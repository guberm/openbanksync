"""SQLite storage for connections, accounts, transactions, grants and settings."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable

ALL_SCOPES = ["read", "sync", "tokens", "feeds", "admin"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    institution_id TEXT,
    institution_name TEXT,
    institution_domain TEXT,
    institution_url TEXT,
    provider TEXT NOT NULL DEFAULT 'manual',
    status TEXT NOT NULL DEFAULT 'good',
    provider_item_id TEXT,
    last_sync_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    connection_id TEXT NOT NULL REFERENCES connections(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'CAD',
    account_type TEXT,
    mask TEXT,
    balance TEXT,
    available_balance TEXT,
    balance_date INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    posted INTEGER NOT NULL DEFAULT 0,
    transacted_at INTEGER,
    amount TEXT NOT NULL,
    description TEXT NOT NULL,
    payee TEXT,
    memo TEXT,
    pending INTEGER NOT NULL DEFAULT 0,
    category TEXT,
    tags TEXT,
    transfer_group TEXT,
    duplicate_of TEXT,
    excluded INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS accesses (
    id TEXT PRIMARY KEY,
    label TEXT,
    secret_hash TEXT NOT NULL,
    scope_account_ids TEXT,
    created_at INTEGER NOT NULL,
    revoked_at INTEGER
);

CREATE TABLE IF NOT EXISTS setup_tokens (
    token TEXT PRIMARY KEY,
    access_id TEXT NOT NULL REFERENCES accesses(id) ON DELETE CASCADE,
    secret_plain TEXT NOT NULL,
    scope_account_ids TEXT,
    created_at INTEGER NOT NULL,
    claimed_at INTEGER
);

CREATE TABLE IF NOT EXISTS plaid_items (
    item_id TEXT PRIMARY KEY,
    access_token TEXT NOT NULL,
    connection_id TEXT NOT NULL,
    institution_id TEXT,
    institution_name TEXT,
    cursor TEXT,
    status TEXT NOT NULL DEFAULT 'good',
    error_code TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS simplefin_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT,
    access_url TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    label TEXT,
    key_hash TEXT NOT NULL,
    scopes TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    last_used_at INTEGER,
    revoked_at INTEGER
);

CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    provider TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    status TEXT NOT NULL,
    counts TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS feeds (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    account_ids TEXT,
    destination TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}',
    field_map TEXT,
    schedule_minutes INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS feed_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    status TEXT NOT NULL,
    rows INTEGER NOT NULL DEFAULT 0,
    error TEXT
);

CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    match TEXT NOT NULL DEFAULT '{}',
    actions TEXT NOT NULL DEFAULT '{}',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS webhooks (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    secret TEXT,
    events TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS webhook_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    webhook_id TEXT NOT NULL,
    event TEXT NOT NULL,
    status_code INTEGER,
    ok INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    attempted_at INTEGER NOT NULL
);
"""


def now() -> int:
    return int(time.time())


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        """Add columns introduced after 0.1.0 to existing databases."""
        wanted = {
            "connections": {
                "provider_item_id": "TEXT",
                "last_sync_at": "INTEGER",
            },
            "transactions": {
                "category": "TEXT",
                "tags": "TEXT",
                "transfer_group": "TEXT",
                "duplicate_of": "TEXT",
                "excluded": "INTEGER NOT NULL DEFAULT 0",
            },
        }
        for table, columns in wanted.items():
            existing = {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            for name, ddl in columns.items():
                if name not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- grants
    def _new_setup_token(self, access_id: str, secret_plain: str, scope: list[str] | None, ts: int) -> str:
        token = secrets.token_urlsafe(24)
        self.conn.execute(
            "INSERT INTO setup_tokens (token, access_id, secret_plain, scope_account_ids, created_at) VALUES (?, ?, ?, ?, ?)",
            (token, access_id, secret_plain, json.dumps(scope) if scope else None, ts),
        )
        return token

    def create_access(self, label: str | None, scope_account_ids: list[str] | None = None) -> dict[str, Any]:
        """Create a grant and a one-time setup token for it."""
        access_id = "obs_" + secrets.token_hex(6)
        secret_plain = secrets.token_urlsafe(24)
        ts = now()
        self.conn.execute(
            "INSERT INTO accesses (id, label, secret_hash, scope_account_ids, created_at) VALUES (?, ?, ?, ?, ?)",
            (access_id, label, _hash(secret_plain), json.dumps(scope_account_ids) if scope_account_ids else None, ts),
        )
        token = self._new_setup_token(access_id, secret_plain, scope_account_ids, ts)
        self.conn.commit()
        return {"access_id": access_id, "token": token}

    def rotate_access(self, access_id: str) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM accesses WHERE id = ? AND revoked_at IS NULL", (access_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown or revoked access: {access_id}")
        scope = json.loads(row["scope_account_ids"]) if row["scope_account_ids"] else None
        secret_plain = secrets.token_urlsafe(24)
        ts = now()
        self.conn.execute("UPDATE accesses SET secret_hash = ? WHERE id = ?", (_hash(secret_plain), access_id))
        token = self._new_setup_token(access_id, secret_plain, scope, ts)
        self.conn.commit()
        return {"access_id": access_id, "token": token}

    def revoke_access(self, access_id: str) -> bool:
        cur = self.conn.execute("UPDATE accesses SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now(), access_id))
        self.conn.commit()
        return cur.rowcount > 0

    def list_accesses(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, label, scope_account_ids, created_at, revoked_at FROM accesses ORDER BY created_at"
        ).fetchall()
        return [dict(r) for r in rows]

    def claim_setup_token(self, token: str) -> dict[str, Any] | None:
        """Consume a setup token once and return the secret to embed in the access URL."""
        row = self.conn.execute("SELECT * FROM setup_tokens WHERE token = ?", (token,)).fetchone()
        if row is None or row["claimed_at"] is not None:
            return None
        access = self.conn.execute(
            "SELECT * FROM accesses WHERE id = ? AND revoked_at IS NULL", (row["access_id"],)
        ).fetchone()
        if access is None:
            return None
        self.conn.execute("UPDATE setup_tokens SET claimed_at = ? WHERE token = ?", (now(), token))
        self.conn.commit()
        return {"access_id": row["access_id"], "secret": row["secret_plain"]}

    def verify_basic(self, access_id: str, secret: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM accesses WHERE id = ? AND revoked_at IS NULL", (access_id,)).fetchone()
        if row is None:
            return None
        if not secrets.compare_digest(row["secret_hash"], _hash(secret)):
            return None
        return dict(row)

    # ------------------------------------------------------------ bank data
    def upsert_snapshot(self, payload: dict[str, Any], provider: str = "manual") -> dict[str, int]:
        """Upsert a SimpleFIN-shaped Account Set into the database."""
        ts = now()
        connections = {c["conn_id"]: c for c in payload.get("connections", []) if c.get("conn_id")}
        counts = {"connections": 0, "accounts": 0, "transactions": 0}
        seen_conns: set[str] = set()
        for acct in payload.get("accounts", []):
            org = acct.get("org") or {}
            conn_id = acct.get("conn_id") or org.get("id") or "conn_default"
            conn = connections.get(conn_id, {})
            name = conn.get("name") or conn.get("org_name") or org.get("name") or "Unknown institution"
            status = conn.get("status") or "good"
            self.conn.execute(
                """
                INSERT INTO connections (
                    id, name, institution_id, institution_name, institution_domain, institution_url,
                    provider, status, last_sync_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    institution_id = excluded.institution_id,
                    institution_name = excluded.institution_name,
                    institution_domain = excluded.institution_domain,
                    institution_url = excluded.institution_url,
                    provider = excluded.provider,
                    status = excluded.status,
                    last_sync_at = excluded.last_sync_at,
                    updated_at = excluded.updated_at
                """,
                (
                    conn_id,
                    name,
                    conn.get("org_id") or org.get("id"),
                    conn.get("org_name") or org.get("name") or name,
                    org.get("domain") or conn.get("domain"),
                    conn.get("org_url") or org.get("url"),
                    provider,
                    status,
                    ts,
                    ts,
                    ts,
                ),
            )
            if conn_id not in seen_conns:
                seen_conns.add(conn_id)
                counts["connections"] += 1
            available = acct.get("available-balance")
            self.conn.execute(
                """
                INSERT INTO accounts (
                    id, connection_id, name, currency, account_type, mask, balance,
                    available_balance, balance_date, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    connection_id = excluded.connection_id,
                    name = excluded.name,
                    currency = excluded.currency,
                    account_type = excluded.account_type,
                    mask = excluded.mask,
                    balance = excluded.balance,
                    available_balance = excluded.available_balance,
                    balance_date = excluded.balance_date,
                    updated_at = excluded.updated_at
                """,
                (
                    acct["id"],
                    conn_id,
                    acct.get("name") or "Account",
                    acct.get("currency") or "CAD",
                    acct.get("account_type") or acct.get("type"),
                    acct.get("mask"),
                    _dec(acct.get("balance")),
                    _dec(available) if available is not None else None,
                    acct.get("balance-date"),
                    ts,
                    ts,
                ),
            )
            counts["accounts"] += 1
            for tx in acct.get("transactions", []):
                self.conn.execute(
                    """
                    INSERT INTO transactions (
                        id, account_id, posted, transacted_at, amount, description, payee, memo,
                        pending, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        account_id = excluded.account_id,
                        posted = excluded.posted,
                        transacted_at = excluded.transacted_at,
                        amount = excluded.amount,
                        description = excluded.description,
                        payee = excluded.payee,
                        memo = excluded.memo,
                        pending = excluded.pending,
                        updated_at = excluded.updated_at
                    """,
                    (
                        tx["id"],
                        acct["id"],
                        int(tx.get("posted") or 0),
                        tx.get("transacted_at") or tx.get("posted") or 0,
                        _dec(tx.get("amount", "0")),
                        tx.get("description") or "",
                        tx.get("payee") or tx.get("description") or "",
                        tx.get("memo"),
                        1 if tx.get("pending") else 0,
                        ts,
                        ts,
                    ),
                )
                counts["transactions"] += 1
        for conn_id, conn in connections.items():
            if conn_id in seen_conns:
                continue
            org = conn.get("org") or {}
            name = conn.get("name") or conn.get("org_name") or org.get("name") or "Unknown institution"
            self.conn.execute(
                """
                INSERT INTO connections (
                    id, name, institution_id, institution_name, institution_domain, institution_url,
                    provider, status, last_sync_at, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    institution_id = excluded.institution_id,
                    institution_name = excluded.institution_name,
                    institution_domain = excluded.institution_domain,
                    institution_url = excluded.institution_url,
                    provider = excluded.provider,
                    status = excluded.status,
                    last_sync_at = excluded.last_sync_at,
                    updated_at = excluded.updated_at
                """,
                (
                    conn_id,
                    name,
                    conn.get("org_id") or org.get("id"),
                    conn.get("org_name") or org.get("name") or name,
                    org.get("domain") or conn.get("domain"),
                    conn.get("org_url") or org.get("url"),
                    provider,
                    conn.get("status") or "good",
                    ts,
                    ts,
                    ts,
                ),
            )
            counts["connections"] += 1
        self.conn.commit()
        return counts

    def delete_transactions(self, ids: Iterable[str]) -> int:
        ids = list(ids)
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        cur = self.conn.execute(f"DELETE FROM transactions WHERE id IN ({placeholders})", ids)
        self.conn.commit()
        return cur.rowcount

    def mark_connection_status(self, connection_id: str, status: str) -> None:
        self.conn.execute("UPDATE connections SET status = ?, updated_at = ? WHERE id = ?", (status, now(), connection_id))
        self.conn.commit()

    def update_connection(self, connection_id: str, **fields: Any) -> None:
        allowed = {
            "name", "institution_id", "institution_name", "institution_domain", "institution_url",
            "provider", "status", "provider_item_id", "last_sync_at",
        }
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        sets["updated_at"] = now()
        clause = ", ".join(f"{k} = ?" for k in sets)
        self.conn.execute(f"UPDATE connections SET {clause} WHERE id = ?", [*sets.values(), connection_id])
        self.conn.commit()

    def get_connection(self, connection_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM connections WHERE id = ?", (connection_id,)).fetchone()
        return dict(row) if row else None

    def delete_connection(self, connection_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM connections WHERE id = ?", (connection_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def list_connections(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM connections ORDER BY name").fetchall()]

    def list_institutions(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT c.id AS connection_id, c.name, c.provider, c.status, c.institution_id,
                   c.institution_name, c.institution_domain, c.institution_url, c.last_sync_at,
                   COUNT(a.id) AS account_count
            FROM connections c
            LEFT JOIN accounts a ON a.connection_id = c.id
            GROUP BY c.id
            ORDER BY c.name
            """
        ).fetchall()
        return [dict(r) for r in rows]

    def list_accounts(self, scope: list[str] | None = None) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM accounts ORDER BY name").fetchall()
        result = [dict(r) for r in rows]
        if scope is not None:
            allowed = set(scope)
            result = [a for a in result if a["id"] in allowed]
        return result

    def list_transactions(
        self,
        account_ids: Iterable[str],
        start: int | None = None,
        end: int | None = None,
        include_pending: bool = False,
        limit: int | None = None,
        include_excluded: bool = True,
        category: str | None = None,
        search: str | None = None,
        updated_since: int | None = None,
        order: str = "desc",
    ) -> list[dict[str, Any]]:
        ids = list(account_ids)
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        sql = f"SELECT * FROM transactions WHERE account_id IN ({placeholders})"
        params: list[Any] = list(ids)
        if not include_pending:
            sql += " AND pending = 0"
        if not include_excluded:
            sql += " AND excluded = 0"
        if category is not None:
            sql += " AND category = ?"
            params.append(category)
        if search:
            sql += " AND (description LIKE ? OR payee LIKE ?)"
            like = f"%{search}%"
            params.extend([like, like])
        if updated_since is not None:
            sql += " AND updated_at > ?"
            params.append(updated_since)
        if start is not None:
            sql += " AND COALESCE(transacted_at, posted) >= ?"
            params.append(start)
        if end is not None:
            sql += " AND COALESCE(transacted_at, posted) < ?"
            params.append(end)
        order_sql = "ASC" if order == "asc" else "DESC"
        sql += f" ORDER BY COALESCE(transacted_at, posted) {order_sql}, id {order_sql}"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def get_transaction(self, tx_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM transactions WHERE id = ?", (tx_id,)).fetchone()
        return dict(row) if row else None

    def update_transaction(self, tx_id: str, **fields: Any) -> None:
        allowed = {"category", "tags", "transfer_group", "duplicate_of", "excluded", "payee", "memo"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        sets["updated_at"] = now()
        clause = ", ".join(f"{k} = ?" for k in sets)
        self.conn.execute(f"UPDATE transactions SET {clause} WHERE id = ?", [*sets.values(), tx_id])
        self.conn.commit()

    def reset_enrichments(self) -> None:
        self.conn.execute(
            "UPDATE transactions SET category = NULL, tags = NULL, transfer_group = NULL, "
            "duplicate_of = NULL, excluded = 0"
        )
        self.conn.commit()

    # ------------------------------------------------------------ sync runs
    def start_sync_run(self, provider: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO sync_runs (provider, started_at, status) VALUES (?, ?, 'running')", (provider, now())
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_sync_run(
        self, run_id: int, status: str, counts: dict[str, Any] | None = None, error: str | None = None
    ) -> None:
        self.conn.execute(
            "UPDATE sync_runs SET finished_at = ?, status = ?, counts = ?, error = ? WHERE id = ?",
            (now(), status, json.dumps(counts) if counts is not None else None, error, run_id),
        )
        self.conn.commit()

    def last_sync_run(self, provider: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM sync_runs WHERE provider = ? ORDER BY id DESC LIMIT 1", (provider,)
        ).fetchone()
        return dict(row) if row else None

    def list_sync_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["counts"] = json.loads(item["counts"]) if item["counts"] else None
            result.append(item)
        return result

    # ----------------------------------------------------------- plaid items
    def add_plaid_item(
        self,
        item_id: str,
        access_token: str,
        connection_id: str,
        institution_id: str | None = None,
        institution_name: str | None = None,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        ts = now()
        name = institution_name or "Plaid item"
        self.conn.execute(
            """
            INSERT INTO plaid_items (
                item_id, access_token, connection_id, institution_id, institution_name, cursor, status,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, 'good', ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                access_token = excluded.access_token,
                connection_id = excluded.connection_id,
                institution_id = excluded.institution_id,
                institution_name = excluded.institution_name,
                cursor = COALESCE(excluded.cursor, plaid_items.cursor),
                status = 'good',
                error_code = NULL,
                updated_at = excluded.updated_at
            """,
            (item_id, access_token, connection_id, institution_id, name, cursor, ts, ts),
        )
        self.conn.execute(
            """
            INSERT INTO connections (
                id, name, institution_id, institution_name, provider, status, provider_item_id,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'plaid', 'good', ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name = excluded.name,
                institution_id = excluded.institution_id,
                institution_name = excluded.institution_name,
                provider = 'plaid',
                provider_item_id = excluded.provider_item_id,
                updated_at = excluded.updated_at
            """,
            (connection_id, name, institution_id, name, item_id, ts, ts),
        )
        self.conn.commit()
        return {"item_id": item_id, "connection_id": connection_id}

    def list_plaid_items(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM plaid_items ORDER BY created_at").fetchall()]

    def get_plaid_item(self, item_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM plaid_items WHERE item_id = ?", (item_id,)).fetchone()
        return dict(row) if row else None

    def update_plaid_item(self, item_id: str, **fields: Any) -> None:
        allowed = {"access_token", "connection_id", "institution_id", "institution_name", "cursor", "status", "error_code"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        sets["updated_at"] = now()
        clause = ", ".join(f"{k} = ?" for k in sets)
        self.conn.execute(f"UPDATE plaid_items SET {clause} WHERE item_id = ?", [*sets.values(), item_id])
        self.conn.commit()

    def remove_plaid_item(self, item_id: str) -> bool:
        row = self.get_plaid_item(item_id)
        if row is None:
            return False
        self.conn.execute("DELETE FROM plaid_items WHERE item_id = ?", (item_id,))
        self.conn.execute("DELETE FROM connections WHERE id = ?", (row["connection_id"],))
        self.conn.commit()
        return True

    # ------------------------------------------------------ simplefin sources
    def add_simplefin_source(self, label: str | None, access_url: str) -> int:
        cur = self.conn.execute(
            "INSERT INTO simplefin_sources (label, access_url, created_at) VALUES (?, ?, ?)",
            (label, access_url, now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_simplefin_sources(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM simplefin_sources ORDER BY id").fetchall()]

    def update_simplefin_source(self, source_id: int, access_url: str, label: str | None = None) -> bool:
        cur = self.conn.execute(
            "UPDATE simplefin_sources SET access_url = ?, label = COALESCE(?, label) WHERE id = ?",
            (access_url, label, source_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def remove_simplefin_source(self, source_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM simplefin_sources WHERE id = ?", (source_id,))
        self.conn.commit()
        return cur.rowcount > 0

    # --------------------------------------------------------------- api keys
    def create_api_key(self, label: str | None, scopes: list[str] | None = None) -> dict[str, Any]:
        key = "obs_key_" + secrets.token_urlsafe(32)
        key_id = "key_" + secrets.token_hex(5)
        ts = now()
        chosen = sorted(set(scopes or ALL_SCOPES))
        self.conn.execute(
            "INSERT INTO api_keys (id, label, key_hash, scopes, created_at) VALUES (?, ?, ?, ?, ?)",
            (key_id, label, _hash(key), json.dumps(chosen), ts),
        )
        self.conn.commit()
        return {"id": key_id, "key": key, "scopes": chosen, "label": label}

    def list_api_keys(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, label, scopes, created_at, last_used_at, revoked_at FROM api_keys ORDER BY created_at"
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["scopes"] = json.loads(item["scopes"])
            result.append(item)
        return result

    def revoke_api_key(self, key_id: str) -> bool:
        cur = self.conn.execute("UPDATE api_keys SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now(), key_id))
        self.conn.commit()
        return cur.rowcount > 0

    def verify_api_key(self, key: str) -> dict[str, Any] | None:
        if not key:
            return None
        row = self.conn.execute("SELECT * FROM api_keys WHERE key_hash = ?", (_hash(key),)).fetchone()
        if row is None or row["revoked_at"] is not None:
            return None
        self.conn.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (now(), row["id"]))
        self.conn.commit()
        item = dict(row)
        item["scopes"] = json.loads(item["scopes"])
        return item

    # --------------------------------------------------------------- settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row is not None else default

    def set_setting(self, key: str, value: str | None) -> None:
        if value is None:
            self.conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            self.conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        self.conn.commit()

    # ------------------------------------------------------------------ feeds
    def create_feed(
        self,
        name: str,
        account_ids: list[str] | None,
        destination: str,
        config: dict[str, Any] | None = None,
        field_map: dict[str, str] | None = None,
        schedule_minutes: int | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        feed_id = "feed_" + secrets.token_hex(5)
        ts = now()
        self.conn.execute(
            """
            INSERT INTO feeds (
                id, name, account_ids, destination, config, field_map, schedule_minutes, enabled, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                feed_id,
                name,
                json.dumps(account_ids) if account_ids else None,
                destination,
                json.dumps(config or {}),
                json.dumps(field_map) if field_map else None,
                schedule_minutes,
                1 if enabled else 0,
                ts,
                ts,
            ),
        )
        self.conn.commit()
        return self.get_feed(feed_id)  # type: ignore[return-value]

    def _feed_row(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["account_ids"] = json.loads(item["account_ids"]) if item["account_ids"] else None
        item["config"] = json.loads(item["config"]) if item["config"] else {}
        item["field_map"] = json.loads(item["field_map"]) if item["field_map"] else None
        item["enabled"] = bool(item["enabled"])
        return item

    def list_feeds(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM feeds ORDER BY created_at").fetchall()
        return [self._feed_row(r) for r in rows]

    def get_feed(self, feed_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM feeds WHERE id = ?", (feed_id,)).fetchone()
        return self._feed_row(row) if row else None

    def update_feed(self, feed_id: str, **fields: Any) -> bool:
        allowed = {"name", "account_ids", "destination", "config", "field_map", "schedule_minutes", "enabled", "last_run_at"}
        sets: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in ("account_ids", "config", "field_map"):
                value = json.dumps(value) if value is not None else None
            elif key == "enabled":
                value = 1 if value else 0
            sets[key] = value
        if not sets:
            return False
        sets["updated_at"] = now()
        clause = ", ".join(f"{k} = ?" for k in sets)
        cur = self.conn.execute(f"UPDATE feeds SET {clause} WHERE id = ?", [*sets.values(), feed_id])
        self.conn.commit()
        return cur.rowcount > 0

    def delete_feed(self, feed_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM feeds WHERE id = ?", (feed_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def record_feed_run(self, feed_id: str, started_at: int, status: str, rows: int = 0, error: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO feed_runs (feed_id, started_at, finished_at, status, rows, error) VALUES (?, ?, ?, ?, ?, ?)",
            (feed_id, started_at, now(), status, rows, error),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_feed_runs(self, feed_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        if feed_id:
            rows = self.conn.execute(
                "SELECT * FROM feed_runs WHERE feed_id = ? ORDER BY id DESC LIMIT ?", (feed_id, limit)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM feed_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ rules
    def _rule_row(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["match"] = json.loads(item["match"]) if item["match"] else {}
        item["actions"] = json.loads(item["actions"]) if item["actions"] else {}
        item["enabled"] = bool(item["enabled"])
        return item

    def create_rule(
        self, name: str, match: dict[str, Any], actions: dict[str, Any], priority: int = 100, enabled: bool = True
    ) -> dict[str, Any]:
        ts = now()
        cur = self.conn.execute(
            "INSERT INTO rules (name, priority, match, actions, enabled, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, priority, json.dumps(match), json.dumps(actions), 1 if enabled else 0, ts, ts),
        )
        self.conn.commit()
        return self.get_rule(int(cur.lastrowid))  # type: ignore[return-value]

    def list_rules(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM rules ORDER BY priority, id").fetchall()
        return [self._rule_row(r) for r in rows]

    def get_rule(self, rule_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone()
        return self._rule_row(row) if row else None

    def update_rule(self, rule_id: int, **fields: Any) -> bool:
        allowed = {"name", "priority", "match", "actions", "enabled"}
        sets: dict[str, Any] = {}
        for key, value in fields.items():
            if key not in allowed:
                continue
            if key in ("match", "actions"):
                value = json.dumps(value)
            elif key == "enabled":
                value = 1 if value else 0
            sets[key] = value
        if not sets:
            return False
        sets["updated_at"] = now()
        clause = ", ".join(f"{k} = ?" for k in sets)
        cur = self.conn.execute(f"UPDATE rules SET {clause} WHERE id = ?", [*sets.values(), rule_id])
        self.conn.commit()
        return cur.rowcount > 0

    def delete_rule(self, rule_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
        self.conn.commit()
        return cur.rowcount > 0

    # --------------------------------------------------------------- webhooks
    def _webhook_row(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["events"] = json.loads(item["events"]) if item["events"] else []
        item["enabled"] = bool(item["enabled"])
        return item

    def create_webhook(
        self, name: str, url: str, secret: str | None = None, events: list[str] | None = None, enabled: bool = True
    ) -> dict[str, Any]:
        webhook_id = "wh_" + secrets.token_hex(5)
        ts = now()
        self.conn.execute(
            "INSERT INTO webhooks (id, name, url, secret, events, enabled, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (webhook_id, name, url, secret or "", json.dumps(events or []), 1 if enabled else 0, ts, ts),
        )
        self.conn.commit()
        return self.get_webhook(webhook_id)  # type: ignore[return-value]

    def list_webhooks(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM webhooks ORDER BY created_at").fetchall()
        return [self._webhook_row(r) for r in rows]

    def get_webhook(self, webhook_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM webhooks WHERE id = ?", (webhook_id,)).fetchone()
        return self._webhook_row(row) if row else None

    def delete_webhook(self, webhook_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM webhooks WHERE id = ?", (webhook_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def record_webhook_delivery(
        self, webhook_id: str, event: str, status_code: int | None, ok: bool, error: str | None = None
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO webhook_deliveries (webhook_id, event, status_code, ok, error, attempted_at) VALUES (?, ?, ?, ?, ?, ?)",
            (webhook_id, event, status_code, 1 if ok else 0, error, now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def list_webhook_deliveries(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM webhook_deliveries ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _dec(value: Any) -> str:
    """Store money as a decimal string, never a float."""
    if value is None:
        return "0"
    return str(value).strip()


def make_setup_token(claim_url: str) -> str:
    """SimpleFIN setup tokens are base64 of the claim URL."""
    return base64.b64encode(claim_url.encode()).decode()
