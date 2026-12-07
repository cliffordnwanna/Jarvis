import asyncio
import os
import httpx
import ast
import math
import operator
import re
from langchain_core.tools import tool


@tool
async def web_search(query: str) -> str:
    """
    Search the web for current, real-time information.

    ALWAYS use this tool when the user asks about:
    - Current news, events, or recent developments
    - Exchange rates, stock prices, crypto prices
    - Weather in other cities (not current location)
    - Sports scores, match results
    - Any factual question that may have changed recently
    - Information about companies, people, or products
    - Anything you are not 100% certain about

    Args:
        query: A clear, specific search query in plain English.
               Examples: "Nigerian Naira to USD exchange rate today"
                         "latest news about OpenAI June 2026"
                         "Acme Corp Nigeria latest news"

    Returns:
        Search results as text with sources.
    """
    api_key = os.getenv("TAVILY_API_KEY")

    if api_key:
        try:
            # The Tavily client is synchronous: run it in a thread so a 2-6 s search never freezes the event loop (in the voice worker that
            # loop carries the audio, so a blocking search stalled speech detection for the whole search).
            return await asyncio.to_thread(_tavily_search, api_key, query)
        except Exception as e:
            print(f"[web_search] Tavily error: {e}")

    # Fallback: DuckDuckGo Instant Answers
    return await _duckduckgo_search(query)


def _tavily_search(api_key: str, query: str) -> str:
    from tavily import TavilyClient
    from backend import source_rank
    client = TavilyClient(api_key=api_key)
    if source_rank.is_latest_query(query):
        # "Latest version / release / current ...": official sources first, every result dated, newest dated wins (backend/source_rank.py).
        results = list(client.search(query=query, search_depth="basic", max_results=8, include_answer=False).get("results", []))
        official = source_rank.official_domain(query)
        if official:
            try:
                seen = {r.get("url") for r in results}
                results += [r for r in client.search(query=query, search_depth="basic", max_results=4, include_domains=[official]).get("results", [])
                            if r.get("url") not in seen]
            except Exception as exc:
                print(f"[web_search] official-domain search failed ({type(exc).__name__})")
        return source_rank.format_results(results, latest=True, limit=5)
    response = client.search(
        query=query,
        search_depth="basic",
        max_results=5,
        include_answer=True,
    )
    parts = []
    if response.get("answer"):
        parts.append(f"Summary: {response['answer']}")
    for result in response.get("results", [])[:3]:
        parts.append(f"\n• {result.get('title', '')}: {result.get('content', '')[:200]}")
        if result.get("url"):
            parts.append(f"  Source: {result['url']}")
    return "\n".join(parts) if parts else "No results found."


async def _duckduckgo_search(query: str) -> str:
    """Fallback DuckDuckGo search."""
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(
                "https://api.duckduckgo.com/",
                params={"q": query, "format": "json", "no_html": 1, "skip_disambig": 1},
            )
            data = r.json()
            abstract = data.get("AbstractText", "")
            if abstract:
                return abstract
            results = data.get("RelatedTopics", [])[:3]
            texts = [t.get("Text", "") for t in results if isinstance(t, dict) and t.get("Text")]
            return " | ".join(texts) if texts else "No results found."
    except Exception as e:
        return f"Search unavailable: {e}"


@tool
async def get_exchange_rate(from_currency: str, to_currency: str) -> str:
    """
    Get the current exchange rate between two currencies.

    CALL THIS when user asks about:
    - "What is dollar to naira today?"
    - "NGN to USD rate"
    - "How much is X in Y currency?"
    - Any currency conversion question

    Uses open.er-api.com (free, no key required).
    from_currency: 3-letter code e.g. "NGN", "USD", "GBP"
    to_currency: 3-letter code e.g. "USD", "NGN", "EUR"
    """
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(
                f"https://open.er-api.com/v6/latest/{from_currency.upper()}",
            )
            data = r.json()
            rate = data.get("rates", {}).get(to_currency.upper())
            if rate:
                return (
                    f"1 {from_currency.upper()} = {rate:.4f} {to_currency.upper()} "
                    f"(as of {data.get('time_last_update_utc', 'today')})"
                )
            return f"Could not find rate for {from_currency} to {to_currency}."
    except Exception as e:
        return f"Exchange rate unavailable: {e}"


@tool
async def calculate(expression: str) -> str:
    """
    Perform mathematical calculations safely.

    CALL THIS when user asks to:
    - Calculate, compute, or work out a number
    - "What is X + Y?"
    - "How much is X% of Y?"
    - Any arithmetic or percentage expression

    expression: a mathematical expression as a string
    Examples: "2500 * 1650", "15% of 50000", "sqrt(144)"
    """
    try:
        result = _arithmetic(expression)
        return f"{expression} = {result}"
    except (ValueError, SyntaxError, ArithmeticError, TypeError) as e:
        return f"Could not calculate '{expression}': {e}"


def _arithmetic(expression: str) -> int | float:
    if not expression.strip() or len(expression) > 512:
        raise ValueError("Expression must contain 1-512 characters")
    normalized = re.sub(r"%\s+of\s+", "/100 * ", expression.strip())
    normalized = re.sub(r"%(?=\s*(?:$|\)))", "/100", normalized)
    tree = ast.parse(normalized, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 100:
        raise ValueError("Expression is too complex")
    functions = {
        "abs": (abs, 1, 1), "round": (round, 1, 2), "sqrt": (math.sqrt, 1, 1),
        "sin": (math.sin, 1, 1), "cos": (math.cos, 1, 1), "tan": (math.tan, 1, 1),
        "log": (math.log, 1, 2), "log10": (math.log10, 1, 1),
        "floor": (math.floor, 1, 1), "ceil": (math.ceil, 1, 1),
    }
    binary = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
              ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}

    def bounded(value):
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e100:
            raise ValueError("Numeric result exceeds limit")
        return value

    def visit(node, depth=0):
        if depth > 16:
            raise ValueError("Expression nesting exceeds limit")
        if isinstance(node, ast.Constant):
            return bounded(node.value)
        if isinstance(node, ast.Name) and node.id in ("pi", "e", "tau"):
            return getattr(math, node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand, depth + 1)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left, depth + 1), visit(node.right, depth + 1)
            if isinstance(node.op, ast.Pow):
                if abs(right) > 100 or (left != 0 and abs(left) > 1 and right > 0 and math.log10(abs(left)) * right > 100):
                    raise ValueError("Exponent exceeds limit")
                return bounded(operator.pow(left, right))
            operation = binary.get(type(node.op))
            if operation:
                return bounded(operation(left, right))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in functions and not node.keywords:
            function, minimum, maximum = functions[node.func.id]
            if not minimum <= len(node.args) <= maximum:
                raise ValueError("Unsupported argument count")
            args = [visit(arg, depth + 1) for arg in node.args]
            if node.func.id == "round" and len(args) == 2 and (type(args[1]) is not int or abs(args[1]) > 100):
                raise ValueError("Rounding precision exceeds limit")
            return bounded(function(*args))
        raise ValueError("Only bounded arithmetic and approved mathematical functions are allowed")

    return visit(tree.body)
