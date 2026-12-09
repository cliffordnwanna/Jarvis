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
        # ...and a main push builds only when API files changed (exit 0 = skip). git diff errors (shallow clone) exit non-zero, so they build.
        cmd = config["ignoreCommand"]
        self.assertTrue(cmd.startswith('[ "$VERCEL_GIT_COMMIT_REF" != "main" ] || git diff --quiet '))
        for path in ("backend", "app.py", "requirements.txt", "vercel.json"):
            self.assertIn(path, cmd.split(" -- ")[1].split())
        self.assertNotIn("frontend", cmd)

    def test_frontend_builds_only_when_its_own_folder_changed(self):
        raw = open(os.path.join(ROOT, "frontend", "vercel.json"), "rb").read()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
        config = json.loads(raw.decode("utf-8"))
        self.assertEqual(config["framework"], "nextjs")
        self.assertTrue(config["ignoreCommand"].endswith(" -- ."))        # Vercel runs it in frontend/, so "." is this project's folder


if __name__ == "__main__":
    unittest.main()
