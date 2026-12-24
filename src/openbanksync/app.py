"""FastAPI application: SimpleFIN API, a minimal status page and health check."""

from __future__ import annotations

from html import escape

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from . import __version__
from .config import Settings
from .simplefin import router as simplefin_router
from .store import Store


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(title="OpenBankSync", version=__version__)
    app.state.settings = settings
    app.state.store = Store(settings.database_path)
    app.include_router(simplefin_router)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/ui", response_class=HTMLResponse)
    def ui() -> str:
        store: Store = app.state.store
        accounts = store.list_accounts()
        accesses = store.list_accesses()
        rows = "".join(
            f"<tr><td>{escape(a['name'])}</td><td>{escape(a['currency'])}</td><td>{escape(str(a['balance']))}</td>"
            f"<td>{escape(str(a['connection_id']))}</td></tr>"
            for a in accounts
        )
        access_rows = "".join(
            f"<tr><td>{escape(a['id'])}</td><td>{escape(a['label'] or '')}</td><td>{escape(str(a['created_at']))}</td>"
            f"<td>{'revoked' if a['revoked_at'] else 'active'}</td></tr>"
            for a in accesses
        )
        return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>OpenBankSync</title>
<style>body{{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem}}
table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ddd;padding:.4rem;text-align:left}}
code{{background:#f4f4f4;padding:.1rem .3rem}}pre{{background:#f4f4f4;padding:1rem;overflow:auto}}</style></head>
<body><h1>OpenBankSync</h1>
<p>Self-hosted bank data bridge. Create a SimpleFIN setup token from the CLI:</p>
<pre>openbanksync token create --label "Sure"</pre>
<p>Then claim it in any SimpleFIN client (for example Sure's SimpleFIN provider):
<code>POST {escape(settings.public_base_url)}/simplefin/claim/&lt;access-token&gt;</code></p>
<h2>Accesses</h2><table><tr><th>id</th><th>label</th><th>created</th><th>status</th></tr>{access_rows}</table>
<h2>Accounts</h2><table><tr><th>name</th><th>currency</th><th>balance</th><th>connection</th></tr>{rows}</table>
</body></html>"""

    return app
