"""
JARVIS LiveKit Voice Agent.

Reverted from a Pipecat-based rewrite back to the LiveKit Agents SDK
(the architecture this file already used before Phase 6 started): LiveKit
Agents already provides automatic worker dispatch, VAD, interruption
handling, and a tool-calling agent session -- Pipecat added no capability
this SDK lacks for this use case, and its LiveKit integration in the
installed version (confirmed by direct inspection) has no automatic job
dispatch, which would have required spawning a worker process per session
from FastAPI -- unnecessary process-management complexity avoided by
staying on this SDK.

What changed from the pre-Phase-6 version of this file (confirmed by
reading that version in full before rewriting):
  - stt: openai.STT("whisper-1") [batch] -> deepgram.STT (streaming,
    interim_results=True by default, model="nova-3" by default -- both
    confirmed via inspect.signature(deepgram.STT.__init__))
  - llm: gpt-4o-mini (unchanged model choice, kept per explicit cost
    instruction to use gpt-4o-mini everywhere rather than gpt-4o)
  - vad: none -> silero.VAD.load() passed to AgentSession(vad=...) --
    confirmed via inspect.signature(AgentSession.__init__) that vad,
    allow_interruptions, min_interruption_duration, and
    min_interruption_words are all real, directly supported parameters;
    the previous file simply never passed vad= at all.
  - tools: 15 independently-reimplemented @function_tool methods on
    JARVISAgent, duplicating (and drifted from) backend/tools/* ->
    backend/voice/tool_adapter.py wraps the SAME tool objects backend/
    agent.py uses. One registry, two calling conventions.
  - memory: zero access to Mem0/memory_files -> backend/voice/context.py
    builds the same BASE_SYSTEM_PROMPT + memory index + Mem0 recall text
    comment.py's.
  - conversation identity: voice was invisible to the conversations/
    messages tables -> every turn is persisted through backend/voice/
    conversation.py, the same tables and insert shape as text chat.

cli.run_app(WorkerOptions(...)) is kept as the startup mechanism exactly
as it was -- confirmed still valid against livekit-agents==1.8.5 by
inspecting cli.run_app and WorkerOptions directly. The LiveKit docs
describe this as a legacy CLI path in favor of `lk agent ...`, but
migrating the startup mechanism is a deployment concern, not a Phase 6
voice-capability concern, per explicit instruction to not let that
derail this phase.
"""
import os
import asyncio
import logging
import time
from dotenv import load_dotenv
load_dotenv()

from livekit import agents
from livekit.agents import AgentSession, Agent, JobContext, WorkerOptions, TurnHandlingOptions, cli
from livekit.agents import stt as lk_stt
from livekit.agents.voice.turn import InterruptionOptions
from livekit.plugins import deepgram, openai, silero

from backend.db.postgres import get_supabase
from backend.db.cache import cache_get
from backend.voice.tool_adapter import get_voice_tools, voice_tool_names
from backend.voice.context import build_voice_system_prompt, shared_context_texts
from backend.voice.idle import IdleWatchdog, idle_seconds
from backend.voice.tts import build_tts
from backend.voice.providers import build_stt, build_llm, gemini_fallback_configured as gemini_on
from backend.voice import turn_log, tool_select
from backend.voice.pronunciation import tts_text_transforms
from backend.voice.conversation import validate_voice_identity, persist_voice_turn, load_voice_history
from backend.models import CHAT_MODEL

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)


FILLER_TEXT = "One moment."          # said once per turn when a tool is slow; never saved to the conversation, never a claim of a result


class VoiceObserver:
    """What the tool wrapper reports to: the spoken filler for a slow tool and the per-turn record. `session` is set once it exists."""

    def __init__(self, recorder: "turn_log.TurnRecorder"):
        self.recorder = recorder
        self.session = None

    def tool_slow(self, name: str) -> None:
        if self.session is None or self.recorder.filler:
            return
        self.recorder.used_filler()
        self.session.say(FILLER_TEXT, add_to_chat_ctx=False)

    def tool_done(self, name: str, ms: int, outcome: str) -> None:
        self.recorder.tool(name, ms, outcome)


class JarvisVoiceAgent(Agent):
    """Same agent as before; the only difference is that it logs speech-to-text confidence."""

    def __init__(self, *args, user_id: str = "", tool_names=(), **kwargs):
        super().__init__(*args, **kwargs)
        self._user_id = user_id
        self.tool_names = frozenset(tool_names)      # what this session can actually call: capability answers and notices come from it
        self.selection = tool_select.ToolSelection(self.tool_names)   # which tool descriptions the model sees this turn (backend/voice/tool_select.py)
        self.turn_tools: set[str] = set()             # tools run since the user last spoke
        self.last_reply = ""                          # the previous assistant reply (a bare "that's wrong" is about it)
        self.corrected = False                        # one spoken correction per user turn, never a loop

    async def on_user_turn_completed(self, turn_ctx, new_message):
        """Runs after the user's turn ends and before the model answers: add labelled memory facts for THIS turn
        only (turn_ctx is a per-turn copy). Bounded by VOICE_RETRIEVAL_BUDGET_MS; failures never block the reply."""
        from backend.voice.retrieval import retrieve_for_turn
        from backend.voice import honesty
        text = new_message.text_content or ""
        self.turn_tools = set()
        self.corrected = False
        try:
            # Honesty notices for this turn only (never stored): a source with no tool, and a disputed location/weather/time answer.
            for note in (honesty.unavailable_notice(text, self.tool_names), honesty.dispute_instruction(text, self.last_reply)):
                if note:
                    logger.info("[faithfulness] voice turn note: %s", note.split(".")[0][:60])
                    turn_ctx.add_message(role="system", content=note)
        except Exception:
            logger.exception("[faithfulness] voice notice failed")
        # The tool chooser (one embedding call) runs alongside the memory lookup, so it adds no time when the lookup is the slower of the two.
        chosen_task = asyncio.ensure_future(tool_select.choose(text))
        try:
            block, _status, _ms = await retrieve_for_turn(text, self._user_id)
            if block:
                turn_ctx.add_message(role="system", content=block)
        except Exception:
            logger.exception("[voice-metrics] per-turn retrieval hook failed")
        try:
            self.selection.new_turn(await asyncio.wait_for(chosen_task, timeout=1.0))
        except Exception:
            self.selection.new_turn([])                # no answer in time: show every tool, exactly as before
            chosen_task.cancel()

    async def llm_node(self, chat_ctx, tools, model_settings):
        # Only the schemas sent to the model change; every tool stays registered, so any call it makes can still run.
        async for chunk in Agent.default.llm_node(self, chat_ctx, self.selection.visible(tools), model_settings):
            yield chunk

    async def stt_node(self, audio, model_settings):
        # Pass every speech event through untouched; just record how sure Deepgram was about each final
        # transcript. Numbers and lengths only: the transcript text itself is never logged here.
        async for event in Agent.default.stt_node(self, audio, model_settings):
            try:
                if getattr(event, "type", None) == lk_stt.SpeechEventType.FINAL_TRANSCRIPT and event.alternatives:
                    alt = event.alternatives[0]
                    logger.info("[voice-metrics] stt_final confidence=%.2f speaker=%s chars=%d language=%s",
                                alt.confidence or 0.0, alt.speaker_id, len(alt.text or ""), alt.language)
            except Exception:
                logger.exception("[voice-metrics] stt confidence logging failed")
            yield event


async def entrypoint(ctx: JobContext):
    boot = time.monotonic()
    phases: dict = {}
    recorder = turn_log.TurnRecorder()
    observer = VoiceObserver(recorder)

    def phase(name: str) -> None:
        phases[name] = round(time.monotonic() - boot, 2)
        logger.info("[voice-boot] %s at +%.2fs job=%s room=%s", name, time.monotonic() - boot, ctx.job.id, ctx.room.name)

    try:
        phase("job received")                      # the worker took the dispatch; if this line never appears the dispatch found no worker
        await ctx.connect()
        phase("connected to room")

        import json
        participant = await ctx.wait_for_participant()
        phase("user joined")
        # Sync Supabase calls inside: run off the event loop (they blocked audio for 125-441 ms).
        user_id, conversation_id = await asyncio.to_thread(
            validate_voice_identity, ctx.room.name, participant.identity, participant.metadata,
        )

        phase("identity validated")
        tool_names = voice_tool_names()
        shared = await shared_context_texts(user_id)
        system_prompt = await build_voice_system_prompt(user_id, shared=shared, tool_names=tool_names)
        phase("system prompt built")
        logger.info("[livekit] shared text/voice context: %s", "on" if shared else "off")
        logger.info(f"[livekit] System prompt built: {len(system_prompt)} chars")

        tools = get_voice_tools(user_id, observer)
        # Names only: which owner-data tools this session has (the answer to "why can't it read my Drive" is here).
        logger.info("[livekit] tools registered: %d; owner-data tools: %s", len(tool_names),
                    sorted(n for n in tool_names if n.startswith(("portfolio_", "gmail_", "calendar_", "drive_"))))
        # Continue this conversation if it already has turns (typed or spoken earlier).
        from livekit.agents import llm as lk_llm
        history = await load_voice_history(conversation_id, user_id)
        chat_ctx = lk_llm.ChatContext.empty()
        for turn in history:
            chat_ctx.add_message(role=turn["role"], content=turn["content"])
        logger.info("[livekit] seeded %d earlier turn(s) into the voice session", len(history))
        from backend.tools import registry as tool_registry
        selection_on = tool_registry.enabled()          # the same switch as chat (JARVIS_TOOL_REGISTRY=1); off = every tool shown every turn
        agent = JarvisVoiceAgent(instructions=system_prompt, tools=tools, chat_ctx=chat_ctx, user_id=user_id, tool_names=tool_names)
        if selection_on:
            await agent.update_tools(list(agent.tools) + [tool_select.rescue_tool(agent.selection)])
            asyncio.create_task(tool_registry._tool_vectors())      # embed the tool descriptions once, now, not on the first question
        logger.info("[livekit] per-turn tool selection: %s", "on" if selection_on else "off")

        vad = silero.VAD.load(
            min_silence_duration=0.7,
            activation_threshold=0.6,
            min_speech_duration=0.25,
        )
        session = AgentSession(
            # Deepgram nova-3 (English, interim results, speaker labels logged but never acted on) with an automatic OpenAI backup:
            # backend/voice/providers.py. The model is OpenAI alone unless the Gemini backup secrets are set.
            stt=build_stt(vad),
            llm=build_llm(),
            tts=build_tts(),  # provider/voice from env (backend/voice/tts.py); VOICE_TTS_PROVIDER=openai is the rollback
            # Same two SDK default filters as before; VOICE_PRONUNCIATION (default off) adds a name respeller (backend/voice/pronunciation.py).
            tts_text_transforms=tts_text_transforms(),
            # Silero 1.8.5 durations are seconds; activation_threshold is
            # its supported threshold name. This stack has no noise
            # cancellation beyond Silero VAD.
            vad=vad,
            # allow_interruptions=True is deprecated in this version
            # (confirmed by the deprecation warning it raises directly);
            # turn_handling=TurnHandlingOptions(interruption=...) is the
            # real, current replacement, confirmed via the TypedDict's own
            # __annotations__.
            turn_handling=TurnHandlingOptions(
                interruption=InterruptionOptions(enabled=True, mode="vad"),
            ),
        )

        session_started = time.monotonic()                   # for the daily voice-minute cap: every saved turn carries its session id and elapsed seconds
        session_id = f"{int(time.time())}-{ctx.room.name[-8:]}"
        transcript_publish_lock = asyncio.Lock()

        async def _publish_transcript(transcript_text: str, is_final: bool, role: str = "user") -> None:
            payload = json.dumps({
                "type": "transcript",
                "role": role,
                "text": transcript_text,
                "final": is_final,
            }).encode()
            try:
                async with transcript_publish_lock:
                    await ctx.room.local_participant.publish_data(payload, reliable=True)
            except Exception:
                logger.exception("[livekit] transcript publish failed")

        # Preserve the SDK's synchronous event callback contract; the
        # scheduled coroutine awaits the async room data publish operation.
        @session.on("user_input_transcribed")
        def _on_user_input_transcribed(event):
            transcript_text = event.transcript
            if not transcript_text:
                return
            if event.is_final and event.speaker_id:
                logger.info(f"[livekit] speaker_id={event.speaker_id} transcript={transcript_text!r}")
            asyncio.create_task(_publish_transcript(transcript_text, event.is_final))

        # Confirmed via direct source inspection (grepped AgentSession's own
        # .emit() calls) that the real event is "conversation_item_added"
        # with a ConversationItemAddedEvent(item=ChatMessage) payload --
        # not "user_speech_committed"/"agent_speech_committed", which don't
        # exist on this SDK version. item.role is one of
        # developer/system/user/assistant; item.text_content gives the
        # plain string (content itself is list[ChatContent], not str).
        @session.on("conversation_item_added")
        def _on_conversation_item(event):
            item = event.item
            if not hasattr(item, "role") or item.role not in ("user", "assistant"):
                return
            text = item.text_content
            if text:
                persist_queue.put_nowait((item.role, text, time.monotonic() - session_started))
                if item.role == "assistant":
                    # The page already renders any final transcript by role; until now only the user's lines were sent.
                    asyncio.create_task(_publish_transcript(text, True, "assistant"))
                    agent.last_reply = text
                    # Same rule as chat: a reply that claims a check or an action while no tool ran gets corrected, once per user turn.
                    # (Chat holds the first sentence back; the voice SDK streams audio, so here the correction follows the claim.)
                    try:
                        from backend.voice import honesty
                        fix = honesty.claim_correction(text, bool(agent.turn_tools))
                        if fix and not agent.corrected:
                            agent.corrected = True
                            logger.info("[faithfulness] voice reply claimed a check with no tool call: correcting once")
                            session.generate_reply(instructions=fix)
                    except Exception:
                        logger.exception("[faithfulness] voice correction failed")

        # One serialized writer per session: DB calls run in a thread (never on the audio loop) and turns
        # are saved in the order they happened. Drained on shutdown so the last turn is not lost.
        persist_queue: asyncio.Queue = asyncio.Queue()

        async def _persist_worker():
            while True:
                role, text, elapsed = await persist_queue.get()
                try:
                    await persist_voice_turn(conversation_id, user_id, role, text, session=session_id, elapsed_s=elapsed)
                except Exception as exc:
                    logger.error("[livekit] voice turn persistence failed (%s)", type(exc).__name__)
                finally:
                    persist_queue.task_done()

        persist_task = asyncio.create_task(_persist_worker())

        async def _drain_persist():
            try:
                await asyncio.wait_for(persist_queue.join(), timeout=10)
            except asyncio.TimeoutError:
                logger.error("[livekit] %d voice turn(s) not saved before shutdown", persist_queue.qsize())
            persist_task.cancel()

        ctx.add_shutdown_callback(_drain_persist)

        # ---- Timing / tool visibility (names and numbers only: no transcripts, no tool arguments) ----
        marks = {"user_stopped": None}

        @session.on("user_state_changed")
        def _on_user_state(event):
            if event.new_state == "speaking":
                marks["user_stopped"] = None          # the user (or someone nearby) is still talking: restart the clock
                recorder.user_speaking()
            elif event.old_state == "speaking":
                marks["user_stopped"] = event.created_at
                recorder.user_done(event.created_at)

        @session.on("agent_state_changed")
        def _on_agent_state(event):
            if event.new_state == "speaking":
                recorder.agent_speaking(event.created_at)
            elif event.old_state == "speaking":
                detail = recorder.take()               # the reply just ended: one row for this turn
                if detail:
                    detail["tools_shown"] = len(agent.selection.shown) if agent.selection.shown else None   # None = all tools were shown
                    logger.info("[voice-metrics] turn_row ttfa_ms=%s prompt_tokens=%s tools=%s", detail.get("ttfa_ms"), detail.get("prompt_tokens"),
                                [t["name"] for t in detail["tools"]])
                    asyncio.create_task(turn_log.write(turn_log.TURN_EVENT, user_id, ctx.room.name, detail))
            # Only a fresh reply counts (thinking -> speaking). The old version fired on every speaking
            # transition, which produced three identical 2,707 ms readings.
            if event.new_state == "speaking" and event.old_state == "thinking" and marks["user_stopped"] is not None:
                ms = int((event.created_at - marks["user_stopped"]) * 1000)
                logger.info("[voice-metrics] time_to_first_audio_ms=%d (user stopped -> agent starts speaking)", ms)
                marks["user_stopped"] = None

        # Second, independent estimate per reply: end-of-utterance delay + first LLM token + first TTS byte
        # (each reported by the SDK for the same speech_id). Excludes tool time and playout buffering.
        parts: dict = {}

        @session.on("metrics_collected")
        def _on_metrics(event):
            m = event.metrics
            kind = getattr(m, "type", "")
            recorder.metric(kind, m)
            sid = getattr(m, "speech_id", None)
            rec = parts.setdefault(sid, {}) if sid else {}
            if kind == "llm_metrics":
                rec["llm"] = m.ttft or 0
                logger.info("[voice-metrics] llm ttft_ms=%d prompt_tokens=%s cached=%s completion_tokens=%s",
                            int((m.ttft or 0) * 1000), m.prompt_tokens, m.prompt_cached_tokens, m.completion_tokens)
            elif kind == "tts_metrics":
                rec["tts"] = m.ttfb or 0
                logger.info("[voice-metrics] tts ttfb_ms=%d audio_s=%.1f", int((m.ttfb or 0) * 1000), m.audio_duration or 0)
                if {"eou", "llm", "tts"} <= rec.keys():
                    logger.info("[voice-metrics] reply_latency_estimate_ms=%d (eou %d + llm %d + tts %d)",
                                int(sum(rec[k] for k in ("eou", "llm", "tts")) * 1000),
                                int(rec["eou"] * 1000), int(rec["llm"] * 1000), int(rec["tts"] * 1000))
                    parts.pop(sid, None)
            elif kind == "eou_metrics":
                rec["eou"] = m.end_of_utterance_delay or 0
                logger.info("[voice-metrics] end_of_utterance_delay_ms=%d transcription_delay_ms=%d",
                            int((m.end_of_utterance_delay or 0) * 1000), int((m.transcription_delay or 0) * 1000))

        @session.on("function_tools_executed")
        def _on_tools(event):
            logger.info("[voice-metrics] tools_executed names=%s", [c.name for c in event.function_calls])
            agent.turn_tools.update(c.name for c in event.function_calls)

        observer.session = session
        # record=False: LiveKit stores none of this session's audio, transcript, traces or logs. Voice now reads email, Drive and the portfolio, and
        # our own numbers-only record (voice_events) is what we use to measure it.
        # Inbound noise filter: off unless VOICE_NOISE_MODE is set (backend/voice/noise.py); the app's solo/shared choice rides in the signed metadata.
        from backend.voice import noise
        try:
            noise_hint = (json.loads(participant.metadata or "{}") or {}).get("noise")
        except (TypeError, ValueError, AttributeError):
            noise_hint = None
        noise_opts, noise_mode = noise.room_options(noise_hint if isinstance(noise_hint, str) else None)
        if noise_opts is None:
            await session.start(room=ctx.room, agent=agent, record=False)
        else:
            await session.start(room=ctx.room, agent=agent, record=False, room_options=noise_opts)
        phase("session started")
        asyncio.create_task(turn_log.write(turn_log.BOOT_EVENT, user_id, ctx.room.name,
                                           {"phases_s": dict(phases), "tools": len(tool_names), "fallback_model": gemini_on(),
                                            "noise": noise_mode}))
        logger.info("[livekit] Session started; agent is listening")

        # ---- Idle auto-disconnect (backend/voice/idle.py) ----
        async def _on_idle():
            logger.info("[livekit] idle for %ss: leaving the room", idle_seconds())
            await _publish_control({"type": "idle_disconnect"})
            await session.aclose()
            ctx.shutdown(reason="idle")

        async def _publish_control(payload: dict) -> None:
            try:
                await ctx.room.local_participant.publish_data(json.dumps(payload).encode(), reliable=True)
            except Exception:
                logger.exception("[livekit] control publish failed")

        watchdog = IdleWatchdog(
            idle_seconds(), _on_idle,
            busy=lambda: session.agent_state in ("thinking", "speaking") or session.user_state == "speaking",
        )
        watchdog.start()
        async def _stop_watchdog():
            watchdog.stop()

        ctx.add_shutdown_callback(_stop_watchdog)
        session.on("user_state_changed", lambda _e: watchdog.touch())
        session.on("agent_state_changed", lambda _e: watchdog.touch())

    except Exception as e:
        logger.error(f"[livekit] Entrypoint crashed: {e}", exc_info=True)
        raise


if __name__ == "__main__":
    # Measured (4 processes importing this module at once on 2 cores): 10 to 12.4 s each against the SDK's default 10 s
    # initialize_process_timeout, which kills a process that is merely slow. One idle process (this is a single-user assistant) removes the
    # contention; the timeout is raised so a slow cold container is not mistaken for a hung one.
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint, initialize_process_timeout=45.0, num_idle_processes=1))
