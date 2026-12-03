"""Import check for the production API (what Vercel installs from the repo-root requirements.txt).

Run it in an environment built from ONLY that file:   python -I scripts/check_prod_imports.py
It fails (exit 1) when:
  1. a production module cannot be imported, or an import statement inside it (at any depth, so also the ones inside functions) fails
     -- a package missing from requirements.txt, or a name that the installed version does not have;
  (Informational only: packages imported only inside functions are listed as NOTE. `mcp` was one and failed with ImportError at the first
   LivePortfolio sync on production on 2026-12-03 while every offline test passed; `tavily` is also one and works there, so being lazy is
   not by itself the cause.)

Worker-only code (backend/livekit_agent.py and backend/voice/* except the modules the API uses) is checked against backend/requirements.txt
by backend/tests/test_worker_startup.py instead.
"""
import ast
import importlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
for key in ("SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_ANON_KEY", "OPENAI_API_KEY"):
    os.environ.setdefault(key, "https://dummy.invalid" if key == "SUPABASE_URL" else "dummy")

API_VOICE_MODULES = {"__init__", "usage", "deepgram_rest", "keyterms", "speech_text"}
ALLOWED_LAZY: dict[str, str] = {}          # top-level package -> why it may be imported only inside functions


def production_files() -> list[str]:
    out = []
    for folder, dirs, files in os.walk(os.path.join(ROOT, "backend")):
        dirs[:] = [d for d in dirs if d not in ("tests", "__pycache__", "migrations", ".tiktoken_cache")]
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, os.path.join(ROOT, "backend")).replace("\\", "/")
            if rel == "livekit_agent.py" or rel == "run_dev.py":
                continue
            if rel.startswith("voice/") and rel[len("voice/"):-3] not in API_VOICE_MODULES:
                continue
            out.append(path)
    return sorted(out)


def module_name(path: str) -> str:
    rel = os.path.relpath(path, ROOT)[:-3].replace(os.sep, ".")
    return rel[: -len(".__init__")] if rel.endswith(".__init__") else rel


def import_statements(tree: ast.AST):
    """Yield (module, names, inside_function) for every import statement, at any depth."""
    def walk(node, in_function):
        for child in ast.iter_child_nodes(node):
            inner = in_function or isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            if isinstance(child, ast.Import):
                for alias in child.names:
                    yield alias.name, [], inner
            elif isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
                yield child.module, [a.name for a in child.names if a.name != "*"], inner
            yield from walk(child, inner)
    yield from walk(tree, False)


def main() -> int:
    failures: list[str] = []
    top_level: set[str] = set()
    function_level: dict[str, str] = {}
    statements: list[tuple[str, str, list[str]]] = []
    stdlib = sys.stdlib_module_names

    files = production_files()
    for path in files:
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        tree = ast.parse(open(path, encoding="utf-8-sig").read(), filename=path)
        for module, names, in_function in import_statements(tree):
            package = module.split(".")[0]
            if package in stdlib or package == "backend":
                continue
            (function_level.setdefault(package, rel) if in_function else top_level.add(package))
            statements.append((rel, module, names))

    for path in files:                                     # 1a. every production module imports
        try:
            importlib.import_module(module_name(path))
        except Exception as exc:                           # noqa: BLE001 - report everything
            failures.append(f"{os.path.relpath(path, ROOT)}: cannot be imported: {type(exc).__name__}: {exc}")

    for rel, module, names in statements:                  # 1b. every import statement, including the ones inside functions
        try:
            mod = importlib.import_module(module)
            for name in names:
                if not hasattr(mod, name):
                    importlib.import_module(f"{module}.{name}")
        except Exception as exc:                           # noqa: BLE001
            failures.append(f"{rel}: `{module}{' ' + ','.join(names) if names else ''}` fails: {type(exc).__name__}: {exc}")

    for package, rel in sorted(function_level.items()):    # 2. informational: packages imported only inside functions (not a failure: tavily is imported this way and works on production)
        if package not in top_level and package not in ALLOWED_LAZY:
            print(f"NOTE {rel}: `{package}` is imported only inside functions")

    for line in sorted(set(failures)):
        print("FAIL", line)
    print(f"checked {len(files)} production modules, {len(statements)} third-party import statements: {'FAILED' if failures else 'ok'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
