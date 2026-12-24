# OpenBankSync

Self-hosted, open-source bank data bridge with a **SimpleFIN-compatible API**, an **MCP server**, and **Sure sync** out of the box.

OpenBankSync is a replacement for hosted SimpleFIN bridges (SimpleFIN Bridge, BankSync): you run it yourself, connect it to your bank data source, and every SimpleFIN-speaking app (Sure, Actual Budget, Home Assistant, ...) or AI agent (via MCP) reads balances and transactions from your own server.

> Status: **0.1.0 skeleton**. The SimpleFIN API, grant lifecycle, MCP server and Sure sync path work end to end. Bank connectivity currently comes from a file-backed JSON snapshot; the Plaid provider is the next milestone.

## What works today

- **SimpleFIN API** (`/simplefin`): `GET /info`, `GET /create`, `POST /claim/{token}`, `GET /accounts` with Basic auth.
- **SimpleFIN v1 + v2 superset Account Set**: `accounts`, `connections`, `errors`, `errlist`; every field is always present (`null` when unknown); money values are decimal strings.
- **Query parameters**: `start-date`, `end-date`, `pending=1`, `account=<id>` (repeatable), `balances-only=1`, `version=2`.
- **Grants**: one-time setup token (base64 claim URL) -> Access URL; per-account scope; rotate and revoke; secrets stored as SHA-256 hashes in SQLite.
- **Providers**: `file` (JSON Account Set snapshot import), `plaid` (roadmap placeholder with a frozen interface).
- **MCP server** over stdio: `server_info`, `list_connections`, `list_accounts`, `get_balances`, `get_transactions`, `sync_now`, `create_setup_token`.
- **Sure sync**: paste the setup token into Sure's SimpleFIN provider; verified against Sure's `Provider::Simplefin` client (claim exchange + account pull).

## Quick start

```bash
git clone https://github.com/guberm/openbanksync.git
cd openbanksync
uv sync --extra dev

# create the database and load the demo snapshot
export OPENBANKSYNC_DB="$PWD/openbanksync.db"
export OPENBANKSYNC_PUBLIC_URL="http://127.0.0.1:8787"
uv run openbanksync init-db
uv run openbanksync import examples/seed.json

# run the HTTP server
uv run openbanksync serve --host 0.0.0.0 --port 8787
```

Create a grant and print its setup token:

```bash
uv run openbanksync token create --label "Sure"
```

The output contains:

- `claim_url`: the one-time claim URL
- `setup_token`: base64 of `claim_url` (this is what SimpleFIN clients paste)
- `access_id`

Claim it yourself to check the API:

```bash
CLAIM_URL=$(printf '%s' "$SETUP_TOKEN" | base64 -d)
ACCESS_URL=$(curl -s -X POST -H 'Content-Length: 0' "$CLAIM_URL")
curl -s "$ACCESS_URL/accounts?version=2"
```

## Connecting Sure

1. `openbanksync token create --label "Sure"` and copy `setup_token`.
2. In Sure: **Settings -> Providers -> SimpleFIN -> Setup Token**, paste the token, **Save and connect**.
3. Sure calls `POST <claim_url>` once, stores the returned Access URL, then polls `GET <access_url>/accounts?version=2`.

The OpenBankSync server must be reachable from the Sure container. For a self-hosted setup on a private network, set `OPENBANKSYNC_PUBLIC_URL` to the address Sure can reach before creating the token (the claim URL and Access URL are built from it).

## MCP server

```bash
openbanksync mcp   # stdio transport
```

Example MCP client config:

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

Tools:

| Tool | Purpose |
| --- | --- |
| `server_info` | Server version, public URL, connection/account counts |
| `list_connections` | Connected institutions with status |
| `list_accounts` | Accounts and balances (optionally by `connection_id`) |
| `get_balances` | Latest ledger + available balances |
| `get_transactions` | Transactions, filterable by account, date range, pending, limit |
| `sync_now` | Pull fresh data from a provider into the local store |
| `create_setup_token` | Create a new SimpleFIN grant and return a setup token |

Read-only tools plus `sync_now` and `create_setup_token` are exposed in 0.1.0.

## CLI

```text
openbanksync init-db
openbanksync import <file.json>
openbanksync sync --provider file --file <file.json>
openbanksync token create [--label LABEL] [--account ACCOUNT_ID ...]
openbanksync token list
openbanksync token rotate <access_id>
openbanksync token revoke <access_id>
openbanksync serve [--host 127.0.0.1] [--port 8787]
openbanksync mcp
```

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
  app.py           FastAPI app, /healthz, minimal /ui status page
  simplefin.py     SimpleFIN router (info, create, claim, accounts)
  store.py         SQLite schema and access/grant logic
  sync.py          provider registry and sync runner
  providers/       base.py, manual.py (file), plaid.py (stub)
  mcp_server.py    MCP server (stdio)
  cli.py           command line
examples/seed.json demo Account Set snapshot
tests/             24 tests
```

## Roadmap

1. **Plaid provider**: Link flow, item/access-token storage, `transactions/sync` + balances pull for US/Canadian institutions.
2. **Web admin UI**: create/rotate/revoke grants, connection health, sync history (the `/ui` page is read-only today).
3. **Remote MCP**: Streamable HTTP transport with OAuth or API keys, mirroring BankSync's hosted MCP.
4. **Multiple providers & institutions catalog**: provider-agnostic connections, reconnect prompts.
5. **Sync pipeline**: feeds, field mappings, enrichments (rules, dedupe, transfer matching), webhooks and scheduled syncs.
6. **Packaging**: Docker image (GHCR), compose file, release automation.

## Development

```bash
uv venv
uv pip install -e ".[dev]"
pytest
```

## License

MIT. See [LICENSE](LICENSE).
