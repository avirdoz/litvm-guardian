"""Deterministic offline test matrix for the LitVM Guardian core (spec §8).

Every test runs against in-process ``127.0.0.1`` ephemeral-port fake JSON-RPC and
webhook HTTP servers plus ``tempfile.TemporaryDirectory`` DB/JSONL paths. There
are zero external network calls and zero third-party imports.
"""
from __future__ import annotations

import contextlib
import hashlib
import hmac
import io
import json
import os
import socket
import sqlite3
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from guardian import cli, outbox, store
from guardian.config import TRANSFER_TOPIC0, ZERO_TOPIC

CHAIN_ID = 4441
TOKEN = "0x00000000000000000000000000000000000000c0"
ADDR_A = "0x00000000000000000000000000000000000000a1"
ADDR_B = "0x00000000000000000000000000000000000000b2"


# --------------------------------------------------------------------------
# Fake JSON-RPC server
# --------------------------------------------------------------------------
class FakeRpcState:
    def __init__(self) -> None:
        self.chain_id = CHAIN_ID
        self.head = 0
        self.supply = {}
        self.supply_default = 0
        self.logs = []
        self.getlogs_calls = []
        self.fail_getlogs = {}  # from_block -> (http_code, error_code, message)
        self.call_error = None  # (http_code, error_code, message)
        self.supply_hex_override = None
        self.token = TOKEN

    def supply_at(self, block: int) -> int:
        return int(self.supply.get(block, self.supply_default))


def _rpc_handler_factory():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # silence
            pass

        def _send(self, code, obj):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _error(self, code, err_code, message):
            self._send(
                code,
                {"jsonrpc": "2.0", "id": 1,
                 "error": {"code": err_code, "message": message}},
            )

        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            body = json.loads(self.rfile.read(length) or b"{}")
            method = body.get("method")
            params = body.get("params", [])
            st = self.server.state
            if method == "eth_chainId":
                return self._send(200, {"jsonrpc": "2.0", "id": 1,
                                        "result": hex(st.chain_id)})
            if method == "eth_blockNumber":
                return self._send(200, {"jsonrpc": "2.0", "id": 1,
                                        "result": hex(st.head)})
            if method == "eth_call":
                if st.call_error is not None:
                    code, err_code, message = st.call_error
                    return self._error(code, err_code, message)
                if st.supply_hex_override is not None:
                    return self._send(200, {"jsonrpc": "2.0", "id": 1,
                                            "result": st.supply_hex_override})
                block = int(params[1], 16) if len(params) > 1 else st.head
                return self._send(200, {"jsonrpc": "2.0", "id": 1,
                                        "result": "0x" + format(st.supply_at(block), "064x")})
            if method == "eth_getLogs":
                filt = params[0]
                frm = int(filt["fromBlock"], 16)
                to = int(filt["toBlock"], 16)
                st.getlogs_calls.append((frm, to))
                if frm in st.fail_getlogs:
                    code, err_code, message = st.fail_getlogs[frm]
                    return self._error(code, err_code, message)
                out = [
                    log for log in st.logs
                    if frm <= int(log["blockNumber"], 16) <= to
                ]
                return self._send(200, {"jsonrpc": "2.0", "id": 1, "result": out})
            return self._error(200, -32601, f"method not found: {method}")

    return Handler


# --------------------------------------------------------------------------
# Fake webhook server
# --------------------------------------------------------------------------
class WebhookState:
    def __init__(self) -> None:
        self.status = 200
        self.requests = []  # list of {"headers": {...}, "body": bytes}


def _webhook_handler_factory():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            body = self.rfile.read(length)
            st = self.server.state
            st.requests.append(
                {"headers": {k.lower(): v for k, v in self.headers.items()},
                 "body": body}
            )
            data = b"{}"
            self.send_response(st.status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def start_server(handler_cls, state):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.state = state
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/"


def dead_url():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}/"


# --------------------------------------------------------------------------
# Log builders
# --------------------------------------------------------------------------
def pad_topic(addr: str) -> str:
    if addr.lower() == ZERO_TOPIC:
        return ZERO_TOPIC
    return "0x" + addr[2:].rjust(64, "0")


def make_log(block, tx, idx, frm, to, amount, address=TOKEN):
    return {
        "address": address,
        "blockNumber": hex(block),
        "transactionHash": tx,
        "logIndex": hex(idx),
        "topics": [TRANSFER_TOPIC0, pad_topic(frm), pad_topic(to)],
        "data": "0x" + format(amount, "064x"),
    }


def mint_log(block, amount, idx=0, tx=None):
    return make_log(block, tx or f"0xmint{block}", idx, ZERO_TOPIC, ADDR_A, amount)


def burn_log(block, amount, idx=0, tx=None):
    return make_log(block, tx or f"0xburn{block}", idx, ADDR_A, ZERO_TOPIC, amount)


def transfer_log(block, amount, idx=0, tx=None):
    return make_log(block, tx or f"0xtx{block}", idx, ADDR_A, ADDR_B, amount)


# --------------------------------------------------------------------------
# Base test case
# --------------------------------------------------------------------------
class GuardianTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.db = os.path.join(self.tmp, "guardian.db")
        self.jsonl = os.path.join(self.tmp, "alerts.jsonl")
        self.rpc_state = FakeRpcState()
        self.rpc_server, self.rpc_url = start_server(
            _rpc_handler_factory(), self.rpc_state
        )
        self.servers = [self.rpc_server]

    def tearDown(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        self._tmp.cleanup()

    # helpers
    def run_cli(self, *extra):
        argv = ["--db", self.db, "--rpc", self.rpc_url, "--token", TOKEN,
                "--chain-id", str(CHAIN_ID)]
        argv += list(extra)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(argv)
        return code, buf.getvalue()

    def run_cli_raw(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.main(argv)
        return code, buf.getvalue()

    def conn(self):
        return store.connect(self.db)

    def scalar(self, sql, params=()):
        conn = sqlite3.connect(self.db)
        try:
            return conn.execute(sql, params).fetchone()[0]
        finally:
            conn.close()

    def jsonl_lines(self):
        if not os.path.exists(self.jsonl):
            return []
        with open(self.jsonl, "r", encoding="utf-8") as fh:
            return [line for line in fh.read().splitlines() if line.strip()]

    def webhook(self):
        server, url = start_server(_webhook_handler_factory(), WebhookState())
        self.servers.append(server)
        return server, url

    def baseline(self, block, supply):
        return self.run_cli("init", "--baseline-block", str(block),
                            "--baseline-supply", str(supply), "--offline-init")


# --------------------------------------------------------------------------
# §8 matrix
# --------------------------------------------------------------------------
class GuardianCoreTests(GuardianTestBase):
    def test_01_init_head_and_idempotency(self):
        self.rpc_state.head = 200
        self.rpc_state.supply = {200: 5000}
        code, out = self.run_cli("init")
        self.assertEqual(code, 0)
        self.assertIn("baseline_block=200", out)
        self.assertIn("baseline_supply=5000", out)
        conn = self.conn()
        base = store.get_baseline(conn, TOKEN)
        self.assertEqual(int(base["block_number"]), 200)
        self.assertEqual(int(base["raw_supply"]), 5000)
        cur = store.get_cursor(conn, TOKEN)
        self.assertEqual(int(cur["last_scanned_block"]), 200)
        # Re-run is a no-op returning identical baseline with zero RPC calls.
        code2, out2 = self.run_cli("init")
        self.assertEqual(code2, 0)
        self.assertIn("baseline_block=200", out2)
        self.assertIn("baseline_supply=5000", out2)
        self.assertIn("rpc_calls=0", out2)

    def test_02_init_explicit_baseline_offline(self):
        code, out = self.run_cli_raw([
            "--db", self.db, "--token", TOKEN, "--chain-id", str(CHAIN_ID),
            "init", "--baseline-block", "76468461", "--baseline-supply", "0",
            "--offline-init",
        ])
        self.assertEqual(code, 0)
        self.assertIn("baseline_block=76468461", out)
        self.assertIn("rpc_calls=0", out)
        conn = self.conn()
        base = store.get_baseline(conn, TOKEN)
        self.assertEqual(int(base["block_number"]), 76468461)
        self.assertEqual(int(base["raw_supply"]), 0)
        cur = store.get_cursor(conn, TOKEN)
        self.assertEqual(int(cur["last_scanned_block"]), 76468461)

    def test_03_empty_events_holds(self):
        self.baseline(100, 1000)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 1000}
        code, out = self.run_cli("verify")
        self.assertEqual(code, 0)
        self.assertIn("status=HOLDS", out)
        self.assertIn("drift=0", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM incident"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM alert_outbox"), 0)

    def test_04_mint_burn_and_transfer_neutrality(self):
        self.baseline(100, 0)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 600}
        self.rpc_state.logs = [
            mint_log(105, 1000),
            transfer_log(106, 250),
            burn_log(107, 400),
        ]
        code, out = self.run_cli("verify")
        self.assertEqual(code, 0)
        self.assertIn("status=HOLDS", out)
        self.assertIn("mints=1", out)
        self.assertIn("burns=1", out)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM supply_event"), 2)

    def test_05_uint256_near_max_no_sqlite_overflow(self):
        big = 2 ** 255
        self.baseline(100, 0)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: big}
        self.rpc_state.logs = [
            mint_log(105, big + 12345),
            burn_log(106, 12345),
        ]
        code, out = self.run_cli("verify")
        self.assertEqual(code, 0)
        self.assertIn("status=HOLDS", out)
        self.assertIn(f"actual_supply={big}", out)
        self.assertIn("drift=0", out)

    def test_06_pre_baseline_events_excluded(self):
        self.baseline(100, 1000)
        conn = self.conn()
        store.commit_chunk(
            conn, TOKEN, 100,
            [(50, "0xpre", 0, "MINT", 999, ZERO_TOPIC, ADDR_A)],
        )
        # commit_chunk advanced the cursor to 100 which is fine; re-set it.
        store.set_cursor(conn, TOKEN, 100)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 1000}
        code, out = self.run_cli("verify")
        self.assertEqual(code, 0)
        self.assertIn("status=HOLDS", out)
        self.assertIn("pre_baseline_events=1", out)
        self.assertIn("expected_supply=1000", out)

    def test_07_multi_chunk_loop_and_exact_boundaries(self):
        self.baseline(100, 0)
        self.rpc_state.head = 130
        self.rpc_state.logs = [
            mint_log(101, 1), mint_log(110, 1), mint_log(111, 1),
            mint_log(120, 1), mint_log(121, 1), mint_log(130, 1),
        ]
        code, out = self.run_cli("--chunk-size", "10", "scan", "--to-block", "130")
        self.assertEqual(code, 0)
        self.assertEqual(
            self.rpc_state.getlogs_calls,
            [(101, 110), (111, 120), (121, 130)],
        )
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM supply_event"), 6)

    def test_08_max_chunks_yields_incomplete_no_false_alert(self):
        self.baseline(100, 0)
        self.rpc_state.head = 130
        self.rpc_state.supply = {130: 500}
        self.rpc_state.logs = [mint_log(130, 500)]
        code, out = self.run_cli("--chunk-size", "10", "verify", "--max-chunks", "2")
        self.assertEqual(code, 3)
        self.assertIn("status=INCOMPLETE", out)
        cur = store.get_cursor(self.conn(), TOKEN)
        self.assertEqual(int(cur["last_scanned_block"]), 120)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM incident"), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM alert_outbox"), 0)
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM alert_outbox"
                        " WHERE event_type='INCIDENT_OPENED'"), 0)

    def test_09_failed_middle_chunk_records_scan_error_and_resumes(self):
        self.baseline(100, 0)
        self.rpc_state.head = 130
        self.rpc_state.supply = {130: 500}
        self.rpc_state.logs = [mint_log(130, 500)]
        self.rpc_state.fail_getlogs[111] = (400, -32602, "block range too large")
        code, out = self.run_cli("--chunk-size", "10", "verify")
        self.assertEqual(code, 2)
        self.assertIn("status=DEGRADED", out)
        conn = self.conn()
        self.assertEqual(store.count_scan_errors(conn, TOKEN), 1)
        self.assertEqual(
            int(store.get_cursor(conn, TOKEN)["last_scanned_block"]), 110
        )
        # Clear the fault; next verify resumes at 111 and reaches HOLDS.
        self.rpc_state.fail_getlogs.clear()
        code2, out2 = self.run_cli("--chunk-size", "10", "verify")
        self.assertEqual(code2, 0)
        self.assertIn("status=HOLDS", out2)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM supply_event"), 1)

    def test_10_replay_and_restart_idempotency(self):
        self.baseline(100, 0)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 500}
        self.rpc_state.logs = [mint_log(105, 500)]
        code, _ = self.run_cli("verify")
        self.assertEqual(code, 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM supply_event"), 1)
        # Rewind the cursor and replay the identical range.
        conn = self.conn()
        store.set_cursor(conn, TOKEN, 100)
        code2, _ = self.run_cli("verify")
        self.assertEqual(code2, 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM supply_event"), 1)

    def test_11_unlogged_supply_increase_opens_incident_and_jsonl(self):
        self.baseline(100, 1000)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 1200}
        code, out = self.run_cli("--alert-jsonl", self.jsonl, "verify")
        self.assertEqual(code, 1)
        self.assertIn("status=VIOLATED", out)
        self.assertIn("drift=200", out)
        conn = self.conn()
        inc = outbox.find_open_incident(conn, TOKEN)
        self.assertIsNotNone(inc)
        self.assertEqual(inc["state"], "OPEN")
        self.assertEqual(inc["occurrences"], 1)
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM alert_outbox"
                        " WHERE event_type='INCIDENT_OPENED'"), 1)
        self.assertEqual(len(self.jsonl_lines()), 1)

    def test_12_unlogged_supply_decrease_negative_drift(self):
        self.baseline(100, 1000)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 700}
        code, out = self.run_cli("verify")
        self.assertEqual(code, 1)
        self.assertIn("status=VIOLATED", out)
        self.assertIn("drift=-300", out)
        conn = self.conn()
        row = conn.execute(
            "SELECT drift_raw FROM incident WHERE state='OPEN'"
        ).fetchone()
        self.assertEqual(row["drift_raw"], "-300")

    def test_13_persistent_violation_deduplicates_across_polls(self):
        self.baseline(100, 1000)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 1200}
        for _ in range(3):
            code, _ = self.run_cli("--alert-jsonl", self.jsonl, "verify")
            self.assertEqual(code, 1)
        conn = self.conn()
        inc = outbox.find_open_incident(conn, TOKEN)
        self.assertEqual(inc["occurrences"], 3)
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM alert_outbox"
                        " WHERE event_type='INCIDENT_OPENED'"), 1)
        self.assertEqual(len(self.jsonl_lines()), 1)

    def test_14_supply_restoration_resolves_incident_and_reopen_works(self):
        self.baseline(100, 1000)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 1200}
        code, _ = self.run_cli("--alert-jsonl", self.jsonl, "verify")
        self.assertEqual(code, 1)
        first_key = outbox.find_open_incident(self.conn(), TOKEN)["incident_key"]
        # Restore supply -> HOLDS, incident RESOLVED, one INCIDENT_RESOLVED alert.
        self.rpc_state.supply = {110: 1000}
        code2, out2 = self.run_cli("--alert-jsonl", self.jsonl, "verify")
        self.assertEqual(code2, 0)
        self.assertIn("status=HOLDS", out2)
        conn = self.conn()
        self.assertIsNone(outbox.find_open_incident(conn, TOKEN))
        resolved = conn.execute(
            "SELECT * FROM incident WHERE incident_key=?", (first_key,)
        ).fetchone()
        self.assertEqual(resolved["state"], "RESOLVED")
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM alert_outbox"
                        " WHERE event_type='INCIDENT_RESOLVED'"), 1)
        # A new violation at a new head opens a fresh incident_key.
        self.rpc_state.head = 120
        self.rpc_state.supply = {120: 1300}
        code3, _ = self.run_cli("--alert-jsonl", self.jsonl, "verify")
        self.assertEqual(code3, 1)
        second_key = outbox.find_open_incident(conn, TOKEN)["incident_key"]
        self.assertNotEqual(first_key, second_key)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM incident"), 2)

    def test_15_degraded_on_rpc_timeout_or_unreachable(self):
        self.baseline(100, 1000)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 1200}
        code, _ = self.run_cli("verify")
        self.assertEqual(code, 1)
        self.assertIsNotNone(outbox.find_open_incident(self.conn(), TOKEN))
        # Point at an unreachable loopback port.
        code2, out2 = self.run_cli_raw([
            "--db", self.db, "--rpc", dead_url(), "--token", TOKEN,
            "--chain-id", str(CHAIN_ID), "verify",
        ])
        self.assertEqual(code2, 2)
        self.assertIn("status=DEGRADED", out2)
        conn = self.conn()
        last = store.last_verify_run(conn, TOKEN)
        self.assertEqual(last["status"], "DEGRADED")
        self.assertGreaterEqual(store.count_scan_errors(conn, TOKEN), 1)
        # Existing OPEN incident must NOT be falsely resolved.
        self.assertIsNotNone(outbox.find_open_incident(conn, TOKEN))

    def test_16_degraded_on_pruned_state_and_malformed_hex(self):
        self.baseline(100, 1000)
        self.rpc_state.head = 110
        # -32000 missing trie node wrapped in HTTP 400.
        self.rpc_state.call_error = (400, -32000, "missing trie node")
        code, out = self.run_cli("verify")
        self.assertEqual(code, 2)
        self.assertIn("status=DEGRADED", out)
        # Empty "0x" result.
        self.rpc_state.call_error = None
        self.rpc_state.supply_hex_override = "0x"
        code2, out2 = self.run_cli("verify")
        self.assertEqual(code2, 2)
        self.assertIn("status=DEGRADED", out2)
        # Short (non 32-byte) result.
        self.rpc_state.supply_hex_override = "0x1234"
        code3, out3 = self.run_cli("verify")
        self.assertEqual(code3, 2)
        self.assertIn("status=DEGRADED", out3)

    def test_17_degraded_on_chain_id_mismatch(self):
        self.baseline(100, 1000)
        self.rpc_state.chain_id = 1
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 1000}
        code, out = self.run_cli("verify")
        self.assertEqual(code, 2)
        self.assertIn("status=DEGRADED", out)
        self.assertIn("CHAIN_ID_MISMATCH", out)
        last = store.last_verify_run(self.conn(), TOKEN)
        self.assertEqual(last["status"], "DEGRADED")

    def test_18_webhook_hmac_signature_and_retry_recovery(self):
        secret = "s3cret-hmac"
        os.environ["GUARDIAN_WEBHOOK_SECRET"] = secret
        try:
            server, url = self.webhook()
            server.state.status = 503
            self.baseline(100, 1000)
            self.rpc_state.head = 110
            self.rpc_state.supply = {110: 1200}
            code, out = self.run_cli_raw([
                "--db", self.db, "--rpc", self.rpc_url, "--token", TOKEN,
                "--chain-id", str(CHAIN_ID), "--webhook-url", url,
                "--webhook-secret-env", "GUARDIAN_WEBHOOK_SECRET", "verify",
            ])
            self.assertEqual(code, 1)  # VIOLATED takes exit precedence
            self.assertIn("status=VIOLATED", out)
            self.assertIn("OUTBOX_DELIVERY_FAILED", out)
            self.assertEqual(
                self.scalar("SELECT COUNT(*) FROM alert_outbox"
                            " WHERE delivery_state='FAILED'"), 1)
            # Restore supply -> HOLDS but sink still fails -> DEGRADED exit 2.
            self.rpc_state.supply = {110: 1000}
            code2, out2 = self.run_cli_raw([
                "--db", self.db, "--rpc", self.rpc_url, "--token", TOKEN,
                "--chain-id", str(CHAIN_ID), "--webhook-url", url,
                "--webhook-secret-env", "GUARDIAN_WEBHOOK_SECRET", "verify",
            ])
            self.assertEqual(code2, 2)
            self.assertIn("status=DEGRADED", out2)
            self.assertIn("OUTBOX_DELIVERY_FAILED", out2)
            # Webhook recovers; flush-outbox delivers both with valid HMAC.
            server.state.status = 200
            code3, out3 = self.run_cli_raw([
                "--db", self.db, "--rpc", self.rpc_url, "--token", TOKEN,
                "--chain-id", str(CHAIN_ID), "--webhook-url", url,
                "--webhook-secret-env", "GUARDIAN_WEBHOOK_SECRET",
                "flush-outbox",
            ])
            self.assertEqual(code3, 0)
            self.assertIn("failed=0", out3)
            self.assertEqual(
                self.scalar("SELECT COUNT(*) FROM alert_outbox"
                            " WHERE delivery_state='DELIVERED'"), 2)
            # verify#1 (1 req) + verify#2 retries 2 pending rows (2 reqs)
            # + flush-outbox retries 2 rows (2 reqs) == 5 requests.
            self.assertEqual(len(server.state.requests), 5)
            for req in server.state.requests:
                headers = req["headers"]
                self.assertIn("x-guardian-outbox-id", headers)
                expected = "sha256=" + hmac.new(
                    secret.encode("utf-8"), req["body"], hashlib.sha256
                ).hexdigest()
                self.assertEqual(headers.get("x-guardian-signature-256"), expected)
        finally:
            os.environ.pop("GUARDIAN_WEBHOOK_SECRET", None)

    def test_19_jsonl_crash_recovery_no_duplicate_line(self):
        self.baseline(100, 1000)
        self.rpc_state.head = 110
        self.rpc_state.supply = {110: 1200}
        code, _ = self.run_cli("--alert-jsonl", self.jsonl, "verify")
        self.assertEqual(code, 1)
        self.assertEqual(len(self.jsonl_lines()), 1)
        # Simulate a crash after the JSONL write but before the DB update.
        conn = self.conn()
        with conn:
            conn.execute(
                "UPDATE alert_outbox SET delivery_state='PENDING',"
                " delivered_at=NULL WHERE delivery_state='DELIVERED'"
            )
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM alert_outbox"
                        " WHERE delivery_state='PENDING'"), 1)
        code2, out2 = self.run_cli("--alert-jsonl", self.jsonl, "flush-outbox")
        self.assertEqual(code2, 0)
        self.assertIn("delivered=1", out2)
        self.assertEqual(len(self.jsonl_lines()), 1)
        self.assertEqual(
            self.scalar("SELECT COUNT(*) FROM alert_outbox"
                        " WHERE delivery_state='DELIVERED'"), 1)

    def test_20_sqlite_row_bracket_access_and_pragma_indexes(self):
        conn = self.conn()
        idx = store.index_names(conn, "supply_event")
        self.assertIn("idx_event_kind", idx)
        self.assertIn("idx_event_block", idx)
        # sqlite3.Row has no .get; access must be bracket-only.
        self.assertFalse(hasattr(sqlite3.Row, "get"))
        conn.row_factory = sqlite3.Row
        conn.execute("INSERT OR REPLACE INTO log_cursor"
                     "(token, last_scanned_block, updated_at) VALUES (?,?,?)",
                     (TOKEN, 7, "2026-01-01T00:00:00Z"))
        conn.commit()
        row = conn.execute(
            "SELECT last_scanned_block FROM log_cursor WHERE token=?", (TOKEN,)
        ).fetchone()
        self.assertEqual(row["last_scanned_block"], 7)
        # Static guards: no Row.get, no SQL SUM()/TOTAL() over raw quantities.
        pkg_dir = os.path.join(os.path.dirname(__file__), "..", "guardian")
        for name in sorted(os.listdir(pkg_dir)):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(pkg_dir, name), "r", encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("row.get(", text, msg=name)
        with open(os.path.join(pkg_dir, "store.py"), "r", encoding="utf-8") as fh:
            store_text = fh.read()
        self.assertNotIn("SUM(", store_text)
        self.assertNotIn("TOTAL(", store_text)


if __name__ == "__main__":
    unittest.main()
