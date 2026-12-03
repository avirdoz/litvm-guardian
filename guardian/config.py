"""Frozen profiles, chain/contract constants, token resolution, and run config.

Everything here is deterministic and offline: no network, no third-party deps.
"""
from __future__ import annotations

from dataclasses import dataclass

# --- Chain & contract constants (frozen, spec §4.1) ---------------------------
DEFAULT_CHAIN_ID = 4441  # 0x1159
SEL_TOTAL_SUPPLY = "0x18160ddd"
TRANSFER_TOPIC0 = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
ZERO_TOPIC = "0x" + ("00" * 32)

INVARIANT_NAME = "ERC20_TOTAL_SUPPLY_RECONCILIATION"
SCHEMA_VERSION = "1.0"
DEFAULT_TOKEN = "ghrn"

TOKEN_ALIASES = {
    "ghrn": "0x2858b504e7247d6e20a7829f5731ff9aaa2a5ed3",
    "harness": "0x2858b504e7247d6e20a7829f5731ff9aaa2a5ed3",
    "fnusd": "0x219f2ac287458cd58ab46abd3cfbe451728323f4",
    "wzkltc": "0xa779d43bcabda81f3324d11392f4ae35bb2fbfec",
}


@dataclass(frozen=True)
class Profile:
    """Configurable adapter profile (spec §4.2)."""

    name: str
    default_rpc_url: str | None
    max_log_chunk_size: int
    rpc_timeout_sec: float
    max_response_bytes: int
    state_pruning_blocks: int | None
    poll_interval_sec: float


PROFILES = {
    "private-node": Profile(
        name="private-node",
        default_rpc_url=None,
        max_log_chunk_size=10_000,
        rpc_timeout_sec=10.0,
        max_response_bytes=16_777_216,
        state_pruning_blocks=None,
        poll_interval_sec=2.0,
    ),
    "public-zeeve-testnet": Profile(
        name="public-zeeve-testnet",
        default_rpc_url="https://rpc.testnet.liteforge.zeeve.net/",
        max_log_chunk_size=3_000,
        rpc_timeout_sec=15.0,
        max_response_bytes=4_194_304,
        state_pruning_blocks=124,
        poll_interval_sec=4.0,
    ),
}


@dataclass
class Config:
    """Fully resolved run configuration."""

    db: str = "guardian.db"
    profile: str = "public-zeeve-testnet"
    rpc_url: str = ""
    chain_id: int = DEFAULT_CHAIN_ID
    token: str = ""
    chunk_size: int = 3000
    timeout: float = 15.0
    max_bytes: int = 4_194_304
    alert_jsonl: str | None = None
    webhook_url: str | None = None
    webhook_secret_env: str | None = None
    telegram_chat_id: str | None = None
    telegram_token_env: str | None = None
    telegram_api_base: str = "https://api.telegram.org"
    poll_interval: float = 4.0


def resolve_token(arg: str) -> str:
    """Return a normalized lowercase 0x + 40-hex address for an alias or address."""
    key = arg.strip().lower()
    if key in TOKEN_ALIASES:
        return TOKEN_ALIASES[key]
    if key.startswith("0x") and len(key) == 42:
        try:
            int(key[2:], 16)
        except ValueError as exc:
            raise SystemExit(f"invalid hex token address {arg!r}") from exc
        return key
    raise SystemExit(
        f"unknown token {arg!r}; known aliases: {', '.join(sorted(TOKEN_ALIASES))}"
    )


def parse_int_or_hex(value: object) -> int:
    """Accept an int or a decimal/hex ('0x...') string."""
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if text.startswith("0x") or text.startswith("0X"):
        return int(text, 16)
    return int(text, 10)


def build_config(ns) -> Config:
    """Resolve a Config from an argparse namespace, applying CLI overrides."""
    profile = PROFILES[ns.profile]
    rpc_url = ns.rpc if ns.rpc else (profile.default_rpc_url or "")
    chain_id = ns.chain_id if ns.chain_id is not None else DEFAULT_CHAIN_ID
    token_arg = ns.token if ns.token else DEFAULT_TOKEN
    chunk_size = (
        ns.chunk_size if ns.chunk_size is not None else profile.max_log_chunk_size
    )
    timeout = ns.timeout if ns.timeout is not None else profile.rpc_timeout_sec
    max_bytes = ns.max_bytes if ns.max_bytes is not None else profile.max_response_bytes
    return Config(
        db=ns.db,
        profile=ns.profile,
        rpc_url=rpc_url,
        chain_id=chain_id,
        token=resolve_token(token_arg),
        chunk_size=chunk_size,
        timeout=timeout,
        max_bytes=max_bytes,
        alert_jsonl=ns.alert_jsonl,
        webhook_url=ns.webhook_url,
        webhook_secret_env=ns.webhook_secret_env,
        telegram_chat_id=ns.telegram_chat_id,
        telegram_token_env=ns.telegram_token_env,
        telegram_api_base=ns.telegram_api_base,
        poll_interval=profile.poll_interval_sec,
    )
