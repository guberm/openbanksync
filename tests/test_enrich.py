"""Enrichment tests: rules, duplicate screen, transfer matching."""

from __future__ import annotations

import json

from openbanksync.enrich import (
    apply_rules,
    mark_duplicates,
    match_transaction,
    match_transfers,
    run_enrichments,
)
from openbanksync.store import Store

from .conftest import SEED


def seeded(tmp_path):
    store = Store(tmp_path / "enrich.db")
    store.upsert_snapshot(json.loads(SEED.read_text()))
    return store


def test_match_transaction_conditions():
    tx = {
        "account_id": "a1",
        "description": "COFFEE SHOP #4",
        "payee": "Coffee Shop",
        "amount": "-12.34",
        "pending": 0,
    }
    assert match_transaction(tx, {}) is True
    assert match_transaction(tx, {"account_id": "a1"}) is True
    assert match_transaction(tx, {"account_id": ["x", "a1"]}) is True
    assert match_transaction(tx, {"account_id": "x"}) is False
    assert match_transaction(tx, {"description_contains": "coffee"}) is True
    assert match_transaction(tx, {"description_contains": ["nope", "shop"]}) is True
    assert match_transaction(tx, {"description_contains": "nope"}) is False
    assert match_transaction(tx, {"description_regex": r"shop #\d"}) is True
    assert match_transaction(tx, {"description_regex": r"^payroll"}) is False
    assert match_transaction(tx, {"description_regex": "("}) is False
    assert match_transaction(tx, {"payee_contains": "coffee"}) is True
    assert match_transaction(tx, {"payee_contains": "x"}) is False
    assert match_transaction(tx, {"amount_min": "-20", "amount_max": "-10"}) is True
    assert match_transaction(tx, {"amount_min": "-10"}) is False
    assert match_transaction(tx, {"amount_max": "-20"}) is False
    assert match_transaction(tx, {"pending": False}) is True
    assert match_transaction(tx, {"pending": True}) is False
    assert match_transaction({**tx, "amount": "bad"}, {"amount_min": "0"}) is True


def test_apply_rules_and_run_enrichments(tmp_path):
    store = seeded(tmp_path)
    store.create_rule(
        "coffee",
        {"description_contains": "coffee"},
        {"set_category": "Coffee", "add_tags": ["food"], "set_payee": "Cafe"},
        priority=10,
    )
    store.create_rule(
        "income",
        {"payee_contains": "employer"},
        {"set_category": "Income", "add_tags": ["income"], "set_memo": "salary"},
        priority=20,
    )
    store.create_rule(
        "small-debit",
        {"amount_max": "-10", "pending": False},
        {"add_tags": ["small"]},
        priority=30,
    )
    store.create_rule("disabled", {"description_contains": "VISa"}, {"exclude": True}, enabled=False)
    store.create_rule("exclude-visa", {"account_id": "demo_visa"}, {"exclude": True}, priority=5)
    store.create_rule("bad-regex", {"description_regex": "("}, {"set_category": "never"})

    counts = run_enrichments(store)
    assert counts["rules_matched"] >= 4

    txs = {t["id"]: t for t in store.list_transactions(["demo_chequing", "demo_visa"], include_pending=True, include_excluded=True)}
    coffee = txs["demo_tx_1"]
    assert coffee["category"] == "Coffee"
    assert coffee["payee"] == "Cafe"
    assert json.loads(coffee["tags"]) == ["food", "small"]
    payroll = txs["demo_tx_2"]
    assert payroll["category"] == "Income"
    assert payroll["memo"] == "salary"
    assert json.loads(payroll["tags"]) == ["income"]
    assert txs["demo_tx_4"]["excluded"] == 1
    assert txs["demo_tx_4"]["category"] is None

    # Excluded transactions are skipped by rules.
    store.update_transaction("demo_tx_4", excluded=0)
    # Rules matching nothing.
    store.create_rule("nothing", {"description_contains": "zzzz"}, {"set_category": "x"})
    assert apply_rules(store) >= 3


def test_no_rules_returns_zero(tmp_path):
    store = seeded(tmp_path)
    assert apply_rules(store) == 0


def test_duplicate_screen(tmp_path):
    store = Store(tmp_path / "dup.db")
    payload = {
        "connections": [{"conn_id": "c1", "name": "Bank"}],
        "accounts": [
            {
                "id": "a1",
                "conn_id": "c1",
                "name": "Cheque",
                "balance": "1",
                "transactions": [
                    {"id": "t1", "amount": "-10.00", "description": "SHOP", "payee": "Shop", "transacted_at": 100000, "posted": 100000},
                    {"id": "t2", "amount": "-10.00", "description": "SHOP #2", "payee": "shop", "transacted_at": 100500, "posted": 100500},
                    {"id": "t3", "amount": "-11.00", "description": "OTHER", "payee": "Shop", "transacted_at": 100500, "posted": 100500},
                ],
            }
        ],
    }
    store.upsert_snapshot(payload)
    store.create_rule("exclude-t2", {"description_contains": "SHOP #2"}, {"exclude": True})
    assert apply_rules(store) == 1
    assert mark_duplicates(store) == 0
    store.reset_enrichments()
    assert mark_duplicates(store) == 1
    assert store.get_transaction("t2")["duplicate_of"] == "t1"
    assert store.get_transaction("t1")["duplicate_of"] is None


def test_transfer_matching(tmp_path):
    store = Store(tmp_path / "transfer.db")
    day = 1_700_000_000
    payload = {
        "connections": [{"conn_id": "c1", "name": "Bank"}],
        "accounts": [
            {
                "id": "cheque",
                "conn_id": "c1",
                "name": "Cheque",
                "balance": "0",
                "transactions": [
                    {"id": "out1", "amount": "-200.00", "description": "TRANSFER", "payee": "Transfer", "transacted_at": day, "posted": day},
                    {"id": "out2", "amount": "-300.00", "description": "TRANSFER", "payee": "Transfer", "transacted_at": day, "posted": day},
                    {"id": "zero", "amount": "0", "description": "ZERO", "payee": "Zero", "transacted_at": day, "posted": day},
                    {"id": "same", "amount": "-50.00", "description": "SAME", "payee": "Same", "transacted_at": day, "posted": day},
                ],
            },
            {
                "id": "visa",
                "conn_id": "c1",
                "name": "Visa",
                "balance": "0",
                "transactions": [
                    {"id": "in1", "amount": "200.00", "description": "PAYMENT", "payee": "Payment", "transacted_at": day + 86400, "posted": day + 86400},
                    {"id": "in2", "amount": "300.00", "description": "PAYMENT", "payee": "Payment", "transacted_at": day + 10 * 86400, "posted": day + 10 * 86400},
                    {"id": "same_in", "amount": "50.00", "description": "SAME", "payee": "Same", "transacted_at": day, "posted": day},
                ],
            },
            {
                "id": "savings",
                "conn_id": "c1",
                "name": "Savings",
                "balance": "0",
                "transactions": [
                    {"id": "same_out2", "amount": "-50.00", "description": "SAME2", "payee": "Same2", "transacted_at": day, "posted": day},
                ],
            },
        ],
    }
    store.upsert_snapshot(payload)
    matched = match_transfers(store)
    assert matched == 2
    assert store.get_transaction("out1")["transfer_group"] == store.get_transaction("in1")["transfer_group"]
    assert store.get_transaction("out1")["transfer_group"].startswith("tr_")
    assert store.get_transaction("out2")["transfer_group"] is None
    assert store.get_transaction("zero")["transfer_group"] is None
    assert store.get_transaction("same")["transfer_group"] == store.get_transaction("same_in")["transfer_group"]
    assert store.get_transaction("same_out2")["transfer_group"] is None
    # Idempotent reset clears derived transfer fields.
    run_enrichments(store)
    assert store.get_transaction("out1")["transfer_group"] is not None
