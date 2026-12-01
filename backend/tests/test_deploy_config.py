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
        self.assertEqual(config["regions"], ["lhr1"])   # next to Supabase (eu-west-2): each database call is about 100 ms cheaper than from iad1


if __name__ == "__main__":
    unittest.main()
