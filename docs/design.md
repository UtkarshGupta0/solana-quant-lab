# Design (milestone 1b, thin)

Status: draft, awaiting critique by the non-author model (brief §3). Date: 2026-12-04.

Inputs: `docs/brief.md` (**brief**), `docs/source-audit.md` (**source audit**),
`docs/decisions/0001-original-implementation.md` (**ADR 0001**) and `docs/sources/*.md`. Any claim about sources,
upstream code, data availability or results that these inputs do not support is marked **unverified**.

This document fixes scope, module boundaries, core data contracts and runtime safety rules. The other
documents listed in brief §4 (data dictionary, methodology, runbook, risk and limitations) are separate work. The
acceptance matrix is in brief §13 and is not repeated here.

## 1. Goal

Test whether the screening and risk-monitoring hypotheses in the sources show a reproducible, net-of-cost edge
on Solana. Use public read-only data, historical replay and simulated execution only (brief §1). A convincing
negative result counts as a successful outcome (brief §1). The implementation is original; no PumpGrok code,
prompts or skill text is reused (ADR 0001).

## 2. Non-goals

- **No wallet.** The system does not create, connect, fund, request access to or store a wallet or key (brief §1).
- **No signing.** No code path signs a transaction or message (brief §1, §10).
- **No transaction sending.** No code path broadcasts or submits a transaction (brief §10).
- **No live orders.** All orders and fills are simulated. A paper strategy is never promoted to live execution
  (brief §1, §11).
- **No paid data.** Only free public data is used. If a source needs sign-in or payment, we do not buy access; we
  use the fixture/replay path instead (brief §3 step 7).
- **No LLM in the decision or simulation path.** Discovery, screening, strategy, simulation, watcher and ledger
  are deterministic code. No LLM opinion can override a hard rule (brief §2, §4, §9).

## 3. Modules

One line per module from brief §4. Every path is under `src/solana_quant/`. Today only `__init__.py` and
`cli.py` exist; these directories are created by the milestones that implement them (brief §10).

| Module | Responsibility (brief §4) | Package path |
|---|---|---|
| Ingestion | Provider adapters, common event format, immutable raw records, schema validation, timestamp provenance | `src/solana_quant/data/` |
| Market state | Per-mint/pool state, observation validity, feature derivation, dedup, event ordering, stale-data handling | `src/solana_quant/features/` |
| Discovery | Filter the universe, enforce age and data availability, emit bounded candidate batches | `src/solana_quant/discovery/` |
| Screening | Deterministic safety, concentration, wallet-activity and momentum gates (optional social evidence) | `src/solana_quant/screening/` |
| Decision | Typed entry requests, deterministic rules backend and simulated order admission | `src/solana_quant/decision/` |
| Strategy | Versioned strategy specs, strict vetoes, position/risk constraints, reason codes | `src/solana_quant/strategies/` |
| Simulator | Executable quote model, fees, impact, slippage, latency, capacity, failed/partial fills, order lifecycle, ledger | `src/solana_quant/simulator/` |
| Watcher | Monitor simulated holds: protective, partial, trailing and time exits; stale inputs; health problems | `src/solana_quant/watcher/` |
| Evaluation | Historical replay, forward simulation, benchmarks, walk-forward, ablation, sensitivity, metrics, reports | `src/solana_quant/evaluation/` |
| Control | Healthchecks, pause/resume, event-triggered monitoring, audit logs, config revisions, operating budgets | `src/solana_quant/control/` |

Mapping notes: `data/`, `features/`, `screening/`, `strategies/`, `simulator/` and `evaluation/` follow the brief
§4 suggested layout. `discovery/`, `watcher/` and `control/` are added because that layout has no directory for
them. The layout's `events/`, `risk/` and `reports/` directories are not separate modules here. The event schema
lives in `data/`, the risk constraints in `strategies/`, and report rendering in `evaluation/`. They can be split
out later if a module grows too large.

## 4. Data contracts

**Event record.** Every ingested observation becomes one immutable event record. It is never edited in place;
a correction is a new record (brief §5). Required fields:

| Field | Meaning |
|---|---|
| `event_time` | UTC timestamp of when the event happened in the market (source/event timestamp); always a timestamp, never a slot number |
| `known_time` | UTC timestamp of when this system could first have known the event (receipt time); decisions use only `known_time <= decision time` |
| `source` | Provider and endpoint that produced the record |
| `dedup_key` | Stable key for the observation (for example provider, mint/pool, slot or source id, kind); repeat receipts collapse to one event |
| `schema_version` | Version of the record schema the payload was validated against |
| `request` | Request data sent to the provider (endpoint parameters, without credentials); required for every provider request |
| `response_status` | Provider response status (for example HTTP status or RPC error code); required for every provider request, failures included |
| `chain_ref` | Chain slot and/or signature/block reference, in its own field; recorded where available, otherwise null |

These follow brief §5, which requires recording provider, request data, response status, source/event and
received timestamps, chain slot/reference where available, and schema version. Ordering and replay use
`event_time` and `known_time`; `chain_ref` is provenance and a tie-breaker, never a substitute for a timestamp.
A mint address identifies a token, never its ticker (brief §5).

**Ledger.** The cash/asset ledger is a SQLite database with exactly one writer process (brief §4, §7). Other
components read it or send intents to the writer. Replay or restart must never debit twice (brief §7). Local
database files are kept out of Git (brief §4).

**Strategy configs.** Every strategy variant is a versioned file under `configs/strategies/`. A version is never
edited after it is frozen; a change creates a new version with its provenance recorded (brief §6, §11). Source
parameters in these files are source-reported and **unverified** hypotheses (source audit §3).

## 5. Boundary policy

Every threshold comparison takes its operator (`<`, `<=`, `>`, `>=`) and its unit (for example USD, minutes,
percent of supply, dimensionless ratio) from the versioned strategy config, never from a literal hidden in code.
Tests pin behaviour exactly at each threshold: one value just below, the value itself and one just above. A
change in operator or unit therefore fails a test unless it comes with a new config version. Where a source can
be read more than one way (strict vs inclusive, the text vs its shorthand table, or two versions of a post), each
reading becomes its own frozen variant with its own config file. We never pick the reading that performs better
(brief §6A, §6B). Known ambiguities are listed as V1–V8 in source audit §4.

## 6. Safety and runtime rules

- **Abstain on stale or missing input.** If a mandatory input is missing, stale beyond its configured freshness
  limit, or comes from a failed provider call, the component abstains and logs a reason code. It does not
  substitute a guessed safe value. A screening abstention counts as a rejection. In the watcher, stale data
  freezes new entries and logs that a safe exit cannot be established, rather than faking an exit (brief §5, §7).
- **Read-only network only.** Outbound network calls go only to read-only endpoints listed in config. There is no
  default host, no signing or broadcast endpoint, no LLM API and no notification channel in the runtime. Tests
  and CI run offline on fixtures (brief §10, §12). Which public endpoints are usable, and their schemas, limits,
  terms and historical coverage, is **unverified** until the official API docs are checked (source audit §1 S6,
  §5).
- **No secrets in the repo.** No keys, tokens, account identifiers or private logs are committed. Any environment
  example file contains placeholders only. Credentials, local databases and runtime state are kept out of Git
  (brief §4, §10, §12).

## 7. Known data limits

Point-in-time holder and insider data, historical RugCheck results, a time-versioned wallet list and historical
executable quotes may not be obtainable. Gates that depend on them may have to be marked constrained or collected
forward. Availability of each is **unverified** (source audit §5).
