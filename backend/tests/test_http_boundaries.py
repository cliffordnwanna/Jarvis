import os
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from backend.tests import test_phase1
from backend.tests.support import A, B, CONVERSATION, PERSON, main
from backend import auth
from backend.middleware import rate_limit
from backend.middleware.request_safety import MAX_BODY_BYTES
from backend.routers import llm
from backend.tools.search_tools import _arithmetic
from fastapi.routing import APIRoute
import httpx


class HttpBoundaryTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = test_phase1.Phase1Tests.asyncSetUp

    async def test_every_private_api_operation_requires_authentication(self):
        main.app.dependency_overrides.clear()
        with patch.object(llm, "_inject_rag", AsyncMock()) as provider:
            for route in main.app.routes:
                # /portfolio/callback is the OAuth redirect target: a browser arrives with no JWT, so it is public by design and is
                # protected by a single-use, 10-minute `state` (tested in test_portfolio.py); it is a 404 unless JARVIS_PORTFOLIO=1.
                # /telegram/webhook is called by Telegram, which sends no JWT: it accepts only the secret-token header and always answers 200
                # (tested in test_telegram_routes.py); it is inert unless TELEGRAM_ENABLED=1.
                if not isinstance(route, APIRoute) or route.path in ("/health", "/portfolio/callback", "/connections/google/callback", "/connections/notion/callback", "/telegram/webhook") or route.path.startswith(("/debug/", "/test/")):
                    continue
                path = route.path
                for param in route.param_convertors:
                    path = path.replace("{" + param + "}", PERSON)
                for method in route.methods:
                    rate_limit._request_counts.clear()
                    with self.subTest(method=method, path=path):
                        response = await self.client.request(method, path, json={} if method in ("POST", "PATCH") else None)
                        self.assertEqual(response.status_code, 401, response.text)
            provider.assert_not_awaited()
        self.assertEqual(self.db.calls, [])

    async def test_invalid_jwt_never_invokes_proxy(self):
        main.app.dependency_overrides.clear()
        with patch.object(auth, "_get_auth_client", return_value=SimpleNamespace(auth=SimpleNamespace(get_user=Mock(side_effect=ValueError("expired"))))), patch.object(llm, "_inject_rag", AsyncMock()) as provider:
            response = await self.client.post("/llm/chat/completions", headers={"Authorization": "Bearer expired"}, json={"messages": [{"role": "user", "content": "hello"}]})
        self.assertEqual(response.status_code, 401)
        provider.assert_not_awaited()

    async def test_development_routes_fail_closed_in_production(self):
        with patch.dict(os.environ, {"APP_ENV": "production", "ENABLE_DEBUG_ENDPOINTS": "true"}):
            for method, path in [("GET", "/debug/context"), ("GET", "/debug/memories"), ("DELETE", "/debug/memories"), ("GET", "/test/morning-briefing")]:
                response = await self.client.request(method, path)
                self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(self.db.calls, [])
        self.context.assert_not_awaited()
        main.app.dependency_overrides.clear()
        with patch.dict(os.environ, {"APP_ENV": "development", "ENABLE_DEBUG_ENDPOINTS": "true"}):
            response = await self.client.get("/debug/context")
            self.assertEqual(response.status_code, 401)

    async def test_cors_preflight_auth_validation_storage_and_size_errors(self):
        headers = {"Origin": "http://localhost:3000"}
        rate_limit._request_counts["127.0.0.1:default"] = [datetime.now()] * 60
        response = await self.client.options("/agent", headers={**headers, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("access-control-allow-origin"), headers["Origin"])
        response = await self.client.get("/world-state", headers=headers)
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response.headers["retry-after"]), 0)
        self.assertEqual(response.headers.get("access-control-allow-origin"), headers["Origin"])
        rate_limit._request_counts.clear()
        cases = [
            ("GET", "/conversations/not-a-uuid", None, 422),
            ("GET", f"/conversations/{PERSON}", None, 404),
            ("POST", "/agent", {}, 422),
        ]
        for method, path, body, expected in cases:
            response = await self.client.request(method, path, json=body, headers=headers)
            self.assertEqual(response.status_code, expected)
            self.assertEqual(response.headers.get("access-control-allow-origin"), headers["Origin"])
        self.db.failure = True
        response = await self.client.get("/goals", headers=headers)
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.headers.get("access-control-allow-origin"), headers["Origin"])
        self.assertNotIn("synthetic storage failure", response.text)
        self.db.failure = False
        main.app.dependency_overrides.clear()
        response = await self.client.get("/goals", headers=headers)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers.get("access-control-allow-origin"), headers["Origin"])

        async def chunks():
            yield b"x" * MAX_BODY_BYTES
            yield b"x"

        response = await self.client.post("/agent", content=chunks(), headers=headers)
        self.assertEqual(response.status_code, 413)
        self.assertEqual(response.headers.get("access-control-allow-origin"), headers["Origin"])
        response = await self.client.get("/goals", headers={"Origin": "https://untrusted.invalid"})
        self.assertNotIn("access-control-allow-origin", response.headers)

    async def test_proxy_bounds_reject_before_provider_calls(self):
        valid = {"messages": [{"role": "user", "content": "hello"}]}
        invalid = [{"model": "unapproved"}, {"max_tokens": 4097}, {"n": 2}, {"user_id": B},
                   {"messages": [{"role": "tool", "content": "x"}]},
                   {"messages": [{"role": "user", "content": "x" * 16001}]},
                   {"messages": [{"role": "user", "content": "x"}] * 101},
                   {"messages": [{"role": "user", "content": "x" * 16000}] * 5}]
        with patch.object(llm, "_inject_rag", AsyncMock()) as provider:
            for changes in invalid:
                response = await self.client.post("/llm/chat/completions", json={**valid, **changes})
                self.assertEqual(response.status_code, 422, response.text)
            provider.assert_not_awaited()
        accepted = llm.CompletionInput(messages=[llm.ProxyMessage(role="user", content="x" * 16000)] * 4, max_tokens=4096)
        self.assertEqual(accepted.max_tokens, 4096)

    async def test_proxy_uses_authenticated_identity_and_closes_provider(self):
        upstream = httpx.Response(200, json={"choices": []})
        provider = Mock()
        provider.send = AsyncMock(return_value=upstream)
        provider.aclose = AsyncMock()

        async def retrieve(payload, user_id):
            self.assertEqual(user_id, A)
            return payload

        with patch.object(llm, "_inject_rag", side_effect=retrieve), patch.object(llm.httpx, "AsyncClient", return_value=provider):
            response = await self.client.post("/llm/chat/completions", json={"stream": False, "messages": [{"role": "user", "content": "hello"}]})
        self.assertEqual(response.status_code, 200, response.text)
        provider.aclose.assert_awaited_once()
        self.assertTrue(upstream.is_closed)

    async def test_provider_rejection_is_not_success_stream(self):
        provider = Mock()
        provider.send = AsyncMock(return_value=httpx.Response(429, text="private upstream details"))
        provider.aclose = AsyncMock()
        with patch.dict(os.environ, {"RAG_ENABLED": "false"}), patch.object(llm.httpx, "AsyncClient", return_value=provider):
            response = await self.client.post("/llm/chat/completions", json={"messages": [{"role": "user", "content": "hello"}]})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("private upstream", response.text)
        provider.aclose.assert_awaited_once()

    async def test_calculator_grammar_and_complexity_bounds(self):
        for expression, expected in [("2 + 3 * 4", 14), ("sqrt(144)", 12), ("-2 ** 3", -8),
                                     ("10 % 3", 1), ("round(pi, 2)", 3.14), ("50%", 0.5), ("15% of 200", 30)]:
            with self.subTest(expression=expression):
                self.assertEqual(_arithmetic(expression), expected)
        for expression in ["__import__('os')", "(1).__class__", "[x for x in (1,)]", "lambda: 1", "x", "[1][0]", "True", "sqrt(x=1)", "9**99999999", "9**9**9", "1e101", "round(1,1000000)", "1/0", "1+" * 51 + "1", "-" * 18 + "1", " " * 512 + "1"]:
            with self.subTest(expression=expression), self.assertRaises((ValueError, SyntaxError, ArithmeticError, TypeError)):
                _arithmetic(expression)
