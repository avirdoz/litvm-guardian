# LitVM Guardian Core — Live Demonstration & Verification Walkthrough

**Target Environment:** LitVM Testnet (Arbitrum Orbit / Nitro L2, `chainId = 4441`)  
**Monitored Token:** `GuardianHarnessToken` (`gHRN`, address `0x2858b504e7247d6e20a7829f5731ff9aaa2a5ed3`)  
**Deployment Block:** `76468461`  
**Deployer / Positive-Control Hook Controller:** `0x0D3890DF0De374CfB67F9b2878C8e4edbEe00C9F`  
**Core Implementation:** Python 3.13 Standard Library ONLY (zero third-party dependencies, zero web3, zero keys)  
**Code Repository Commit:** `45cee0baef0c21bc9612df766215fcc4e985acab`

---

## 1. Executive Summary & Architecture

LitVM Guardian is an independent, deterministic, read-only monitoring and incident-alerting system designed for LiteForge on LitVM (`chainId = 4441`). Abnormal supply events (unauthorized mints, phantom supply injections, state corruption) are translated into verified, provenance-rich, deduplicated alerts delivered through durable sinks (JSONL, HMAC-signed webhooks, Telegram).

Guardian establishes an uncompromised trust boundary:
- **Zero Signing Authority:** The monitor process has no private keys, signs no transactions, and holds no blockchain authority. It cannot be coerced into broadcasting transactions or modifying on-chain state.
- **Fail-Safe Categorization:** When network connections fail, RPC nodes return pruned state, or alerts fail to deliver, Guardian enters an explicit **`DEGRADED`** or **`INCOMPLETE`** state rather than remaining silent or falsely claiming health.
- **Strict Supply Invariant:**
  $$\text{Expected Supply} = S_{\text{baseline}} + \sum \text{Mints}_{>\text{baseline}} - \sum \text{Burns}_{>\text{baseline}}$$
  $$\text{Drift} = \text{Actual Supply}(\text{block } H) - \text{Expected Supply}$$
- **Arbitrary-Precision Arithmetic:** All token quantities live as raw base-10 strings in SQLite and are evaluated strictly in Python arbitrary-precision `int`, eliminating 64-bit integer overflow risks on `uint256` token supplies.

---

## 2. Controlled Positive-Control Harness (`gHRN`)

To validate Guardian on chain `4441` with positive and negative controls without financial risk, `GuardianHarnessToken` was deployed:
- **Contract Address:** `0x2858b504e7247d6e20a7829f5731ff9aaa2a5ed3`
- **Deployment Transaction:** `0x2f9561084889bb20aeeaf972795798616187d90a2f4e1c29eb935974299596f6`
- **Bytecode & Unit Tests:** 1,797 bytes runtime bytecode (`0` warnings, immutable addresses right-aligned), 24/24 offline unit tests passing in Foundry (`libs = []`).
- **Positive-Control Mutation Hook:** `setUnloggedSupply(uint256 newTotalSupply) external onlyController` allows authorized controller simulation of arbitrary supply drift without emitting `Transfer` events, enabling deterministic live testing of incident detection and resolution.

---

## 3. Live Healthy & Incident Drill Walkthrough (`DRILL-01`, Step 9)

Drill database: `./data/guardian.db`  
Baseline block: `77109498` (supply `0`)  
Alert sink: `./data/alerts.jsonl`

### Step 9.1: Baseline Initialization (`I1`)
```bash
python3 -m guardian --db ./data/guardian.db --profile public-zeeve-testnet init
python3 -m guardian --db ./data/guardian.db --profile public-zeeve-testnet --alert-jsonl ./data/alerts.jsonl verify
```
- **Result:** `status=HOLDS`, `drift=0`, `mints=0`, `burns=0`, `outbox_delivered=0`, alerts generated: `0`.

### Step 9.2: Authorized Supply Expansion (`mint`)
- Transaction: `0xed519937b39f8d6d944f2033c4dd72da74304a8f37e25bba035d30829523ee60` (block `77144113`, gas `68,745`).
- Deployer minted `1,000 gHRN` (`1000000000000000000000`).
- **Detection:** Detected at block `77144114` (+1 block latency).
- **Result:** `status=HOLDS`, `drift=0`, `expected_supply=1000e18`, `actual_supply=1000e18`, alerts: `0`.

### Step 9.3: Supply-Neutral Transfer & Authorized Supply Reduction (`burn`)
- Transfer: `0x30df9721f40a930ba0ea86cc0dca8560cad5389f284612dee3506d1831d98dc2` (block `77144712`, `250 gHRN` to `0xdEaD`).
- Burn: `0xd341a97443e98f9a0dff0018edb2c6ab84f6c9e89f85ca3d936759cd326f0c65` (block `77144716`, `400 gHRN` burned).
- **Detection:** Detected at block `77144717`.
- **Result:** `status=HOLDS`, `drift=0`, `expected_supply=600e18`, `actual_supply=600e18`, alerts: `0`.

### Step 9.4: Process Restart Catch-Up
- Fresh process launched against SQLite store at head `77145664`.
- **Result:** `status=HOLDS`, `new_events=0`, `drift=0`, idempotent cursor verification.

### Step 9.5: Positive-Control Fault Injection (`I2` Incident Opened)
- Transaction: `0x1bfab12a685f7c3b6137a88321f1847fa78b1e2313b4d7bba8fb3517bc1fa4ce` (block `77146208`, gas `26,774`).
- Controller invoked `setUnloggedSupply(1200e18)`, introducing an unlogged phantom drift of `+600 gHRN`.
- **Detection:** Detected at block `77146209` (+1 block latency).
- **Exit Code:** `1` (`VIOLATED`).
- **State Transition:** Incident `3fa64dd6b357cb260223b840ae784ae0` opened.
- **Alert Dispatch:** 1 `CRITICAL` `INCIDENT_OPENED` alert dispatched to `alerts.jsonl` with full cryptographic provenance.

### Step 9.6: Alert Deduplication Under Persistent Violation
- Two subsequent consecutive `verify` cycles executed while `VIOLATED` state persisted.
- **Result:** `status=VIOLATED`, `occurrences=3`. Zero duplicate alert lines written to outbox or sink.

### Step 9.7: Supply Restoration & Incident Resolution (`I3`)
- Transaction: `0xa9bd06dcedd66fcefc352f2613436daef839fbb0a9dffc1b129dbdb5064a4ee1` (block `77147706`, gas `26,774`).
- Controller invoked `setUnloggedSupply(600e18)`, returning actual supply to reconciliation parity.
- **Detection:** Detected at block `77147707` (+1 block latency).
- **Exit Code:** `0` (`HOLDS`).
- **State Transition:** Incident `3fa64dd6b357cb260223b840ae784ae0` transitioned to `RESOLVED` (`resolved_block=77147707`).
- **Alert Dispatch:** 1 `INFO` `INCIDENT_RESOLVED` alert dispatched. Total alerts in sink: strictly `2`.

---

## 4. Fault-Injection & Degraded State Drill (`DRILL-02`, Step 10)

Drill databases: `./data/guardian-{10a,10b,10c}.db` (isolated clones; source database SHA-256 untouched).

### Step 10.1: Unreachable RPC Transport Fault (10a)
- Monitor directed to closed local TCP port with `--timeout 2`.
- **Result:** Exit code `2`, `status=DEGRADED`, `degraded_reason=TRANSPORT`.
- Scan error logged (`phase=chain_id`, `error_kind=TRANSPORT`). Cursor preserved at `77147707`. Zero crash, zero false `HOLDS`.

### Step 10.2: Malformed / Pruned RPC Faults with Open Incident (10b)
- An active `VIOLATED` incident (`f1ceb9c93320a170f1bf6b8523995697`) was established.
- Three RPC faults were sequentially injected:
  1. `-32000` pruned trie node state on `eth_call(totalSupply)`: Exit `2`, `DEGRADED`, reason `RPC_ERROR`.
  2. Chain ID mismatch (`0x1` vs `4441`): Exit `2`, `DEGRADED`, reason `CHAIN_ID_MISMATCH`.
  3. Malformed empty hex result (`0x`): Exit `2`, `DEGRADED`, reason `EMPTY_RESULT`.
- **Critical Invariant:** In all cases, the active `OPEN` incident was **never falsely resolved** (`resolved_block=None`, occurrences remained 1).

### Step 10.3: Webhook Sink Failure, Escalation, & Retry Recovery (10c)
- Ephemeral webhook server returned HTTP `503 Service Unavailable`.
- Violation occurred: Exit `1` (`VIOLATED`), `degraded_reason=OUTBOX_DELIVERY_FAILED`, outbox row marked `FAILED` (`attempts=1`, `last_error='http 503'`).
- Supply restored while webhook still returned `503`: On-chain invariant `HOLDS`, but monitor exited with code `2` (**`DEGRADED`**) due to pending failed alert delivery.
- Webhook transitioned to HTTP `200`: Running `flush-outbox` delivered both alerts (`attempts=3` and `attempts=2`), verified HMAC-SHA256 signatures (`5/5` valid), and maintained crash-recovery deduplication (strictly `2` JSONL lines).
- Replay verification: Running `flush-outbox` again delivered `0` rows and triggered `0` duplicate webhook requests.

---

## 5. How to Run the Demonstration

### 5.1 Run the Full Offline Verification Suite
```bash
# Run Task 01 Foundry test suite (24 tests)
forge test -vv

# Run Task 02 Core Monitor unit test suite (20 tests, zero external network)
python3 -m unittest discover -s tests -p "test_*.py" -v
```

### 5.2 Generate an On-Chain Report
```bash
python3 -m guardian \
  --db ./data/guardian.db \
  --profile public-zeeve-testnet \
  report --json
```
Example output:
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
