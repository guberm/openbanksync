# OpenBankSync project memory

Status: 0.2.0 complete (all roadmap items) as of 2026-12-24.

## Done
- Repo at /home/mg/projects/openbanksync, GitHub guberm/openbanksync.
- SimpleFIN v1+v2 superset API: info, create, claim, accounts; grants with one-time setup tokens, scope, rotate, revoke.
- Providers: file snapshot, Plaid (link tokens, exchange, item storage, balances, transactions/sync cursor + removals, reauth detection, update-link, remove, institutions search), SimpleFIN chaining (namespaced ids, errlist con.auth).
- Admin UI (server-rendered): login (optional password), dashboard, grants, connections, Plaid connect/reconnect, SimpleFIN sources, transactions, feeds, rules, webhooks, API keys, sync history.
- Remote MCP: Streamable HTTP at POST /mcp, stateless, scoped API keys (read/sync/tokens/feeds/admin) via ASGI middleware; 13 tools.
- Feeds: jsonl/csv/webhook exports, field map, incremental updated_at cursor, schedule_minutes, feed_runs history.
- Enrichments: rule engine (priority, match conditions, actions), duplicate screen, transfer matching; runs after each sync.
- Webhooks: HMAC signed, event filters, delivery history; events sync.completed/sync.failed/feed.completed.
- Scheduler: run_tick + background thread in app (OPENBANKSYNC_SCHEDULER=1) + CLI scheduler/tick.
- Packaging: Dockerfile (non-root, healthcheck), docker-compose, GHCR publish workflow + release job on v* tags, CI workflow (pytest 3.11/3.12/3.13 + ruff on push to main).
- Tests: 164 tests with 100% statement and branch coverage (pytest-cov, --cov-fail-under=100 enforced in CI); covers API, providers (MockTransport), UI, CLI, remote MCP, feeds, rules, scheduler and entrypoints. README has a 100% coverage badge linked to CI.
- Sure sync verified earlier against Sure's real Provider::Simplefin client on flex-backup.

## Decisions
- Python/FastAPI + SQLite, MCP SDK 2.x (MCPServer; tools are plain functions re-registered per server; structured_content field).
- Remote MCP stateless HTTP + JSON responses so contextvars (API key scopes + app store) apply per request without session state.
- Access secrets stored as SHA-256; setup tokens single-use, store plaintext secret until claim.
- Plaid tokens and SimpleFIN source URLs stored in SQLite (documented as secret; protect DB).
- SimpleFIN chaining prefixes ids with sfin<source_id>_.
- Instruction: UI mutations open when OPENBANKSYNC_ADMIN_PASSWORD unset; MCP always key-protected.
- Avoid em dash in docs; keep project files ASCII-safe mostly.

## Next / ideas
- Real Plaid sandbox/production smoke test with live credentials (so far mock transport only).
- Optional OAuth for remote MCP (currently API keys only).
- PyPI package publishing if requested.
- Test Docker image build in CI (currently Dockerfile/compose not built in CI; publish workflow builds on tags).
