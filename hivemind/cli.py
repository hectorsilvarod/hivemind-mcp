"""Command-line interface for hivemind-mcp."""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import sys

from .brain import Brain, BrainError
from .config import load_settings
from .war_room import WarRoom, WarRoomError


def _print(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hivemind", description="Shared Git-backed AI brain and AI War Room.")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="Start the MCP server and web dashboard.")
    serve.add_argument("--host", default=None, help="Bind address (default 127.0.0.1 or HIVEMIND_HOST).")
    serve.add_argument("--port", type=int, default=None, help="Port (default 8765 or HIVEMIND_PORT).")

    add = sub.add_parser("add", help="Add a memory to the shared brain.")
    add.add_argument("text")
    add.add_argument("--source", default="user")
    add.add_argument("--category", default="notes")

    search = sub.add_parser("search", help="Search the shared brain.")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--source", default=None)
    search.add_argument("--category", default=None)
    search.add_argument("--limit", type=int, default=20)

    history = sub.add_parser("history", help="Show the Git audit log.")
    history.add_argument("--limit", type=int, default=30)

    undo = sub.add_parser("undo", help="Undo the last change or a specific commit.")
    undo.add_argument("--commit", default=None)

    war = sub.add_parser("war-room", help="Run the AI War Room on a question.")
    war.add_argument("question")
    war.add_argument("--demo", action="store_true", help="Force Demo Mode (no API keys needed).")
    war.add_argument("--mode", default="auto", choices=["auto", "demo", "openrouter", "direct"])
    war.add_argument("--models", default=None, help="Comma-separated model ids.")
    war.add_argument("--save", action="store_true", help="Save the verdict into decisions.md.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings()

    if args.command == "serve":
        host = args.host or settings.host
        port = args.port or settings.port
        if not _is_loopback_host(host) and not settings.api_token:
            print(
                "Refusing to listen on a non-local address without HIVEMIND_API_TOKEN. "
                "Set HIVEMIND_API_TOKEN to a long random value first.",
                file=sys.stderr,
            )
            return 2
        import uvicorn

        from .server import create_app

        app = create_app(settings)
        print(f"hivemind-mcp dashboard: http://{host}:{port}/")
        print(f"hivemind-mcp MCP endpoint: http://{host}:{port}/mcp")
        print(f"Brain data directory: {settings.data_dir}")
        uvicorn.run(app, host=host, port=port, proxy_headers=False, log_level="info")
        return 0

    brain = Brain(settings.data_dir)
    try:
        if args.command == "add":
            _print(brain.add(args.text, source=args.source, category=args.category))
        elif args.command == "search":
            _print(brain.search(args.query, source=args.source, category=args.category, limit=args.limit))
        elif args.command == "history":
            _print(brain.history(args.limit))
        elif args.command == "undo":
            _print(brain.undo(args.commit))
        elif args.command == "war-room":
            mode = "demo" if args.demo else args.mode
            models = [m.strip() for m in args.models.split(",") if m.strip()] if args.models else None
            session = asyncio.run(WarRoom(brain).run(args.question, models=models, mode=mode, save_to_brain=args.save))
            _print(session)
    except (BrainError, WarRoomError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
