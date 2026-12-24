"""SQLite storage for connections, accounts, transactions and SimpleFIN grants."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Iterable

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
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- grants
    def _new_setup_token(self, access_id: str, secret_plain: str, scope: list[str] | None, ts: int) -> str:
        token = secrets.token_urlsafe(32)
        self.conn.execute(
            "INSERT INTO setup_tokens (token, access_id, secret_plain, scope_account_ids, created_at) VALUES (?, ?, ?, ?, ?)",
            (token, access_id, secret_plain, json.dumps(scope) if scope else None, ts),
        )
        return token

    def create_access(self, label: str | None, scope_account_ids: list[str] | None = None) -> dict[str, Any]:
        """Create a grant and a one-time setup token for it."""
        access_id = "obs_" + secrets.token_hex(6)
        secret_plain = secrets.token_urlsafe(32)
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
        secret_plain = secrets.token_urlsafe(32)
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
        rows = self.conn.execute("SELECT id, label, scope_account_ids, created_at, revoked_at FROM accesses ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def claim_setup_token(self, token: str) -> dict[str, Any] | None:
        """Consume a setup token once and return the secret to embed in the access URL."""
        row = self.conn.execute("SELECT * FROM setup_tokens WHERE token = ?", (token,)).fetchone()
        if row is None or row["claimed_at"] is not None:
            return None
        access = self.conn.execute("SELECT * FROM accesses WHERE id = ? AND revoked_at IS NULL", (row["access_id"],)).fetchone()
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
            self.conn.execute(
                """
                INSERT INTO connections (id, name, institution_id, institution_name, institution_domain, institution_url, provider, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'good', ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    institution_id = excluded.institution_id,
                    institution_name = excluded.institution_name,
                    institution_domain = excluded.institution_domain,
                    institution_url = excluded.institution_url,
                    provider = excluded.provider,
                    status = 'good',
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
                INSERT INTO accounts (id, connection_id, name, currency, account_type, mask, balance, available_balance, balance_date, created_at, updated_at)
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
                    INSERT INTO transactions (id, account_id, posted, transacted_at, amount, description, payee, memo, pending, created_at, updated_at)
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
        self.conn.commit()
        return counts

    def mark_connection_status(self, connection_id: str, status: str) -> None:
        self.conn.execute("UPDATE connections SET status = ?, updated_at = ? WHERE id = ?", (status, now(), connection_id))
        self.conn.commit()

    def list_connections(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM connections ORDER BY name").fetchall()]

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
    ) -> list[dict[str, Any]]:
        ids = list(account_ids)
        if not ids:
            return []
        placeholders = ",".join("?" for _ in ids)
        sql = f"SELECT * FROM transactions WHERE account_id IN ({placeholders})"
        params: list[Any] = list(ids)
        if not include_pending:
            sql += " AND pending = 0"
        if start is not None:
            sql += " AND COALESCE(transacted_at, posted) >= ?"
            params.append(start)
        if end is not None:
            sql += " AND COALESCE(transacted_at, posted) < ?"
            params.append(end)
        sql += " ORDER BY COALESCE(transacted_at, posted) DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]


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
