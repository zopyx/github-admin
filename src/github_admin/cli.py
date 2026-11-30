"""Command line entry point."""

from __future__ import annotations

import argparse
import sys

from .api import DEFAULT_TTL, GitHubClient, GitHubError
from .app import GitHubAdminApp


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="github-admin",
        description="Browse, filter, sort and (guarded) delete GitHub repositories.",
    )
    parser.add_argument("owner", nargs="?", default="zopyx", help="user or org (default: zopyx)")
    parser.add_argument(
        "--allow-delete",
        action="store_true",
        help="unlock deletion; each delete still needs two typed confirmations",
    )
    parser.add_argument(
        "--ttl",
        type=float,
        default=DEFAULT_TTL,
        metavar="SECONDS",
        help=f"cache freshness window (default: {DEFAULT_TTL:.0f}s)",
    )
    parser.add_argument("--no-cache", action="store_true", help="bypass the on-disk cache")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        client = GitHubClient()
    except GitHubError as exc:
        print(f"github-admin: {exc}", file=sys.stderr)
        return 2
    app = GitHubAdminApp(
        args.owner,
        client,
        allow_delete=args.allow_delete,
        ttl=args.ttl,
        use_cache=not args.no_cache,
    )
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
