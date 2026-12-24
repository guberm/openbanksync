"""FastAPI application: SimpleFIN API, admin UI, MCP (stdio + HTTP), health check."""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from . import __version__
from .config import Settings
from .mcp_server import build_http_app
from .middleware import McpAuthMiddleware
from .scheduler import scheduler_loop
from .simplefin import router as simplefin_router
from .store import Store
from .web import router as web_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    store = Store(settings.database_path)
    mcp_app, session_manager = build_http_app()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop = threading.Event()
        thread: threading.Thread | None = None
        if settings.scheduler_enabled:
            thread = threading.Thread(target=scheduler_loop, args=(settings, stop, 60.0), daemon=True)
            thread.start()
        async with session_manager.run():
            yield
        stop.set()
        if thread is not None:
            thread.join(timeout=2)
        store.close()

    app = FastAPI(title="OpenBankSync", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.store = store
    app.add_middleware(McpAuthMiddleware, store=store)
    app.include_router(simplefin_router)
    app.include_router(web_router)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/")
    def root() -> RedirectResponse:
        return RedirectResponse("/ui", status_code=307)

    # Streamable HTTP MCP endpoint at /mcp (authenticated by McpAuthMiddleware).
    app.mount("/", mcp_app)

    return app
