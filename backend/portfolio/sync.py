"""portfolio_get -> PII strip -> snapshot -> chunks + embeddings -> replace. Never raises: a failure is written to portfolio_sync_state.last_error."""
import asyncio
import json
import logging
import os

from backend.portfolio import chunks as chunking, enabled, oauth, sanitize, store
from backend.portfolio.mcp_client import PortfolioError, call_tool

logger = logging.getLogger(__name__)


async def embed_texts(texts: list[str]) -> list[list[float]]:
    from openai import AsyncOpenAI
    res = await AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY")).embeddings.create(model="text-embedding-3-small", input=[t[:6000] for t in texts])
    return [d.embedding for d in res.data]


def _safe(exc: Exception) -> str:
    # PortfolioError messages are written to be safe; anything else is reduced to its class name.
    return str(exc)[:200] if isinstance(exc, PortfolioError) else type(exc).__name__


async def sync(user_id: str, force: bool = False, fetch=None, embed=None, db=None) -> dict:
    """fetch(user_id) -> the raw portfolio_get dict (injectable for tests); embed(texts) -> vectors."""
    if not enabled():
        return {"status": "disabled"}
    fetch = fetch or _fetch
    embed = embed or embed_texts
    try:
        raw = await fetch(user_id)
        version = raw.get("version")
        if not isinstance(version, int):
            raise PortfolioError("the portfolio has no version number")
        state = await asyncio.to_thread(store.get_state, user_id, db)
        if not force and state.get("last_version") == version:
            await asyncio.to_thread(store.set_state, user_id, db, last_synced_at=_now(), last_error=None)
            return {"status": "unchanged", "version": version}
        clean = sanitize.strip_pii(raw)
        digest = chunking.content_hash(json.dumps(clean, sort_keys=True, ensure_ascii=False))
        built = chunking.build_chunks(chunking.locate(clean), version)
        if not built:
            raise PortfolioError(f"the portfolio produced no chunks (fields: {chunking.shape_hint(clean)})")
        vectors = await embed([c["text"] for c in built])
        rows = [{"chunk_id": c["chunk_id"], "section": c["section"], "content": c["text"], "content_hash": chunking.content_hash(c["text"]),
                 "embedding": v} for c, v in zip(built, vectors)]
        await asyncio.to_thread(store.save_snapshot, user_id, version, clean, digest, db)
        stored = await asyncio.to_thread(store.replace_chunks, user_id, version, rows, db)
        await asyncio.to_thread(store.set_state, user_id, db, last_version=version, last_synced_at=_now(), last_error=None)
        logger.info("[portfolio] synced version=%s chunks=%d", version, stored)       # numbers only, no portfolio text
        return {"status": "synced", "version": version, "chunks": stored}
    except Exception as exc:
        reason = _safe(exc)
        if isinstance(exc, ImportError):
            logger.error("[portfolio] sync failed (ImportError): %s", exc)         # a missing module name is not sensitive; the bare class name hid this cause
        else:
            logger.error("[portfolio] sync failed (%s)", reason)
        try:
            await asyncio.to_thread(store.set_state, user_id, db, last_error=reason)
        except Exception:
            pass
        return {"status": "error", "error": reason}


async def _fetch(user_id: str) -> dict:
    token = await oauth.access_token(user_id)
    return await call_tool(token, "portfolio_get")


def _now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
