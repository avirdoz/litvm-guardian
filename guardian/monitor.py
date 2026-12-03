"""Monitor engine: init, scan, verify, poll, flush-outbox, report (spec §7).

Deterministic 4-state evaluation with CLI exit codes (spec §6.1):
    HOLDS = 0, VIOLATED = 1, DEGRADED = 2, INCOMPLETE = 3
"""
from __future__ import annotations

import json
import time

from . import outbox, store
from .config import INVARIANT_NAME, parse_int_or_hex
from .rpc import RpcClient, RpcFailure, decode_transfer_logs

HOLDS = 0
VIOLATED = 1
DEGRADED = 2
INCOMPLETE = 3


def _kv(key, value):
    print(f"{key}={value}")


# --- scanning -----------------------------------------------------------------
def scan_to(client: RpcClient, conn, cfg, token, target, max_chunks=0):
    """Scan (cursor, target] in inclusive chunks. Returns (inserted, complete).

    Each chunk commits events + cursor atomically. On a chunk failure the chunk
    is rolled back, a scan_error row is written, and the failure re-raised; the
    next run resumes cleanly at the start of the failed chunk.
    """
    row = store.get_cursor(conn, token)
    if row is None:
        raise RuntimeError("cursor missing; run init first")
    cursor = int(row["last_scanned_block"])
    if cursor >= target:
        return 0, True
    start = cursor + 1
    inserted = 0
    chunks = 0
    while start <= target:
        if max_chunks and chunks >= max_chunks:
            return inserted, False
        end = min(start + cfg.chunk_size - 1, target)
        try:
            entries = client.get_logs(token, start, end)
            events = decode_transfer_logs(entries)
        except RpcFailure as fail:
            store.record_scan_error(
                conn, token, "get_logs", start, end, fail.kind, fail.detail
            )
            raise
        inserted += store.commit_chunk(conn, token, end, events)
        start = end + 1
        chunks += 1
    return inserted, True


def _ensure_baseline_head(client, conn, cfg, token):
    cid = client.chain_id()
    if cid != cfg.chain_id:
        raise RpcFailure("CHAIN_ID_MISMATCH", f"got {cid} want {cfg.chain_id}")
    head = client.block_number()
    supply = client.total_supply(token, head)
    store.set_baseline(conn, token, cfg.chain_id, head, supply)
    return head, supply


# --- init ---------------------------------------------------------------------
def cmd_init(cfg, args) -> int:
    conn = store.connect(cfg.db)
    token = cfg.token
    existing = store.get_baseline(conn, token)
    if existing is not None and not args.force_reinit:
        _kv("token", token)
        _kv("chain_id", existing["chain_id"])
        _kv("baseline_block", existing["block_number"])
        _kv("baseline_supply", existing["raw_supply"])
        _kv("note", "existing_baseline_preserved")
        _kv("rpc_calls", 0)
        return HOLDS

    client = RpcClient(cfg.rpc_url, cfg.timeout, cfg.max_bytes)
    try:
        if args.baseline_block is not None and args.baseline_supply is not None:
            block = parse_int_or_hex(args.baseline_block)
            supply = int(str(args.baseline_supply), 10)
            if not args.offline_init:
                cid = client.chain_id()
                if cid != cfg.chain_id:
                    raise RpcFailure(
                        "CHAIN_ID_MISMATCH", f"got {cid} want {cfg.chain_id}"
                    )
            store.set_baseline(conn, token, cfg.chain_id, block, supply)
        elif args.offline_init:
            print("status=ERROR")
            print("kind=USAGE")
            print("detail=--offline-init requires --baseline-block and --baseline-supply")
            return DEGRADED
        else:
            block, supply = _ensure_baseline_head(client, conn, cfg, token)
    except RpcFailure as fail:
        print("status=ERROR")
        print(f"kind={fail.kind}")
        print(f"detail={fail.detail}")
        return DEGRADED

    _kv("token", token)
    _kv("chain_id", cfg.chain_id)
    _kv("baseline_block", block)
    _kv("baseline_supply", supply)
    _kv("rpc_calls", client.rpc_calls)
    return HOLDS


# --- scan ---------------------------------------------------------------------
def cmd_scan(cfg, args) -> int:
    conn = store.connect(cfg.db)
    token = cfg.token
    client = RpcClient(cfg.rpc_url, cfg.timeout, cfg.max_bytes)
    try:
        if store.get_baseline(conn, token) is None:
            _ensure_baseline_head(client, conn, cfg, token)
        else:
            cid = client.chain_id()
            if cid != cfg.chain_id:
                raise RpcFailure("CHAIN_ID_MISMATCH", f"got {cid} want {cfg.chain_id}")
        head = client.block_number()
        target = parse_int_or_hex(args.to_block) if args.to_block is not None else head
        if target > head:
            _kv("warn", f"target_beyond_head target={target} head={head} clamped_to_head")
            target = head
        inserted, complete = scan_to(client, conn, cfg, token, target, args.max_chunks)
    except RpcFailure as fail:
        print("status=ERROR")
        print(f"kind={fail.kind}")
        print(f"detail={fail.detail}")
        return DEGRADED

    row = store.get_cursor(conn, token)
    _kv("token", token)
    _kv("target_block", target)
    _kv("new_events", inserted)
    _kv("cursor", row["last_scanned_block"])
    _kv("complete", "yes" if complete else "NO (max_chunks reached)")
    _kv("rpc_calls", client.rpc_calls)
    return HOLDS if complete else INCOMPLETE


# --- verify -------------------------------------------------------------------
def _evaluate_incident(
    conn, cfg, token, head, base_block, base_supply, expected, actual, drift,
    mints_count, burns_count,
):
    """Apply the I1/I2/I3 incident state machine and enqueue outbox rows."""
    open_inc = outbox.find_open_incident(conn, token)
    if drift != 0:
        observed_at = store.now_utc()
        if open_inc is None:
            incident_key = outbox.compute_incident_key(cfg.chain_id, token, head)
            with conn:
                conn.execute(
                    "INSERT INTO incident"
                    "(incident_key, token, invariant_name, state, opened_block,"
                    " last_seen_block, resolved_block, expected_raw, actual_raw,"
                    " drift_raw, occurrences, opened_at, updated_at, resolved_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        incident_key,
                        token,
                        INVARIANT_NAME,
                        "OPEN",
                        head,
                        head,
                        None,
                        str(expected),
                        str(actual),
                        str(drift),
                        1,
                        observed_at,
                        observed_at,
                        None,
                    ),
                )
            outbox_id = f"{incident_key}:OPEN"
            payload = outbox.build_payload(
                outbox_id, incident_key, "INCIDENT_OPENED", "CRITICAL", cfg.chain_id,
                token, head, base_block, base_supply, expected, actual, drift,
                mints_count, burns_count, observed_at,
            )
            outbox.enqueue(
                conn, incident_key, "INCIDENT_OPENED", "CRITICAL", token, head,
                payload, outbox_id,
            )
        else:
            incident_key = open_inc["incident_key"]
            with conn:
                conn.execute(
                    "UPDATE incident SET last_seen_block=?, expected_raw=?,"
                    " actual_raw=?, drift_raw=?, occurrences=occurrences+1,"
                    " updated_at=? WHERE incident_key=?",
                    (
                        head,
                        str(expected),
                        str(actual),
                        str(drift),
                        store.now_utc(),
                        incident_key,
                    ),
                )
    else:
        if open_inc is not None:
            incident_key = open_inc["incident_key"]
            observed_at = store.now_utc()
            with conn:
                conn.execute(
                    "UPDATE incident SET state='RESOLVED', resolved_block=?,"
                    " expected_raw=?, actual_raw=?, drift_raw='0', resolved_at=?,"
                    " updated_at=? WHERE incident_key=?",
                    (
                        head,
                        str(expected),
                        str(actual),
                        observed_at,
                        observed_at,
                        incident_key,
                    ),
                )
            outbox_id = f"{incident_key}:RESOLVED"
            payload = outbox.build_payload(
                outbox_id, incident_key, "INCIDENT_RESOLVED", "INFO", cfg.chain_id,
                token, head, base_block, base_supply, expected, actual, drift,
                mints_count, burns_count, observed_at,
            )
            outbox.enqueue(
                conn, incident_key, "INCIDENT_RESOLVED", "INFO", token, head,
                payload, outbox_id,
            )


def _run_verify_once(cfg, conn, args):
    """Run one verify cycle. Returns (exit_code, status)."""
    token = cfg.token
    client = RpcClient(cfg.rpc_url, cfg.timeout, cfg.max_bytes)
    baseline = store.get_baseline(conn, token)
    head = None
    actual = None
    expected = None
    drift = None
    base_block = None
    base_supply = None
    mints_count = 0
    burns_count = 0

    phase = "chain_id"
    try:
        if baseline is None:
            head, actual = _ensure_baseline_head(client, conn, cfg, token)
            baseline = store.get_baseline(conn, token)
        else:
            cid = client.chain_id()
            if cid != cfg.chain_id:
                raise RpcFailure(
                    "CHAIN_ID_MISMATCH", f"got {cid} want {cfg.chain_id}"
                )
        phase = "block_number"
        head = client.block_number()
        phase = "total_supply"
        actual = client.total_supply(token, head)
    except RpcFailure as fail:
        store.record_scan_error(conn, token, phase, None, None, fail.kind, fail.detail)
        cur = store.get_cursor(conn, token)
        cursor_block = int(cur["last_scanned_block"]) if cur else None
        store.record_verify_run(
            conn, token, head, cursor_block, None, None, None, "DEGRADED",
            fail.kind, client.rpc_calls,
        )
        _kv("token", token)
        _kv("status", "DEGRADED")
        _kv("degraded_reason", fail.kind)
        _kv("detail", fail.detail)
        _kv("rpc_calls", client.rpc_calls)
        _flush(cfg, conn)
        return DEGRADED, "DEGRADED"

    try:
        inserted, complete = scan_to(client, conn, cfg, token, head, args.max_chunks)
    except RpcFailure as fail:
        cur = store.get_cursor(conn, token)
        cursor_block = int(cur["last_scanned_block"]) if cur else None
        store.record_verify_run(
            conn, token, head, cursor_block, None, None, None, "DEGRADED",
            fail.kind, client.rpc_calls,
        )
        _kv("token", token)
        _kv("scanned_to", head)
        _kv("status", "DEGRADED")
        _kv("degraded_reason", fail.kind)
        _kv("detail", fail.detail)
        _kv("cursor", cursor_block)
        _kv("rpc_calls", client.rpc_calls)
        _flush(cfg, conn)
        return DEGRADED, "DEGRADED"

    (
        base_block,
        base_supply,
        mints_count,
        mint_total,
        burns_count,
        burn_total,
        expected,
    ) = store.compute_expected(conn, token)
    pre_baseline = store.count_pre_baseline(conn, token, base_block)
    drift = actual - expected

    if not complete:
        status = "INCOMPLETE"
    elif drift == 0:
        status = "HOLDS"
    else:
        status = "VIOLATED"

    degraded_reason = ""
    if status in ("HOLDS", "VIOLATED"):
        _evaluate_incident(
            conn, cfg, token, head, base_block, base_supply, expected, actual,
            drift, mints_count, burns_count,
        )

    delivered, failed = _flush(cfg, conn)

    exit_code = {"HOLDS": HOLDS, "VIOLATED": VIOLATED, "INCOMPLETE": INCOMPLETE}[status]
    if failed and status == "HOLDS":
        status = "DEGRADED"
        degraded_reason = "OUTBOX_DELIVERY_FAILED"
        exit_code = DEGRADED
    elif failed and status == "VIOLATED":
        degraded_reason = "OUTBOX_DELIVERY_FAILED"

    cur = store.get_cursor(conn, token)
    cursor_block = int(cur["last_scanned_block"]) if cur else None
    store.record_verify_run(
        conn, token, head, cursor_block, str(expected), str(actual), str(drift),
        status, degraded_reason, client.rpc_calls,
    )

    _kv("token", token)
    _kv("baseline_block", base_block)
    _kv("baseline_supply", base_supply)
    _kv("scanned_to", head)
    _kv("new_events", inserted)
    _kv("pre_baseline_events", pre_baseline)
    _kv("mints", mints_count)
    _kv("mint_total", mint_total)
    _kv("burns", burns_count)
    _kv("burn_total", burn_total)
    _kv("expected_supply", expected)
    _kv("actual_supply", actual)
    _kv("drift", drift)
    _kv("status", status)
    if degraded_reason:
        _kv("degraded_reason", degraded_reason)
    _kv("outbox_delivered", delivered)
    _kv("outbox_failed", failed)
    _kv("rpc_calls", client.rpc_calls)
    return exit_code, status


def _flush(cfg, conn):
    sinks = outbox.build_sinks(cfg)
    if not sinks:
        return 0, 0
    return outbox.flush(conn, sinks)


def cmd_verify(cfg, args) -> int:
    conn = store.connect(cfg.db)
    code, _status = _run_verify_once(cfg, conn, args)
    return code


# --- poll ---------------------------------------------------------------------
def cmd_poll(cfg, args) -> int:
    iterations = int(args.iterations)
    interval = args.interval if args.interval is not None else cfg.poll_interval
    conn = store.connect(cfg.db)
    last = HOLDS
    count = 0
    while iterations == 0 or count < iterations:
        count += 1
        _kv("iteration", count)
        last, _status = _run_verify_once(cfg, conn, args)
        if iterations != 0 and count >= iterations:
            break
        time.sleep(interval)
    return last


# --- flush-outbox -------------------------------------------------------------
def cmd_flush_outbox(cfg, args) -> int:
    conn = store.connect(cfg.db)
    sinks = outbox.build_sinks(cfg)
    delivered, failed = outbox.flush(conn, sinks)
    _kv("delivered", delivered)
    _kv("failed", failed)
    return HOLDS if failed == 0 else DEGRADED


# --- report -------------------------------------------------------------------
def cmd_report(cfg, args) -> int:
    conn = store.connect(cfg.db)
    token = cfg.token
    base = store.get_baseline(conn, token)
    cursor = store.get_cursor(conn, token)
    mints = conn.execute(
        "SELECT COUNT(*) FROM supply_event WHERE token=? AND kind='MINT'", (token,)
    ).fetchone()[0]
    burns = conn.execute(
        "SELECT COUNT(*) FROM supply_event WHERE token=? AND kind='BURN'", (token,)
    ).fetchone()[0]
    errs = store.count_scan_errors(conn, token)
    last = store.last_verify_run(conn, token)
    incidents = conn.execute(
        "SELECT COUNT(*) FROM incident WHERE token=?", (token,)
    ).fetchone()[0]
    open_inc = outbox.find_open_incident(conn, token)

    if args.json:
        doc = {
            "token": token,
            "baseline": None
            if base is None
            else {
                "block": base["block_number"],
                "supply": base["raw_supply"],
                "at": base["observed_at"],
            },
            "cursor": None if cursor is None else cursor["last_scanned_block"],
            "mints": mints,
            "burns": burns,
            "scan_errors": errs,
            "incidents": incidents,
            "open_incident": None if open_inc is None else open_inc["incident_key"],
            "last_verify": None
            if last is None
            else {
                "block": last["block_number"],
                "expected": last["expected_raw"],
                "actual": last["actual_raw"],
                "drift": last["drift_raw"],
                "status": last["status"],
                "observed_at": last["observed_at"],
            },
        }
        print(json.dumps(doc, sort_keys=True))
        return HOLDS

    _kv("token", token)
    if base is None:
        _kv("baseline", "NONE (run init)")
        return VIOLATED
    _kv("baseline_block", base["block_number"])
    _kv("baseline_supply", base["raw_supply"])
    _kv("baseline_at", base["observed_at"])
    _kv("cursor", cursor["last_scanned_block"] if cursor else "none")
    _kv("events_mint", mints)
    _kv("events_burn", burns)
    _kv("scan_errors", errs)
    _kv("incidents", incidents)
    if open_inc is not None:
        _kv("open_incident", open_inc["incident_key"])
    if last is not None:
        _kv("last_verify_block", last["block_number"])
        _kv("last_verify_expected", last["expected_raw"])
        _kv("last_verify_actual", last["actual_raw"])
        _kv("last_verify_drift", last["drift_raw"])
        _kv("last_verify_status", last["status"])
    else:
        _kv("last_verify", "NONE")
    return HOLDS
