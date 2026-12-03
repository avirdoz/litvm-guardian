"""SQLite state/event store with atomic chunk commits (spec §3, §5).

Binding invariants enforced here:
- All uint256 / signed-256 quantities live in TEXT columns as base-10 strings.
  Sums/subtractions happen ONLY in Python arbitrary-precision int. SQL
  aggregate functions are never issued for supplies, amounts, or drift.
- sqlite3.Row columns are accessed strictly by bracket index (row["col"]) or
  positional index; never ``.get`` (sqlite3.Row has no such method).
- Each inclusive chunk [start, end] writes supply_event rows and advances
  log_cursor.last_scanned_block inside a single ``with conn:`` transaction.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS supply_baseline (
    token        TEXT PRIMARY KEY,
    chain_id     INTEGER NOT NULL,
    block_number INTEGER NOT NULL,
    raw_supply   TEXT NOT NULL,
    observed_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS supply_event (
    token        TEXT NOT NULL,
    block_number INTEGER NOT NULL,
    tx_hash      TEXT NOT NULL,
    log_index    INTEGER NOT NULL,
    kind         TEXT NOT NULL CHECK(kind IN ('MINT','BURN')),
    from_addr    TEXT NOT NULL,
    to_addr      TEXT NOT NULL,
    amount_raw   TEXT NOT NULL,
    PRIMARY KEY (token, tx_hash, log_index)
);
CREATE INDEX IF NOT EXISTS idx_event_kind ON supply_event(token, kind);
CREATE INDEX IF NOT EXISTS idx_event_block ON supply_event(token, block_number);
CREATE TABLE IF NOT EXISTS log_cursor (
    token              TEXT PRIMARY KEY,
    last_scanned_block INTEGER NOT NULL,
    updated_at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scan_error (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    token       TEXT NOT NULL,
    phase       TEXT NOT NULL,
    from_block  INTEGER,
    to_block    INTEGER,
    error_kind  TEXT NOT NULL,
    detail      TEXT NOT NULL,
    observed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verify_run (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    token           TEXT NOT NULL,
    block_number    INTEGER,
    cursor_block    INTEGER,
    expected_raw    TEXT,
    actual_raw      TEXT,
    drift_raw       TEXT,
    status          TEXT NOT NULL CHECK(status IN ('HOLDS','VIOLATED','INCOMPLETE','DEGRADED')),
    degraded_reason TEXT NOT NULL DEFAULT '',
    rpc_calls       INTEGER NOT NULL,
    observed_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS incident (
    incident_key    TEXT PRIMARY KEY,
    token           TEXT NOT NULL,
    invariant_name  TEXT NOT NULL,
    state           TEXT NOT NULL CHECK(state IN ('OPEN','RESOLVED')),
    opened_block    INTEGER NOT NULL,
    last_seen_block INTEGER NOT NULL,
    resolved_block  INTEGER,
    expected_raw    TEXT NOT NULL,
    actual_raw      TEXT NOT NULL,
    drift_raw       TEXT NOT NULL,
    occurrences     INTEGER NOT NULL,
    opened_at       TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    resolved_at     TEXT
);
CREATE TABLE IF NOT EXISTS alert_outbox (
    outbox_id      TEXT PRIMARY KEY,
    incident_key   TEXT NOT NULL,
    event_type     TEXT NOT NULL CHECK(event_type IN ('INCIDENT_OPENED','INCIDENT_RESOLVED')),
    severity       TEXT NOT NULL CHECK(severity IN ('CRITICAL','INFO')),
    token          TEXT NOT NULL,
    block_number   INTEGER NOT NULL,
    payload_json   TEXT NOT NULL,
    delivery_state TEXT NOT NULL CHECK(delivery_state IN ('PENDING','DELIVERED','FAILED')),
    attempts       INTEGER NOT NULL DEFAULT 0,
    last_error     TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    delivered_at   TEXT
);
"""


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(db_path: str) -> sqlite3.Connection:
    """Open (or create) the SQLite store with Row factory and schema applied."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


# --- baseline / cursor --------------------------------------------------------
def get_baseline(conn: sqlite3.Connection, token: str):
    return conn.execute(
        "SELECT token, chain_id, block_number, raw_supply, observed_at"
        " FROM supply_baseline WHERE token=?",
        (token,),
    ).fetchone()


def set_baseline(conn, token, chain_id, block_number, raw_supply):
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO supply_baseline"
            "(token, chain_id, block_number, raw_supply, observed_at)"
            " VALUES (?,?,?,?,?)",
            (token, chain_id, block_number, str(raw_supply), now_utc()),
        )
        conn.execute(
            "INSERT OR REPLACE INTO log_cursor(token, last_scanned_block, updated_at)"
            " VALUES (?,?,?)",
            (token, block_number, now_utc()),
        )


def get_cursor(conn: sqlite3.Connection, token: str):
    return conn.execute(
        "SELECT last_scanned_block FROM log_cursor WHERE token=?", (token,)
    ).fetchone()


def set_cursor(conn, token, block_number):
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO log_cursor(token, last_scanned_block, updated_at)"
            " VALUES (?,?,?)",
            (token, block_number, now_utc()),
        )


# --- scan errors --------------------------------------------------------------
def record_scan_error(conn, token, phase, from_block, to_block, error_kind, detail):
    with conn:
        conn.execute(
            "INSERT INTO scan_error"
            "(token, phase, from_block, to_block, error_kind, detail, observed_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (token, phase, from_block, to_block, error_kind, detail, now_utc()),
        )


def count_scan_errors(conn, token):
    return conn.execute(
        "SELECT COUNT(*) FROM scan_error WHERE token=?", (token,)
    ).fetchone()[0]


# --- atomic chunk commit ------------------------------------------------------
def commit_chunk(conn, token, end_block, events):
    """Insert events for [start, end] and advance the cursor atomically.

    ``events`` is an iterable of ``(block_number, tx_hash, log_index, kind,
    amount, from_addr, to_addr)``. The event insert and the cursor update share
    one transaction: either the whole chunk is durable or none of it is.
    """
    inserted = 0
    with conn:
        for block_number, tx_hash, log_index, kind, amount, frm, to in events:
            cur = conn.execute(
                "INSERT OR IGNORE INTO supply_event"
                "(token, block_number, tx_hash, log_index, kind, from_addr,"
                " to_addr, amount_raw) VALUES (?,?,?,?,?,?,?,?)",
                (
                    token,
                    block_number,
                    tx_hash,
                    log_index,
                    kind,
                    frm,
                    to,
                    str(amount),
                ),
            )
            inserted += cur.rowcount
        conn.execute(
            "UPDATE log_cursor SET last_scanned_block=?, updated_at=? WHERE token=?",
            (end_block, now_utc(), token),
        )
    return inserted


# --- reconciliation (Python int only) ----------------------------------------
def compute_expected(conn, token):
    """Return (base_block, base_supply, mint_n, mint_total, burn_n, burn_total,
    expected) summing events strictly above the baseline block in Python int."""
    base = get_baseline(conn, token)
    if base is None:
        raise RuntimeError("no baseline; run init first")
    base_block = int(base["block_number"])
    base_supply = int(base["raw_supply"])
    mint_n = mint_total = burn_n = burn_total = 0
    for row in conn.execute(
        "SELECT kind, amount_raw FROM supply_event WHERE token=? AND block_number>?",
        (token, base_block),
    ):
        amount = int(row["amount_raw"])
        if row["kind"] == "MINT":
            mint_n += 1
            mint_total += amount
        elif row["kind"] == "BURN":
            burn_n += 1
            burn_total += amount
    expected = base_supply + mint_total - burn_total
    return base_block, base_supply, mint_n, mint_total, burn_n, burn_total, expected


def count_pre_baseline(conn, token, base_block):
    return conn.execute(
        "SELECT COUNT(*) FROM supply_event WHERE token=? AND block_number<=?",
        (token, base_block),
    ).fetchone()[0]


def count_events(conn, token):
    return conn.execute(
        "SELECT COUNT(*) FROM supply_event WHERE token=?", (token,)
    ).fetchone()[0]


# --- verify runs --------------------------------------------------------------
def record_verify_run(
    conn,
    token,
    block_number,
    cursor_block,
    expected_raw,
    actual_raw,
    drift_raw,
    status,
    degraded_reason,
    rpc_calls,
):
    with conn:
        conn.execute(
            "INSERT INTO verify_run"
            "(token, block_number, cursor_block, expected_raw, actual_raw,"
            " drift_raw, status, degraded_reason, rpc_calls, observed_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                token,
                block_number,
                cursor_block,
                expected_raw,
                actual_raw,
                drift_raw,
                status,
                degraded_reason,
                rpc_calls,
                now_utc(),
            ),
        )


def last_verify_run(conn, token):
    return conn.execute(
        "SELECT * FROM verify_run WHERE token=? ORDER BY id DESC LIMIT 1", (token,)
    ).fetchone()


# --- introspection ------------------------------------------------------------
def index_names(conn, table):
    """Return the set of index names on ``table`` via PRAGMA index_list."""
    return {row["name"] for row in conn.execute(f"PRAGMA index_list('{table}')")}
