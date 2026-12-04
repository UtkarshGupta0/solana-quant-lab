# Master project brief: Solana memecoin quantitative research and paper-trading laboratory

**Give this document to Claude Code (or the Chief role of my existing Claude–Codex orchestration system). Execute the brief. Build the project, test it, and maintain its real GitHub repository. Do not merely propose an architecture.**

## 1. Mission

I want to investigate whether the multi-stage token-screening and risk-monitoring systems described in the following posts have a reproducible, statistically meaningful trading edge on Solana:

- https://x.com/itsbramo/status/2128580190146060683
- Attached Andrew Bramo article: https://x.com/itsbramo/status/2125628138247888904 (mirror: https://teapaw.org/itsbramo/article/2125628138247888904)
- https://github.com/swcstudiospace/PumpGrok — referenced agent, skill, and research-tool repository.
- https://x.com/solst1ne/status/2118660158804959248 — independent screening, account-level caps, execution staging, rejection logs and controlled changes.
- https://x.com/hanakoxbt/status/2118428117597667708 — the persistent agent harness, evidence-driven loops, task routing and human approval architecture.

I study computer science and have experience with Python, ML and algorithmic trading projects. I want a serious quantitative engineering project, not a clone of a promotional trading dashboard or a collection of prompts. Develop it so it can test the authors' hypotheses, discover genuine limitations and support well-controlled experiments of our own. Aim to produce the best reproducible net-of-cost evidence, not the highest number displayed in a report.

Treat every return claim in these articles as an unverified hypothesis. There is no profit target or guarantee. A convincingly negative result is a successful research outcome. A profitable backtest alone is not proof of a live-trading edge. For this project, use public read-only market data, historical replay and simulated executions. Do not create a real-money order executor or connect, fund, sign with, request access to, or store a wallet. Never convert a paper strategy into live execution, even after impressive results. Any future live initiative would need entirely separate authorization, independently assessed risk, legal suitability and an executable design review.

## 2. Existing environment and collaboration

Read my existing repository CLAUDE.md, AGENTS.md, any applicable project instructions, and global engineering instructions before starting. Discover the Claude–Codex orchestrator and installed integration capabilities rather than writing a competing framework. Inspect provider versions, skills, hooks, MCP tools, current directory, repo status, Python/tooling and existing local code. Confirm both model families are actually callable using the existing supported delegation mechanisms. If an adapter is blocked, diagnose it without broadening security permissions; state the limitation and finish independent authorized work.

The Chief is the sole routing authority. Enter the objective on the shared board, define checkable contracts, dependencies, scope, evidence, model-call/time/resource budgets and role ownership. Use small handoff packets pointing to real files and revisions, not full chat histories. No recursive agent delegation. Respect the existing controller's harder limits; default at most two review/repair rounds and three total implementation attempts for an individual bounded task, with earlier stops on repeated failure. Use independent verification, not votes, for promotion. Maintain the decisions, artifacts, review findings, experiment registry, verification status and blockers in the established persistent state.

Use roles according to their actual strengths and access. Initial division:

| Role | Initial assignment |
|---|---|
| Chief | Objective, contracts, graph, resource limits, conflict resolution, staging and reporting |
| Quant research/design | Claude-led hypothesis research, strategy specification, market microstructure, ML options, design documents |
| Implementation | Codex-led data pipelines, event replay, simulation, tests, debugging and profiling |
| Independent reviewer | Other model family in a fresh context; reviews the actual artifact, checks evidence and attempts to falsify claims |
| Operations | Health, reproducibility, task state, routine receipts, budgets and repository hygiene |

These are assignments, not fixed assumptions about model superiority. Reverse builder/reviewer where appropriate. For architecture, require a critique by the non-author model before expensive implementation. For subsystems, partition work by dependency and file ownership; use isolated Git worktrees, disjoint writable paths, and serialized integration. Prefer native skills already installed (such as spec, design, TDD, documentation, security review, Python debugging, UI/Playwright or Git skills) where relevant. Discover actual names and verify their usage. Do not invoke every plugin for every task. Respect the existing human approval policy and do not bypass permissions via the other model.

Important distinction: Claude and Codex are the engineering/research team. The market-data and simulation runtime should be ordinary deterministic software. Do not invoke a reasoning model on every token, tick, gate or simulated trade. Use scripts, caches, asynchronous I/O and bounded concurrency for frequent work. Use ML only if empirically justified.

## 3. Start with an evidence-driven reconnaissance

1. Determine whether we are in an existing relevant project or a new repository. Preserve user changes, record baseline commit and environment, and do not modify unrelated projects. If no project exists, create a dedicated local project with a neutral descriptive name, such as solana-quant-lab.
2. Retrieve the actual sources and linked repo. Pin the upstream commit used in our audit. Inspect README, LICENSE, SECURITY, architecture, agent and skill definitions, Python source, dependency lock, tests, setup, and issue/CI state as relevant. Do not execute arbitrary downloaded scripts or install a plugin merely because an article links it.
3. Record exactly what PumpGrok implements versus what is simulated, incomplete or only described. At the time the source was inspected, its README described read-only helpers, role definitions, paper replay, no signing/sending, and limitations in its paper and scout commands. Recheck the current checkout and actual source rather than assume those facts are unchanged.
4. Audit for supply-chain risks, unsafe tool permissions, prompt injection, hidden outbound network calls, secret exposure, suspicious execution paths, dependency issues, unsupported APIs, missing data, and false performance claims.
5. The upstream repository is AGPL-3.0 in the version reviewed. Check its actual current license and any third-party license obligations. Decide whether to write an original implementation using public data and documented concepts, or reuse compatible code with proper attribution, license notices and compliance. Prefer an original lightweight implementation when appropriate. Do not copy copyrighted article text, entire prompts, or upstream source without satisfying applicable terms.
6. Research relevant official documentation for Solana data/RPC, market discovery, pool and token metadata, historical logs, holder snapshots, liquidity, pricing, rate limits, data availability, and fee/quote semantics (e.g. Solana, Pump.fun, DexScreener, RugCheck and Jupiter where appropriate). Verify endpoint schemas, timestamps, limits, authentication, terms of use and historical coverage. Do not fabricate endpoints or assume free APIs expose historical point-in-time holder/insider data.
7. Produce docs/source-audit.md with source/date, reliable observations, uncertainties, evidence links, limitations, and an explicit claim-to-evidence table. Identify missing requirements and data blockers early. If sign-in or paid data is required, do not buy access; build the fixture/replay path and ask only for necessary decisions.

Write a concise design in docs/design.md covering goals, non-goals, requirements, architecture, data model, component boundaries, choice of dependencies, alternatives, test plan, failure scenarios, threat model, rollout, resource cost, reproducibility, and incremental delivery. Make a measurable acceptance matrix. Have the other model critique the design, resolve material findings, and implement.

## 4. Architecture

Build modular components that can be exercised and tested independently:

- **Data ingestion:** provider adapters and a common event format, immutable raw records, schema validation and timestamp provenance.
- **Market-state reconstruction:** per-mint/pool state, observation validity, feature derivation, deduplication, event ordering and stale-data handling.
- **Candidate discovery:** filters universe, enforces age/data availability, emits bounded candidate batches.
- **Screening gates:** deterministic safety, concentration, wallet activity and momentum gates (plus optional social evidence).
- **Strategy engine:** versioned strategy specifications; strict veto logic, position/risk constraints, and reason codes. Nothing can override a hard rule based on an LLM opinion.
- **Execution simulator:** executable quote modeling, fees/price impact/slippage, latency, liquidity capacity, failed/partial fills, chronological order lifecycle and ledger.
- **Position watcher:** monitor simulated holds, protective exits, partial exits, trailing thresholds, time exits, stale inputs, resource/health problems.
- **Research/evaluation:** historical replay, forward simulation, benchmarks, walk-forward validation, ablation, sensitivity analysis, metrics and reports.
- **Control/observability:** healthchecks, pause/resume, deterministic event-triggered monitoring, audit logs, configuration revisions, evidence and operating budgets.

Prefer straightforward Python, typed data contracts, SQLite for state/ledger and a columnar format for larger datasets where justified. Reuse existing package management/test conventions and lock dependencies. A CLI plus generated reports is sufficient initially; no dashboard, service mesh or distributed architecture until a real requirement is demonstrated. Keep market calculations deterministic and testable. Avoid overengineering and isolate provider-specific code.

Suggested layout (adapt to existing repo):

    src/
      solana_quant/
        data/
        events/
        features/
        screening/
        strategies/
        simulator/
        risk/
        evaluation/
        reports/
        cli.py
    configs/
      strategies/
      data/
      risk/
    tests/
      unit/
      integration/
      fixtures/
      replay/
    docs/
      design.md
      source-audit.md
      data-dictionary.md
      methodology.md
      runbook.md
      risk-and-limitations.md
      decisions/
    experiments/
      manifest/
    reports/
    scripts/
    README.md
    LICENSE
    pyproject.toml
    .gitignore

Keep large datasets, virtual environments, credentials, private runtime state, unredacted model logs, generated caches and local database files out of Git. Include only safely shareable fixtures, manifests, small representative results and reproducible report-generation scripts.

## 5. Data and research integrity

Ingest public sources using documented read-only interfaces. Make provider and endpoint selection configurable; record provider, request data, response status, source/event timestamps, received time, chain slot/reference where available, and schema version. Use stable deduplication keys. Preserve both market event time and when the bot could actually know the event. Handle duplicates, out-of-order events, retries, restarts, rate limiting, stale responses, inconsistent providers, corrupt data, and partial outages. Bound queues and retries.

Capture:
- mint address, pool identifiers, token creation/listing/observation times, lifecycle and migrations;
- price/quotes per amount, reserves or available liquidity, volume and buy/sell activity over defined windows;
- mint and freeze authorities, independently available risk flags, liquidity lock/burn provenance and lock changes;
- holder concentrations, creator/insider ownership, flagged clusters and wallet activity, excluding pool/locker accounts when verified;
- time-stamped wallet list/qualification, trades and holdings as known at the decision;
- recorded social observations only if relevant and verifiable, including ticker/mint ambiguity and duplicate or spam patterns;
- missingness, freshness, source confidence and sampling/selection mechanisms.

A mint is the identity, never its ticker. Record raw events so replay can reproduce decisions. Store observation timestamps and an input manifest/hash for every experiment. Missing/stale mandatory input leads to a logged abstention; not a guessed safe value. If a field is unavailable historically, label the study constrained, disable the relevant variant or collect forward data. Do not reconstruct point-in-time ownership from today's holders or use a present-day RugCheck score on a past token.

Avoid survivor bias: retain failed, dead, inactive, delisted, untradable and rejected candidates, not just tokens that appear on current lists. Define the universe and selection process before accessing outcomes. Avoid look-ahead: no decisions from candles that hadn't closed, wallets chosen because of future P&L, future liquidity, future rug labels, use of later corrections before their availability, or data transformations fitted on held-out samples. For wallet selection, use only prior evidence and record date/criteria. Do not represent marketing labels about smart wallets as verified performance without data.

Use small representative samples for model context rather than dumping datasets into chats. Document acquisition, data license, missingness, survivorship, resolution/microstructure limitations, coverage windows and reliability. Where real history is not obtainable, deliver honest bounded replay on fixtures and a collector capable of improving the dataset going forward. Never substitute synthetic profitability for real evidence.

## 6. Implement the article's ideas as frozen research baselines

Define explicit versioned variants; do not mix incompatible article descriptions or silently tune them. The figures below are source-reported experimental hypotheses, not recommended live parameters. Check exact original versions from the article and record differences, ambiguity and source provenance. All evaluations here use simulated units and no wallet.

### A. Bramo baseline (attached guide, not the different promotional post)

Implement a staged discovery pipeline:
- Discovery: require an observable market, minimum age and usable liquidity; dedupe mint/pool observations; cap candidates per scan.
- Safety: reject known scam/rug flags, active token privileges, dangerous contract flags, weak LP security, or sell-side anomalies that indicate potential untradeability. Interpret data according to the actual API, not names guessed from prose.
- Concentration: inspect linked/insider holdings, creator share, top-N ownership, and remove verified pool/locker accounts before calculating.
- Wallet confirmation: require sufficient qualifying wallets from a time-versioned user/research list and check recent exits.
- Activity: compute short-window momentum against a longer baseline and inspect buy/sell balance and excessive prior moves.
- Verdict: unanimous mandatory passes within a deadline; optional extra social check for no verifiable posts, ambiguous mint identity or coordinated spam. Missing gate = reject/abstain. Produce compact evidence.
- Watcher: observe held simulated positions for market/contract/holder deterioration, stop conditions, staged profit-taking, trailing threshold, and time-based exit; evaluate abort conditions before optional profit targets.

For fidelity, the archived guide's example parameters include minimum age 10 minutes, liquidity USD 20,000, LP security 90%, concentration maxima 20% insider/bundle, 5% creator and 30% top 10, a quorum of three qualifying wallets without recent exits, activity ratio 3, and a late-entry cutoff of 300% prior one-hour price rise. Its paper example uses a flat 25-unit ticket, max four open positions and a 50-unit daily realized loss halt. Exit hypotheses include a 30% decline in pool liquidity, creator disposal, large-holder sale, excessive sell pressure, a 25% price stop, staged 40%/40% exits at +50%/+150%, then a 30% peak-based trail on the residual, and a six-hour time condition with a +20% milestone. Preserve these in a source-linked experimental config, with explicit boundary semantics and units. If the source's text disagrees with its shorthand table, document and test both plausible interpretations separately; do not silently choose the better performer.

The Dec 3 promotional post claims split entry, different/faster fills and repeated risk checks; treat those as separate experimental variants and never assume its claimed sub-second fills or that a poll guarantees a filled exit. If the required conditions are not observable, mark that component untested. Split-order simulation must consume liquidity, account for execution timing, and not magically improve quote quality.

### B. st1ne baseline

Implement the earlier five-stage hypothesis separately: initial liquidity/age screen; contract/holder audit; documented quality ranking; pre-staged trade sizing and protective constraints; position management. Record source thresholds in a frozen research config: minimum liquidity 20,000 USD, maximum token age six hours, maximum top-ten concentration 35%, maximum creator share 5% and revoked mint authority; a proposed score cutoff of 80/100; proportional simulated allocation of 4% of current marked equity, 25% initial price stop, maximum six open positions, three new entries in an hour, 3% execution tolerance and 10% daily equity loss halt. Its stated staged exits liquidate half the original position at +100%, a quarter at +200%, and trail the remainder at 30% (a later version changes that trailing value to 25%). Record the creator-to-exchange emergency exit hypothesis, no averaging down and no re-entry after a stop. Test the alternate trail as a separate preregistered version, not an in-sample improvement. Preserve the original source’s strict-versus-inclusive boundary ambiguity in test cases, and do not treat nominal exit thresholds as fill prices. Avoid inventing an undocumented numeric "Judge" model. Test explicit, preregistered score definitions as variants, or report that the subjective score is not reproducible. Compare against the same strategy without the subjective rank. Missing facts or conflicting policies fail closed.

### C. New hypotheses

Only after exact baselines are running, propose candidate changes: cost-aware liquidity filters, empirically justified wallet quality definitions, realistic orderability, volatility/regime features, capacity, concentration quality, feature interactions and anomaly detection. No ad-hoc threshold search against final results. Create a research hypothesis before testing, describe why it might work, and specify what would falsify it. A version of the policy or strategy cannot edit itself.

## 7. Realistic event-driven simulator and risk control

A candlestick close or screen price is not a fill. Design around actual information availability, bid/ask or amount-specific executable quotes where data permits; if missing, implement a transparent conservative assumption and sensitivity range. Use future events only to decide what happens *after* a simulated order becomes eligible. Include order decision time, observation delay, compute/routing/network latency, quote validity, execution delay, price impact, pool liquidity, AMM/network/priority/aggregator fees where applicable, slippage and illiquid/no-route cases. Support rejected, expired, failed, partial and unfilled orders, not just perfect fills. If modeling a past quote is impossible, expose that limitation and do not present precise live-equivalent results.

Use a single-writer auditable cash/asset ledger: balances, remaining size, fills, cost basis, realized/unrealized P&L, fees, exposure, open orders, reservations, timestamps and reasons. Never debit twice on replay/restart. Ensure arithmetic reconciles, no unintended negative balance or oversell, correct rounding/precision, and chronological event ordering. Do not double-count fees. Report both realized and mark-to-market equity, with explicit stale/illiquid asset valuation. Mark unexitable holdings conservatively and stress total loss. Do not assume a protective stop can be filled near its threshold: price gaps, liquidity withdrawal or transaction failure can defeat it.

All constraints are predeclared, parameterized and enforced by code: total simulated capital, exposure, position concentration, number of positions, entry rate, daily halt, overall drawdown limits, per-experiment/collector resource caps, and data freshness. Distinguish entry freeze from monitor/exit behavior. Hard safety conditions always outrank momentum or an ML score. Record reason codes, timestamp, inputs, execution state, rule version and evidence for every approved/rejected/skipped candidate and each simulated order/fill/exit. No automatic relaxing of filters because no trade passed. No auto-refunding capital or resetting losses to inflate results.

Monitor positions independently of the candidate pipeline, using a deterministic watcher. Bound evaluation cadence using actual data refresh and provider limits: a 2-second poll of a slower endpoint is not a 2-second source. Health monitor checks lag, stale feeds, worker heartbeat, queue size, errors, duplicate events, ledger invariants, resource use and policy violations. If data is stale, suspend new entries; log inability to establish safe exits rather than fake them. Resume from durable state after reconciling reservations/events, not blindly retrying. Add a pause/stop mechanism and default no external side effects.

## 8. Evaluation methodology

Before any tuning, establish a simple baseline, chronological development/validation/held-out test spans, appropriate label horizons, and the metrics. Compare article variants with a no-trade/cash baseline, simple momentum-only and safety-plus-momentum baselines, and individual gate ablations. Consider suitable matched/random candidate selection under identical risk/execution conditions. Report rejection/acceptance counts and false rejection/acceptance proxies. A filter that skips many tokens is not inherently valuable; estimated avoided losses must compare like-for-like opportunities using only information available at decision time.

Use walk-forward/time-series evaluation, sufficient temporal separation or purge/embargo where labels overlap, and only training-time preprocessing and wallet selection. Do not randomly split highly overlapping correlated records across train and test. Group correlated token/pool lifecycles where appropriate. Timestamp joins must be as-of. Use fixed seeds for stochastic baselines. Freeze all strategy settings before the final held-out evaluation. Maintain an experiment ledger with hypothesis, dataset snapshot, date ranges, exact command, code/config commit, feature set, metrics, computational cost, deviations and outcome. Record failed/negative results and how many variants were tried. Adjust interpretation for selection bias/multiple comparisons. Never optimize against held-out or forward results.

Report:
- total/annualized results only where mathematically meaningful, gross and net P&L, cumulative equity, cash exposure, realized versus marked holdings;
- trade count, hit rate, payoff ratio, expectancy, profit factor (with zero-denominator handling), return distribution and tail outcomes;
- maximum drawdown, drawdown duration, volatility and risk-adjusted measures only with valid assumptions and sufficient data;
- execution failures, fill rates, latency, fees, slippage/price impact, no-route cases and capacity;
- subgroup/regime performance, sensitivity to costs/latency and thresholds, rejection funnel by gate, and contribution of each gate;
- uncertainty with meaningful confidence intervals or dependence-aware resampling where appropriate, along with sample size and limitations.

Test stressed scenarios: increased latency/fees, stale observations, widespread loss, liquidity evaporation, unavailable exits, sudden gaps and provider downtime. Compare outcomes across multiple market regimes and robust time windows rather than one spectacular day. Analyze concentration in a few winners and realistic risk of catastrophic losses; do not extrapolate short-window growth. Keep final test immutable; if evidence motivates changes, start a new preregistered experiment and use fresh evaluation data. Forward paper testing can run for a defined audited window (e.g. initial week as a shakedown, then several weeks or more of unseen conditions as justified by sample size). No time window is a guarantee. If data, time or compute prevent valid evidence now, report the exact blocker and leave the collector/replay tools runnable.

## 9. ML only after credible deterministic baselines

Do not start with a neural network or LLM sentiment scorer. First establish an edge or lack of edge using simple hypotheses. If data supports modeling, define explicit prediction target(s) at decision time (e.g. an observable, executable-price-based event within a specified horizon), handling censored, untradeable and missing outcomes rather than ignoring them. Use a straightforward calibrated baseline and only then compare regularized linear models, tree boosting or other justified approaches. Start with CPU-scale tests. Use leakage-safe normalization, encoding, resampling/class weighting and training folds where relevant. Record seeds, splits, dependency versions, compute and hyperparameter search.

Evaluate predictive calibration, imbalance-sensitive metrics, net simulated value and stability rather than accuracy alone. Use feature importance cautiously and test by ablation. Prefer interpretable, reproducible methods that improve held-out performance after friction. Do not claim that an impressive classifier metric proves trading profitability. Use an LLM for literature critique, hypothesis generation, review or summarizing evidence, never as uncalibrated confidence in a high-speed autonomous executor.

## 10. Build and verification milestones

Deliver small vertical slices, each verified and reviewed appropriately:

1. **Project baseline:** source audit, design, contract, environment lock, packaging, safe local CLI, fixture schema, test setup and secret scanning. First commit contains real scaffolding.
2. **Data/replay:** provider interfaces, fixture/event ingestion, immutable snapshots, deduplication, staleness, error handling, chronological reconstruction. Prove deterministic replay.
3. **Screening:** source-linked versioned baselines, hard vetoes, independent gates, rejection reasons, input freshness and deterministic feature tests.
4. **Simulation:** executable order/fill abstraction, ledger, fees/slippage/latency, exposure constraints, position watcher, reconciliation, crash/resume and stress fixtures.
5. **Research CLI:** frozen experiments, benchmarks, chronological splits, ablations, metrics/reports and reproducible command manifests.
6. **Live-public-data paper pilot:** verify official read-only data, bounded collector and monitoring. No wallet or trading permissions. Stage any optional persistent scheduling for my approval; do not enable it silently.
7. **Quality and research:** independent audit, fix verified issues, record actual experimental results including negative results, measured limitations and next hypotheses; add optional ML only if warranted.

Suggested CLI (implement actual equivalents, document exact commands):
    quant-lab doctor
    quant-lab collect --duration ... --config ...
    quant-lab prepare-data --snapshot ...
    quant-lab replay --fixture ... --strategy ...
    quant-lab backtest --dataset ... --strategy ... --split ...
    quant-lab compare --experiment ...
    quant-lab paper --duration ... --strategy ... --budget ...
    quant-lab status
    quant-lab report --run-id ...
    quant-lab verify

Only use read-only provider endpoints; no signing or broadcast capability in the application. Provide environment example containing no secrets; lockfile, fixture demo, minimal command documentation, and clearly marked research-only behavior.

Use tests for source contract edge cases and exact boundaries, missing/stale data, all veto paths, deduplication, time/slot ordering, lookahead/survivor leakage prevention, snapshot and feature alignment, quote expiration, simulated fills/rejections, fee/rounding correctness, partial exits, time/peak stops, daily halt, caps, gap/illiquid scenarios, restart/idempotency, deterministic outputs and metrics/ledger reconciliation. Include adversarial input and dependency/permission tests. Add a deterministic mini scenario with hand-calculated balances and an independent verifier. Never weaken assertions to pass. Run lint, formatting check, type checks where appropriate, tests, bounded replay and documented smoke demo; check actual exit codes. Codex and Claude independently review changes and high-risk correctness issues without self-grading.

## 11. Continuous improvement and maintenance

Use the existing orchestrator's task state, proof gates, bounded retry policy and autonomy levels. Store experiment state and recent evidence separately from chat. Periodic deterministic prechecks should not call LLMs when no relevant input changed. Make no-action/no-trade a legitimate result. Add separate, bounded research and monitoring routines only after manual verification. Start disabled and document exact triggers, maximum resource use, failure handling, outputs and user-controlled pause/resume. No unattended escalation or spending.

Produce a concise weekly research receipt (manual initially): data coverage, system uptime, stale/denied inputs, counts rejected per gate, paper trade/execution stats, net-of-cost outcomes with limitations, failed experiments, verified bugs, and at most two evidence-backed research proposals. A proposal must name observed cases, mechanism, alternative explanations, expected result, falsification criteria and incremental budget. Propose changes to stable strategy/risk settings rather than apply them autonomously. Change one major hypothesis at a time, record old/new config and exact provenance, compare on equivalent inputs, and get required approval. Never switch from paper to real execution. Never label a rule "proven" from a handful of observations.

## 12. GitHub: maintain the repository like a careful engineer

I want the codebase to have normal, useful evolution, not one enormous AI-generated dump or manufactured activity. Git is a record of actual engineering progress.

- Inspect git status, current branch, remotes, existing history, upstream ownership and repo conventions before editing. Preserve any user modifications. If new, initialize local Git. If remote already exists, verify I own/authorized it and it is the intended project. If creating a new GitHub repository or initially publishing, show the exact name, visibility (private by default for unreleased work), license, target and what will be shared; obtain the required explicit approval. Do not push to an upstream author's repo.
- Make genuine incremental local commits as verified slices become useful. One logical change per commit. Keep code, tests and necessary docs together when that makes review coherent; separate focused refactors or independent data improvements. Do not force one commit per file or manufacture redundant changes. Use the repository's existing commit convention and clear, natural summaries that describe the actual change. Examples (only if they match real work): "Add deterministic token replay fixtures", "Reject stale holder data before screening", "Fix partial-fill accounting", "Document limitations of wallet history".
- Before commit: inspect diff; preserve unrelated changes; run relevant tests; verify no secrets, keys, large raw datasets, account identifiers or private logs; update relevant docs. Record real results without exaggeration. Do not falsify authorship or impersonate me, backdate commits, hide AI assistance where disclosure is required, artificially distribute activity, or invent issue/PR discussions.
- Use task branches and isolated worktrees for concurrent workers, review checkpoints, and one integration owner. Avoid changing the same file in parallel. Respect branch protection and CI. Prepare PRs with actual summary, rationale, tests, limitations and related issue IDs. Never fabricate a PR, status, benchmark or code-review result. Push, create remote PRs, merge, release, delete or change visibility only when authorized for that exact repo/action; use existing scoped ongoing permission when already granted. No force push or history rewriting.
- Add GitHub Actions CI for a fast offline test suite with safe fixtures, formatting/lint and checks. Pin trusted actions/deps sensibly and use least privileges. No costly live API calls, wallets or private secrets in CI. Optional slow integration checks are opt-in. Update README with concise scope, architecture, setup, reproducible demo, limitations, and verified results; no promotional return promises. Maintain docs/methodology and experiment results as implementation evolves. Keep source and license attribution correct.
- Maintain Issues/PRs only as relevant actual work or when I request it; do not flood the repo, create empty daily commits or alter remote settings unnecessarily. Perform dependency and security reviews on a reasonable cadence if authorized. For previously approved ongoing maintenance, generate scoped receipts and stop when there is no genuine change.
- Track all work on the existing orchestrator board, not in an unnecessary competing issue system. Use GitHub as external collaboration surface only, with the appropriate approvals.

## 13. Acceptance and final handoff

Do not call the project complete until the promised offline research pipeline runs end to end, with honest scope on any live-public-data or historical coverage limitation. Demonstrate:

1. Clean checkout and documented setup, successful fixture demo without keys or paid data.
2. Same data/config/revision produces identical decisions, reproducible ledger and metrics.
3. A candidate rejected by a mandatory gate cannot become a position, including provider errors and missing evidence.
4. Realistic failed/no-fill and worst-case liquidity events do not create fictitious fills or gains.
5. Correct simulated accounting, constraints, watcher and crash/restart behavior.
6. No lookahead, wallet-label leakage or survivor-only evaluation in the specified dataset; remaining limitations explicitly disclosed.
7. Fixed baseline and fair comparative results, with uncertainty and costs; no performance claims beyond evidence.
8. At least one independent real Claude–Codex design/code/evaluation review and recorded outcomes (if blocked, precisely label which direction couldn't run). Relevant tests and CI configuration actually verified locally; remote CI status only if observed.
9. Clean local commit history with real logical milestones; intended remote/visibility and publication status accurately recorded, not assumed.
10. README, data dictionary, methodology, design, risk/limitations, experiment manifests, reports, tests and operator runbook synchronized.

At handoff provide: repo path and verified GitHub URL if published; implemented versus deferred modules; exact setup/doctor/demo/backtest/paper commands; test results and evidence paths; actual source/data availability, model involvement, experimental conclusions and limitations; commits and publication status; safe operating and stop/resume instructions; and a short prioritized list of evidence-based next experiments. Do not invent metrics or promise future returns. Continue through permissible reversible work instead of waiting for routine decisions. If blocked by a material permission, missing data or dependency, complete independent work and request only the smallest necessary decision.

Begin now by inspecting the environment, existing project, orchestrator readiness, and cited sources, and by recording the initial task and design contract. Then implement the first runnable slice and iterate. Do not stop after producing a plan.
