# Design: typed decision layer, Jev evaluation, run reconciliation (v2)

Status: v2 2026-12-05, author Claude (lead). v1 was critiqued by Codex through the orchestrator
(obj-d0f715c2f8, `docs/reviews/design-decision-layer-critique.md`, verdict APPROVE WITH CHANGES); resolutions are in
`docs/reviews/design-decision-layer-resolution.md`. Scope: solana-quant-lab only, built through the existing
orchestrator without changing its architecture, protocol or Git history. Research only: no wallet, no signing, no
live orders (brief hard rules).

## 1. Gap analysis against the requested improvements

Controller (agent-orchestrator) claims are from its `docs/architecture.md` and `src/orchestrator/store.py`, read by
the lead; the critique could not verify them from the lab checkout.

| # | Requested improvement | Current coverage (evidence) | Gap | Action |
|---|---|---|---|---|
| 1 | Provider-independent typed decision interface | Controller: typed contract/verdict schemas and an adapter interface. Lab: `screen()` returns a frozen `Verdict` (`screening/engine.py:18-30,64-67`); no interchangeable decision backends. | Missing in lab. | `solana_quant.decision` (s3). |
| 2 | Valid action choices generated from runtime state | Replay already applies deterministic entry checks: daily risk guard, cash with reservations, entry snapshot, pending orders (`evaluation/replay_runner.py:277-320`). No explicit option set. | Typed option generator missing; existing checks must be preserved. | s4. |
| 3 | Read-only bridge to the research engine | Point-in-time reads exist (`features/state.py:60-79`). No backend-facing request builder. `Ledger` cannot serve as a reader: its constructor runs DDL and `BEGIN IMMEDIATE` (`simulator/ledger.py:120-138`). | Missing. | s5 (no ledger reads in v1). |
| 4 | Separate research, classification, execution simulation, verification | Separate packages (`docs/design.md:32-52`). Metrics read the ledger's private connection (`evaluation/metrics.py:33-49`). | Package split adequate; verification read path needed. | s7 adds a SELECT-only reader. |
| 5 | Evaluate Jev vs deterministic rules, conventional classifiers, model-based routing | Strategy comparisons, ablations and sensitivity exist (`evaluation/compare.py:68-82`); no labelled benchmark for decision backends. | Missing. | s6. |
| 6 | Accuracy, calibration, latency, cost, unnecessary escalations, false approvals | Lab: trade and execution metrics incl. fees, rejects, modelled latency (`evaluation/metrics.py:80-91`). Controller: per-call duration, tokens, reported cost, review verdicts (`store.py` tables `calls`, `verdicts`). No decision labels anywhere. | Decision metrics missing. | s6. |
| 7 | Model decisions never override hard constraints | Lab entry is deterministic; controller gates never read model confidence. | Needed once models decide. | Admission boundary s4. |
| 8 | Reconcile every reported simulated position and execution with ledger evidence | `Ledger.reconcile()` checks final cash and quantities against fills at replay end (`replay_runner.py:374`, `ledger.py:217-254`). Not checked: settlement/entry records vs fills, fees, cost basis, realized PnL, residuals, compare rows. Settlement records omit fee and fill id (`replay_runner.py:267-275`). | Partial. | s7. |
| 9 | Recurring failures become regression tests | Audit F1-F2, key sentinels, short accounts are tested (`tests/unit/test_metrics.py:59`, `test_helius_rpc.py:175-200`, `test_helius_holders.py:323`). | Two new live failures: version-1 transactions (pinned in 8e AC1) and multi-instruction pump transactions skipped (8e fix, AC3). | s8. |
| 10 | Preserve protocol, architecture, history | Every milestone goes through `orchestrator submit`, review, human approval, `--no-ff` merge. | None. | Constraint. |

## 2. Requirements and non-goals
- R1 one typed request/response for every backend. R2 options derived from trusted point-in-time state. R3 a single
  admission boundary enforces hard constraints; backends cannot bypass it. R4 offline deterministic tests. R5 Jev
  is opt-in: everything, including the full evaluation, runs without `TYPESAFE_API_KEY`, and a present key is never
  used unless enabled. R6 metrics per backend on identical requests with a purged, mint-grouped chronological split.
  R7 every reported fill, position, fee and cash figure reconciles with the ledger.
- Non-goals (v1): model-driven exits (exits stay with the deterministic watcher); live trading; Jev in the
  controller's control path; new dependencies.

## 3. Decision interface (`decision/types.py`)
`Option(name, description)`; `DecisionRequest(question, mint, as_of, state, options, default, request_hash)`;
`Decision(choice, probabilities, backend, model_version, status, attempts, latency_s, input_tokens, cost_usd,
detail)`; `Backend` protocol with `decide(request) -> Decision`. `status` is one of ok, abstain, error. A backend
must not raise for provider failures; it returns `status="error"`. `request_hash` is sha256 of the canonical JSON of
(question, mint, as_of, state, option names).

## 4. Options and the admission boundary (`decision/actions.py`, `decision/admission.py`)
- v1 has one question, `entry.v1`, with options {enter, skip}; default skip.
- `entry_options(trusted)` derives options from a frozen `EntryContext` built by replay code, never by a backend:
  "enter" is offered only if the mint is not held or pending, the daily risk guard allows entry, cash minus
  reservations covers the ticket, the entry snapshot is valid (`_entry_snapshot`), and every hard gate passes. Hard
  gates: `mint_authority_revoked`, `freeze_authority_revoked`, fresh positive `liquidity_usd`, plus every gate of the
  frozen strategy config when evaluating that strategy as a rules baseline. Missing or invalid gate results, or a
  missing config, remove "enter" (fail closed).
- `admit(decision, context)` is the only function that turns a decision into an `Order`. It recomputes options from
  `context` (ignoring the request's options), maps any status other than ok, any invalid probability vector (not
  finite, not summing to 1 within 1e-6, keys not equal to options), or a choice not in the recomputed options to
  the default, and logs the reason. Immediate and delayed buys both go through it; reservation happens there, as
  today. Settlement keeps today's semantics: the daily guard is checked when the order is placed (an order already
  sent before a halt still settles); the entry snapshot is rechecked at fill time as today.
- Watcher exits keep absolute priority and are untouched.

## 5. Read-only bridge (`decision/bridge.py`)
- `entry_request(market_state, mint, t, context, features) -> DecisionRequest`. Input is an already materialized
  `MarketState` and the frozen `EntryContext`; the bridge copies only an allow-list of feature values with
  missing/stale reasons and the screening gate results. It performs no I/O and has no ledger access in v1.
- For evaluation, requests use a fixed reference context (empty portfolio, full cash, guard clear), so portfolio
  constraints never differ between backends.

## 6. Evaluation (`evaluation/decisions.py`, CLI `evaluate-decisions`)
- Requests: for each mint, holder-snapshot known_times with token age >= 10 min, thinned online to at most one per
  5 minutes (first eligible time, then next eligible time >= previous + 5 min; ties by replay order). Requests are
  built only from data known at as_of.
- Label (primary): isolated counterfactual paper trade per request: buy 25 units at as_of + configured latency using
  the existing simulator and execution config; exits by `bramo-v1-exits` watcher rules on later events; maximum
  horizon 6 h, at which an exit at the last valid snapshot is attempted. Label = sign of net PnL after fees and
  impact (breakeven counts as negative). No-fill entry -> request ineligible. Residual not sellable at horizon ->
  valued at 0 (conservative). Data ending before exit or horizon -> right-censored and ineligible. Rates of
  ineligible, censored and residual cases are reported per split. Fees, impact and freshness come from frozen
  configs, never fitted.
- Secondary label (sensitivity): sign of executable net return at fixed horizons 30 min and 2 h.
- Split: mints ordered by first request time; cutoff at the 60th percentile. Train = mints whose every label
  availability time (exit or horizon) is before the first test request; others before the cutoff are purged
  (count reported). The logistic model and any threshold are fitted on train only.
- Backends on identical test requests: rules (each frozen strategy: enter iff all gates pass), logistic (stdlib, L2,
  fixed iterations and seed, features = allow-listed numeric fields with missing indicators), Jev (opt-in), router
  (rules decide; when rules abstain because of missing advisory data, Jev decides; opt-in with Jev), LLM baseline
  (`claude -p` with a JSON schema; opt-in, capped, separate approval).
- Primary, pre-registered comparison: paired difference in mean policy value per eligible test request (net PnL of
  the counterfactual trade if the backend enters, 0 if it skips), each backend versus `bramo-v1-nowallets` rules.
  Uncertainty: block bootstrap over 30-minute cohorts of mints (by first request time), 1,000 resamples, seed 0;
  with fewer than 10 test blocks, results are descriptive only.
- Reported per backend: counts of requests, eligible, enter, skip; accuracy and balanced accuracy on eligible
  requests; false approvals as both P(label negative | enter) and P(enter | label negative) with denominators;
  Brier score and log loss (probabilistic backends); reliability table with 5 bins and counts; latency p50/p95 per
  attempt and total including retries; input tokens and cost; fallback counts by reason; avoidable abstentions
  (abstain or error on an eligible request where the backend produced no usable choice).
- Live Jev lane: enabled with `--enable-jev` and `--jev-max-calls N`. Key read from `TYPESAFE_API_KEY` at
  call time, sent only in the Authorization header to `https://api.typesafe.ai/v1/systemone`; redirects refused;
  errors and archives redacted. Model pinned `jev-1.14.0`; request built from the bridge state and the options as
  Choice criteria. Every attempt is archived (request hash, model version, parsed answer, usage, latency, status),
  never the key; scoring re-runs offline with `--jev-archive FILE`. Retries: 429/529 with Retry-After or exponential backoff,
  at most 2, within a per-call deadline of 30 s; cost = reported input tokens x $0.042 per million summed over all
  attempts, unknown usage counted separately. Response validation: answer present, probabilities finite and
  normalized over exactly the options; otherwise status error.

## 7. Run reconciliation (`evaluation/reconcile.py`, CLI `verify-run`)
- Log schema change: entry and settlement execution records gain `fill_id` and `fee` (exact ledger decimals as
  strings) next to the existing display fields; decision-log schema version increments; golden files are updated in
  the same change.
- Checks: every fill-bearing record joins exactly one ledger fill by fill id with equal side, qty, price and fee;
  every ledger fill is referenced exactly once; no-fill, rejected and blocked records reference no fill; no pending
  orders remain at the end, otherwise the run is reported incomplete; replaying fills in order never gives negative
  cash or quantity; cash, per-mint quantity, fees, cost basis and realized PnL recomputed from fills equal the ledger
  and the summary, residual positions included; displayed values equal the exact values under the report rounding
  policy; each compare row matches its child run's summary and manifest.
- Reader: SELECT-only SQLite connection via `file:...?mode=ro` URI in one read transaction, on a finished run (no
  concurrent writer). Missing file, read-only directory and WAL sidecar cases are tested.
- Runs automatically at the end of `replay` and `compare`; any violation fails the command.

## 8. Regression tests for recurring failures
- `maxSupportedTransactionVersion: 1` in getTransaction bodies (8e AC1).
- Creation and migration transactions with extra pump instructions (8e fix AC3).
- Short bonding-curve accounts (8d, existing).

## 9. Out of scope
- Labelling controller review verdicts as false approvals: no ground truth per objective; tracked manually.
- Jev or any model in controller routing: controller decisions are deterministic by design.
- Model-driven exits: deferred until entry results justify them.

## 10. Milestones (orchestrator objectives; Codex builds, Claude reviews)
- 9a: types, options, admission boundary wired into both replay buy paths, rules backend, bridge; replay output
  unchanged when the rules backend is used (golden files byte-identical).
- 9b: counterfactual labels, purged split, logistic backend, metrics, block bootstrap, `evaluate-decisions` (keyless).
- 9c: Jev backend and router, opt-in, with archive and offline re-scoring; fake transport tests only.
- 9d: reconciliation (s7) with the log schema change.
- 9e (optional, separate approval): LLM baseline backend.
