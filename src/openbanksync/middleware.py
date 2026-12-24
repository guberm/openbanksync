"""ASGI middleware authenticating remote MCP requests with OpenBankSync API keys."""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from .auth import reset_scopes, set_scopes
from .mcp_server import reset_request_store, set_request_store


class McpAuthMiddleware:
    def __init__(self, app, store):
        self.app = app
        self.store = store

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path", "").rstrip("/") != "/mcp":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        key = headers.get("x-api-key") or ""
        if not key:
            authorization = headers.get("authorization", "")
            if authorization.lower().startswith("bearer "):
                key = authorization.split(" ", 1)[1].strip()
        row = self.store.verify_api_key(key) if key else None
        if row is None:
            response = JSONResponse(
                {
                    "error": "unauthorized",
                    "detail": "Provide a valid OpenBankSync API key via Authorization: Bearer <key> or X-API-Key.",
                },
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        scope_token = set_scopes(row["scopes"])
        store_token = set_request_store(self.store)
        try:
            await self.app(scope, receive, send)
        finally:
            reset_scopes(scope_token)
            reset_request_store(store_token)
