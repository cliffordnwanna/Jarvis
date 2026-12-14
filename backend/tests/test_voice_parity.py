"""Voice must have every tool chat has, except a short written list. Each case runs in a fresh interpreter because the tool list is built at import time from
the environment (JARVIS_PORTFOLIO, GOOGLE_CLIENT_ID/SECRET). If someone adds a chat tool and excludes it from voice, or excludes a read tool, this fails."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The only chat tools voice may lack, each with the reason. A new entry needs a reason a person can read.
ALLOWED_VOICE_GAPS = {
    "calendar_create_event": "a calendar write needs a confirmation step a voice-only conversation cannot show",
    "calendar_update_event": "same: a write that needs confirmation",
    "gmail_compose_link": "a compose link has no use without a screen",
    "drive_create_doc": "creating a file needs a preview the owner can read before saying yes",
    "drive_create_sheet": "same: a file write with a written preview",
    "drive_append_sheet": "same: a file write with a written preview",
    "notes_add": "a Notion write: joins voice with the spoken read-back (Batch 6)",
    "notes_append": "same: a Notion write, Batch 6",
    "notion-create-pages": "NOTION_RAW_TOOLS writes: same rule as the notes writes",
    "notion-update-page": "same",
    "notion-create-comment": "same",
}
READ_TOOLS = {"portfolio_read", "gmail_search", "gmail_read", "calendar_list", "drive_search", "drive_read", "drive_list_folder", "drive_recent",
              "notes_recent", "notes_find", "notes_read"}

BASE_ENV = {
    "OPENAI_API_KEY": "sk-dummy", "DEEPGRAM_API_KEY": "dummy", "TOMTOM_API_KEY": "dummy", "TAVILY_API_KEY": "dummy",
    "SUPABASE_URL": "https://dummy.supabase.invalid", "SUPABASE_ANON_KEY": "dummy", "SUPABASE_SERVICE_ROLE_KEY": "dummy",
    "DATABASE_URL": "postgresql://postgres:dummy@db.invalid:5432/postgres", "APP_ENV": "production",
}
CONNECTED = {"JARVIS_PORTFOLIO": "1", "GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "csecret", "PORTFOLIO_TOKEN_KEY": "k" * 40, "DRIVE_V2": "1",
             "NOTION_MCP": "1"}
NOT_CONNECTED = {"JARVIS_PORTFOLIO": "", "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "", "PORTFOLIO_TOKEN_KEY": "", "DRIVE_V2": "",
                 "NOTION_MCP": ""}

PROBE = r'''
import json, sys, dotenv
dotenv.load_dotenv = lambda *a, **k: False
sys.path.insert(0, sys.argv[1])
from backend.agent import ALL_TOOLS
from backend.voice.tool_adapter import get_voice_tools, voice_tool_names, VOICE_EXCLUDED
from backend.voice import honesty
chat = [t.name for t in ALL_TOOLS]
voice = voice_tool_names()
built = [getattr(t, "info", None) and t.info.name for t in get_voice_tools("00000000-0000-4000-8000-000000000001")]
print(json.dumps({"chat": chat, "voice": voice, "built": built, "excluded": sorted(VOICE_EXCLUDED), "capabilities": honesty.capabilities_text(voice)}))
'''


def probe(extra):
    system = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA",
              "APPDATA", "PROGRAMDATA", "PROGRAMFILES", "OS", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL"}
    env = {k: v for k, v in os.environ.items() if k.upper() in system}
    env.update(BASE_ENV)
    env.update(extra)
    with tempfile.TemporaryDirectory() as cwd:
        path = os.path.join(cwd, "probe.py")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(PROBE)
        done = subprocess.run([sys.executable, path, ROOT], env=env, cwd=cwd, capture_output=True, text=True, timeout=180)
    if done.returncode != 0:
        raise AssertionError(done.stderr[-3000:])
    return json.loads(done.stdout.strip().splitlines()[-1])


class VoiceParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.connected = probe(CONNECTED)
        cls.bare = probe(NOT_CONNECTED)

    def test_voice_has_every_chat_tool_except_the_written_list(self):
        chat, voice = set(self.connected["chat"]), set(self.connected["voice"])
        # The raw Notion writes are only registered with NOTION_RAW_TOOLS=1 (off here), so compare against the gaps that exist in chat.
        self.assertEqual(chat - voice, {g for g in ALLOWED_VOICE_GAPS if g in chat}, "voice is missing chat tools beyond the allowed list")
        self.assertEqual(voice - chat, set(), "voice has tools chat does not")

    def test_the_exclusion_list_is_exactly_the_allowed_gaps(self):
        self.assertEqual(set(self.connected["excluded"]), set(ALLOWED_VOICE_GAPS))

    def test_every_chat_read_tool_is_in_voice_when_connected(self):
        for name in READ_TOOLS:
            self.assertIn(name, self.connected["chat"], f"{name} is not registered in chat even with every connector configured")
            self.assertIn(name, self.connected["voice"], f"voice is missing the chat read tool {name}")

    def test_the_registered_tools_are_the_ones_the_sdk_receives(self):
        self.assertEqual(len(self.connected["built"]), len(self.connected["voice"]))
        self.assertEqual(set(self.connected["built"]), set(self.connected["voice"]))

    def test_what_voice_says_it_can_do_follows_what_is_configured(self):
        for word in ("portfolio", "Gmail", "Calendar", "Drive"):
            self.assertIn(word, self.connected["capabilities"].split("Not available")[0], word)
        self.assertNotIn("Not available", self.connected["capabilities"])
        # Unconfigured: no connector tool is registered anywhere, and voice does not promise one.
        self.assertFalse(READ_TOOLS & set(self.bare["chat"]))
        self.assertFalse(READ_TOOLS & set(self.bare["voice"]))
        self.assertIn("Not available in this session", self.bare["capabilities"])
        for word in ("portfolio", "Gmail", "Calendar", "Drive"):
            self.assertNotIn(word, self.bare["capabilities"].split("Not available")[0], word)


if __name__ == "__main__":
    unittest.main()
