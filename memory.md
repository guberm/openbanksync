# OpenBankSync project memory

Status: 0.1.0 skeleton built 2026-12-23.

## Done
- Repo at /home/mg/projects/openbanksync, GitHub guberm/openbanksync.
- SimpleFIN v1+v2 superset API: info, create, claim, accounts; grants with one-time setup tokens, scope, rotate, revoke.
- SQLite store: connections, accounts, transactions.
- Providers: file JSON snapshot; plaid stub (roadmap).
- MCP server (stdio) with 7 tools.
- Sure sync verified against Sure's real Provider::Simplefin client on flex-backup (claim + get_accounts, 2 accounts).
- 24 pytest tests pass.

## Decisions
- Python/FastAPI + SQLite, MCP SDK 2.x (MCPServer).
- Access secrets stored as SHA-256; setup tokens single-use, store plaintext secret until claim.
- Money as decimal strings in SimpleFIN shape.
- Sure pulls via SimpleFIN protocol; no separate push API needed.

## Next
- Plaid provider (link flow, token storage, transactions/balance sync).
- Remote MCP (streamable HTTP) + web UI for grants.
- Docker image + GHCR publish.
- Feeds/enrichments/webhooks later.
