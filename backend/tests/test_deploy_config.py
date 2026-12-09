import json
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class DeployConfigTests(unittest.TestCase):
    """A byte-order mark in vercel.json (PowerShell 5.1 writes one by default) makes Vercel refuse the whole deploy."""

    def test_vercel_json_is_plain_utf8_json_with_the_api_region(self):
        raw = open(os.path.join(ROOT, "vercel.json"), "rb").read()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), "vercel.json must not start with a BOM")
        config = json.loads(raw.decode("utf-8"))
        self.assertEqual(config["framework"], "fastapi")
        self.assertEqual(config["regions"], ["lhr1"])
        # Git deploys of the API: only main builds. Exit 0 = skip, so the command must be true for every OTHER branch.
        # It must NOT use git: .vercelignore removes .git before this command runs, so `git diff` fails and the whole deploy ends in Error
        # (tried 2026-12-09, both projects). Skipping builds by changed folder needs another mechanism.
        self.assertEqual(config["ignoreCommand"], '[ "$VERCEL_GIT_COMMIT_REF" != "main" ]')   # next to Supabase (eu-west-2): each database call is about 100 ms cheaper than from iad1
        self.assertNotIn("git ", config["ignoreCommand"])

    def test_frontend_vercel_json_is_plain_utf8_and_declares_nextjs(self):
        raw = open(os.path.join(ROOT, "frontend", "vercel.json"), "rb").read()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        config = json.loads(raw.decode("utf-8"))
        self.assertEqual(config["framework"], "nextjs")
        self.assertNotIn("git ", config.get("ignoreCommand", ""))


if __name__ == "__main__":
    unittest.main()
