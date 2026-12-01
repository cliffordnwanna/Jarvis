import asyncio
import datetime as dt
import os
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.models import BACKGROUND_MODEL, CHAT_MODEL, out_limit
from backend.routers import llm


class ProxyAllowlistTests(unittest.TestCase):
    def body(self, **kw):
        return {"messages": [{"role": "user", "content": "hi"}], **kw}

    def test_configured_models_are_allowed_and_default_is_the_chat_model(self):
        self.assertEqual(llm.CompletionInput(**self.body()).model, CHAT_MODEL)
        self.assertEqual(llm.CompletionInput(**self.body(model=BACKGROUND_MODEL)).model, BACKGROUND_MODEL)

    def test_retiring_or_unknown_models_are_rejected(self):
        for name in ("gpt-4o", "gpt-4o-mini", "unapproved"):
            if name in (CHAT_MODEL, BACKGROUND_MODEL):
                continue
            with self.assertRaises(ValidationError):
                llm.CompletionInput(**self.body(model=name))

    def test_gpt5_models_get_max_completion_tokens_not_max_tokens(self):
        self.assertEqual(out_limit("gpt-5.4-mini", 100), {"max_completion_tokens": 100})
        self.assertEqual(out_limit("gpt-4o-mini", 100), {"max_tokens": 100})


class SummaryTableTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_nonexistent_summaries_table_is_not_queried_by_default(self):
        from backend.context import builder
        calls = []

        def fake(*_a):
            calls.append(1)
            return "S"
        with patch.object(builder, "_get_conversation_summary", fake), patch.dict(os.environ, {"CONTEXT_SUMMARY_TABLE": ""}):
            await builder.build_context(user_id="u", conversation_id="c", current_message="hello there friend", world_state=None,
                                        supabase=None, profile_text="P", world_state_text="W")
        self.assertEqual(calls, [])


class TtsShutdownGuardTests(unittest.TestCase):
    def test_openai_tts_fallback_fails_clearly_after_the_published_shutdown_date(self):
        from backend.voice import tts
        with patch.dict(os.environ, {"VOICE_TTS_PROVIDER": "openai"}), patch.object(tts, "_today", lambda: dt.date(2027, 1, 7)):
            with self.assertRaises(ValueError) as ctx:
                tts.build_tts()
        self.assertIn("2027-01-06", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
