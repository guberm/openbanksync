# OpenBankSync project memory

Status: 0.4.0 complete and deployed on Legion as of 2026-12-24 (MX provider + UI; 0.3.x UI redesign and upstream error propagation included). Live image is a local 0.4.0 build; no v0.4.0 GitHub tag or GHCR image yet.

## Done
- Repo at /home/mg/projects/openbanksync, GitHub guberm/openbanksync.
- SimpleFIN v1+v2 superset API: info, create, claim, accounts; grants with one-time setup tokens, scope, rotate, revoke.
- Providers: file snapshot, Plaid (link tokens, exchange, item storage, balances, transactions/sync cursor + removals, reauth detection, update-link, remove, institutions search), MX (hosted Connect Widget, single MX user, member status monitoring, account balances, paginated transactions; `development`/`production` base URLs), SimpleFIN chaining (namespaced ids, errlist con.auth).
- Admin UI (server-rendered): login (optional password), dashboard, grants, connections, Plaid connect/reconnect, MX connect/reconnect, SimpleFIN sources, transactions, feeds, rules, webhooks, API keys, sync history.
- Remote MCP: Streamable HTTP at POST /mcp, stateless, scoped API keys (read/sync/tokens/feeds/admin) via ASGI middleware; 13 tools.
- Feeds: jsonl/csv/webhook exports, field map, incremental updated_at cursor, schedule_minutes, feed_runs history.
- Enrichments: rule engine (priority, match conditions, actions), duplicate screen, transfer matching; runs after each sync.
- Webhooks: HMAC signed, event filters, delivery history; events sync.completed/sync.failed/feed.completed.
- Scheduler: run_tick + background thread in app (OPENBANKSYNC_SCHEDULER=1) + CLI scheduler/tick.
- Packaging: Dockerfile (non-root, healthcheck), docker-compose, GHCR publish workflow + release job on v* tags, CI workflow (pytest 3.11/3.12/3.13 + ruff on push to main).
- Tests: 183 tests with 100% statement and branch coverage (pytest-cov, --cov-fail-under=100 enforced in CI); covers API, providers (MockTransport), UI, CLI, remote MCP, feeds, rules, scheduler and entrypoints. README has a 100% coverage badge linked to CI.
- Sure sync verified earlier against Sure's real Provider::Simplefin client on flex-backup.
- Deployed on Legion: Docker Compose service at /home/mg/services/openbanksync (currently image ghcr.io/guberm/openbanksync:0.4.0 from a local Docker build; official GHCR 0.4.0 tag not published yet), container `openbanksync`, tailnet URL http://100.93.213.108:8890, data volume `openbanksync-data`, admin password/secret in 0600 .env. Health reports 0.4.0.
- Public HTTPS on 2026-12-25: https://banksync.guber.me routed via dedicated Cloudflare tunnel `banksync` (id c4c1a0e2-69e6-4a16-aaf4-e929885fc95a) to http://100.93.213.108:8890; config /home/mg/.cloudflared/banksync.yml, user unit cloudflared-banksync.service enabled/active; OPENBANKSYNC_PUBLIC_URL set to https://banksync.guber.me. Verified DNS CNAME (proxied), public /healthz 200 version 0.4.0, public /ui login 303->/ui/login, authenticated UI 200 with MX nav/pages; tailnet health still 200.
- Admin UI redesign (0.3.x): dark sidebar with grouped nav, light content, stat cards, badges, responsive mobile menu, design tokens in src/openbanksync/ui_assets.py. New `/ui/accounts`, `/ui/add` (Add accounts hub: Plaid, MX, SimpleFIN source, JSON snapshot import), `/ui/import`; nav now directly exposes Plaid, MX and SimpleFIN sources. ux-gate PASS at 1280x900 and 390x844 for overview, accounts, add, grants, connections, plaid, sources, transactions, feeds, rules, webhooks, keys, sync, and login.
- Live instance connected to BankSync upstream via SimpleFIN chaining: 5 connections, 6 accounts, 90 transactions synced. MCP key stored at /home/mg/services/openbanksync/mcp_api_key (0600); Sure grant obs_a2023a6269e5 is claimed (sure_grant.json marked claimed). Verified UI login and all pages, SimpleFIN claim/accounts/one-time claim, remote MCP auth/tools/list_accounts, and feed export.
- Sure production (sure.guber.me on flex-backup) switched to OpenBankSync on 2026-12-24: SimpleFIN item host now 100.93.213.108, six served accounts remapped to sfin1 ids, balances-only import ok, then full sync completed (last_synced_at 18:13:34Z); entries 7093 -> 7106 with no duplicate burst, 21 recent CIBC entries rekeyed to sfin1 external ids. Backups: /home/mg/simplefin-swap/sure-pre-openbanksync-20261224.dump.gz and openbanksync_swap_backup_20261224.json.
- CIBC Smart Account linked in Sure on 2026-12-24 to a new Depository/checking account b8746df9-adf2-4b14-afa5-762dfb92bd46 (0.72 CAD, 3 entries, AccountProvider d7740434-506b-4212-8d52-fca00f8d1c24); Sure status now "10 accounts synced", existing CIBC account linked to CIBC MG untouched. Backup: sure-pre-smartlink-20261224.dump.gz.
- Missing-account cleanup 2026-12-24: Tangerine connection in BankSync returns act.failed; OpenBankSync 0.3.1 now creates the Tangerine connection with status error and emits errlist/errors even without accounts, and Sure raw_payload now shows errlist act.failed. Tangerine SFA account_ids pre-mapped to sfin1_acct_135I8UwS4vy5OhMqqXA2hR and sfin1_acct_135I8UwOTZRhC9Hv5TqTUf so recovery is automatic. CIBC VISA CREDIT (7262) (only a 2024 opening balance) disabled in Sure. MBNA Amazon card remains active with recent Dec 14 activity but has no BankSync connection; needs BankSync reconnect or Plaid. Backup: sure-pre-stale-cleanup-20261224.dump.gz.
- Plaid UI is present at /ui/plaid and under Add accounts, but Plaid credentials are not set on the deployment (no PLAID_* env), so the page shows Setup needed.
- 0.4.0 adds MX provider + `/ui/mx` page + Add accounts card + CLI `mx widget-url`; env vars `MX_CLIENT_ID`, `MX_API_KEY`, `MX_ENV` (development/production), `MX_API_VERSION`, `MX_USER_ID`. MX API credentials remain unset on the deployment; page shows Setup needed until set. Verified live UI 2026-12-24 on deployed 0.4.0: `/ui/add` shows MX card alongside Plaid/SimpleFIN/JSON, `/ui/mx` opens with Setup needed, sidebar has MX, existing 5 connections and 6 accounts remain visible. CIBC connection currently shows requires reauth upstream.
- Plaid production onboarding: Pay As You Go registration confirmed; MSA accepted and all 4 Compliance Center data-security attestations submitted on 2026-12-24; awaiting Plaid review (estimate 2-3 business days). MX production request submitted through mx.com/request-demo on 2026-12-24; MX development dashboard account exists. Plaid public coverage lacks MBNA Canada; MX is the planned second aggregator for MBNA.

## Decisions
- Python/FastAPI + SQLite, MCP SDK 2.x (MCPServer; tools are plain functions re-registered per server; structured_content field).
- Remote MCP stateless HTTP + JSON responses so contextvars (API key scopes + app store) apply per request without session state.
- Access secrets stored as SHA-256; setup tokens single-use, store plaintext secret until claim.
- Plaid tokens and SimpleFIN source URLs stored in SQLite (documented as secret; protect DB).
- SimpleFIN chaining prefixes ids with sfin<source_id>_.
- Instruction: UI mutations open when OPENBANKSYNC_ADMIN_PASSWORD unset; MCP always key-protected.
- Avoid em dash in docs; keep project files ASCII-safe mostly.

## Next / ideas
- Await Plaid production approval and MX production access; then set Plaid/MX credentials in /home/mg/services/openbanksync/.env and run live smoke tests.
- Before direct-provider migration, design stable account-id remapping from existing `sfin1_` ids to Plaid/MX ids so Sure does not create duplicate accounts; test against a Sure DB copy.
- Push `v0.4.0` tag so GHCR publishes the official 0.4.0 image, then keep deployment aligned with GHCR (live currently uses local 0.4.0 build).
- Optional OAuth for remote MCP (currently API keys only).
- PyPI package publishing if requested.
- Test Docker image build in CI (currently Dockerfile/compose not built in CI; publish workflow builds on tags).
