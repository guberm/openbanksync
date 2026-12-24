"""Command line interface for OpenBankSync."""

from __future__ import annotations

import argparse
import json
import sys

from .config import Settings
from .store import Store, make_setup_token
from .sync import sync_provider


def _store() -> Store:
    return Store(Settings.from_env().database_path)


def _print(payload: object) -> None:
    print(json.dumps(payload, indent=2, default=str))


def cmd_init_db(_args: argparse.Namespace) -> None:
    store = _store()
    store.close()
    print("database ready")


def cmd_import(args: argparse.Namespace) -> None:
    counts = sync_provider(_store(), "file", path=args.file)
    _print({"provider": "file", "synced": counts})


def cmd_sync(args: argparse.Namespace) -> None:
    kwargs = {}
    if args.file:
        kwargs["path"] = args.file
    counts = sync_provider(_store(), args.provider, **kwargs)
    _print({"provider": args.provider, "synced": counts})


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="openbanksync", description="Self-hosted SimpleFIN-compatible bank bridge")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create the database").set_defaults(func=cmd_init_db)

    p = sub.add_parser("import", help="import a JSON Account Set snapshot")
    p.add_argument("file", help="path to a SimpleFIN-shaped JSON file")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("sync", help="run a provider sync")
    p.add_argument("--provider", default="file")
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

    p = sub.add_parser("serve", help="run the HTTP server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)
    p.set_defaults(func=cmd_serve)

    sub.add_parser("mcp", help="run the MCP server over stdio").set_defaults(func=cmd_mcp)
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main(sys.argv[1:])
