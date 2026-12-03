"""Voice session record: signed LiveKit webhooks, app-reported events, per-attempt room names. Offline: the database write is patched."""
import base64
import hashlib
import json
import os
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from livekit.api import AccessToken

from backend.auth import get_current_user
from backend.routers import voice
from backend.voice import events
from backend.voice.conversation import room_belongs_to

USER = "11111111-1111-4111-8111-111111111111"
KEY, SECRET = "APIkeytest", "s" * 40


def signed(body: bytes, key=KEY, secret=SECRET) -> str:
    digest = base64.b64encode(hashlib.sha256(body).digest()).decode()
    return AccessToken(key, secret).with_sha256(digest).to_jwt()


def event_body(event="participant_joined", identity=USER, kind=0, room="jarvis-" + USER):
    return json.dumps({"event": event, "id": "EV_1", "createdAt": "1790000000", "room": {"name": room, "sid": "RM_1"},
                       "participant": {"identity": identity, "sid": "PA_1", "kind": kind}}).encode()


class AppTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(voice.router, prefix="/voice")
        app.dependency_overrides[get_current_user] = lambda: USER
        self.client = TestClient(app)
        self.env = mock.patch.dict(os.environ, {"LIVEKIT_API_KEY": KEY, "LIVEKIT_API_SECRET": SECRET})
        self.env.start()
        self.addCleanup(self.env.stop)

    def post_webhook(self, body, auth):
        with mock.patch.object(events, "record", return_value=True) as rec:
            res = self.client.post("/voice/webhook", content=body, headers={"Authorization": auth, "Content-Type": "application/webhook+json"})
        return res, rec

    def test_a_correctly_signed_webhook_is_recorded_with_the_participant_kind(self):
        body = event_body(identity="agent-AJ_x", kind=4)
        res, rec = self.post_webhook(body, signed(body))
        self.assertEqual(res.status_code, 200)
        source, event, user_id, room, detail = rec.call_args.args
        self.assertEqual((source, event, user_id, room), ("webhook", "participant_joined", None, "jarvis-" + USER))   # an agent identity is not a user id
        self.assertEqual(detail["kind"], "agent")

    def test_a_user_participant_is_attributed_to_the_user(self):
        body = event_body(kind=0)
        _, rec = self.post_webhook(body, signed(body))
        self.assertEqual(rec.call_args.args[2], USER)
        self.assertEqual(rec.call_args.args[4]["kind"], "standard")

    def test_unsigned_wrongly_signed_or_tampered_requests_are_refused_and_nothing_is_written(self):
        body = event_body()
        for label, auth, sent in (("none", "", body), ("wrong secret", signed(body, secret="x" * 40), body),
                                  ("wrong key", signed(body, key="OTHER"), body), ("tampered body", signed(body), body + b" ")):
            res, rec = self.post_webhook(sent, auth)
            self.assertEqual(res.status_code, 401, label)
            rec.assert_not_called()

    def test_app_event_is_accepted_and_stored_without_transcripts(self):
        with mock.patch.object(events, "record", return_value=True) as rec:
            res = self.client.post("/voice/event", json={"outcome": "listening", "seconds_to_listening": 14.2, "build": "abc123", "room": "jarvis-" + USER})
        self.assertEqual(res.status_code, 202)
        self.assertEqual(rec.call_args.args[:3], ("app", "listening", USER))
        self.assertEqual(rec.call_args.args[4], {"seconds_to_listening": 14.2, "build": "abc123"})

    def test_app_event_rejects_unknown_outcomes_and_oversized_fields(self):
        for bad in ({"outcome": "exploded"}, {"outcome": "failed", "reason": "x" * 500}, {"outcome": "listening", "seconds_to_listening": -1}):
            self.assertEqual(self.client.post("/voice/event", json=bad).status_code, 422, bad)

    def test_a_failed_write_never_breaks_the_caller(self):
        with mock.patch("backend.db.postgres.get_supabase", side_effect=RuntimeError("no table")):
            self.assertFalse(events.record("app", "listening"))


class RoomNameTests(unittest.TestCase):
    def test_old_and_per_attempt_room_names_are_accepted_nothing_else(self):
        self.assertTrue(room_belongs_to("jarvis-" + USER, USER))
        self.assertTrue(room_belongs_to("jarvis-" + USER + "-0a1b2c3d", USER))
        for bad in ("jarvis-" + USER + "-0a1b2c3", "jarvis-" + USER + "-0A1B2C3D", "jarvis-" + USER + "-0a1b2c3d-x", "jarvis-" + USER + "x",
                    "jarvis-22222222-2222-4222-8222-222222222222", "", "room"):
            self.assertFalse(room_belongs_to(bad, USER), bad)


if __name__ == "__main__":
    unittest.main()
