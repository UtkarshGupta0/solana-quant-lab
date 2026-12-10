# Runbook

Exact commands for the `quant-lab` CLI (`src/solana_quant/cli.py`). Run every command from the repository root
with the project installed (see Setup in [README.md](../README.md)). `quant-lab <command> --help` lists all
options. Network access applies to live collection and explicitly enabled Jev evaluation.

## 1. Collect

`collect` polls one source with the limits in its config file and appends to three files in `--out`.

| Option | Meaning |
|---|---|
| `--source` | `dexscreener` (default), `jupiter`, `solana_rpc`, `helius_rpc`, `helius_holders`, `pump_feed` or `pump_bundle` |
| `--config` | collector TOML in `configs/data/` (allowed hosts, request ceilings, poll interval) |
| `--tokens` | lookup list required for sources other than `pump_feed`. Use one entry per line. Comments start with `#`, and blank lines and duplicates are ignored |
| `--out` | output directory, created if missing; files are appended to, never replaced |
| `--duration S` | stop after S seconds if that is shorter than the configured `max_duration_s` |
| `--dry-run` | print the request order and exit without making requests or writing files |

The `--tokens` files are not committed; create them yourself. Their formats are:

- DexScreener: one token mint per line, or `pair:ADDRESS` for a pair address.
- Solana RPC: one mint per line.
- Jupiter: `INPUT_MINT OUTPUT_MINT AMOUNT` per line, with AMOUNT in integer base units.

### DexScreener pairs

```sh
quant-lab collect --source dexscreener --config configs/data/dexscreener.toml \
  --tokens runs/mints.txt --out runs/collect-dexscreener --dry-run
quant-lab collect --source dexscreener --config configs/data/dexscreener.toml \
  --tokens runs/mints.txt --out runs/collect-dexscreener --duration 120
```

### Solana JSON-RPC mint authorities

```sh
quant-lab collect --source solana_rpc --config configs/data/solana-rpc.toml \
  --tokens runs/mints.txt --out runs/collect-solana-rpc --duration 120
```

### Helius JSON-RPC largest token accounts

Set and export `SOLANA_RPC_API_KEY` in the shell that runs the collector. Use one mint per line in
the tokens file. The collector adds the credential when opening the HTTPS request and records the
keyless endpoint in its output.

```sh
quant-lab collect --source helius_rpc --config configs/data/helius-rpc.toml \
  --tokens runs/mints.txt --out runs/collect-helius-rpc --duration 120
```

### Helius holder snapshots

Export `SOLANA_RPC_API_KEY` and use one mint per line.

```sh
quant-lab collect --source helius_holders --config configs/data/helius-holders.toml \
  --tokens runs/mints.txt --out runs/collect-helius-holders --duration 120
```

A successful poll costs four to six requests per mint. It fetches the largest accounts, the parsed token accounts,
the unique owner accounts, then the mint supply. A resolved creator adds one request for that creator's
token accounts for the mint. Exactly one verified PumpSwap pool with a readable LP layout adds
one `getTokenSupply` request. Each request costs one Helius RPC credit and retries count toward the configured
limits. A dry run prints the initial keyless request for each mint. Later requests depend on live responses.

At startup, the holder collector reads the output directory's existing `events.jsonl` to order mints.
Mints without a successful holder snapshot go first, followed by mints with the oldest latest snapshots.
Ties follow token-file order. The dry run displays the same order.

### Pump launch and migration feeds

Export `SOLANA_RPC_API_KEY`. The source uses two built-in authority addresses, so omit `--tokens`.

```sh
quant-lab collect --source pump_feed --config configs/data/pump-feed.toml \
  --out runs/collect-pump-feed --duration 120
```

Each feed poll costs 1 + selected transactions credits: one signature-page request and one request
per selected transaction. The default cap is 30 transactions per feed poll. Retries count toward
the configured request limit. A dry run prints the two initial keyless signature requests.

### Pump creation-slot bundles

Export `SOLANA_RPC_API_KEY` and use one mint per line.

```sh
quant-lab collect --source pump_bundle --config configs/data/pump-bundle.toml \
  --tokens runs/mints.txt --out runs/collect-pump-bundle --duration 300
```

The collector attempts each unrecorded mint once per run. One finalized
`getTransactionsForAddress` signatures request, sorted oldest first with limit 1, locates the
candidate creation slot. A second request fetches full parsed transactions in that slot with
a limit of one more than `max_slot_transactions`. The collector looks for Create among successful
transactions and checks candidate wallet owners with `getMultipleAccounts` in batches of up to 100.
An absent or failed oldest signature, missing Create, or truncated slot produces an incomplete bundle
with no wallets. The bundle's `requests` field counts RPC attempts for that mint, including retries.
An interrupted lookup records a collection error and is eligible on a future run. A recorded
bundle, including an incomplete bundle, is skipped on subsequent runs to the same output directory.

Pass both event files to derive the bundle share.

```sh
quant-lab prepare-data --events runs/collect-helius-holders/events.jsonl \
  --events runs/collect-pump-bundle/events.jsonl --out runs/prepared-holders.jsonl
```

Historical collection gives the bundle its actual receive time, so only snapshots observed at or
after that time can use it.

### Jupiter quotes (internal only)

```sh
mkdir -p data/internal
quant-lab collect --source jupiter --config configs/data/jupiter.toml \
  --tokens data/internal/jupiter-quotes.txt --out data/internal/jupiter-run --duration 120
```

ADR 0002 ([docs/decisions/0002-jupiter-internal-only.md](decisions/0002-jupiter-internal-only.md)) applies to
all Jupiter output:

- Raw and derived Jupiter data is written only under `data/internal/`, which is gitignored. The CLI rejects a
  Jupiter `--out` (and its `raw.jsonl`, `events.jsonl`, `runs.jsonl`) that does not resolve inside
  `data/internal/` under the current directory, so run it from the repository root.
- Jupiter data is never committed, never included in fixtures, and never uploaded to CI or GitHub.
- Any report whose inputs include a Jupiter event is `internal_only` and must not be published or shared,
  including in the README, docs, PRs or the weekly receipt. Jupiter events carry `source = "jupiter"` and
  `internal_only: true` in their payload.

### Collector outputs

Written by `src/solana_quant/collect/collector.py` into `--out`, in append mode:

| File | Content |
|---|---|
| `raw.jsonl` | one record per HTTP response (multi-request sequence transport failures also record an attempt with null status and body): `run_id`, `url`, `status`, `received_time`, `schema_version`, `sha256`, `body_base64` |
| `events.jsonl` | decoded events (canonical JSON), plus `collection_error` events for transport errors, non-2xx statuses and undecodable bodies |
| `runs.jsonl` | one run receipt per invocation with timing, stop reason, request and event counts, and the keyless `url` for Helius runs |

### Stop reasons in the run receipt

| `stop_reason` | When |
|---|---|
| `no_lookups` | the `--tokens` file had no entries |
| `forbidden` | three consecutive HTTP 403 responses |
| `max_requests` | the config's `max_requests` ceiling was reached |
| `max_duration_s` | the run deadline was reached (`max_duration_s`, or `--duration` if shorter) |

HTTP 429 and 5xx responses are retried up to twice with backoff; each attempt counts as a request.

## 2. Prepare a replay fixture

`prepare-data` converts collector `events.jsonl` files into one replay fixture. `--events` is repeatable. The
output is replaced atomically, and its parent directory must exist.

```sh
quant-lab prepare-data \
  --events runs/collect-dexscreener/events.jsonl \
  --events runs/collect-solana-rpc/events.jsonl \
  --events runs/collect-helius-holders/events.jsonl \
  --out runs/fixture.jsonl
```

It keeps DexScreener `pair_snapshot` events (the highest-liquidity pool per mint and time) and Solana RPC
`mint_authority` events as snapshots and derives `top10_pct` and `creator_pct` from Helius `holder_snapshot` events. It skips other events, including Helius `largest_accounts`,
`collection_error`, and all Jupiter events. It prints `written` and `skipped` counts per source and kind.

### Add qualifying wallets

Add a `[[wallets]]` table to `configs/wallets/qualifying.toml` for each activity
interval. Set `address` to the wallet's 32–44 character base58 address and
`source` to a non-empty description of where it came from. Set `added` to the
actual time the wallet was added, using an RFC 3339 UTC timestamp such as
`2026-12-06T12:00:00Z`. Never backdate `added`. To end an interval, set
`removed` to a later RFC 3339 UTC timestamp. The wallet stops qualifying at
`removed`. Keep prior intervals and add a new table for any later readmission.
Intervals for the same address must be disjoint and may touch at their endpoints.

Pass `--wallets configs/wallets/qualifying.toml` to the `prepare-data` command
above to enable wallet enrichment. The shipped list starts empty.

## 3. Replay

```sh
quant-lab replay \
  --fixture runs/fixture.jsonl \
  --strategy configs/strategies/bramo-v1.toml \
  --exits configs/strategies/bramo-v1-exits.toml \
  --max-age-config configs/freshness/cadence-v1.toml \
  --out runs/replay-bramo-v1
```

Optional: `--starting-cash` (default 1000), `--latency-seconds` (0), `--max-pool-fraction` (0.01), `--fee-pct`
(0.003), `--max-slippage-pct` (0.05), `--max-age-seconds` (60). The age setting applies to fields other than
`mint_authority_revoked` and `freeze_authority_revoked`, which have no age
limit by default. The replay manifest and decision evaluation report record
per-field limits in `max_age_seconds`, with `null` for unlimited.

Use `--max-age-config` with replay, compare or evaluate-decisions to override
the age of individual fields. Unlisted fields use `--max-age-seconds` in
replay and 60 s in compare and evaluate-decisions.

Replay artifacts, written by `src/solana_quant/evaluation/replay_runner.py`. Replay fails if any of them already
exists in `--out`, so use a new directory for each run.

| File | Content |
|---|---|
| `decisions.jsonl` | one `screening` record per screen (per-gate outcome and reason) one `exit_intent` record per exit intent, and `settlement` records for delayed orders |
| `summary.json` | `trades`, `realized_pnl`, `ending_cash`, `fees_paid`, `open_positions`, `rejected_per_gate` |
| `manifest.json` | sha256 of fixture, strategy and exits, package version, decision-log schema version, and all parameters |
| `ledger.sqlite` | the simulated-fill ledger |

## 4. Compare

```sh
quant-lab compare \
  --fixture runs/fixture.jsonl \
  --exits configs/strategies/bramo-v1-exits.toml \
  --strategy configs/strategies/bramo-v1.toml \
  --strategy configs/strategies/bramo-v1-creator25.toml \
  --ablate mint_authority_revoked \
  --fee-pct 0.003 0.01 \
  --latency-s 0 5 \
  --out runs/compare-bramo-v1
```

- `--strategy` and `--ablate` are repeatable (one value per flag). Each `--ablate` gate name must exist in at least
  one strategy; it adds a variant of each strategy that has that gate, with the gate removed.
- `--fee-pct` and `--latency-s` take one or more values each. Every variant, plus a cash baseline, runs at every
  fee/latency combination. Defaults are 0.003 and 0.
- Optional: `--starting-cash` (default 1000), `--max-slippage-pct` (0.05).

Outputs in `--out` (written by `src/solana_quant/evaluation/compare.py`): `comparison.json`, `comparison.md`, and
one `run-NNN/` directory per run containing the replay artifacts above. `--out` must be a new directory.

## Verify replay and comparison artifacts

```sh
quant-lab verify-run --run runs/replay-bramo-v1
quant-lab verify-run --compare runs/compare-bramo-v1
```

The command prints JSON with `status` and a list of `violations`. It exits
zero for `ok` and nonzero for `incomplete` (orders still pending) or
`violations` (inconsistent or unreadable artifacts). Replay and compare run
the same checks after writing their outputs and preserve those files when
verification fails.

Verification opens the ledger read-only and works from a read-only artifact
directory. For WAL-mode ledgers, checkpoint the database, switch to DELETE
journal mode, and close the writer before verifying. To verify an old replay
with an implicit version 1 log, rerun it into a fresh directory.

## Graduates pilot

Set `SOLANA_RPC_API_KEY` in the environment and run from the repository root. Use a fresh output directory for
each independent pilot.

```sh
quant-lab pilot --config configs/pilot/graduates-2026-12.toml \
  --out runs/graduates-2026-12
```

Collector config paths are relative to the pilot TOML. Each round snapshots the sorted mints from recent
Pump launch and migration events in `tokens/round-N.txt`. The feed runs in parallel with DexScreener, holders,
bundle, and authority collection. Token collectors start only when they have work. Bundle collection uses the
subset without a previously observed bundle event. The required `authority` collector uses public Solana RPC
to record mint and freeze authority snapshots for tracked mints without a prior `solana_rpc` `mint_authority`
event in `authority/events.jsonl`. It reads those mints from `tokens/round-N-authority.txt`.

The 2026-12-05 pilot ran without the authority collector. Its authority data was backfilled post hoc in a
labelled sensitivity run.

Before admitting a round, add cumulative estimated Helius credits to the largest increase in
that estimate during a completed round of this invocation. The projected round cost starts at
zero. The pilot stops if this sum exceeds the configured budget. Each feed and holders request
counts as one estimated credit. Each bundle request counts as ten, including owner-account
requests and retries. DexScreener and public Solana RPC authority requests are excluded. The round
receipt records the raw Helius request total in `helius_requests` and the cumulative weighted total
in `helius_credits_estimate`. This admission rule can overshoot if a round costs more than
estimated. A terminated collector may also have issued requests before it could write a receipt.
Check provider usage for billed credits.

Press Ctrl+C or send SIGTERM to the pilot process to stop it. The driver terminates and reaps active
collectors, then appends an `interrupted` receipt. Round records and the final stop reason and config hash
are in `pilot.jsonl`. Child exit codes are recorded there. The CLI exits with status 130 on interruption
and 1 when a collector fails on two consecutive attempts. Skipping a collector preserves its failure
streak, and a successful attempt clears it. The duration is checked before each round, so an admitted
round can finish after the pilot deadline.

## Evaluate entry decisions offline

Use a prepared fixture that contains Helius holder observations and market
snapshots with price, liquidity, and simulated pool reserves.

```sh
quant-lab evaluate-decisions \
  --fixture data/fixtures/events.jsonl \
  --strategies configs/strategies \
  --exits configs/strategies/bramo-v1-exits.toml \
  --out runs/decision-evaluation
```

The strategies directory must include `bramo-v1-nowallets.toml`. The command
requires a new output directory. By default it runs offline without API keys.
It writes four reproducible files.

- `requests.jsonl` holds every thinned request and its hash.
- `labels.jsonl` links each request to its primary and secondary outcomes and mint split.
- `decisions.jsonl` records each backend's decisions on test requests.
- `report.json` records the cutoff, split counts, fitted logistic parameters,
  backend metrics, and paired policy-value comparisons.

See [methodology.md](methodology.md) for the split, labeling, and bootstrap rules.

### Evaluate with Jev

Live Jev evaluation requires the owner's approval and their key in the
`TYPESAFE_API_KEY` environment variable. Each HTTP attempt, including retries,
counts against the live budget. The output directory includes `jev-attempts.jsonl`.

```sh
quant-lab evaluate-decisions \
  --fixture data/fixtures/events.jsonl \
  --strategies configs/strategies \
  --exits configs/strategies/bramo-v1-exits.toml \
  --enable-jev --jev-max-calls 100 \
  --out runs/decision-evaluation-jev
```

To score saved decisions offline, use the same fixture and configuration
with the archive and a new output directory.

```sh
quant-lab evaluate-decisions \
  --fixture data/fixtures/events.jsonl \
  --strategies configs/strategies \
  --exits configs/strategies/bramo-v1-exits.toml \
  --jev-archive runs/decision-evaluation-jev/jev-attempts.jsonl \
  --out runs/decision-evaluation-jev-offline
```

## Research dashboard

`python scripts/dashboard.py [--port 8790]` serves a read-only dashboard on 127.0.0.1 (open the printed URL;
add `?theme=light` or `?theme=dark` to force a theme). It reads `runs/<pilot>/` receipts, collector logs,
`compare/` and `eval/` artifacts, the orchestrator board and git history; it writes nothing and shows no keys.
A running pilot is detected from its process and refreshed every 10 s. The HTTP server lives in `scripts/`
because the `solana_quant` package keeps network modules out of everything but `collect/http_transport.py`.
