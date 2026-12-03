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
from backend.voice.tool_adapter import get_voice_tools
from backend.voice.context import build_voice_system_prompt, shared_context_texts
from backend.voice.ptt import IdleWatchdog, PttController, idle_seconds, parse_control, ptt_allowed
from backend.voice.tts import build_tts
from backend.voice.pronunciation import tts_text_transforms
from backend.voice.conversation import validate_voice_identity, persist_voice_turn, load_voice_history
from backend.models import CHAT_MODEL

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)


class JarvisVoiceAgent(Agent):
    """Same agent as before; the only difference is that it logs speech-to-text confidence."""

    def __init__(self, *args, user_id: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self._user_id = user_id

    async def on_user_turn_completed(self, turn_ctx, new_message):
        """Runs after the user's turn ends and before the model answers: add labelled memory facts for THIS turn
        only (turn_ctx is a per-turn copy). Bounded by VOICE_RETRIEVAL_BUDGET_MS; failures never block the reply."""
        from backend.voice.retrieval import retrieve_for_turn
        try:
            block, _status, _ms = await retrieve_for_turn(new_message.text_content or "", self._user_id)
            if block:
                turn_ctx.add_message(role="system", content=block)
        except Exception:
            logger.exception("[voice-metrics] per-turn retrieval hook failed")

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
    try:
        await ctx.connect()

        import json
        participant = await ctx.wait_for_participant()
        # Sync Supabase calls inside: run off the event loop (they blocked audio for 125-441 ms).
        user_id, conversation_id = await asyncio.to_thread(
            validate_voice_identity, ctx.room.name, participant.identity, participant.metadata,
        )

        # Push-to-talk is requested by the page through the token metadata, so page and worker always agree.
        try:
            ptt_mode = bool(json.loads(participant.metadata).get("ptt")) and ptt_allowed()
        except (TypeError, ValueError, AttributeError):
            ptt_mode = False

        shared = await shared_context_texts(user_id)
        system_prompt = await build_voice_system_prompt(user_id, shared=shared)
        logger.info("[livekit] shared text/voice context: %s", "on" if shared else "off")
        logger.info(f"[livekit] System prompt built: {len(system_prompt)} chars")

        tools = get_voice_tools(user_id)
        # Continue this conversation if it already has turns (typed or spoken earlier).
        from livekit.agents import llm as lk_llm
        history = await load_voice_history(conversation_id, user_id)
        chat_ctx = lk_llm.ChatContext.empty()
        for turn in history:
            chat_ctx.add_message(role=turn["role"], content=turn["content"])
        logger.info("[livekit] seeded %d earlier turn(s) into the voice session", len(history))
        agent = JarvisVoiceAgent(instructions=system_prompt, tools=tools, chat_ctx=chat_ctx, user_id=user_id)

        session = AgentSession(
            stt=deepgram.STT(
                model="nova-3",
                # "multi" (code-switching) misdetected a short first utterance as Turkish and the
                # agent answered in Turkish (2026-11-30 session). Pin English.
                language="en",
                interim_results=True,
                # Confirmed via inspect.signature(deepgram.STT.__init__) and
                # by reading the plugin's stt.py: enable_diarization=True
                # makes Deepgram tag each transcribed word with a speaker
                # label, which the plugin reduces to one speaker_id per
                # utterance (majority vote across words) and which flows
                # through to UserInputTranscribedEvent.speaker_id (confirmed
                # via grep of livekit.agents.voice.agent_activity/events).
                # Enabled here only to capture and log that label -- JARVIS
                # does not yet change behavior based on it (e.g. does not
                # announce a second speaker), since this is a single-user
                # assistant today, not a meeting transcriber.
                enable_diarization=True,
                api_key=os.getenv("DEEPGRAM_API_KEY"),
            ),
            llm=openai.LLM(model=CHAT_MODEL),
            tts=build_tts(),  # provider/voice from env (backend/voice/tts.py); VOICE_TTS_PROVIDER=openai is the rollback
            # Same two SDK default filters as before; VOICE_PRONUNCIATION (default off) adds a name respeller (backend/voice/pronunciation.py).
            tts_text_transforms=tts_text_transforms(),
            # Silero 1.8.5 durations are seconds; activation_threshold is
            # its supported threshold name. This stack has no noise
            # cancellation beyond Silero VAD.
            vad=silero.VAD.load(
                min_silence_duration=0.7,
                activation_threshold=0.6,
                min_speech_duration=0.25,
            ),
            # allow_interruptions=True is deprecated in this version
            # (confirmed by the deprecation warning it raises directly);
            # turn_handling=TurnHandlingOptions(interruption=...) is the
            # real, current replacement, confirmed via the TypedDict's own
            # __annotations__.
            turn_handling=TurnHandlingOptions(
                interruption=InterruptionOptions(enabled=True, mode="vad"),
                # Push-to-talk: the turn ends only when the page says "end" (commit_user_turn).
                **({"turn_detection": "manual"} if ptt_mode else {}),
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
            elif event.old_state == "speaking":
                marks["user_stopped"] = event.created_at

        @session.on("agent_state_changed")
        def _on_agent_state(event):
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

        await session.start(room=ctx.room, agent=agent)
        logger.info("[livekit] Session started; waiting for user input (ptt=%s)", ptt_mode)

        # ---- Push-to-talk and idle auto-disconnect (backend/voice/ptt.py) ----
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

        if ptt_mode:
            ptt = PttController(session, on_activity=watchdog.touch)
            ptt.mute()                    # nothing is transcribed until the button is held

            def _on_data(packet):
                if packet.participant is None or packet.participant.identity != user_id:
                    return                # only the owner of this room can drive the turn
                state = parse_control(packet.data)
                if state is None:
                    return
                if state == "end":
                    marks["user_stopped"] = time.time()   # release = end of the user's turn, for time_to_first_audio
                asyncio.create_task(ptt.handle(state))

            ctx.room.on("data_received", _on_data)

    except Exception as e:
        logger.error(f"[livekit] Entrypoint crashed: {e}", exc_info=True)
        raise


if __name__ == "__main__":
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))
