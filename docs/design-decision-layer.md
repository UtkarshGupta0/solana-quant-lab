# Design: typed decision layer, Jev evaluation, run reconciliation (draft for cross-model critique)

Status: draft 2026-12-05, author Claude (lead). To be critiqued by Codex through the orchestrator before any code.
Scope: solana-quant-lab only, built through the existing orchestrator (agent-orchestrator) without changing its
architecture, protocol or Git history. Research only: no wallet, no signing, no live orders (brief hard rules).

## 1. Gap analysis against the requested improvements

| # | Requested improvement | Current coverage (evidence) | Gap | Action |
|---|---|---|---|---|
| 1 | Provider-independent typed decision interface | Orchestrator: typed contract/verdict schemas, adapter interface (`agent-orchestrator/docs/architecture.md` s2). Lab: `screening.screen()` returns a typed `Verdict`, but there is no interface for interchangeable decision backends. | Lab has no backend-agnostic decision type. | Build `solana_quant.decision` (s3). |
| 2 | Valid action choices generated from runtime state | None in the lab; options are implicit (screen pass means enter). | Missing. | `decision.actions` (s4). |
| 3 | Read-only bridge to the research engine | Orchestrator runs lab checks read-only in a sandbox; no typed read path from lab state to a decision backend. | Missing. | `decision.bridge` (s5). |
| 4 | Separate research, classification, execution simulation, verification | Already separate packages: `collect`/`data` (research data), `screening` (classification), `simulator` (execution), `evaluation` (verification). | Adequate. | None; new code respects the split. |
| 5 | Evaluate Jev vs deterministic rules, conventional classifier, model-based routing | None. | Missing. | `evaluation.decisions` (s6). |
| 6 | Accuracy, calibration, latency, cost, unnecessary escalations, false approvals | Orchestrator `calls` table stores duration, tokens, reported cost; `verdicts` table stores review verdicts. No ground-truth labels, so no accuracy there. Lab: none. | Missing in lab; orchestrator lacks labels (out of scope, see s9). | Metrics in s6. |
| 7 | Model decisions never override hard constraints | Orchestrator: "Gates never read model confidence" (architecture s6). Lab: no model decisions yet. | Must hold for new backends. | Guard in s4. |
| 8 | Reconcile every reported simulated position/execution with ledger evidence | `Ledger.reconcile()` checks stored cash and quantities against the fill tally and runs at replay end (`replay_runner.py` ~l.374). The decision log's `settlement` records and the reported metrics are not cross-checked against ledger fills. | Partial. | `evaluation.reconcile` (s7). |
| 9 | Recurring failures become regression tests | Most past defects have tests (audit F1-F3, key-leak sentinels, scope). | Two uncovered recurrences (s8). | Add tests. |
| 10 | Preserve Claude-Codex protocol, architecture, Git history | All work goes through `orchestrator submit`, branch workflow, human approval, `--no-ff` merges. | None. | Constraint on every milestone. |

## 2. Requirements and non-goals
- Requirements: R1 one typed request/response for every backend; R2 options computed from point-in-time state; R3
  hard constraints applied before and after every backend; R4 offline deterministic tests; R5 Jev optional: the
  lab and every test work without `TYPESAFE_API_KEY`; R6 metrics reported per backend on the same decision points
  with a time- and mint-grouped split; R7 every run's reported fills, positions and cash reconcile with the ledger.
- Non-goals: live trading or signing; Jev in the orchestrator's control path (its gates stay deterministic); tuning
  thresholds on the test block; new dependencies (stdlib only, `pyproject.toml` unchanged).

## 3. Decision interface (`src/solana_quant/decision/types.py`)
```python
@dataclass(frozen=True)
class Option:            # one valid action
    name: str            # e.g. "enter", "skip", "hold", "exit_all"
    description: str

@dataclass(frozen=True)
class DecisionRequest:
    question: str                  # stable id, e.g. "entry.v1"
    mint: str
    as_of: datetime                # point in time; state contains nothing known after it
    state: Mapping[str, object]    # JSON-safe features from the bridge
    options: tuple[Option, ...]    # produced by decision.actions, never by a backend
    default: str                   # safe option used when a backend fails or is rejected

@dataclass(frozen=True)
class Decision:
    choice: str                         # always one of request.options
    probabilities: Mapping[str, float]  # per option, sums to 1 (rules backend: 0/1)
    backend: str                        # "rules", "logistic", "jev", "llm"
    model_version: str | None
    latency_s: float
    input_tokens: int | None
    cost_usd: float | None
    status: Literal["ok", "fallback", "guard_rejected", "error"]
    detail: str | None

class Backend(Protocol):
    name: str
    def decide(self, request: DecisionRequest) -> Decision: ...
```
Backends never see or return anything outside `request.options`; `decide()` returns a `Decision` with
`status="error"` instead of raising for provider failures.

## 4. Action generation and hard-constraint guard (`decision/actions.py`, `decision/guard.py`)
- Entry question options: start from {"enter", "skip"}; remove "enter" when any hard constraint fails: open
  positions >= max_open, daily realized-loss halt active, cash < ticket, data stale or missing for a required
  field, or a hard screening gate fails. Hard gates (config list, default): `mint_authority_revoked`,
  `freeze_authority_revoked`. All other gates are advisory inputs to backends, and their pass/fail is in `state`.
- Position question options: {"hold"} plus "exit_all" when a position exists; staged exits remain the watcher's
  deterministic rules (watcher exit rules are hard constraints and fire regardless of any backend).
- Guard: `guarded_decide(backend, request)` calls the backend, then checks `choice in options`; otherwise returns
  `request.default` with `status="guard_rejected"`. The simulator only ever receives guarded decisions. Default
  is always the conservative option ("skip", "hold").

## 5. Read-only bridge (`decision/bridge.py`)
- `entry_request(market_state, mint, t, portfolio, config) -> DecisionRequest`: reads features through
  `MarketState.require` (point-in-time, `Missing`/`Stale` preserved as null plus a reason), the screening verdict,
  and portfolio counters. Ledger access opens SQLite with `file:...?mode=ro` URI. The bridge has no method that
  writes, places orders or calls a network.
- The orchestrator can run the evaluation as a read-only manifest check or routine; no orchestrator code change.

## 6. Evaluation (`evaluation/decisions.py`, CLI `evaluate-decisions`)
- Decision points: for each mint, its holder-snapshot times with token age >= 10 min, thinned to at most one per
  5 minutes; frozen before results are seen.
- Label: the net-of-cost PnL sign of a fixed paper trade entered at that point (ticket 25 units, `bramo-v1-exits`
  rules, configured fee and price impact, existing simulator), so the label uses only simulator outputs after t.
- Split: chronological by first decision time per mint; first 60% of mints train, last 40% test. All decision points
  of a mint stay in one split. Logistic regression (stdlib, L2, fixed iterations) is fitted on train only.
- Backends compared on identical test requests: rules (bramo-v1, bramo-v1-nowallets, st1ne-v1), logistic, Jev
  (`jev-1.14.0` pinned; Choice question with the same options; run only if the key is present), and an LLM baseline
  through `claude -p` with a JSON schema (optional, capped at 200 calls, needs owner approval for spend).
- Metrics per backend: accuracy, balanced accuracy, precision of "enter" (false approval rate = share of "enter"
  decisions with negative label), Brier score, log loss, 10-bin reliability table and ECE, latency p50/p95, total
  input tokens and cost, fallback and guard-rejection counts, and "unnecessary escalations" = decisions that fell
  back to the default although the backend's top option equalled the label. Uncertainty: bootstrap over mints
  (1,000 resamples, fixed seed) for every metric.
- Jev request: `{"model": "jev-1.14.0", "state": <bridge state>, "questions": {"entry": {"type": "choice",
  "instructions": ..., "criteria": {option.name: option.description, ...}}}}` to
  `https://api.typesafe.ai/v1/systemone`, Bearer key from `TYPESAFE_API_KEY` (same key handling rules as Helius:
  never logged, never in URLs or files). Response `answers.entry.probabilities` maps to `Decision.probabilities`;
  `usage.input_tokens` x $0.042/Mtok gives cost. 429/529 retry with backoff, then `status="error"`.

## 7. Run reconciliation (`evaluation/reconcile.py`, CLI `verify-run`)
For a replay output directory: every `settlement` record in the decision log matches exactly one ledger fill
(mint, side, qty, price, fee); every fill has exactly one settlement record; final cash and per-mint quantities in
the run summary equal the ledger tallies; `Ledger.reconcile()` returns no violations. Runs automatically at the end of
`replay` and `compare`; any mismatch fails the command. Ledger opened read-only.

## 8. Recurring failures to pin with regression tests
- Version-1 transactions need `maxSupportedTransactionVersion: 1` (failed live on 2026-12-05): request-body test in
  the pump feed (8e AC1).
- Bonding-curve accounts shorter than the current layout (fields appended by upgrades): already tested in 8d; keep.
- Objective paths outside the manifest `allowed_paths` (obj-7f blocked): orchestrator already blocks at contract
  freeze; a lab-side test that the manifest scope matches the documented scope is not useful; no action.

## 9. Out of scope, with reasons
- Labelling orchestrator review verdicts as false approvals needs ground truth per objective (post-merge defects);
  record manually in the audit log instead of building a classifier.
- Using Jev for orchestrator routing: the orchestrator's control decisions are deterministic by design (ADR 0001).

## 10. Milestones (each one orchestrator objective, Codex builder, Claude reviewer)
- 9a: decision types, actions, guard, rules backend, bridge; tests with fake state.
- 9b: logistic backend and evaluation harness with metrics and bootstrap; offline fixtures.
- 9c: Jev backend (fake transport tests; live only with key).
- 9d: run reconciliation and its wiring into replay/compare.
- 9e (optional, approval needed): LLM baseline backend.

## 11. Open questions for the critique
1. Is the label (fixed paper trade outcome) leakage-free and adequate, or should the label be forward return at
   fixed horizons?
2. Are the hard-gate defaults right, or should liquidity and top-10 also be hard?
3. Is "unnecessary escalation" defined usefully here?
4. Is 60/40 by mint with about 170 mints enough to say anything, given heavy autocorrelation?
