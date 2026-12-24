"""Rule-based enrichments: rules, duplicate screen and transfer matching."""

from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from .store import Store


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def match_transaction(tx: dict[str, Any], match: dict[str, Any]) -> bool:
    """Evaluate a rule's match conditions against a transaction row."""
    if not match:
        return True
    if "account_id" in match and tx["account_id"] not in _as_list(match["account_id"]):
        return False
    if "description_contains" in match:
        haystack = (tx.get("description") or "").lower()
        if not any(str(needle).lower() in haystack for needle in _as_list(match["description_contains"])):
            return False
    if "description_regex" in match:
        try:
            if not re.search(str(match["description_regex"]), tx.get("description") or "", re.IGNORECASE):
                return False
        except re.error:
            return False
    if "payee_contains" in match:
        haystack = (tx.get("payee") or "").lower()
        if not any(str(needle).lower() in haystack for needle in _as_list(match["payee_contains"])):
            return False
    amount = _decimal(tx.get("amount"))
    if "amount_min" in match and amount < _decimal(match["amount_min"]):
        return False
    if "amount_max" in match and amount > _decimal(match["amount_max"]):
        return False
    if "pending" in match and bool(tx.get("pending")) != bool(match["pending"]):
        return False
    return True


def apply_rules(store: Store) -> int:
    """Apply enabled rules in priority order. Returns the number of rule matches."""
    rules = [rule for rule in store.list_rules() if rule["enabled"]]
    if not rules:
        return 0
    account_ids = [a["id"] for a in store.list_accounts()]
    rows = store.list_transactions(account_ids, include_pending=True, include_excluded=True, order="asc")
    matched = 0
    for tx in rows:
        if tx["excluded"]:
            continue
        view = dict(tx)
        tags: list[str] = json.loads(tx["tags"]) if tx["tags"] else []
        changed = False
        for rule in rules:
            if not match_transaction(view, rule["match"]):
                continue
            matched += 1
            actions = rule["actions"] or {}
            if actions.get("set_payee"):
                view["payee"] = str(actions["set_payee"])
                changed = True
            if actions.get("set_memo") is not None:
                view["memo"] = str(actions["set_memo"])
                changed = True
            if actions.get("set_category"):
                view["category"] = str(actions["set_category"])
                changed = True
            for tag in _as_list(actions.get("add_tags")):
                if str(tag) not in tags:
                    tags.append(str(tag))
                    changed = True
            if actions.get("exclude"):
                view["excluded"] = 1
                changed = True
        if changed:
            store.update_transaction(
                tx["id"],
                payee=view.get("payee"),
                memo=view.get("memo"),
                category=view.get("category"),
                tags=json.dumps(tags),
                excluded=int(view.get("excluded") or 0),
            )
    return matched


def mark_duplicates(store: Store) -> int:
    """Mark same-account duplicate transactions (same day, amount and description)."""
    account_ids = [a["id"] for a in store.list_accounts()]
    rows = store.list_transactions(account_ids, include_pending=False, include_excluded=False, order="asc")
    seen: dict[tuple[str, str, str, str], str] = {}
    duplicates = 0
    for tx in rows:
        day = int(tx.get("transacted_at") or tx.get("posted") or 0) // 86400
        key = (tx["account_id"], str(_decimal(tx["amount"])), str(day), _norm(tx.get("payee") or tx.get("description")))
        first = seen.get(key)
        if first is None:
            seen[key] = tx["id"]
        elif first != tx["id"]:
            store.update_transaction(tx["id"], duplicate_of=first)
            duplicates += 1
    return duplicates


def match_transfers(store: Store, window_days: int = 3) -> int:
    """Pair opposite-amount transactions across different accounts within the window."""
    account_ids = [a["id"] for a in store.list_accounts()]
    rows = store.list_transactions(account_ids, include_pending=False, include_excluded=False, order="asc")
    rows = [r for r in rows if not r.get("transfer_group") and not r.get("duplicate_of")]
    by_amount: dict[Decimal, list[dict[str, Any]]] = {}
    for tx in rows:
        amount = _decimal(tx["amount"])
        if amount == 0:
            continue
        by_amount.setdefault(abs(amount), []).append(tx)
    window = window_days * 86400
    matched = 0
    for group in by_amount.values():
        used: set[str] = set()
        for i, first in enumerate(group):
            if first["id"] in used:
                continue
            first_amount = _decimal(first["amount"])
            first_date = int(first.get("transacted_at") or first.get("posted") or 0)
            for second in group[i + 1 :]:
                if second["id"] in used or second["account_id"] == first["account_id"]:
                    continue
                if _decimal(second["amount"]) != -first_amount:
                    continue
                second_date = int(second.get("transacted_at") or second.get("posted") or 0)
                if abs(first_date - second_date) > window:
                    continue
                digest = hashlib.sha1(":".join(sorted([first["id"], second["id"]])).encode()).hexdigest()[:10]
                label = "tr_" + digest
                store.update_transaction(first["id"], transfer_group=label)
                store.update_transaction(second["id"], transfer_group=label)
                used.update({first["id"], second["id"]})
                matched += 1
                break
    return matched


def run_enrichments(store: Store) -> dict[str, int]:
    """Reset derived fields and run rules, duplicate screen and transfer matching."""
    store.reset_enrichments()
    return {
        "rules_matched": apply_rules(store),
        "duplicates": mark_duplicates(store),
        "transfers": match_transfers(store),
    }
