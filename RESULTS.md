# LitVM Guardian Core — Measured Results, Receipts, & Technical Metrics

**Status:** Complete & Sealed across Steps 1–10  
**Evaluated Chain:** LitVM Testnet (Arbitrum Orbit / Nitro L2, `chainId = 4441`)  
**Deployment / Controller EOA:** `0x0D3890DF0De374CfB67F9b2878C8e4edbEe00C9F`  
**Deployed Contract:** `GuardianHarnessToken` (`gHRN`, `0x2858b504e7247d6e20a7829f5731ff9aaa2a5ed3`)  
**Code Commit:** `45cee0baef0c21bc9612df766215fcc4e985acab`

---

## 1. Verified Machine Hashes & Gate Seals

| Milestone / Gate | Primary Artifacts | Status |
|---|---|---|
| **Step 1 Toolchain** | `solc 0.8.28`, Foundry `v1.10.1`, Python signing environment | `PASS` |
| **Step 2 Deployer Preflight** | Nonce `0/0`, Balance `0.15` zkLTC verified on chain 4441 | `PASS` |
| **Step 3 Charter & Spec** | System charter and harness token technical specification | `PASS` |
| **Step 4 Task 1 Implementation** | `GuardianHarnessToken.sol`, `24/24` offline Foundry unit tests | `PASS` |
| **Step 5 Task 1 Audit & Merge** | Independent security audit review, promoted to `main` (`6a981db`) | `PASS` |
| **Step 6 Deploy on Chain 4441** | Human-signed deploy tx, byte-exact bytecode match verified on-chain | `PASS` |
| **Step 7 Task 2 Spec & Code** | Core monitor specification and stdlib implementation (`guardian/`) | `PASS` |
| **Step 8 Task 2 Audit & Merge** | 20 loopback tests, cross-family security audit, promoted to `main` (`45cee0b`) | `PASS` |
| **Step 9 Live Testnet Drill** | Live testnet verification: 5 txs, positive-control drift detection & resolution | `PASS` |
| **Step 10 Fault-Injection Drill** | 3 fault suites: unreachable RPC, pruned state, webhook failure + recovery | `PASS` |

---

## 2. On-Chain Transaction Receipts & Gas Accounting

All transactions executed on LitVM Testnet (`chainId = 4441`, Arbitrum Orbit / Nitro L2, base fee floor `10,000,000` wei = `0.01` gwei).

| # | Step / Purpose | Transaction Hash | Nonce | Block | Gas Limit | Gas Used | Effective Gas Price | Gas Cost (wei) | Cost (zkLTC) |
|---|---|---|---|---|---|---|---|---|---|
| **0** | Deploy `gHRN` Contract | `0x2f9561084889bb20aeeaf972795798616187d90a2f4e1c29eb935974299596f6` | 0 | 76468461 | 582,102 | 442,801 | 10,000,000 wei | 4,428,010,000,000 | 0.000004428010 |
| **1** | Mint `1000e18 gHRN` | `0xed519937b39f8d6d944f2033c4dd72da74304a8f37e25bba035d30829523ee60` | 1 | 77144113 | 90,591 | 68,745 | 10,000,000 wei | 687,450,000,000 | 0.000000687450 |
| **2** | Transfer `250e18` to `0xdEaD` | `0x30df9721f40a930ba0ea86cc0dca8560cad5389f284612dee3506d1831d98dc2` | 2 | 77144712 | 67,989 | 51,507 | 10,000,000 wei | 515,070,000,000 | 0.000000515070 |
| **3** | Burn `400e18 gHRN` | `0xd341a97443e98f9a0dff0018edb2c6ab84f6c9e89f85ca3d936759cd326f0c65` | 3 | 77144716 | 45,794 | 34,693 | 10,000,000 wei | 346,930,000,000 | 0.000000346930 |
| **4** | Positive Control Violation (`1200e18`) | `0x1bfab12a685f7c3b6137a88321f1847fa78b1e2313b4d7bba8fb3517bc1fa4ce` | 4 | 77146208 | 35,341 | 26,774 | 10,000,000 wei | 267,740,000,000 | 0.000000267740 |
| **5** | Positive Control Restore (`600e18`) | `0xa9bd06dcedd66fcefc352f2613436daef839fbb0a9dffc1b129dbdb5064a4ee1` | 5 | 77147706 | 35,341 | 26,774 | 10,000,000 wei | 267,740,000,000 | 0.000000267740 |
| **Totals** | **6 Live Transactions** | — | — | — | — | **651,294** | — | **6,512,940,000,000** | **0.000006512940** |

### Deployer Account Balance Audit
- **Starting Balance:** `150,000,000,000,000,000` wei (`0.150000000` zkLTC)
- **Cumulative Gas Spent:** `6,512,940,000,000` wei (`0.000006512940` zkLTC)
- **Remaining Balance:** `149,993,487,060,000,000` wei (`0.149993487060` zkLTC)
- **Next Clean Nonce:** `6`

---

## 3. RPC Call Budget & Efficiency

Public RPC Endpoint: `https://rpc.testnet.liteforge.zeeve.net/`  
Every public JSON-RPC HTTP call was counted and logged:

| Stage / Phase | RPC Calls | Cumulative | Purpose |
|---|---|---|---|
| **Preflight 01** | 3 | 3 | Chain ID & gas price discovery |
| **Deployer Preflight 01** | 4 | 7 | Nonce & balance verification |
| **Step 6a Deployment Preflight** | 7 | 14 | Keyless `eth_estimateGas` and baseFee checks |
| **Step 6b Deployment Execution** | 48 | 62 | Receipt polling, immutable verification, state checks |
| **Step 9 Live Drill (DRILL-01)** | 73 | 135 | Baseline init + 5 transaction verification cycles |
| **Step 10 Fault-Injection Drill (DRILL-02)** | **0** | **135** | Pure local loopback fault injection (`127.0.0.1`) |
| **Total Public RPC Calls** | **135** | **135** | **100% accounted for with zero runaway load** |

---

## 4. Detection Latency & Invariant Performance

| Test / Event | Transaction Block | Detection Block | Block Latency | Time Latency (~250ms L2 blocks) | Result |
|---|---|---|---|---|---|
| **Mint `1000e18`** | 77144113 | 77144114 | **+1 block** | ~0.25 seconds | `HOLDS` (`drift=0`) |
| **Transfer + Burn `400e18`** | 77144712 / 77144716 | 77144717 | **+1 block** (post-burn) | ~0.25 seconds | `HOLDS` (`drift=0`) |
| **Unlogged Supply Violation** | 77146208 | 77146209 | **+1 block** | ~0.25 seconds | `VIOLATED` (`drift=+600e18`), 1 `CRITICAL` alert |
| **Unlogged Supply Restoration** | 77147706 | 77147707 | **+1 block** | ~0.25 seconds | `HOLDS` (`drift=0`), 1 `INFO` alert (`RESOLVED`) |

**Summary Metrics:**
- **Detection Latency:** Exact **1-block** latency on all single-event cycles.
- **Alert Deduplication:** `3` consecutive verify cycles during active violation yielded strictly `1` `INCIDENT_OPENED` alert (`0` duplicates).
- **False Positive Rate:** `0` false incidents opened across `5` normal transactions and restart cycles.
- **False Negative Rate:** `0` missed incidents; phantom supply drift detected immediately upon block inclusion.
- **Degraded State Safety:** `0` incidents falsely resolved during RPC timeouts, chain ID mismatches, pruned node responses, or alert sink delivery failures.

---

## 5. Offline Automated Test Verification Gates

1. **Task 01 Foundry Unit Tests (`test/GuardianHarnessToken.t.sol`):**
   - **Result:** `24/24` tests passing in Foundry `v1.10.1` (`libs = []`, inline `Vm` cheatcodes).
   - **Bytecode Inspection:** Bytecode runtime size `1,797` bytes (below `24,576` byte Spurious Dragon cap), `0` compiler warnings.
2. **Task 02 Guardian Core Test Suite (`tests/test_guardian_core.py`):**
   - **Result:** `20/20` unit tests passing in Python 3.13 standard library (`0.00` network dependencies, in-process ephemeral loopback servers).
   - **AST Verification:** All 9 repository Python files verified clean with `ast.parse`.
   - **Code Standards Compliance:** `0` `row.get(` violations, `0` SQL `SUM`/`TOTAL` violations, `0` third-party library imports.

---

## 6. Known Non-Blocking Caveats & Documented Edge Cases

The following minor edge cases are formally documented:
1. **Sink-less Verification vs. Stale Outbox Failures:**
   In `guardian/monitor.py`, `_run_verify_once` triggers `DEGRADED` status if `failed > 0` during the current cycle's `_flush`. If an operator runs subsequent `verify` passes **without configured sinks** (`--alert-jsonl` or `--webhook-url` omitted) while earlier failed outbox rows exist, `_flush` returns `(0, 0)` and does not escalate to `DEGRADED`. Running `flush-outbox` with configured sinks retries and delivers these rows cleanly.
2. **Public RPC Horizon on Arbitrum Nitro:**
   The public Zeeve endpoint enforces a 124-block (~31s) state pruning horizon on `eth_call(totalSupply, block)`. Historical backfills must be seeded via `--offline-init` with known baseline supplies, or run against the recommended production `private-node` profile (full archive state).
