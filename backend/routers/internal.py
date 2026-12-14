"""Scheduler triggers for hosts without a long-lived process (Vercel + pg_cron).

Not a user API: authenticated with a dedicated shared secret (CRON_SECRET), never a user JWT
and never the Supabase service key. Disabled (404) unless CRON_SECRET is set.
Each job is the same function the in-process APScheduler runs, so behavior is identical.
"""
import asyncio
import hmac
import logging
import os

from fastapi import APIRouter, Header, HTTPException

from backend import delivery, telegram_inbox
from backend import scheduler as jobs
from backend.portfolio import job as portfolio_job

logger = logging.getLogger(__name__)
router = APIRouter()

# Allowlist only. Names and cadence mirror backend/scheduler.py start_scheduler().
JOBS = {
    "check_due_events": jobs.check_due_events,                  # every 5 min
    "check_birthdays": jobs.check_birthdays,                    # 08:00 UTC
    "recompute_strength_signals": jobs.recompute_strength_signals,  # 00:00 UTC
    "morning_weather_briefing": jobs.morning_weather_briefing,  # 02:00 UTC
    "portfolio_sync": portfolio_job.run,                        # 03:00 UTC; a no-op unless JARVIS_PORTFOLIO=1
    "deliver": delivery.run,                                    # migration 011: on delivery insert + a 1-minute sweep when something is due;
                                                                # a no-op unless NOTIFY_DB_KEYS=1 and TELEGRAM_ENABLED=1
    "telegram": telegram_inbox.run,                             # migration 012: on inbox insert + a 1-minute sweep when a row is open;
                                                                # answers the owner's Telegram messages; closes open rows unless TELEGRAM_INBOUND=1
}
JOB_TIMEOUT_SECONDS = 240


def _require_cron_secret(authorization: str | None) -> None:
    expected = os.getenv("CRON_SECRET", "")
    if len(expected) < 24:
        # Unset or weak secret: the route is effectively disabled. Same 401 as a bad token so the
        # Phase 1 "every private operation rejects unauthenticated calls" guarantee holds.
        raise HTTPException(401, "Unauthorized")
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(401, "Unauthorized")


@router.post("/jobs/{job_name}")
async def run_job(job_name: str, authorization: str | None = Header(default=None)):
    _require_cron_secret(authorization)
    job = JOBS.get(job_name)
    if job is None:
        raise HTTPException(404, "Not found")
    try:
        async with asyncio.timeout(JOB_TIMEOUT_SECONDS):
            await job()
    except Exception as exc:
        logger.error("Scheduled job %s failed (%s)", job_name, type(exc).__name__)
        raise HTTPException(500, "Job failed") from None
    return {"job": job_name, "status": "ok"}
