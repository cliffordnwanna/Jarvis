"""Startup smoke test for the LiveKit voice worker.

The worker image gets ONLY the secrets listed in deploy/livekit/make-worker-secrets.ps1 (plus the three LIVEKIT_* values LiveKit injects).
A fresh interpreter, with exactly that environment, no .env file and dummy values, must be able to import the worker, build its tool set and
its speech output, and every third-party package the worker's code imports must be listed in backend/requirements.txt (the image installs only that).
Missing OPTIONAL configuration (Google, LivePortfolio, research, Mem0 pooler URL, CRON_SECRET ...) must switch a feature off, never stop the worker.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The worker's real secret names (what `lk agent secrets` lists) and the values LiveKit injects. Dummy values only.
WORKER_ENV = {
    "APP_ENV": "production",
    "OPENAI_API_KEY": "sk-dummy", "DEEPGRAM_API_KEY": "dummy", "TOMTOM_API_KEY": "dummy", "TAVILY_API_KEY": "dummy",
    "SUPABASE_URL": "https://dummy.supabase.invalid", "SUPABASE_ANON_KEY": "dummy", "SUPABASE_SERVICE_ROLE_KEY": "dummy",
    "DATABASE_URL": "postgresql://postgres:dummy@db.invalid:5432/postgres",
    "LIVEKIT_URL": "wss://dummy.livekit.invalid", "LIVEKIT_API_KEY": "dummy", "LIVEKIT_API_SECRET": "dummy-secret-dummy-secret-dummy-secret",
}

PROBE = r'''
import json, sys, importlib, importlib.metadata, ast, os, re
import dotenv
dotenv.load_dotenv = lambda *a, **k: False          # the image has no .env: never read the developer's
sys.path.insert(0, sys.argv[1])
import backend.livekit_agent as worker
from backend.voice.tool_adapter import get_voice_tools
from backend.voice.tts import build_tts
from backend.voice.idle import IdleWatchdog, idle_seconds

tools = get_voice_tools("00000000-0000-4000-8000-000000000001")
build_tts()
assert callable(worker.entrypoint)

# Every third-party import in the backend files the worker loaded must be a requirement of the worker image.
root = os.path.join(sys.argv[1], "backend")
files = {m.__file__ for n, m in list(sys.modules.items()) if n.startswith("backend") and getattr(m, "__file__", None)}
imported = set()
for f in files:
    tree = ast.parse(open(f, encoding="utf-8-sig").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])
third = sorted(n for n in imported if n not in sys.stdlib_module_names and n != "backend")
owners = importlib.metadata.packages_distributions()
norm = lambda s: re.sub(r"[-_.]+", "-", s).lower()
req = set()
for line in open(os.path.join(root, "requirements.txt"), encoding="utf-8-sig"):
    line = line.split("#")[0].strip()
    if line:
        req.add(norm(re.split(r"[=<>!~\[; ]", line)[0]))
closure, todo = set(), list(req)                    # what pip would install: the listed packages and everything they depend on
while todo:
    name = todo.pop()
    if name in closure:
        continue
    closure.add(name)
    try:
        for r in importlib.metadata.requires(name) or []:
            if "extra ==" not in r:
                todo.append(norm(re.split(r"[=<>!~\[; (]", r.strip())[0]))
    except importlib.metadata.PackageNotFoundError:
        pass
missing = sorted(n for n in third if not any(norm(d) in closure for d in owners.get(n, [n])))
print(json.dumps({"tools": len(tools), "missing_requirements": missing}))
'''


class WorkerStartupTests(unittest.TestCase):
    def run_probe(self, extra_env=None):
        # Operating-system plumbing only (Windows needs several of these for sockets); no application configuration leaks in from the developer's shell.
        system = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "PATH", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LOCALAPPDATA",
                  "APPDATA", "PROGRAMDATA", "PROGRAMFILES", "OS", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL"}
        env = {k: v for k, v in os.environ.items() if k.upper() in system}
        env.update(WORKER_ENV)
        env.update(extra_env or {})
        with tempfile.TemporaryDirectory() as cwd:
            probe = os.path.join(cwd, "probe.py")
            with open(probe, "w", encoding="utf-8") as handle:
                handle.write(PROBE)
            return subprocess.run([sys.executable, probe, ROOT], env=env, cwd=cwd, capture_output=True, text=True, timeout=180)

    def test_worker_starts_with_only_the_secrets_the_deployed_worker_has(self):
        result = self.run_probe()
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        report = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertGreater(report["tools"], 10)
        self.assertEqual(report["missing_requirements"], [], "imported by the worker but not in backend/requirements.txt (the worker image would not have them)")

    def test_worker_starts_with_the_connector_secrets_and_has_every_package_they_need(self):
        # What the worker runs with once GOOGLE_CLIENT_ID/SECRET, PORTFOLIO_TOKEN_KEY and JARVIS_PORTFOLIO=1 are set: the portfolio and Google tool
        # modules are imported only then, so only this run proves their packages are in backend/requirements.txt.
        bare = json.loads(self.run_probe().stdout.strip().splitlines()[-1])
        result = self.run_probe({"JARVIS_PORTFOLIO": "1", "GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "csecret", "PORTFOLIO_TOKEN_KEY": "k" * 40})
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        report = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(report["tools"] - bare["tools"], 7, "portfolio_read + the six Google read tools (incl. connected_account) should be added in voice")
        self.assertEqual(report["missing_requirements"], [], "imported by the connector tools but not in backend/requirements.txt")

    def test_optional_features_are_off_without_their_configuration(self):
        result = self.run_probe({"JARVIS_PORTFOLIO": "", "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "", "PORTFOLIO_TOKEN_KEY": ""})
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])

    def test_the_worker_secret_list_matches_the_script(self):
        script = open(os.path.join(ROOT, "deploy", "livekit", "make-worker-secrets.ps1"), encoding="utf-8-sig").read()
        for name in WORKER_ENV:
            if not name.startswith("LIVEKIT_") and name != "APP_ENV":
                self.assertIn(name, script, f"{name} is assumed by this test but the worker secrets script does not send it")


if __name__ == "__main__":
    unittest.main()
