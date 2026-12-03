"""Incident lifecycle, durable alert outbox, and pluggable delivery sinks.

Sinks (spec §6.3):
- JSONL file sink: append one compact JSON line per outbox item, fsync, and
  skip re-writing a line whose ``outbox_id`` is already present (crash
  recovery).
- Webhook sink: POST JSON with ``X-Guardian-Outbox-Id`` and, when a secret env
  var is set, ``X-Guardian-Signature-256: sha256=<hmac_hex>`` over the raw
  UTF-8 payload bytes.
- Telegram sink: POST JSON to ``{api_base}/bot{token}/sendMessage``.

The secret/token values are read from ``os.environ`` only, never accepted on
CLI flags and never logged.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import urllib.error
import urllib.request

from . import store
from .config import INVARIANT_NAME, SCHEMA_VERSION


# --- incident key -------------------------------------------------------------
def compute_incident_key(chain_id: int, token: str, block_number: int) -> str:
    material = f"{chain_id}:{token}:{INVARIANT_NAME}:{block_number}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()[:32]


def find_open_incident(conn, token):
    return conn.execute(
        "SELECT * FROM incident WHERE token=? AND invariant_name=? AND state='OPEN'",
        (token, INVARIANT_NAME),
    ).fetchone()


# --- payload ------------------------------------------------------------------
def build_payload(
    outbox_id,
    incident_key,
    event_type,
    severity,
    chain_id,
    token,
    block_number,
    baseline_block,
    baseline_supply,
    expected_supply,
    actual_supply,
    drift,
    mints_count,
    burns_count,
    observed_at,
) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "outbox_id": outbox_id,
        "incident_key": incident_key,
        "event_type": event_type,
        "severity": severity,
        "chain_id": chain_id,
        "token": token,
        "invariant": INVARIANT_NAME,
        "block_number": block_number,
        "baseline_block": baseline_block,
        "baseline_supply": str(baseline_supply),
        "expected_supply": str(expected_supply),
        "actual_supply": str(actual_supply),
        "drift": str(drift),
        "mints_count": mints_count,
        "burns_count": burns_count,
        "observed_at": observed_at,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def enqueue(
    conn,
    incident_key,
    event_type,
    severity,
    token,
    block_number,
    payload_json,
    outbox_id,
):
    """Insert a single outbox row idempotently (PK on outbox_id)."""
    with conn:
        conn.execute(
            "INSERT OR IGNORE INTO alert_outbox"
            "(outbox_id, incident_key, event_type, severity, token, block_number,"
            " payload_json, delivery_state, attempts, last_error, created_at,"
            " delivered_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                outbox_id,
                incident_key,
                event_type,
                severity,
                token,
                block_number,
                payload_json,
                "PENDING",
                0,
                "",
                store.now_utc(),
                None,
            ),
        )


def pending_rows(conn):
    return conn.execute(
        "SELECT * FROM alert_outbox WHERE delivery_state IN ('PENDING','FAILED')"
        " ORDER BY created_at ASC, rowid ASC"
    ).fetchall()


def count_outbox(conn):
    return conn.execute("SELECT COUNT(*) FROM alert_outbox").fetchone()[0]


def count_failed(conn):
    return conn.execute(
        "SELECT COUNT(*) FROM alert_outbox WHERE delivery_state='FAILED'"
    ).fetchone()[0]


# --- sinks --------------------------------------------------------------------
class SinkResult:
    def __init__(self, ok: bool, error: str = "") -> None:
        self.ok = ok
        self.error = error


class JsonlSink:
    """Append-only JSONL sink with idempotent crash recovery."""

    def __init__(self, path: str) -> None:
        self.path = path

    def _existing_outbox_ids(self) -> set:
        ids = set()
        if not os.path.exists(self.path):
            return ids
        with open(self.path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    doc = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(doc, dict) and "outbox_id" in doc:
                    ids.add(doc["outbox_id"])
        return ids

    def deliver(self, row) -> SinkResult:
        outbox_id = row["outbox_id"]
        if outbox_id in self._existing_outbox_ids():
            return SinkResult(True)
        line = row["payload_json"]
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return SinkResult(True)


class WebhookSink:
    """POST payload_json to a URL, optionally HMAC-SHA256 signed."""

    def __init__(self, url: str, secret_env: str | None = None, timeout: float = 10.0):
        self.url = url
        self.secret_env = secret_env
        self.timeout = timeout

    def _secret(self):
        if not self.secret_env:
            return None
        value = os.environ.get(self.secret_env)
        return value

    def sign(self, payload_bytes: bytes) -> str:
        secret = self._secret()
        if secret is None:
            return ""
        digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256)
        return "sha256=" + digest.hexdigest()

    def deliver(self, row) -> SinkResult:
        payload_json = row["payload_json"]
        body = payload_json.encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-Guardian-Outbox-Id": row["outbox_id"],
        }
        sig = self.sign(body)
        if sig:
            headers["X-Guardian-Signature-256"] = sig
        req = urllib.request.Request(
            self.url, data=body, headers=headers, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                code = resp.getcode()
        except urllib.error.HTTPError as exc:
            return SinkResult(False, f"http {exc.code}")
        except urllib.error.URLError as exc:
            return SinkResult(False, f"url {exc.reason}")
        except TimeoutError:
            return SinkResult(False, "timeout")
        except OSError as exc:
            return SinkResult(False, f"os errno={exc.errno}")
        if 200 <= code < 300:
            return SinkResult(True)
        return SinkResult(False, f"http {code}")


class TelegramSink:
    """Telegram Bot API adapter; token is read from os.environ only."""

    def __init__(
        self,
        chat_id: str,
        token_env: str,
        api_base: str = "https://api.telegram.org",
        timeout: float = 10.0,
    ) -> None:
        self.chat_id = chat_id
        self.token_env = token_env
        self.api_base = api_base.rstrip("/")
        self.timeout = timeout

    def _token(self):
        return os.environ.get(self.token_env)

    def format_message(self, row) -> str:
        try:
            doc = json.loads(row["payload_json"])
        except json.JSONDecodeError:
            return f"[guardian] {row['event_type']} {row['outbox_id']}"
        return (
            f"[guardian] {doc.get('event_type')} severity={doc.get('severity')} "
            f"token={doc.get('token')} block={doc.get('block_number')} "
            f"expected={doc.get('expected_supply')} actual={doc.get('actual_supply')} "
            f"drift={doc.get('drift')}"
        )

    def deliver(self, row) -> SinkResult:
        token = self._token()
        if not token:
            return SinkResult(False, f"missing env {self.token_env}")
        url = f"{self.api_base}/bot{token}/sendMessage"
        body = json.dumps(
            {"chat_id": self.chat_id, "text": self.format_message(row)},
            separators=(",", ":"),
        ).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                code = resp.getcode()
        except urllib.error.HTTPError as exc:
            return SinkResult(False, f"http {exc.code}")
        except urllib.error.URLError as exc:
            return SinkResult(False, f"url {exc.reason}")
        except TimeoutError:
            return SinkResult(False, "timeout")
        except OSError as exc:
            return SinkResult(False, f"os errno={exc.errno}")
        if 200 <= code < 300:
            return SinkResult(True)
        return SinkResult(False, f"http {code}")


def build_sinks(cfg):
    sinks = []
    if cfg.alert_jsonl:
        sinks.append(JsonlSink(cfg.alert_jsonl))
    if cfg.webhook_url:
        sinks.append(WebhookSink(cfg.webhook_url, cfg.webhook_secret_env, cfg.timeout))
    if cfg.telegram_chat_id and cfg.telegram_token_env:
        sinks.append(
            TelegramSink(
                cfg.telegram_chat_id,
                cfg.telegram_token_env,
                cfg.telegram_api_base,
                cfg.timeout,
            )
        )
    return sinks


# --- flush --------------------------------------------------------------------
def flush(conn, sinks) -> tuple:
    """Deliver all PENDING/FAILED rows to every sink. Returns (delivered, failed).

    A row becomes DELIVERED only once every sink succeeds. On any sink failure
    the row stays FAILED with attempts incremented and last_error recorded.
    """
    delivered = 0
    failed = 0
    for row in pending_rows(conn):
        ok = True
        error = ""
        attempts = int(row["attempts"]) + 1
        for sink in sinks:
            result = sink.deliver(row)
            if not result.ok:
                ok = False
                error = result.error
                break
        with conn:
            if ok:
                conn.execute(
                    "UPDATE alert_outbox SET delivery_state='DELIVERED',"
                    " attempts=?, last_error='', delivered_at=? WHERE outbox_id=?",
                    (attempts, store.now_utc(), row["outbox_id"]),
                )
                delivered += 1
            else:
                conn.execute(
                    "UPDATE alert_outbox SET delivery_state='FAILED',"
                    " attempts=?, last_error=? WHERE outbox_id=?",
                    (attempts, error, row["outbox_id"]),
                )
                failed += 1
    return delivered, failed
