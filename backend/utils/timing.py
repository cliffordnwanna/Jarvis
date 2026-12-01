"""Per-request timing spans (numbers only: never content). Used to find where the time goes before the model starts.

    timing.start()                      # at the top of a request; installs a collector for this request's context
    with timing.span("profile"): ...    # accumulates milliseconds under that name (sync or async code; also inside to_thread)
    timing.snapshot()                   # {"profile": 12, ...} for the response / log

Spans that run in parallel overlap, so their sum can exceed the wall-clock total: read them as "how long this step took", not as a budget.
When no collector is installed (tests, scheduler), span() does nothing and costs almost nothing.
"""
import contextvars
import logging
import time
from contextlib import contextmanager

logger = logging.getLogger(__name__)
_current: contextvars.ContextVar = contextvars.ContextVar("jarvis_timings", default=None)


def start() -> dict:
    timings: dict = {}
    _current.set(timings)
    return timings


def snapshot() -> dict:
    return dict(_current.get() or {})


@contextmanager
def span(name: str):
    timings = _current.get()
    if timings is None:
        yield
        return
    began = time.perf_counter()
    try:
        yield
    finally:
        timings[name] = timings.get(name, 0) + int((time.perf_counter() - began) * 1000)


def mark(name: str, ms: int) -> None:
    timings = _current.get()
    if timings is not None:
        timings[name] = ms


def log_line(label: str, timings: dict | None = None) -> None:
    timings = snapshot() if timings is None else timings
    logger.info("[timing] %s %s", label, " ".join(f"{k}={v}" for k, v in sorted(timings.items())))
