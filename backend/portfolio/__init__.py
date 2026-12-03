"""LivePortfolio integration (read path). Off unless JARVIS_PORTFOLIO=1. See docs/PORTFOLIO.md."""
import os


def enabled() -> bool:
    return os.getenv("JARVIS_PORTFOLIO", "").strip() == "1"


def mcp_url() -> str:
    return os.getenv("PORTFOLIO_MCP_URL", "https://liveportfolio.site/mcp").strip()


def api_base() -> str:
    return os.getenv("PUBLIC_API_URL", "https://jarvis-api-sooty.vercel.app").strip().rstrip("/")


def frontend_url() -> str:
    return os.getenv("FRONTEND_URL", "https://jarvis-eta-self.vercel.app").strip().rstrip("/")
