# LitVM Guardian — Technical Brief, Ecosystem Architecture, & Grant Proposal
### Independent Real-Time Supply-Invariant Monitoring & Exploit Detection for LitVM / LiteForge

**Target Program:** LitVM Builders Program (Incentivized Testnet & Ecosystem Grant)  
**Track / Category:** Infrastructure / Tooling & DeFi Security  
**Network / Stack:** LitVM Testnet (`chainId = 4441`, Arbitrum Orbit / Nitro L2 Stack powered by zkLTC)  
**Contract Verification:** `GuardianHarnessToken` (`gHRN`) deployed at `0x2858b504e7247d6e20a7829f5731ff9aaa2a5ed3` (Block `76468461`)  
**Core Implementation:** Python 3.13 Standard Library (Zero Third-Party Dependencies, Zero Signer Honeypots) + Solidity 0.8.28  
**Repository State:** Code frozen @ `45cee0baef0c21bc9612df766215fcc4e985acab`

---

## 1. Executive Summary

DeFi protocols built on high-throughput Layer 2 environments like LitVM operate with unprecedented execution speeds. While Arbitrum Nitro technology yields ~250ms block times and sub-cent transaction fees, it also fundamentally accelerates exploit vectors: an unlogged supply inflation, malicious mint, or compromised bridge can drain protocol collateral before human operators can detect anomalies through manual dashboard inspection.

Existing monitoring solutions often introduce substantial security risks:
- They require privileged signer keys or automated execution permissions, creating high-value honeypots.
- They rely on heavy third-party framework stacks that suffer from silent failures, dependency bloat, and unhandled network timeouts.
- They report network connection drops or pruned RPC responses as "healthy" silence.

**LitVM Guardian** solves these fundamental challenges. Developed under a strict read-only security boundary, Guardian delivers **independent, deterministic, real-time supply reconciliation and incident alerting** with zero private key exposure, zero third-party dependencies, and zero silent failures.

Guardian has already been deployed, tested, and validated live on the LitVM Testnet (Chain `4441`), proving 1-block detection latency (~250ms), micro-gas expenditure (`0.0000065 zkLTC` total across 6 transactions), and 100% test pass rates across Foundry (`24/24`) and Python (`20/20`) test suites.

---

## 2. Core Technical Architecture & Invariants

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

### 2.1 The Mathematical Supply Invariant
For any monitored token asset initialized with baseline $(B_0, S_{\text{baseline}})$:
$$\text{Expected Supply} = S_{\text{baseline}} + \sum_{b > B_0} \text{Mints}(b) - \sum_{b > B_0} \text{Burns}(b)$$
$$\text{Drift} = \text{TotalSupply}(H) - \text{Expected Supply}$$

1. **Supply-Neutral Transfers:** Any `Transfer(from, to, amount)` where both `from != 0x0` and `to != 0x0` is classified as supply-neutral and strictly leaves $\text{Expected Supply}$ unchanged.
2. **Pre-Baseline Boundary:** Any event occurring at or before baseline block $B_0$ is segregated into historical telemetry and never alters expected supply.
3. **Arbitrary-Precision Arithmetic:** Standard 64-bit SQL integer types overflow on 256-bit token supplies. Guardian stores all supplies, transfers, and balances as raw base-10 strings in SQLite, performing all mathematical reconciliation strictly in Python arbitrary-precision `int`.

### 2.2 The Deterministic 4-State Machine
Guardian evaluates health into four mutually exclusive operational states:

| State | CLI Exit | Evaluation Condition | Incident Behavior |
|---|---|---|---|
| **`HOLDS`** | `0` | Chain ID verified, actual supply read at block $H$, cursor synchronized to $H$, drift $\equiv 0$, outbox delivery healthy. | Resolves any existing `OPEN` incident (`I3`); otherwise idle. |
| **`VIOLATED`** | `1` | Chain ID verified, actual supply read at block $H$, cursor synchronized to $H$, drift $\neq 0$. | Enqueues `INCIDENT_OPENED` `CRITICAL` alert (`I2`); deduplicates subsequent checks. |
| **`DEGRADED`** | `2` | Transport timeout, HTTP failure, RPC error (e.g. `-32000` pruned trie node), chain ID mismatch, malformed payload, or alert sink delivery failure. | **Never opens or resolves incidents.** Preserves existing `OPEN` incident state. |
| **`INCOMPLETE`** | `3` | Scan bounded by `--max-chunks` before reaching target head $H$. | **Never opens or resolves incidents.** Indicates partial progression. |

---

## 3. Proven Verification & Testnet Metrics

Guardian has been rigorously validated across simulated unit suites and live Arbitrum Nitro L2 execution:

- **Zero Signing Honeypot:** Guardian holds no blockchain signing authority. All on-chain transactions during the validation drill were executed by an isolated human deployer runtime.
- **Micro-Cost Footprint:** Over 6 live testnet transactions (contract deployment + mint + transfer + burn + 2 unlogged supply injections), total testnet gas consumed was **`651,294` gas**, costing **`6,512,940,000,000` wei** (**`0.000006512940` zkLTC**, or under `$0.001` USD).
- **Exact Detection Latency:** Measured block latency from transaction inclusion to detection was consistently **+1 block** (~0.25 seconds).
- **100% RPC Budget Discipline:** Exactly **135** public RPC calls were executed across the entire development and live drill lifecycle. Zero runaway polling loops.
- **Rigorous Independent Security Audits:** Independent security audits confirmed zero SQL injection vulnerabilities, zero SQLite `.get()` flaws, and zero parity discrepancies.

---

## 4. Product Tiers for LitVM Ecosystem

### Tier 1: Open-Source Self-Hosted Monitor (Available Immediately)
- Available to all LitVM builders deploying tokens or protocols during the testnet.
- Run as a local daemon or sidecar (`systemd` / Docker).
- Zero external dependencies; uses SQLite + local config.
- Emits real-time alerts to the team's Telegram channel or Discord webhook.

### Tier 2: LitVM Ecosystem Sentinel & Status Portal (Phase 2 Funded Scope)
- Managed, highly available public infrastructure operated for the LitVM ecosystem.
- Connected directly to a dedicated private LitVM archive node (solving the public Zeeve 124-block pruning limit).
- Continuous monitoring and public health dashboard for primary ecosystem primitives (FnUSD, wzkLTC, TroveManager).
- Public Proof-of-Reserve / Health status page for the community.

---

## 5. Phase 2 Funded Roadmap (Post-Grant Objectives)

With the core detection engine and proof-of-concept completely proven on LitVM Testnet, Phase 2 focuses on deploying Guardian as a high-availability, multi-asset security infrastructure service for the LiteForge ecosystem:

```
[ Phase 1: Core Engine (COMPLETED) ]
  ├── Positive-Control Harness (gHRN) Deployed on LitVM (0x2858b5...)
  ├── Stdlib Monitor, Atomic SQLite Store, Durable Outbox
  ├── Live Healthy + Incident + Dedup Drill Sealed (DRILL-01)
  └── Fault-Injection & DEGRADED Drill Sealed (DRILL-02)
                                 │
                                 ▼
[ Phase 2: Production Hosted Service & Protocol Integration (FUNDED ROADMAP) ]
  ├── Milestone 2.1: Private LitVM Full/Archive Node Operation
  ├── Milestone 2.2: Multi-Protocol Asset Detectors (FnUSD, wzkLTC, TroveManager)
  ├── Milestone 2.3: Production Hosted Infrastructure (systemd / Hardened Container)
  └── Milestone 2.4: Operator Dashboard & Redundant Sink Network
```

### Milestone 2.1: Dedicated Private LitVM Node Deployment
- **Objective:** Eliminate reliance on public RPC rate limits and 124-block pruning windows.
- **Implementation:** Deploy an operator-controlled, private LitVM Arbitrum Orbit full/archive node.
- **Benefits:** Enables continuous 10,000-block log scans, pinned historical state reconciliation, and sub-100ms detection latencies.

### Milestone 2.2: Multi-Protocol DeFi Detectors
Expand beyond simple ERC-20 supply invariant monitoring to encompass complex LiteForge protocol contracts:
1. **FnUSD Stablecoin Invariant:** Reconcile total circulating FnUSD against active Trove debt positions and stability pool deposits.
2. **wzkLTC Collateral Reconciliation:** Monitor wrapped zkLTC token reserves against underlying bridge and custodial balances.
3. **TroveManager & Collateralization Monitoring:** Detect Trove under-collateralization events and verify liquidation trigger invariants in real time.
4. **Oracle Integrity & Staleness Monitoring:** Flag diverging price feeds and frozen oracle updates before liquidations become impaired.

### Milestone 2.3: Production Hardened Service Packaging
- **Containerization & Service Daemon:** Build lightweight, minimal-footprint OCI containers and `systemd` service configurations with automated health checks, restart backoffs, and memory cgroups.
- **Fail-Safe Monitoring:** Implement heartbeat monitors ("dead man's switch") alerting operators if the Guardian process itself experiences host-level hardware or OS failures.

### Milestone 2.4: Redundant Alerting & Ecosystem Dashboard
- **Multi-Channel Alert Dispatch:** Integrate production PagerDuty, Discord, Telegram, and authenticated webhook endpoints with automated retry backoffs and deduplication.
- **Public Proof-of-Reserve / Health Status Page:** Provide a read-only, cryptographic status interface allowing LiteForge users and LPs to independently verify invariant health.

---

## 6. Conclusion & Grant Request

LitVM Guardian proves that mission-critical DeFi security monitoring does not require complex, risk-prone architectures. By adhering to strict read-only design principles, standard library implementations, and formal degraded-state accounting, Guardian delivers unmatched reliability.

We invite the LitVM Builders Program and Ecosystem Grant Committee to review the sealed receipts, verbatim command logs, and live drill artifacts in `DEMO.md` and `RESULTS.md`, and to partner with us in funding the Phase 2 production rollout to safeguard LitVM.
