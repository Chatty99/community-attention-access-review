"""Explicit commands; importing or checking status never opens a network connection."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path

from community_access_review.collector import Collector
from community_access_review.config import RuntimeConfig
from community_access_review.policy import APPROVED_SUBREDDITS
from community_access_review.store import MinimizedStore
from community_access_review.transport import OAuthCredentials, RedditOAuthTransport

MAX_SYMBOL_FILE_BYTES = 1_000_000


def main(arguments: Sequence[str] | None = None) -> int:
    parser = _parser()
    options = parser.parse_args(arguments)
    if options.command == "status":
        print(
            json.dumps(
                {
                    "status": "inactive_pending_written_approval",
                    "live_enabled_by_default": False,
                    "allowed_subreddits": list(APPROVED_SUBREDDITS),
                    "content_operations": ["GET new posts", "GET new comments"],
                    "scheduler_included": False,
                    "broker_integration_included": False,
                },
                sort_keys=True,
            )
        )
        return 0

    if options.command == "run-once":
        if not options.confirm_approved_use:
            parser.error("run-once requires --confirm-approved-use")
        config = RuntimeConfig.from_environment()
        symbols = _load_symbols(options.symbols_file)
        transport = RedditOAuthTransport(
            credentials=OAuthCredentials(
                client_id=config.client_id,
                client_secret=config.client_secret,
                user_agent=config.user_agent,
            ),
            policy=config.policy,
        )
        with MinimizedStore(options.database) as store:
            summary = Collector(
                transport=transport,
                store=store,
                policy=config.policy,
                author_hmac_key=config.author_hmac_key,
                allowed_symbols=symbols,
            ).run_once()
        print(json.dumps(asdict(summary), sort_keys=True))
        return 0

    parser.error("unknown command")
    return 2


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="community-attention-review",
        description="Proposed read-only collector prepared for Reddit review.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Show the inactive review scope.")
    run_once = commands.add_parser(
        "run-once",
        help="Read one bounded page per allowlisted community and stream.",
    )
    run_once.add_argument("--database", type=Path, required=True)
    run_once.add_argument("--symbols-file", type=Path, required=True)
    run_once.add_argument("--confirm-approved-use", action="store_true")
    return parser


def _load_symbols(path: Path) -> frozenset[str]:
    if not path.is_file() or path.stat().st_size > MAX_SYMBOL_FILE_BYTES:
        raise ValueError("symbol_file_invalid")
    values = frozenset(
        line.strip().upper()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )
    if not values:
        raise ValueError("symbol_file_empty")
    return values


if __name__ == "__main__":
    raise SystemExit(main())
