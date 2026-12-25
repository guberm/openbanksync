# OpenBankSync

[![Coverage: 100%](https://img.shields.io/badge/coverage-100%25-brightgreen)](https://github.com/guberm/openbanksync/actions/workflows/ci.yml)

Self-hosted, open-source bank data bridge with a **SimpleFIN-compatible API**, an **MCP server**, an **admin UI**, and **Sure sync** out of the box.

OpenBankSync is a replacement for hosted SimpleFIN bridges (SimpleFIN Bridge, BankSync): you run it yourself, connect it to your bank data sources, and every SimpleFIN-speaking app (Sure, Actual Budget, Home Assistant, ...) or AI agent (via MCP) reads balances and transactions from your own server.

> Status: **0.4.0**. Adds the MX Platform provider and MX Connect page as a second direct aggregator for institutions Plaid does not cover, such as MBNA Canada. The 0.3.x admin UI redesign, Plaid provider, chained SimpleFIN sources, remote Streamable HTTP MCP with API keys, feeds/enrichments/webhooks/scheduler, Docker packaging and release automation remain in place.

## Features

- **SimpleFIN API** (`/simplefin`): `GET /info`, `GET /create`, `POST /claim/{token}`, `GET /accounts` with Basic auth.
- **SimpleFIN v1 + v2 superset Account Set**: `accounts`, `connections`, `errors`, `errlist`; money values are decimal strings.
- **Query parameters**: `start-date`, `end-date`, `pending=1`, `account=<id>` (repeatable), `balances-only=1`, `version=2`.
- **Grants**: one-time setup token (base64 claim URL) -> Access URL; per-account scope; rotate and revoke; secrets stored as SHA-256 hashes in SQLite.
- **Providers** (provider-agnostic connections, reconnect prompts):
  - `plaid`: primary direct aggregator for US and Canadian institutions. Link flow (create/update link tokens, exchange public tokens), item/access-token storage, balances pull, incremental `transactions/sync` with cursor and removals, re-auth detection (`requires_reauth`).
  - `mx`: second direct aggregator for institutions Plaid does not cover, such as MBNA Canada. Hosted MX Connect Widget, member status monitoring, account balances, and paginated transaction pull.
  - `simplefin`: chain another SimpleFIN server (Bridge, BankSync, or another OpenBankSync) by Access URL.
  - `file`: import a JSON Account Set snapshot (`examples/seed.json`).
- **Admin UI** (`/ui`): dashboard, grant create/rotate/revoke, connection health, Plaid connect/reconnect page, MX Connect page, SimpleFIN source management, transaction browser with filters, sync history, feeds, rules, webhooks, API keys. Optional password login.
- **MCP server**:
  - stdio (`openbanksync mcp`) for local agents.
  - Streamable HTTP at `POST /mcp` authenticated with scoped OpenBankSync API keys (`Authorization: Bearer <key>` or `X-API-Key`).
- **Feeds**: export transactions to JSONL, CSV files or signed webhooks; optional field mapping; incremental cursor on `updated_at`; manual or scheduled (minutes).
- **Enrichments**: rule engine (match by account, description contains/regex, payee, amount range, pending; actions set payee/memo/category, add tags, exclude), duplicate screen and transfer matching across accounts.
- **Webhooks**: HMAC-SHA256 signed events (`sync.completed`, `sync.failed`, `feed.completed`), per-hook event subscription, delivery history.
- **Scheduler**: in-process background thread (`OPENBANKSYNC_SCHEDULER=1`) or foreground `scheduler`/`tick` CLI; syncs due providers every N minutes and runs due feeds.
- **Sure sync**: paste the setup token into Sure's SimpleFIN provider; verified against Sure's `Provider::Simplefin` client (claim exchange + account pull).

## Quick start

```bash
git clone https://github.com/guberm/openbanksync.git
cd openbanksync
uv sync --extra dev

export OPENBANKSYNC_DB="$PWD/openbanksync.db"
export OPENBANKSYNC_PUBLIC_URL="http://127.0.0.1:8787"
uv run openbanksync init-db
uv run openbanksync import examples/seed.json

# run the HTTP server (UI at http://127.0.0.1:8787/ui)
uv run openbanksync serve --host 0.0.0.0 --port 8787
```

Create a grant from the UI (**Grants -> Create setup token**) or the CLI:

```bash
uv run openbanksync token create --label "Sure"
```

The output contains `claim_url`, `setup_token` (base64 of `claim_url`, what SimpleFIN clients paste) and `access_id`.

Claim it yourself to check the API:

```bash
CLAIM_URL=$(printf '%s' "$SETUP_TOKEN" | base64 -d)
ACCESS_URL=$(curl -s -X POST -H 'Content-Length: 0' "$CLAIM_URL")
curl -s "$ACCESS_URL/accounts?version=2"
```

## Docker

```bash
cp .env.example .env   # set OPENBANKSYNC_PUBLIC_URL, admin password, Plaid creds if used
docker compose up -d --build
```

The image is published to GHCR on version tags:

```bash
docker run -d --name openbanksync -p 8787:8787 \
  -v openbanksync-data:/data \
  -e OPENBANKSYNC_PUBLIC_URL=http://localhost:8787 \
  -e OPENBANKSYNC_ADMIN_PASSWORD=change-me \
  -e OPENBANKSYNC_SCHEDULER=1 \
  ghcr.io/guberm/openbanksync:latest
```

Data (SQLite DB) lives in the `/data` volume. The container runs as a non-root user and exposes a `/healthz` healthcheck.

## Connecting Sure

1. `openbanksync token create --label "Sure"` (or UI) and copy `setup_token`.
2. In Sure: **Settings -> Providers -> SimpleFIN -> Setup Token**, paste the token, **Save and connect**.
3. Sure calls `POST <claim_url>` once, stores the returned Access URL, then polls `GET <access_url>/accounts?version=2`.

The OpenBankSync server must be reachable from the Sure container. Set `OPENBANKSYNC_PUBLIC_URL` to the address Sure can reach before creating the token (claim URL and Access URL are built from it).

## Plaid setup

Set `PLAID_CLIENT_ID`, `PLAID_SECRET`, `PLAID_ENV` (`sandbox`, `development` or `production`).

- **UI**: open `/ui/plaid`, click **Connect a bank with Plaid** (uses Plaid Link), then run **Sync Plaid now** on `/ui/connections`. A `requires_reauth` item shows **Reconnect**, which opens Link in update mode.
- **CLI**: `openbanksync plaid link-token` (use the token in any Plaid Link client), `openbanksync plaid exchange <public_token> [--institution-name NAME]`, then `openbanksync sync --provider plaid`.
- **Institutions search**: `openbanksync plaid search "cibc"`.

Plaid item access tokens are stored in the SQLite database. Protect the DB file like a password. Re-auth failures mark the connection `requires_reauth` and are reported to SimpleFIN clients as `con.auth`.

## MX setup

MX is the optional second aggregator for institutions that Plaid does not cover, such as MBNA Canada. OpenBankSync creates one MX user, opens the hosted MX Connect Widget so MX handles bank credentials, then pulls members, accounts, and transactions through the Platform API.

Set `MX_CLIENT_ID`, `MX_API_KEY`, and `MX_ENV` (`development` for `https://int-api.mx.com`, `production` for `https://api.mx.com`). Optional: `MX_API_VERSION` (default `v20260929`) and `MX_USER_ID` (default `openbanksync`).

Before creating a widget URL, add the server's public outbound IP to the allowlist in the MX Client Dashboard. MX normally accepts US IPs by default; non-US addresses require approval.

- **UI**: open `/ui/mx`, click **Connect a bank with MX** (opens the hosted widget in a new tab), then run **Sync MX now** on `/ui/mx` or `/ui/connections`. Connections needing attention show **Reconnect with MX**.
- **CLI**: `openbanksync mx widget-url` prints a fresh Connect Widget URL and `openbanksync sync --provider mx` pulls the stored MX user's data.
- MX users are stored in SQLite settings; bank usernames and passwords are entered only inside MX. Member statuses map to `good`, `requires_reauth`, or `error` and surface through the same SimpleFIN connection status fields as other providers.

### Choosing a provider

Use Plaid first for US and Canadian banks and card issuers it covers. Add MX only for institutions missing from Plaid, such as MBNA Canada. Keep SimpleFIN chaining when you still want accounts from another SimpleFIN bridge during a migration. Multiple providers can feed the same OpenBankSync database and one SimpleFIN grant.

## Chaining another SimpleFIN server

```bash
openbanksync source add "https://<id>:<secret>@bridge.example/simplefin" --label BankSync
openbanksync sync --provider simplefin
```

Remote connections/accounts/transactions are namespaced under `sfin<source_id>_...`. A revoked upstream Access URL marks that source's connections `requires_reauth`; update the URL from `/ui/sources` or `openbanksync source update <id> <new_url>`.

## Admin UI and authentication

Open `http://<host>:8787/ui`.

- **Add accounts** (`/ui/add`) is the hub for new sources: open Plaid (`/ui/plaid`), open MX (`/ui/mx`), manage SimpleFIN sources (`/ui/sources`), or paste a JSON Account Set snapshot to import.
- **Accounts** (`/ui/accounts`) lists every account; **Connections** (`/ui/connections`) shows provider status and sync actions.
- Without `OPENBANKSYNC_ADMIN_PASSWORD` the UI is open (intended for localhost or a private tailnet).
- With a password set, `/ui` requires login and sets an HMAC-signed session cookie (7 days). Set `OPENBANKSYNC_SECRET` to pin the signing key.
- The MCP endpoint `/mcp` is always protected by API keys, independent of the UI password.

## MCP server

### stdio

```json
{
  "mcpServers": {
    "openbanksync": {
      "command": "/path/to/openbanksync/.venv/bin/openbanksync",
      "args": ["mcp"],
      "env": {
        "OPENBANKSYNC_DB": "/path/to/openbanksync.db",
        "OPENBANKSYNC_PUBLIC_URL": "http://192.168.1.10:8787"
      }
    }
  }
}
```

### Remote Streamable HTTP

Create a key in **UI -> API keys** or `openbanksync apikey create --label agent --scope read --scope sync`.
The endpoint is `POST http://<host>:8787/mcp` (stateless Streamable HTTP, JSON responses).

Available scopes: `read`, `sync`, `tokens`, `feeds`, `admin` (`admin` implies all).

```bash
curl -s http://127.0.0.1:8787/mcp \
  -H "Authorization: Bearer $OPENBANKSYNC_API_KEY" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

Tools:

| Tool | Scope | Purpose |
| --- | --- | --- |
| `server_info` | read | Server version, public URL, connection/account counts |
| `list_connections` | read | Connected institutions with status |
| `list_accounts` | read | Accounts and balances (optionally by `connection_id`) |
| `get_balances` | read | Latest ledger + available balances |
| `get_transactions` | read | Transactions with account, date range, pending, category, search, limit |
| `list_institutions` | read | Connected institutions catalog with account counts |
| `get_sync_runs` | read | Recent sync history |
| `list_feeds` | read | Configured feeds |
| `sync_now` | sync | Sync `file`, `plaid`, `mx`, `simplefin` or `all` |
| `enrich_now` | sync | Re-run rules, duplicates and transfer matching |
| `create_setup_token` | tokens | Create a SimpleFIN grant and setup token |
| `run_feed` | feeds | Run a feed by id |
| `create_api_key` | admin | Create another remote API key |

## Feeds

A feed selects transactions (all accounts or a subset) and exports them:

- `jsonl`: append one JSON object per line to `config.path`.
- `csv`: append rows to `config.path` (header written once).
- `webhook`: POST `{feed_id, feed, count, rows}` to `config.url`, signed with `X-OpenBankSync-Signature: sha256=...` when `config.secret` is set.

Optional `field_map` maps output column -> source field, e.g. `{"date": "date", "amount": "amount", "who": "payee", "acct": "account_name"}`. Default fields: `id, date, amount, description, payee, memo, account_id, account_name, currency, category, tags, pending, transfer_group`.

Feeds run manually (UI/CLI/MCP) or on a schedule (`--schedule 60` minutes; scheduler ticks every `OPENBANKSYNC_FEED_INTERVAL_SECONDS`, default 300). Failed runs record an error and do not advance the feed cursor.

## Enrichments

Rules (priority order, lower first) match on `account_id`, `description_contains`, `description_regex`, `payee_contains`, `amount_min`, `amount_max`, `pending` and act with `set_payee`, `set_memo`, `set_category`, `add_tags` (list) or `exclude` (bool). After every sync (or `openbanksync enrich`) the pipeline:

1. Resets derived fields and applies rules.
2. Marks same-account duplicates (same day, amount and normalized description) with `duplicate_of`.
3. Pairs opposite-amount transactions in different accounts within 3 days as transfers (`transfer_group`).

## Webhooks

Register a webhook with a URL, optional signing secret and event list (`sync.completed`, `sync.failed`, `feed.completed`; empty = all). Deliveries include `X-OpenBankSync-Event` and `X-OpenBankSync-Signature: sha256=<hex hmac of raw body>` headers; results are saved in delivery history.

## CLI

```text
openbanksync init-db
openbanksync import <file.json>
openbanksync sync --provider file|plaid|mx|simplefin|all [--file FILE]
openbanksync token create|list|rotate|revoke ...
openbanksync apikey create|list|revoke ...
openbanksync plaid link-token|exchange|items|remove|update-link|search ...
openbanksync mx widget-url
openbanksync source add|list|update|remove ...
openbanksync feed add|list|run|delete ...
openbanksync rule add|list|delete ...
openbanksync webhook add|list|delete ...
openbanksync enrich
openbanksync tick
openbanksync scheduler [--interval 60]
openbanksync serve [--host 127.0.0.1] [--port 8787]
openbanksync mcp
```

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPENBANKSYNC_DB` | `~/.local/share/openbanksync/openbanksync.db` | SQLite database path |
| `OPENBANKSYNC_PUBLIC_URL` | `http://127.0.0.1:8787` | URL used in claim/Access URLs and redirects |
| `OPENBANKSYNC_ADMIN_PASSWORD` | empty | Admin UI password (empty = open) |
| `OPENBANKSYNC_SECRET` | derived | UI session cookie signing key |
| `OPENBANKSYNC_SCHEDULER` | `0` | Run background scheduler in `serve` |
| `OPENBANKSYNC_SYNC_MINUTES` | `60` | Provider sync interval (0 disables scheduled sync) |
| `OPENBANKSYNC_FEED_INTERVAL_SECONDS` | `300` | Scheduler pass interval |
| `OPENBANKSYNC_IMPORT_FILE` | empty | Default snapshot for `file` provider |
| `PLAID_CLIENT_ID`, `PLAID_SECRET`, `PLAID_ENV` | empty, empty, `sandbox` | Plaid provider credentials |
| `MX_CLIENT_ID`, `MX_API_KEY`, `MX_ENV` | empty, empty, `development` | MX Platform API credentials and environment |
| `MX_API_VERSION` | `v20260929` | MX Platform API version header |
| `MX_USER_ID` | `openbanksync` | Partner-defined MX user id |

## SimpleFIN protocol notes

- Setup tokens are standard base64 of the claim URL.
- `POST /simplefin/claim/{token}` returns the Access URL as plain text (`https://<id>:<secret>@host/simplefin`), exactly once; a second claim returns `403`.
- `GET /simplefin/accounts` authenticates with the Access URL's Basic credentials.
- A `403` response still returns a well-formed Account Set with `errlist: [{code: "gen.auth", ...}]`.
- Pending transactions are excluded by default and included with `pending=1`.
- `balances-only=1` omits the `transactions` key entirely.
- A connection that needs re-authentication is reported as `con.auth` (`Connection to <name> may need attention`); healthy connections still ship.
- `account=<id>` can narrow a grant's scope but never widen it.
- Rotating a grant invalidates the previous secret immediately; revoking ends it permanently.

## Project layout

```text
src/openbanksync/
  app.py           FastAPI app, lifespan, /healthz, MCP mount
  simplefin.py     SimpleFIN router (info, create, claim, accounts)
  web.py           Admin UI (server-rendered HTML)
  middleware.py    MCP API-key ASGI middleware
  store.py         SQLite schema, grants, keys, feeds, rules, webhooks, runs
  auth.py          UI session signing and API-key scopes
  sync.py          provider registry, sync runner, enrichment/webhook hooks
  scheduler.py     due-provider and due-feed tick loop
  enrich.py        rules, duplicate screen, transfer matching
  feeds.py         jsonl/csv/webhook exports
  webhooks.py      signed webhook deliveries
  providers/       base.py, manual.py (file), plaid.py, mx.py, simplefin_remote.py
  mcp_server.py    MCP tools + Streamable HTTP app (stdio too)
  cli.py           command line
examples/seed.json demo Account Set snapshot
tests/             full test suite (unit + TestClient + MockTransport)
```

## Development

```bash
uv venv
uv pip install -e ".[dev]"
pytest -q --cov=openbanksync --cov-report=term-missing
ruff check src tests
```

CI runs pytest on Python 3.11, 3.12 and 3.13 plus ruff on every push to `main` and on pull requests. Pushing a `v*` tag builds and publishes `ghcr.io/guberm/openbanksync` and creates a GitHub release.

## Security notes

- Set `OPENBANKSYNC_ADMIN_PASSWORD` whenever the server is reachable beyond localhost; the UI can create setup tokens and API keys.
- Treat the SQLite database as a secret: it stores Plaid access tokens, SimpleFIN source Access URLs and webhook secrets. Grant tokens themselves are stored hashed (SHA-256), but pending setup tokens keep the secret until claimed.
- MX bank credentials are entered only inside the hosted MX Connect Widget; OpenBankSync stores the MX user guid in SQLite and keeps MX API credentials in the server environment.
- API keys are stored as SHA-256 hashes and can be revoked; use the narrowest scope.
- Serve behind TLS (reverse proxy or private network) because the SimpleFIN Access URL and API keys travel in headers.

## License

MIT. See [LICENSE](LICENSE).
