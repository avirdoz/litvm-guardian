"""Bounded stdlib JSON-RPC client with strict envelope/hex validation (spec §3).

All network I/O goes through urllib.request with an explicit timeout and a hard
response-size cap. The client counts every HTTP POST in ``rpc_calls`` so runs
can assert exact call counts. No third-party imports.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request


class RpcFailure(Exception):
    """A deterministic, categorizable RPC/transport/parse failure."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail


class RpcClient:
    """A minimal JSON-RPC 2.0 client over urllib with a call counter."""

    def __init__(self, url: str, timeout: float = 15.0, max_bytes: int = 4_194_304):
        self.url = url
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.rpc_calls = 0

    # -- transport ----------------------------------------------------------
    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=body,
            headers={"content-type": "application/json"},
            method="POST",
        )
        self.rpc_calls += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read(self.max_bytes + 1)
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:  # pragma: no cover - defensive
                detail = ""
            raise RpcFailure("TRANSPORT", f"http {exc.code} body={detail}") from exc
        except urllib.error.URLError as exc:
            raise RpcFailure("TRANSPORT", f"url {exc.reason}") from exc
        except TimeoutError as exc:
            raise RpcFailure("TRANSPORT", "timeout") from exc
        except OSError as exc:
            raise RpcFailure("TRANSPORT", f"os errno={exc.errno}") from exc
        if len(raw) > self.max_bytes:
            raise RpcFailure("TRANSPORT", "response exceeded size cap")
        try:
            doc = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RpcFailure("TRANSPORT", "non-json response") from exc
        if not isinstance(doc, dict):
            raise RpcFailure("RPC_ERROR", "response was not an object")
        return doc

    def call(self, method: str, params: list) -> object:
        doc = self._post(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        )
        err = doc.get("error")
        if isinstance(err, dict):
            code = err.get("code")
            msg = err.get("message")
            raise RpcFailure("RPC_ERROR", f"code={code} msg={msg}")
        if "result" not in doc:
            raise RpcFailure("RPC_ERROR", "no result and no error field")
        return doc["result"]

    # -- typed helpers ------------------------------------------------------
    def chain_id(self) -> int:
        result = self.call("eth_chainId", [])
        if not isinstance(result, str) or not result.startswith("0x"):
            raise RpcFailure("BAD_RESULT", "eth_chainId returned non-hex")
        try:
            return int(result, 16)
        except ValueError as exc:
            raise RpcFailure("BAD_RESULT", "eth_chainId non-hex payload") from exc

    def block_number(self) -> int:
        result = self.call("eth_blockNumber", [])
        if not isinstance(result, str) or not result.startswith("0x"):
            raise RpcFailure("BAD_RESULT", "eth_blockNumber returned non-hex")
        try:
            return int(result, 16)
        except ValueError as exc:
            raise RpcFailure("BAD_RESULT", "eth_blockNumber non-hex payload") from exc

    def total_supply(self, token: str, block_number: int) -> int:
        result = self.call(
            "eth_call",
            [{"to": token, "data": "0x18160ddd"}, hex(block_number)],
        )
        return parse_u256_hex(result)

    def get_logs(self, token: str, from_block: int, to_block: int) -> list:
        result = self.call(
            "eth_getLogs",
            [
                {
                    "address": token,
                    "fromBlock": hex(from_block),
                    "toBlock": hex(to_block),
                    "topics": [
                        "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
                    ],
                }
            ],
        )
        if not isinstance(result, list):
            raise RpcFailure("BAD_RESULT", "eth_getLogs did not return a list")
        return result


def parse_u256_hex(value: object) -> int:
    """Parse a 32-byte hex quantity, rejecting malformed/short/empty payloads."""
    if not isinstance(value, str):
        raise RpcFailure("BAD_RESULT", f"not a string ({type(value).__name__})")
    if not value.startswith("0x"):
        raise RpcFailure("BAD_RESULT", "missing 0x prefix")
    hexpart = value[2:]
    if hexpart == "":
        raise RpcFailure("EMPTY_RESULT", "result was 0x")
    if len(hexpart) < 64:
        raise RpcFailure("SHORT_RESULT", f"{len(hexpart) // 2} bytes, need 32")
    try:
        return int(hexpart[:64], 16)
    except ValueError as exc:
        raise RpcFailure("BAD_RESULT", "non-hex payload") from exc


def decode_transfer_logs(entries: list) -> list:
    """Decode raw eth_getLogs entries into mint/burn tuples.

    Returns a list of ``(block_number, tx_hash, log_index, kind, amount,
    from_addr, to_addr)`` for MINT/BURN only. Non-standard payloads raise
    ``RpcFailure('BAD_RESULT', ...)`` rather than being silently skipped.
    """
    from .config import ZERO_TOPIC

    out = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise RpcFailure("BAD_RESULT", "log entry was not an object")
        topics = entry.get("topics") or []
        if len(topics) < 3:
            raise RpcFailure("BAD_RESULT", "Transfer log missing topics")
        frm = str(topics[1]).lower()
        to = str(topics[2]).lower()
        if frm == ZERO_TOPIC and to != ZERO_TOPIC:
            kind = "MINT"
        elif to == ZERO_TOPIC and frm != ZERO_TOPIC:
            kind = "BURN"
        else:
            continue  # supply-neutral transfer (or 0x0 -> 0x0)
        data = entry.get("data", "0x")
        if not isinstance(data, str) or len(data) < 66:
            raise RpcFailure(
                "BAD_RESULT",
                f"Transfer amount not in data (non-standard token?) "
                f"tx={entry.get('transactionHash')}",
            )
        try:
            amount = int(data[2:66], 16)
        except ValueError as exc:
            raise RpcFailure("BAD_RESULT", "non-hex amount in Transfer data") from exc
        block_number = entry.get("blockNumber")
        tx_hash = entry.get("transactionHash")
        log_index = entry.get("logIndex")
        if not isinstance(block_number, str) or not block_number.startswith("0x"):
            raise RpcFailure("BAD_RESULT", "log missing blockNumber hex")
        if not isinstance(log_index, str) or not log_index.startswith("0x"):
            raise RpcFailure("BAD_RESULT", "log missing logIndex hex")
        if not isinstance(tx_hash, str):
            raise RpcFailure("BAD_RESULT", "log missing transactionHash")
        out.append(
            (
                int(block_number, 16),
                tx_hash,
                int(log_index, 16),
                kind,
                amount,
                frm,
                to,
            )
        )
    return out
