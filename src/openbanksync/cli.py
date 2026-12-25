"""Command line interface for OpenBankSync."""

from __future__ import annotations

import argparse
import json
import sys
import time

from .config import Settings
from .enrich import run_enrichments
from .feeds import run_feed
from .providers import MxProvider, PlaidProvider, ProviderError
from .scheduler import run_tick
from .store import ALL_SCOPES, Store, make_setup_token
from .sync import sync_all, sync_and_record, sync_provider


def _store() -> Store:
    return Store(Settings.from_env().database_path)


def _print(payload: object) -> None:
    print(json.dumps(payload, indent=2, default=str))


def _parse_json(text: str, label: str) -> object:
    try:
        return json.loads(text)
    except ValueError as exc:
        raise SystemExit(f"invalid {label} JSON: {exc}") from exc


def _mask_url(url: str) -> str:
    if "@" in url:
        return "***@" + url.split("@", 1)[1]
    return url


def cmd_init_db(_args: argparse.Namespace) -> None:
    store = _store()
    store.close()
    print("database ready")


def cmd_import(args: argparse.Namespace) -> None:
    counts = sync_provider(_store(), "file", path=args.file)
    _print({"provider": "file", "synced": counts})


def cmd_sync(args: argparse.Namespace) -> None:
    store = _store()
    if args.provider == "all":
        _print({"provider": "all", "results": sync_all(store)})
        return
    kwargs = {}
    if args.file:
        kwargs["path"] = args.file
    result = sync_and_record(store, args.provider, **kwargs)
    _print(result)


def cmd_token_create(args: argparse.Namespace) -> None:
    settings = Settings.from_env()
    store = _store()
    created = store.create_access(args.label, args.account or None)
    claim_url = f"{settings.public_base_url}/simplefin/claim/{created['token']}"
    _print(
        {
            "access_id": created["access_id"],
            "claim_url": claim_url,
            "setup_token": make_setup_token(claim_url),
            "hint": "Paste setup_token into Sure (or another SimpleFIN client). It can be claimed once.",
        }
    )


def cmd_token_list(_args: argparse.Namespace) -> None:
    _print(_store().list_accesses())


def cmd_token_rotate(args: argparse.Namespace) -> None:
    settings = Settings.from_env()
    store = _store()
    rotated = store.rotate_access(args.access_id)
    claim_url = f"{settings.public_base_url}/simplefin/claim/{rotated['token']}"
    _print({"access_id": rotated["access_id"], "claim_url": claim_url, "setup_token": make_setup_token(claim_url)})


def cmd_token_revoke(args: argparse.Namespace) -> None:
    ok = _store().revoke_access(args.access_id)
    _print({"access_id": args.access_id, "revoked": ok})


def cmd_serve(args: argparse.Namespace) -> None:
    import uvicorn

    from .app import create_app

    uvicorn.run(create_app(Settings.from_env()), host=args.host, port=args.port)


def cmd_mcp(_args: argparse.Namespace) -> None:
    from .mcp_server import run

    run()


# ------------------------------------------------------------------ API keys
def cmd_key_create(args: argparse.Namespace) -> None:
    scopes = args.scope or ALL_SCOPES
    invalid = [s for s in scopes if s not in ALL_SCOPES]
    if invalid:
        raise SystemExit(f"unknown scopes: {', '.join(invalid)} (valid: {', '.join(ALL_SCOPES)})")
    _print(_store().create_api_key(args.label, scopes))


def cmd_key_list(_args: argparse.Namespace) -> None:
    _print(_store().list_api_keys())


def cmd_key_revoke(args: argparse.Namespace) -> None:
    _print({"id": args.key_id, "revoked": _store().revoke_api_key(args.key_id)})


# ---------------------------------------------------------------------- plaid
def cmd_plaid_link_token(args: argparse.Namespace) -> None:
    token = PlaidProvider().client.create_link_token(args.user_id)
    _print({"link_token": token, "env": PlaidProvider().client.env})


def cmd_plaid_update_link(args: argparse.Namespace) -> None:
    token = PlaidProvider().update_link_token(_store(), args.item_id)
    _print({"item_id": args.item_id, "link_token": token})


def cmd_plaid_exchange(args: argparse.Namespace) -> None:
    provider = PlaidProvider()
    created = provider.exchange_and_store(
        _store(),
        args.public_token,
        institution_id=args.institution_id,
        institution_name=args.institution_name,
    )
    _print(created)


def cmd_plaid_items(_args: argparse.Namespace) -> None:
    items = [{k: v for k, v in item.items() if k != "access_token"} for item in _store().list_plaid_items()]
    _print(items)


def cmd_plaid_remove(args: argparse.Namespace) -> None:
    _print({"item_id": args.item_id, "removed": PlaidProvider().remove_item(_store(), args.item_id)})


def cmd_plaid_search(args: argparse.Namespace) -> None:
    institutions = PlaidProvider().client.institutions_search(args.query)
    _print(
        [
            {
                "id": inst.get("institution_id"),
                "name": inst.get("name"),
                "country_codes": inst.get("country_codes"),
                "url": inst.get("url"),
            }
            for inst in institutions
        ]
    )


# ------------------------------------------------------------------------- mx
def cmd_mx_widget_url(_args: argparse.Namespace) -> None:
    provider = MxProvider()
    url = provider.widget_url(_store())
    _print({"url": url, "env": provider.client.env})


# -------------------------------------------------------------------- sources
def cmd_source_add(args: argparse.Namespace) -> None:
    source_id = _store().add_simplefin_source(args.label, args.access_url)
    _print({"id": source_id, "label": args.label, "host": _mask_url(args.access_url)})


def cmd_source_list(_args: argparse.Namespace) -> None:
    _print(
        [
            {"id": s["id"], "label": s["label"], "host": _mask_url(s["access_url"])}
            for s in _store().list_simplefin_sources()
        ]
    )


def cmd_source_update(args: argparse.Namespace) -> None:
    ok = _store().update_simplefin_source(args.source_id, args.access_url, args.label)
    _print({"id": args.source_id, "updated": ok})


def cmd_source_remove(args: argparse.Namespace) -> None:
    _print({"id": args.source_id, "removed": _store().remove_simplefin_source(args.source_id)})


# ---------------------------------------------------------------------- feeds
def cmd_feed_add(args: argparse.Namespace) -> None:
    config: dict[str, object] = {}
    if args.path:
        config["path"] = args.path
    if args.url:
        config["url"] = args.url
    if args.secret:
        config["secret"] = args.secret
    field_map = _parse_json(args.field_map, "field-map") if args.field_map else None
    if field_map is not None and not isinstance(field_map, dict):
        raise SystemExit("field-map must be a JSON object")
    feed = _store().create_feed(
        args.name,
        args.account or None,
        args.destination,
        config,
        field_map,
        args.schedule,
    )
    _print(feed)


def cmd_feed_list(_args: argparse.Namespace) -> None:
    _print(_store().list_feeds())


def cmd_feed_run(args: argparse.Namespace) -> None:
    store = _store()
    feed = store.get_feed(args.feed_id)
    if feed is None:
        raise SystemExit(f"unknown feed: {args.feed_id}")
    result = run_feed(store, feed, full=args.full)
    _print(result)
    if result["status"] != "ok":
        raise SystemExit(1)
    _print(store.list_feed_runs(args.feed_id, limit=5))


def cmd_feed_delete(args: argparse.Namespace) -> None:
    _print({"feed_id": args.feed_id, "deleted": _store().delete_feed(args.feed_id)})


# ---------------------------------------------------------------------- rules
def cmd_rule_add(args: argparse.Namespace) -> None:
    match = _parse_json(args.match, "match")
    actions = _parse_json(args.actions, "actions")
    if not isinstance(match, dict) or not isinstance(actions, dict):
        raise SystemExit("match and actions must be JSON objects")
    _print(_store().create_rule(args.name, match, actions, args.priority))


def cmd_rule_list(_args: argparse.Namespace) -> None:
    _print(_store().list_rules())


def cmd_rule_delete(args: argparse.Namespace) -> None:
    _print({"rule_id": args.rule_id, "deleted": _store().delete_rule(args.rule_id)})


def cmd_enrich(_args: argparse.Namespace) -> None:
    _print(run_enrichments(_store()))


# ------------------------------------------------------------------- webhooks
def cmd_webhook_add(args: argparse.Namespace) -> None:
    _print(_store().create_webhook(args.name, args.url, args.secret, args.event or None))


def cmd_webhook_list(_args: argparse.Namespace) -> None:
    _print(
        [
            {**hook, "secret": "***" if hook.get("secret") else ""}
            for hook in _store().list_webhooks()
        ]
    )


def cmd_webhook_delete(args: argparse.Namespace) -> None:
    _print({"webhook_id": args.webhook_id, "deleted": _store().delete_webhook(args.webhook_id)})


# ------------------------------------------------------------------ scheduler
def cmd_tick(_args: argparse.Namespace) -> None:
    settings = Settings.from_env()
    _print(run_tick(_store(), settings))


def cmd_scheduler(args: argparse.Namespace) -> None:
    interval = max(1.0, float(args.interval))
    print(f"scheduler running every {interval:.0f}s (Ctrl+C to stop)", flush=True)
    settings = Settings.from_env()
    try:
        while True:
            store = _store()
            try:
                result = run_tick(store, settings)
            finally:
                store.close()
            _print(result)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("scheduler stopped")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openbanksync", description="Self-hosted SimpleFIN-compatible bank bridge")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create the database").set_defaults(func=cmd_init_db)

    p = sub.add_parser("import", help="import a JSON Account Set snapshot")
    p.add_argument("file", help="path to a SimpleFIN-shaped JSON file")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("sync", help="run a provider sync")
    p.add_argument("--provider", default="file", help="file, plaid, mx, simplefin or all")
    p.add_argument("--file", default=None)
    p.set_defaults(func=cmd_sync)

    tok = sub.add_parser("token", help="manage SimpleFIN access grants")
    tok_sub = tok.add_subparsers(dest="token_command", required=True)

    p = tok_sub.add_parser("create", help="create a grant and print its setup token")
    p.add_argument("--label", default=None)
    p.add_argument("--account", action="append", help="limit the grant to this account id (repeatable)")
    p.set_defaults(func=cmd_token_create)

    tok_sub.add_parser("list", help="list grants").set_defaults(func=cmd_token_list)

    p = tok_sub.add_parser("rotate", help="rotate a grant's secret")
    p.add_argument("access_id")
    p.set_defaults(func=cmd_token_rotate)

    p = tok_sub.add_parser("revoke", help="revoke a grant")
    p.add_argument("access_id")
    p.set_defaults(func=cmd_token_revoke)

    key = sub.add_parser("apikey", help="manage remote MCP API keys")
    key_sub = key.add_subparsers(dest="key_command", required=True)
    p = key_sub.add_parser("create", help="create an API key (shown once)")
    p.add_argument("--label", default=None)
    p.add_argument("--scope", action="append", help=f"scope to grant (repeatable); default all: {', '.join(ALL_SCOPES)}")
    p.set_defaults(func=cmd_key_create)
    key_sub.add_parser("list", help="list API keys").set_defaults(func=cmd_key_list)
    p = key_sub.add_parser("revoke", help="revoke an API key")
    p.add_argument("key_id")
    p.set_defaults(func=cmd_key_revoke)

    plaid = sub.add_parser("plaid", help="Plaid link flow and item management")
    plaid_sub = plaid.add_subparsers(dest="plaid_command", required=True)
    p = plaid_sub.add_parser("link-token", help="create a Plaid Link token")
    p.add_argument("--user-id", default="openbanksync")
    p.set_defaults(func=cmd_plaid_link_token)
    p = plaid_sub.add_parser("exchange", help="exchange a public_token from Plaid Link")
    p.add_argument("public_token")
    p.add_argument("--institution-id", default=None)
    p.add_argument("--institution-name", default=None)
    p.set_defaults(func=cmd_plaid_exchange)
    p = plaid_sub.add_parser("items", help="list stored Plaid items")
    p.set_defaults(func=cmd_plaid_items)
    p = plaid_sub.add_parser("remove", help="remove a Plaid item")
    p.add_argument("item_id")
    p.set_defaults(func=cmd_plaid_remove)
    p = plaid_sub.add_parser("update-link", help="create a Link update token for reconnect")
    p.add_argument("item_id")
    p.set_defaults(func=cmd_plaid_update_link)
    p = plaid_sub.add_parser("search", help="search Plaid institutions")
    p.add_argument("query")
    p.set_defaults(func=cmd_plaid_search)

    mx = sub.add_parser("mx", help="MX Connect Widget flow")
    mx_sub = mx.add_subparsers(dest="mx_command", required=True)
    mx_sub.add_parser("widget-url", help="create an MX Connect Widget URL").set_defaults(func=cmd_mx_widget_url)

    source = sub.add_parser("source", help="manage upstream SimpleFIN sources")
    source_sub = source.add_subparsers(dest="source_command", required=True)
    p = source_sub.add_parser("add", help="add a SimpleFIN Access URL")
    p.add_argument("access_url")
    p.add_argument("--label", default=None)
    p.set_defaults(func=cmd_source_add)
    source_sub.add_parser("list", help="list sources").set_defaults(func=cmd_source_list)
    p = source_sub.add_parser("update", help="replace a source Access URL")
    p.add_argument("source_id", type=int)
    p.add_argument("access_url")
    p.add_argument("--label", default=None)
    p.set_defaults(func=cmd_source_update)
    p = source_sub.add_parser("remove", help="remove a source")
    p.add_argument("source_id", type=int)
    p.set_defaults(func=cmd_source_remove)

    feed = sub.add_parser("feed", help="manage transaction feeds")
    feed_sub = feed.add_subparsers(dest="feed_command", required=True)
    p = feed_sub.add_parser("add", help="create a feed")
    p.add_argument("--name", required=True)
    p.add_argument("--destination", required=True, choices=["jsonl", "csv", "webhook"])
    p.add_argument("--account", action="append", help="account id to include (repeatable; default all)")
    p.add_argument("--path", default=None)
    p.add_argument("--url", default=None)
    p.add_argument("--secret", default=None)
    p.add_argument("--schedule", type=int, default=None, help="schedule in minutes")
    p.add_argument("--field-map", default=None, help="JSON object output_field -> source_field")
    p.set_defaults(func=cmd_feed_add)
    feed_sub.add_parser("list", help="list feeds").set_defaults(func=cmd_feed_list)
    p = feed_sub.add_parser("run", help="run a feed now")
    p.add_argument("feed_id")
    p.add_argument("--full", action="store_true", help="re-export all matching transactions")
    p.set_defaults(func=cmd_feed_run)
    p = feed_sub.add_parser("delete", help="delete a feed")
    p.add_argument("feed_id")
    p.set_defaults(func=cmd_feed_delete)

    rule = sub.add_parser("rule", help="manage enrichment rules")
    rule_sub = rule.add_subparsers(dest="rule_command", required=True)
    p = rule_sub.add_parser("add", help="create a rule")
    p.add_argument("--name", required=True)
    p.add_argument("--match", default="{}", help="JSON match conditions")
    p.add_argument("--actions", default="{}", help="JSON actions")
    p.add_argument("--priority", type=int, default=100)
    p.set_defaults(func=cmd_rule_add)
    rule_sub.add_parser("list", help="list rules").set_defaults(func=cmd_rule_list)
    p = rule_sub.add_parser("delete", help="delete a rule")
    p.add_argument("rule_id", type=int)
    p.set_defaults(func=cmd_rule_delete)
    sub.add_parser("enrich", help="run rules, duplicate screen and transfer matching").set_defaults(func=cmd_enrich)

    webhook = sub.add_parser("webhook", help="manage outbound webhooks")
    webhook_sub = webhook.add_subparsers(dest="webhook_command", required=True)
    p = webhook_sub.add_parser("add", help="add a webhook")
    p.add_argument("--name", required=True)
    p.add_argument("--url", required=True)
    p.add_argument("--secret", default=None)
    p.add_argument("--event", action="append", help="event name (repeatable; default all)")
    p.set_defaults(func=cmd_webhook_add)
    webhook_sub.add_parser("list", help="list webhooks").set_defaults(func=cmd_webhook_list)
    p = webhook_sub.add_parser("delete", help="delete a webhook")
    p.add_argument("webhook_id")
    p.set_defaults(func=cmd_webhook_delete)

    sub.add_parser("tick", help="run one scheduler tick").set_defaults(func=cmd_tick)
    p = sub.add_parser("scheduler", help="run the scheduler loop in the foreground")
    p.add_argument("--interval", default=60, help="seconds between ticks")
    p.set_defaults(func=cmd_scheduler)

    p = sub.add_parser("serve", help="run the HTTP server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)
    p.set_defaults(func=cmd_serve)

    sub.add_parser("mcp", help="run the MCP server over stdio").set_defaults(func=cmd_mcp)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except (ProviderError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main(sys.argv[1:])
