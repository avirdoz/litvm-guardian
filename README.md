# LitVM Guardian Core

[![LitVM Testnet](https://img.shields.io/badge/LitVM%20Testnet-Chain%204441-blue.svg)](https://docs.litvm.com)
[![Deployed Token](https://img.shields.io/badge/Deployed%20Harness-0x2858b5...a5ed3-green.svg)](https://rpc.testnet.liteforge.zeeve.net/)
[![Foundry Tests](https://img.shields.io/badge/Foundry%20Tests-24%2F24%20PASS-success.svg)](test/GuardianHarnessToken.t.sol)
[![Python Tests](https://img.shields.io/badge/Python%20Tests-20%2F20%20PASS-success.svg)](tests/test_guardian_core.py)
[![Dependencies](https://img.shields.io/badge/Dependencies-Python%20Stdlib%20Only-brightgreen.svg)](guardian/)
[![Security Boundary](https://img.shields.io/badge/Trust%20Boundary-Zero%20Signer%20Keys-orange.svg)](#trust-boundary--zero-signer-architecture)
[![License](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**Independent, deterministic, read-only supply-invariant monitoring and exploit detection for LitVM (`chainId = 4441`).**

LitVM brings the security of Litecoin's 14+ years of proof-of-work to high-throughput smart contracts via an Arbitrum Nitro EVM rollup powered by ZK proofs. With ~250ms block times and sub-cent fees, exploit vectors can execute and drain collateral in seconds.

**LitVM Guardian** is purpose-built ecosystem security infrastructure that continuously reconciles on-chain token supplies in real time. It operates with **zero private key honeypots**, **zero third-party dependencies**, and an **explicit 4-state fail-safe engine** that treats pruned RPCs, connection drops, and sink failures as actionable `DEGRADED` states rather than silence.

---

## Key Features

- **Zero Signer Honeypot:** Guardian holds no blockchain signing authority, executes no transactions, and requires no hot wallet keys. It cannot be coerced into unauthorized contract interactions.
- **Python 3.13 Standard Library ONLY:** Zero `web3.py`, zero `eth-account`, zero bloated dependency trees. The entire monitor, RPC client, SQLite store, and alert outbox run exclusively on standard library modules (`urllib.request`, `sqlite3`, `hmac`, `hashlib`).
- **Arbitrary-Precision Arithmetic:** Standard SQL integer aggregates overflow on 256-bit token quantities. Guardian stores all supplies, transfers, and drift values as raw base-10 strings in SQLite, reconciling balances strictly in Python arbitrary-precision `int`.
- **Explicit 4-State Evaluation:** Evaluates every check into `HOLDS`, `VIOLATED`, `DEGRADED`, or `INCOMPLETE`. RPC transport timeouts, `-32000` pruned trie nodes, chain ID mismatches, and failed alert sinks are classified as `DEGRADED`—never falsely reporting health or prematurely resolving active incidents.
- **Durable Alert Outbox:** Atomic SQLite-backed delivery engine supporting append-only JSONL with crash-recovery deduplication, HMAC-SHA256 authenticated webhooks, and direct Telegram Bot API dispatch.
- **Live Testnet Proven:** Deployed and verified on LitVM Testnet (Chain `4441`) at block `76468461`. Detection latency: exact **1-block** (~250ms). Cumulative testnet gas across 6 transactions: **0.0000065 zkLTC** (~$0.001 USD).

---

## Mathematical Invariant

For any monitored token asset initialized with baseline $(B_0, S_{\text{baseline}})$:

$$\text{Expected Supply} = S_{\text{baseline}} + \sum_{b > B_0} \text{Mints}(b) - \sum_{b > B_0} \text{Burns}(b)$$
$$\text{Drift} = \text{Actual Supply}(\text{block } H) - \text{Expected Supply}$$

- **MINT:** `Transfer(0x000...000, to, amount)` where `to != 0x0`
- **BURN:** `Transfer(from, 0x000...000, amount)` where `from != 0x0`
- **NEUTRAL:** Any transfer where both `from != 0x0` and `to != 0x0` strictly leaves $\text{Expected Supply}$ untouched.
- **HISTORICAL BOUNDARY:** Events at block $b \le B_0$ are segregated into historical telemetry and excluded from reconciliation.

---

## 60-Second Quickstart & Verification

Run the entire offline test suite in under 5 seconds with zero external package installation:

```bash
# 1. Clone repository
git clone https://github.com/avirdoz/litvm-guardian.git
cd litvm-guardian

# 2. Run the 20-test Python standard library suite (0 external network)
python3 -m unittest discover -s tests -p "test_*.py" -v

# 3. (Optional) Run the 24-test Foundry contract test suite
forge test -vv
```

### Running the Core Monitor

```bash
# Initialize baseline at current head (or deploy block)
python3 -m guardian \
  --profile public-zeeve-testnet \
  --token ghrn \
  init

# Scan events and verify invariant against on-chain head
python3 -m guardian \
  --profile public-zeeve-testnet \
  --token ghrn \
  --alert-jsonl alerts.jsonl \
  verify

# Generate an on-chain status report in JSON
python3 -m guardian \
  --profile public-zeeve-testnet \
  --token ghrn \
  report --json
```

Example JSON report:
```json
{
  "baseline": {
    "at": "2026-12-02T13:48:19Z",
    "block": 77109498,
    "supply": "0"
  },
  "burns": 1,
  "cursor": 77147707,
  "incidents": 1,
  "last_verify": {
    "actual": "600000000000000000000",
    "block": 77147707,
    "drift": "0",
    "expected": "600000000000000000000",
    "observed_at": "2026-12-02T15:22:47Z",
    "status": "HOLDS"
  },
  "mints": 1,
  "open_incident": null,
  "scan_errors": 0,
  "token": "0x2858b504e7247d6e20a7829f5731ff9aaa2a5ed3"
}
```

---

## Architecture & Trust Boundary

```
               [ LitVM Arbitrum Orbit L2 (chainId = 4441) ]
                                   │
                     Bounded RPC (urllib / stdlib)
                                   ▼
             ┌───────────────────────────────────────────┐
             │         LitVM Guardian Core Monitor       │
             │   (Zero Signer Keys, Pure Standard Lib)   │
             ├───────────────────────────────────────────┤
             │  • Chunked Log Ingestion (Atomic SQLite)  │
             │  • Arbitrary-Precision Python Arithmetic │
             │  • Explicit 4-State Evaluation Engine     │
             │  • Strict I1 -> I2 -> I3 Incident FSM     │
             └─────────────────────┬─────────────────────┘
                                   │
              Durable Alert Outbox (Atomic SQLite Trans.)
                                   │
         ┌─────────────────────────┼─────────────────────────┐
         ▼                         ▼                         ▼
   [ JSONL Sink ]         [ Webhook Sink ]          [ Telegram Sink ]
   (fsync / dedup)      (HMAC-SHA256 Auth)        (Direct Bot API)
```

### Deterministic State Evaluation

| State | CLI Exit | Condition | Behavior |
|---|---|---|---|
| **`HOLDS`** | `0` | Chain ID matches, supply read at block $H$, cursor at $H$, drift $\equiv 0$, outbox healthy. | Resolves open incident (`I3`) or remains idle. |
| **`VIOLATED`** | `1` | Chain ID matches, supply read at block $H$, cursor at $H$, drift $\neq 0$. | Enqueues `CRITICAL` alert (`I2`); deduplicates subsequent checks. |
| **`DEGRADED`** | `2` | RPC timeout, HTTP error, pruned state (`-32000`), chain ID mismatch, malformed payload, or sink delivery failure. | **Preserves existing open incidents.** Never falsely resolves. |
| **`INCOMPLETE`** | `3` | Log scanning stopped by `--max-chunks` before reaching target head $H$. | **Preserves state.** Indicates partial sync progression. |

---

## Live Testnet Receipts & Benchmarks

All metrics verified and sealed on LitVM Testnet (`chainId = 4441`, Arbitrum Orbit / Nitro L2, deployer EOA `0x0D3890DF0De374CfB67F9b2878C8e4edbEe00C9F`):

| Transaction | Type | Tx Hash | Block | Gas Used | Cost (zkLTC) | Detection Latency |
|---|---|---|---|---|---|---|
| **Deploy** | Contract Creation | `0x2f9561084889bb20aeeaf972795798616187d90a2f4e1c29eb935974299596f6` | 76468461 | 442,801 | 0.000004428 | — |
| **Mint** | `mint(1000e18)` | `0xed519937b39f8d6d944f2033c4dd72da74304a8f37e25bba035d30829523ee60` | 77144113 | 68,745 | 0.000000687 | **+1 block** |
| **Transfer** | `transfer(250e18)` | `0x30df9721f40a930ba0ea86cc0dca8560cad5389f284612dee3506d1831d98dc2` | 77144712 | 51,507 | 0.000000515 | (supply-neutral) |
| **Burn** | `burn(400e18)` | `0xd341a97443e98f9a0dff0018edb2c6ab84f6c9e89f85ca3d936759cd326f0c65` | 77144716 | 34,693 | 0.000000347 | **+1 block** |
| **Violate** | Positive Hook (`1200e18`) | `0x1bfab12a685f7c3b6137a88321f1847fa78b1e2313b4d7bba8fb3517bc1fa4ce` | 77146208 | 26,774 | 0.000000268 | **+1 block** (CRITICAL alert) |
| **Restore** | Positive Hook (`600e18`) | `0xa9bd06dcedd66fcefc352f2613436daef839fbb0a9dffc1b129dbdb5064a4ee1` | 77147706 | 26,774 | 0.000000268 | **+1 block** (INFO resolved) |
| **Totals** | **6 Live Transactions** | — | — | **651,294** | **0.000006513 zkLTC** | **~250ms average** |

- **Public RPC Calls Logged:** Exactly **135** calls across all development, deployment, and live drill runs (zero runaway load).
- **Incident Deduplication:** 3 consecutive verify cycles during active violation yielded strictly 1 `INCIDENT_OPENED` alert.
- **Detailed Documentation:** See [DEMO.md](DEMO.md) for full drill walkthroughs and [RESULTS.md](RESULTS.md) for verbatim machine hashes.

---

## Ecosystem & Grant Roadmap (LitVM Builders Program)

LitVM Guardian is built to support the LitVM Builders Program and incentivize early ecosystem security.

- **[GRANT-BRIEF.md](GRANT-BRIEF.md):** Full technical brief, ecosystem architecture, two-tier product model, and Phase 2 funded roadmap.
- **Tier 1 (Available Today):** Open-source self-hosted monitor for all builders deploying tokens or protocols on the incentivized testnet.
- **Tier 2 (Phase 2 Funded Scope):** High-availability hosted service powered by an operator-controlled private LitVM archive node, featuring multi-protocol detectors for **FnUSD**, **wzkLTC**, **TroveManager**, and a public community health status portal.

---

## Repository Structure

```text
litvm-guardian/
├── README.md               # You are here: Executive overview & quickstart
├── DEMO.md                 # Verifiable operator walkthrough of Live & Fault drills
├── RESULTS.md              # Machine hashes, on-chain receipts, and gas accounting
├── GRANT-BRIEF.md          # Technical brief & Phase 2 roadmap for Builders Program
├── foundry.toml            # Foundry configuration (offline tests, libs = [])
├── src/
│   └── GuardianHarnessToken.sol  # Controlled-harness token (Solidity 0.8.28)
├── test/
│   └── GuardianHarnessToken.t.sol # 24 offline unit tests
├── guardian/               # Core monitor engine (Python 3.13 stdlib only)
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py              # CLI argument parser & subcommand routing
│   ├── config.py           # Frozen chain constants, token aliases, adapter profiles
│   ├── monitor.py          # 4-state verification engine & incident FSM
│   ├── outbox.py           # Durable SQLite alert outbox, JSONL/Webhook/Telegram sinks
│   ├── rpc.py              # Bounded urllib JSON-RPC client with call counter
│   └── store.py            # SQLite schema, atomic commits, Python int reconciliation
└── tests/
    └── test_guardian_core.py # 20 deterministic loopback unit tests (0 external network)
```

---

## License

This project is licensed under the [MIT License](LICENSE).
