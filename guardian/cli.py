"""CLI entrypoint for ``python3 -m guardian`` (spec §7)."""
from __future__ import annotations

import argparse
import sys

from . import monitor
from .config import PROFILES, build_config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="guardian",
        description="LitVM Guardian supply-invariant monitor (stdlib only, offline tests)",
    )
    parser.add_argument("--db", default="guardian.db")
    parser.add_argument(
        "--profile",
        choices=sorted(PROFILES),
        default="public-zeeve-testnet",
    )
    parser.add_argument("--rpc", default=None)
    parser.add_argument("--chain-id", type=int, default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--chunk-size", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=None)
    parser.add_argument("--max-bytes", type=int, default=None)
    parser.add_argument("--alert-jsonl", default=None)
    parser.add_argument("--webhook-url", default=None)
    parser.add_argument("--webhook-secret-env", default=None)
    parser.add_argument("--telegram-chat-id", default=None)
    parser.add_argument("--telegram-token-env", default=None)
    parser.add_argument(
        "--telegram-api-base", default="https://api.telegram.org"
    )

    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="set the baseline (head or explicit)")
    p.add_argument("--baseline-block", default=None)
    p.add_argument("--baseline-supply", default=None)
    p.add_argument("--offline-init", action="store_true")
    p.add_argument("--force-reinit", action="store_true")
    p.set_defaults(func=monitor.cmd_init)

    p = sub.add_parser("scan", help="scan events forward to a block")
    p.add_argument("--to-block", default=None)
    p.add_argument("--max-chunks", type=int, default=0)
    p.set_defaults(func=monitor.cmd_scan)

    p = sub.add_parser("verify", help="scan to head and check the invariant")
    p.add_argument("--max-chunks", type=int, default=0)
    p.set_defaults(func=monitor.cmd_verify)

    p = sub.add_parser("poll", help="bounded verify loop")
    p.add_argument("--iterations", type=int, required=True)
    p.add_argument("--interval", type=float, default=None)
    p.add_argument("--max-chunks", type=int, default=0)
    p.set_defaults(func=monitor.cmd_poll)

    p = sub.add_parser("flush-outbox", help="retry pending/failed alerts")
    p.set_defaults(func=monitor.cmd_flush_outbox)

    p = sub.add_parser("report", help="show baseline, cursor, counts, last verify")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=monitor.cmd_report)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = build_config(args)
    return args.func(cfg, args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
