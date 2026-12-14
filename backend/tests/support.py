import copy
import os
import socket
import threading
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

A = "00000000-0000-4000-8000-000000000001"
B = "00000000-0000-4000-8000-000000000002"
CONVERSATION = "10000000-0000-4000-8000-000000000001"
PERSON = "20000000-0000-4000-8000-000000000001"

_environment = patch.dict(os.environ, {
    **{key: value for key, value in os.environ.items() if key.upper() in {
        "SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
    }},
    "OPENAI_API_KEY": "offline-test-placeholder",
    "LIVEKIT_API_KEY": "offline-test",
    "LIVEKIT_API_SECRET": "offline-test-secret-not-for-use-outside-tests",
    "LIVEKIT_URL": "wss://offline.invalid",
    "MEM0_TELEMETRY": "false",
    "LANGSMITH_TRACING": "false",
    "LANGCHAIN_TRACING_V2": "false",
    "APP_ENV": "production",
}, clear=True)
_environment.start()
_dotenv = patch("dotenv.load_dotenv", return_value=False)
_dotenv.start()

# Windows event loops create an internal socketpair. Permit only that operation,
# never an application connection, including connections to localhost services.
_local = threading.local()
_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_socketpair = socket.socketpair


def _guarded_connect(sock, address):
    if getattr(_local, "socketpair", False):
        return _connect(sock, address)
    raise AssertionError("Unexpected network access in an offline test")


def _guarded_connect_ex(sock, address):
    if getattr(_local, "socketpair", False):
        return _connect_ex(sock, address)
    raise AssertionError("Unexpected network access in an offline test")


def _internal_socketpair(*args, **kwargs):
    _local.socketpair = True
    try:
        return _socketpair(*args, **kwargs)
    finally:
        _local.socketpair = False


socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex
socket.socketpair = _internal_socketpair

from backend import main
from backend.db import postgres
from backend.memory import mem0_client
from backend.scheduler import scheduler


def unavailable(*args, **kwargs):
    raise AssertionError("Unmocked database, memory or scheduler access")


postgres.get_supabase.__globals__["create_client"] = unavailable
mem0_client.get_memory = unavailable
main.start_scheduler = unavailable
main.get_checkpointer = unavailable
scheduler.start = unavailable


class Query:
    def __init__(self, db, table):
        self.db = db
        self.table = table
        self.filters = []
        self.operation = "select"
        self.payload = None
        self.one = False
        self.maximum = None

    def select(self, *args): return self
    def eq(self, key, value): self.filters.append(lambda row: row.get(key) == value); return self
    def gte(self, key, value): self.filters.append(lambda row: str(row.get(key) or "") >= str(value)); return self
    def neq(self, key, value): self.filters.append(lambda row: row.get(key) != value); return self
    def is_(self, key, value): self.filters.append(lambda row: row.get(key) is None); return self
    def lt(self, key, value): self.filters.append(lambda row: row.get(key) is not None and str(row.get(key)) < str(value)); return self
    def lte(self, key, value): self.filters.append(lambda row: row.get(key) is not None and str(row.get(key)) <= str(value)); return self
    def in_(self, key, values): self.filters.append(lambda row: row.get(key) in list(values)); return self

    @property
    def not_(self): return _Negated(self)

    def order(self, *args, **kwargs): return self
    def limit(self, count): self.maximum = count; return self
    def maybe_single(self): self.one = True; return self
    def single(self): self.one = True; return self
    def insert(self, data): self.operation = "insert"; self.payload = data; return self
    def update(self, data): self.operation = "update"; self.payload = data; return self
    def delete(self): self.operation = "delete"; return self

    def execute(self):
        self.db.calls.append((self.table, self.operation))
        if self.db.failure:
            raise RuntimeError("synthetic storage failure")
        rows = self.db.rows.setdefault(self.table, [])
        selected = [row for row in rows if all(f(row) for f in self.filters)]
        if self.operation == "insert":
            from postgrest.exceptions import APIError
            if self.payload.get("id") and any(row.get("id") == self.payload["id"] for row in rows):
                raise APIError({"code": "23505", "message": "synthetic duplicate key"})
            key = getattr(self.db, "unique", {}).get(self.table)          # e.g. {"telegram_inbox": "update_id"}: a primary key other than id
            if key and any(row.get(key) == self.payload.get(key) for row in rows):
                raise APIError({"code": "23505", "message": "synthetic duplicate key"})
            row = {"id": str(__import__("uuid").uuid4()), "created_at": datetime.now(timezone.utc).isoformat(), **self.payload}
            rows.append(copy.deepcopy(row))
            selected = [row]
        elif self.operation == "update":
            for row in selected: row.update(self.payload)
        elif self.operation == "delete":
            for row in selected: rows.remove(row)
        if self.maximum is not None:
            selected = selected[:self.maximum]
        return SimpleNamespace(data=copy.deepcopy((selected[0] if selected else None) if self.one else selected))


class _Negated:
    """query.not_.is_(key, "null") = key IS NOT NULL (the only negation the code uses)."""
    def __init__(self, query): self.query = query
    def is_(self, key, value): self.query.filters.append(lambda row: row.get(key) is not None); return self.query


class Database:
    def __init__(self):
        self.failure = False
        self.calls = []
        self.rows = {
            "conversations": [{"id": CONVERSATION, "user_id": A, "title": "Owned by A"}],
            "people": [{"id": PERSON, "user_id": A, "name": "Synthetic A", "relationship_type": "friend", "circle": "inner", "strength_signal": "warm"}],
            "messages": [],
        }

    def table(self, name): return Query(self, name)


def install_database(test, db):
    # Patch the singleton, not just one import alias. All existing aliases use it.
    test.enterContext(patch.object(postgres, "_client", db))


def make_graph(checkpointer=None):
    from backend.agent import JarvisState
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.graph import END, START, StateGraph

    async def reply(state):
        history = [m.content for m in state["messages"] if m.type == "human"]
        return {"messages": [AIMessage(content=" | ".join(history))]}

    builder = StateGraph(JarvisState)
    builder.add_node("agent", reply)
    builder.add_edge(START, "agent")
    builder.add_edge("agent", END)
    return builder.compile(checkpointer=checkpointer or MemorySaver())
