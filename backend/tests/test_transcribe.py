import json
import os
import unittest
from unittest.mock import patch

import httpx

from backend import main
from backend.auth import get_current_user
from backend.voice import deepgram_rest as dg
from backend.voice import keyterms as kt
from backend.voice.speech_text import strip_for_speech

USER = "22222222-2222-2222-2222-222222222222"


class SpeechTextTests(unittest.TestCase):
    def test_markdown_urls_and_sentinels_are_removed(self):
        raw = ("## Plan\n**Bold** and *italic* with `code`.\n- item one\n1. item two\n[a link](https://x.io/path) and https://bare.url/x\n"
               "__TIMER__:60:tea\n```py\nprint(1)\n```\ndone")
        out = strip_for_speech(raw)
        for bad in ("#", "*", "`", "http", "__TIMER__", "print(1)", "](", "- item", "1. item"):
            self.assertNotIn(bad, out)
        for good in ("Plan", "Bold", "italic", "code", "item one", "item two", "a link", "done"):
            self.assertIn(good, out)

    def test_map_sentinels_removed_and_empty_is_empty(self):
        self.assertEqual(strip_for_speech('Here you go\n__MAP_PLACES__:[{"a":1}]\n'), "Here you go")
        self.assertEqual(strip_for_speech("  \n "), "")
        self.assertEqual(strip_for_speech("https://only.a.url"), "")


class KeytermTests(unittest.TestCase):
    TEXTS = ["User's sister is Obiageli Cherry Nwanna.", "User's mum is Uju Nwanna, a lecturer at Nnamdi Azikiwe University.",
             "Her birthday is on August 22.", "User works on the project and her phone is saved."]

    def test_names_mined_by_shape_not_by_a_list(self):
        found = kt.mine_proper_nouns(self.TEXTS)
        for name in ("Obiageli", "Cherry", "Nwanna", "Uju", "Nnamdi", "Azikiwe"):
            self.assertIn(name, found)
        for word in ("Her", "User", "The"):
            self.assertNotIn(word, found)          # seen in lower case ("her"), or only ever sentence-initial

    def test_people_and_display_name_come_first_and_cap_and_budget_apply(self):
        terms = kt.build_from_data("Clifford", ["Somkene Kennedy"], self.TEXTS, max_terms=5, max_tokens=400)
        self.assertEqual(terms[:3], ["Clifford", "Somkene", "Kennedy"])
        self.assertLessEqual(len(terms), 5)
        tiny = kt.build_from_data("Clifford", [], self.TEXTS, max_terms=60, max_tokens=12)
        self.assertLessEqual(sum(kt._estimate_tokens(t) for t in tiny), 12)

    def test_dedupe_case_insensitive_and_short_words_dropped(self):
        self.assertEqual(kt.trim_terms(["Ada", "ada", "Jo", "Ada"], 10, 100), ["Ada"])

    def test_possessive_is_stripped(self):
        self.assertEqual(kt._clean("Nnenna’s"), "Nnenna")

    def test_lookup_failure_never_raises_and_result_is_cached(self):
        kt._cache.clear()
        with patch.object(kt, "_load", side_effect=RuntimeError("db down")):
            self.assertEqual(kt.keyterms_for("u1"), [])
        calls = []
        with patch.object(kt, "_load", lambda u: calls.append(u) or ["Ada"]):
            self.assertEqual(kt.keyterms_for("u2"), ["Ada"])
            self.assertEqual(kt.keyterms_for("u2"), ["Ada"])
        self.assertEqual(calls, ["u2"])


class DeepgramRestTests(unittest.IsolatedAsyncioTestCase):
    def test_every_request_opts_out_of_model_improvement(self):
        self.assertIn(("mip_opt_out", "true"), dg.listen_params([]))
        self.assertIn(("mip_opt_out", "true"), dg.speak_params())

    def test_keyterms_are_repeated_parameters(self):
        params = dg.listen_params(["Obiageli", "Uju"])
        self.assertEqual([v for k, v in params if k == "keyterm"], ["Obiageli", "Uju"])

    async def test_transcribe_sends_optout_and_parses(self):
        seen = {}

        def handler(request: httpx.Request):
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("authorization")
            seen["ct"] = request.headers.get("content-type")
            return httpx.Response(200, json={"metadata": {"duration": 4.2},
                                             "results": {"channels": [{"alternatives": [{"transcript": " hello there "}]}]}})

        with patch.dict(os.environ, {"DEEPGRAM_API_KEY": "k"}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                out = await dg.transcribe(b"audio", "audio/webm;codecs=opus", ["Obiageli"], client=c)
        self.assertEqual(out, {"text": "hello there", "duration_s": 4.2})
        self.assertIn("mip_opt_out=true", seen["url"])
        self.assertIn("keyterm=Obiageli", seen["url"])
        self.assertEqual(seen["auth"], "Token k")
        self.assertEqual(seen["ct"], "audio/webm;codecs=opus")

    async def test_error_status_does_not_leak_the_response_body(self):
        def handler(request):
            return httpx.Response(402, text="secret transcript text echoed back")
        with patch.dict(os.environ, {"DEEPGRAM_API_KEY": "k"}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                with self.assertRaises(dg.DeepgramError) as ctx:
                    await dg.transcribe(b"a", "audio/webm", [], client=c)
        self.assertNotIn("secret", str(ctx.exception))

    async def test_missing_key_is_503(self):
        with patch.dict(os.environ, {"DEEPGRAM_API_KEY": ""}):
            with self.assertRaises(dg.DeepgramError) as ctx:
                await dg.transcribe(b"a", "audio/webm", [])
        self.assertEqual(ctx.exception.status, 503)

    async def test_speak_sends_optout_and_returns_audio(self):
        seen = {}

        def handler(request: httpx.Request):
            seen["url"], seen["body"] = str(request.url), json.loads(request.content)
            return httpx.Response(200, content=b"MP3DATA")
        with patch.dict(os.environ, {"DEEPGRAM_API_KEY": "k"}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
                self.assertEqual(await dg.speak("hello", client=c), b"MP3DATA")
        self.assertIn("mip_opt_out=true", seen["url"])
        self.assertEqual(seen["body"], {"text": "hello"})


class EndpointTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        main.app.dependency_overrides[get_current_user] = lambda: USER
        self.addCleanup(main.app.dependency_overrides.clear)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app, raise_app_exceptions=False),
                                        base_url="http://offline.invalid")
        self.addAsyncCleanup(self.client.aclose)
        from backend.middleware import rate_limit
        rate_limit._request_counts.clear()

    async def test_auth_is_required(self):
        main.app.dependency_overrides.clear()
        r = await self.client.post("/transcribe", content=b"x", headers={"content-type": "audio/webm"})
        self.assertIn(r.status_code, (401, 403))
        r = await self.client.post("/speak", json={"text": "hi"})
        self.assertIn(r.status_code, (401, 403))

    async def test_transcribe_happy_path_returns_only_text_fields(self):
        async def fake(audio, ct, terms, client=None):
            return {"text": "who is my sister", "duration_s": 3.14159}
        with patch.object(dg, "transcribe", fake), patch("backend.routers.transcribe.keyterms_for", lambda u: ["Uju"]):
            r = await self.client.post("/transcribe", content=b"\x1a\x45audio", headers={"content-type": "audio/webm;codecs=opus"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"text": "who is my sister", "duration_s": 3.1, "language": "en"})

    async def test_rejects_wrong_type_empty_and_oversize(self):
        r = await self.client.post("/transcribe", content=b"x", headers={"content-type": "text/plain"})
        self.assertEqual(r.status_code, 415)
        r = await self.client.post("/transcribe", content=b"", headers={"content-type": "audio/webm"})
        self.assertEqual(r.status_code, 422)
        with patch.dict(os.environ, {"TRANSCRIBE_MAX_BYTES": "1000"}):
            r = await self.client.post("/transcribe", content=b"a" * 6000, headers={"content-type": "audio/webm"})
        self.assertEqual(r.status_code, 413)

    async def test_two_megabyte_audio_passes_the_body_limit_but_other_routes_stay_at_256k(self):
        async def fake(audio, ct, terms, client=None):
            return {"text": "ok", "duration_s": 5}
        with patch.object(dg, "transcribe", fake), patch("backend.routers.transcribe.keyterms_for", lambda u: []):
            r = await self.client.post("/transcribe", content=b"a" * (1_500_000), headers={"content-type": "audio/webm"})
        self.assertEqual(r.status_code, 200)
        r = await self.client.post("/speak", content=b"a" * 300_000, headers={"content-type": "application/json"})
        self.assertEqual(r.status_code, 413)

    async def test_too_long_recording_is_refused_after_transcription(self):
        async def fake(audio, ct, terms, client=None):
            return {"text": "long", "duration_s": 200}
        with patch.object(dg, "transcribe", fake), patch("backend.routers.transcribe.keyterms_for", lambda u: []):
            r = await self.client.post("/transcribe", content=b"a", headers={"content-type": "audio/webm"})
        self.assertEqual(r.status_code, 413)

    async def test_kill_switches_return_404(self):
        with patch.dict(os.environ, {"ENABLE_TRANSCRIBE": "0", "ENABLE_SPEAK": "0"}):
            r = await self.client.post("/transcribe", content=b"x", headers={"content-type": "audio/webm"})
            self.assertEqual(r.status_code, 404)
            r = await self.client.post("/speak", json={"text": "hi"})
            self.assertEqual(r.status_code, 404)

    async def test_provider_failure_is_a_clean_502(self):
        async def fake(audio, ct, terms, client=None):
            raise dg.DeepgramError(402)
        with patch.object(dg, "transcribe", fake), patch("backend.routers.transcribe.keyterms_for", lambda u: []):
            r = await self.client.post("/transcribe", content=b"a", headers={"content-type": "audio/webm"})
        self.assertEqual(r.status_code, 502)
        self.assertNotIn("402", r.text)

    async def test_speak_strips_markdown_and_truncates_at_a_sentence(self):
        sent = {}

        async def fake(text, client=None):
            sent["text"] = text
            return b"MP3"
        long_text = "**Hello** [link](https://x.io). " + ("This is a sentence. " * 200)
        with patch.object(dg, "speak", fake), patch.dict(os.environ, {"SPEAK_MAX_CHARS": "300"}):
            r = await self.client.post("/speak", json={"text": long_text})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "audio/mpeg")
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertNotIn("*", sent["text"])
        self.assertNotIn("http", sent["text"])
        self.assertLessEqual(len(sent["text"]), 300)
        self.assertTrue(sent["text"].endswith("."))

    async def test_speak_with_nothing_readable_is_422(self):
        r = await self.client.post("/speak", json={"text": "https://only.a.url"})
        self.assertEqual(r.status_code, 422)

    async def test_rate_limit_is_20_per_minute(self):
        async def fake(audio, ct, terms, client=None):
            return {"text": "x", "duration_s": 1}
        codes = []
        with patch.object(dg, "transcribe", fake), patch("backend.routers.transcribe.keyterms_for", lambda u: []):
            for _ in range(22):
                codes.append((await self.client.post("/transcribe", content=b"a", headers={"content-type": "audio/webm"})).status_code)
        self.assertEqual(codes.count(200), 20)
        self.assertEqual(codes[-1], 429)

    async def test_logs_never_contain_the_transcript(self):
        async def fake(audio, ct, terms, client=None):
            return {"text": "my secret family name is Uju", "duration_s": 2}
        with patch.object(dg, "transcribe", fake), patch("backend.routers.transcribe.keyterms_for", lambda u: ["Uju"]):
            with self.assertLogs("backend.routers.transcribe", level="INFO") as logs:
                await self.client.post("/transcribe", content=b"a", headers={"content-type": "audio/webm"})
        joined = " ".join(logs.output)
        self.assertNotIn("secret", joined)
        self.assertNotIn("Uju", joined)
        self.assertIn("chars=", joined)


if __name__ == "__main__":
    unittest.main()
