"""Daily sync for every connected user (POST /internal/jobs/portfolio_sync, called by pg_cron). Errors are recorded per user, never raised."""
import asyncio

from backend.portfolio import enabled, store
from backend.portfolio.sync import sync


async def run() -> None:
    if not enabled():
        return
    from backend.db.postgres import get_supabase
    rows = await asyncio.to_thread(lambda: get_supabase().table("portfolio_oauth").select("user_id,refresh_token_enc").execute().data or [])
    for row in rows:
        if row.get("refresh_token_enc"):
            await sync(row["user_id"])
