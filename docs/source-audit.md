# Source audit (milestone 1a)

Audit date: 2026-12-04. Baseline revision: `6bf3bc81a8944af64a0e5a7a3369c749de7dc15e`.

## Scope and evidence rules

This audit uses only three inputs:

- `docs/brief.md` (cited as **brief**)
- `docs/sources/recon-2026-12-04.md` (cited as **recon note**): the lead's read-only reconnaissance of PumpGrok
- `docs/sources/bramo-article-2026-12-04.md` (cited as **Bramo note**): the lead's paraphrase of the Bramo article mirror

The workers who wrote this audit had no network access. Nothing here was fetched, executed or installed for this
document. Any statement that the three inputs do not support is labelled **unverified**. Parameters are
paraphrased, and quotes are kept short. This document does not analyse boundaries (strict vs inclusive); that
belongs to the design objective.

## 1. Sources

These are the sources listed in brief §1, plus the official API documentation that brief §3 step 6 requires.

| # | Source | URL | Access result | Retrieved by / date | Evidence |
|---|---|---|---|---|---|
| S1 | Bramo promotional X post | https://x.com/itsbramo/status/2128580190146060683 | HTTP 402 Payment Required; content not retrieved | fetch attempted by the lead, 2026-12-04 | Bramo note |
| S2a | Bramo article on X (original) | https://x.com/itsbramo/status/2125628138247888904 | HTTP 402; content not retrieved. The Bramo note says x.com returned HTTP 402 to the fetcher, so the mirror was not checked against this original | fetch attempted by the lead, 2026-12-04 | Bramo note |
| S2b | Bramo article, teapaw mirror | https://teapaw.org/itsbramo/article/2125628138247888904 | HTTP 200, about 23.6k chars, retrieved by the lead. Header date "Nov 25"; the year (2026) is inferred from embedded posts | the lead, 2026-12-04 | Bramo note |
| S3 | PumpGrok repository | https://github.com/swcstudiospace/PumpGrok | Read-only clone by the lead, pinned at `285db9ead4acd051cdfc8a3a0f3cb103296cf625`. Nothing was executed or installed. Licence GNU AGPL-3.0 | the lead, 2026-12-04 | recon note |
| S4 | st1ne X post | https://x.com/solst1ne/status/2118660158804959248 | HTTP 402 Payment Required; content not retrieved | fetch attempted by the lead, 2026-12-04 | Bramo note |
| S5 | hanako X post | https://x.com/hanakoxbt/status/2118428117597667708 | HTTP 402 Payment Required; content not retrieved | fetch attempted by the lead, 2026-12-04 | Bramo note |
| S6 | Official API docs (Solana RPC, pump.fun, DexScreener, RugCheck, Jupiter) | not recorded | Not retrieved; not yet checked for schemas, limits, terms or historical coverage | pending for the lead | recon note |

Consequences:

- Brief §6A (Bramo baseline) can be checked only against the mirror, through the Bramo note. It cannot be
  checked against the original X article.
- Brief §6B (st1ne baseline) is only the brief author's transcription. It stays unverified (Bramo note).
- The promotional post (S1) and the hanako post (S5) were not read. Anything the brief attributes to them is
  unverified.

## 2. PumpGrok (restated from the recon note)

All facts below come from the recon note and apply to pin `285db9ead4acd051cdfc8a3a0f3cb103296cf625`. The recon
note says its contents are observations to verify or falsify, not conclusions.

- **Pin:** commit `285db9ead4acd051cdfc8a3a0f3cb103296cf625`, dated 2026-12-04T14:09:16+11:00, which is the merge of
  PR #187.
- **Licence:** GNU AGPL-3.0, "Copyright (c) 2026 Spectrum Web Co LLC". The note records the decision input as:
  write an original implementation and do not copy source, prompts or skill text. See ADR 0001.
- **Size and layout:** about 1883 files, of which about 955 are Python (`src/pumpgrok/`, `tests/`, `services/`,
  `ci/`). The repo also has `agents/` (10 seat definitions), `skills/` (35 SKILL.md files),
  `prompts-assembled/*.xml`, `.planning/` and plugin manifests for several hosts.
- **Runtime dependencies (pyproject):** pydantic, pydantic-settings, httpx, websockets, pyyaml, tenacity,
  prometheus-client, defusedxml, solders.
- **README claims:** Python helpers that "never sign or send". The default mode is research. `paper` mode means
  simulated fills via `pumpgrok run --mode paper --once --replay <dir>`.
- **Observed vs claimed:** there is a live-execution path under `src/pumpgrok/execution/live/` (`adapter.py`,
  `arm.py`, `live_gate.py`, `signer_client.py`, `tx_builder.py`, `reconcile.py`).
  - According to its docstring, `tx_builder.py` decodes a Jupiter `swapTransaction`, checks that it is unsigned,
    and passes instruction descriptions to an external "desk-signer" policy.
  - SECURITY.md says `pumpgrok run --mode live` exits with code 3 until every live-gate precondition holds.
  - The note concludes that the repo does not sign in-process but is built toward live execution through a
    separate signer.
  - **Unverified:** whether the live gate can be satisfied today.
- **Outbound hosts found in non-test source/config:**
  - `api.jup.ag` (quote_url `/swap/v2/order`)
  - `frontend-api.pump.fun` (rest_url)
  - `api.mainnet-beta.solana.com` (default RPC)
  - `api.x.ai/v1` (LLM base_url in the paper/dev overlays)
  - `api.telegram.org` (`tools/notify/telegram.py` sendMessage; `risk/alert_channel.py` getUpdates)
- **Engine provenance:** the engine was formerly vendored as `vendor/grokbot-pumpfun/`, with pin `409e74c9...`
  recorded in `docs/VENDOR_PIN.md`.

This milestone does not cover the rest of the audit that brief §3 steps 3–4 ask for, which is out of scope here:
supply-chain risk, tool permissions, prompt injection, hidden network calls, secret exposure, third-party
licences and CI state. That audit remains **unverified**.

## 3. Claim table (brief §6A and §6B numeric parameters)

Every value below is a source-reported research hypothesis. None is a recommended setting.

- **brief** means the value appears in the brief.
- **Bramo note** means the value appears in the lead's paraphrase of the article mirror.
- **brief; Bramo note** means both record it.
- Rows sourced only from the Bramo note fill in numbers that the brief leaves implicit.

No value has been checked against an original X source (see §1).

### 3A. Bramo baseline (brief §6A)

| id | parameter | value + unit | source | status |
|---|---|---|---|---|
| B-01 | Discovery minimum token age | 10 min | brief; Bramo note | source-reported, unverified |
| B-02 | Discovery minimum liquidity | 20,000 USD | brief; Bramo note | source-reported, unverified |
| B-03 | LP locked/burned share | 90 % | brief; Bramo note | source-reported, unverified |
| B-04 | Maximum insider + bundled holder share | 20 % of supply | brief; Bramo note | source-reported, unverified |
| B-05 | Maximum creator share (gates.md / BUNDLE) | 5 % of supply | brief; Bramo note | source-reported, unverified |
| B-06 | Maximum top-10 holder share | 30 % of supply | brief; Bramo note | source-reported, unverified |
| B-07 | Qualifying listed-wallet quorum | 3 wallets | brief; Bramo note | source-reported, unverified |
| B-08 | Recent-exit lookback for listed wallets | 60 min | Bramo note | source-reported, unverified |
| B-09 | Activity (heat) ratio threshold | 3 (dimensionless; vol_5m / (vol_1h / 12)) | brief; Bramo note | source-reported, unverified |
| B-10 | Heat short window | 5 min | Bramo note | source-reported, unverified |
| B-11 | Heat baseline window | 1 h | Bramo note | source-reported, unverified |
| B-12 | Entry sell-pressure ratio (5 min sells vs buys) | 1x | Bramo note | source-reported, unverified |
| B-13 | Late-entry cutoff: prior price rise | 300 % | brief; Bramo note | source-reported, unverified |
| B-14 | Late-entry lookback window | 1 h | brief; Bramo note | source-reported, unverified |
| B-15 | Flat ticket size | 25 simulated units | brief; Bramo note | source-reported, unverified |
| B-16 | Maximum open positions | 4 positions | brief; Bramo note | source-reported, unverified |
| B-17 | Daily realized loss halt | 50 simulated units | brief; Bramo note | source-reported, unverified |
| B-18 | Maximum risk per trade (risk agent; not reconciled with B-15) | 2 % | Bramo note | source-reported, unverified |
| B-19 | Exit poll interval | 15 s | Bramo note | source-reported, unverified |
| B-20 | Abort: pool liquidity decline from entry | 30 % | brief; Bramo note | source-reported, unverified |
| B-21 | Abort: single top-10 holder sale | 5 % of supply | Bramo note | source-reported, unverified |
| B-22 | Abort: exit sell-pressure ratio (5 min sells vs buys) | 3x | Bramo note | source-reported, unverified |
| B-23 | Abort: price stop from entry | 25 % | brief; Bramo note | source-reported, unverified |
| B-24 | Take-profit 1 trigger | +50 % | brief; Bramo note | source-reported, unverified |
| B-25 | Take-profit 1 size | 40 % of position | brief; Bramo note | source-reported, unverified |
| B-26 | Take-profit 2 trigger | +150 % | brief; Bramo note | source-reported, unverified |
| B-27 | Take-profit 2 size | 40 % of position | brief; Bramo note | source-reported, unverified |
| B-28 | Residual after staged exits | 20 % of position | Bramo note | source-reported, unverified |
| B-29 | Residual peak-based trail | 30 % below peak | brief; Bramo note | source-reported, unverified |
| B-30 | Time exit horizon | 6 h | brief; Bramo note | source-reported, unverified |
| B-31 | Time exit milestone | +20 % | brief; Bramo note | source-reported, unverified |
| B-32 | Alternate creator kill threshold (Nov 21 post; article section 14) | 25 % of supply | Bramo note | source-reported, unverified |
| B-33 | GATE 4 edge score (embedded Nov 21 post only) | 80 (score) | Bramo note | source-reported, unverified |

The brief mentions a "Dec 3 promotional post" that claims split entry, faster fills and repeated risk checks
(brief §6A). Those claims are not numeric parameters, and the post was not retrieved (§1, S1), so they are
unverified. The Bramo note also lists promotional performance figures (152 trades / 78 % green, $101 -> $3,199,
$100 -> $8,549, "214 rugs dodged"). These are performance claims, not parameters, and are unverified.

### 3B. st1ne baseline (brief §6B)

The st1ne post was not retrieved (§1, S4). Every row comes from the brief author's transcription only.

| id | parameter | value + unit | source | status |
|---|---|---|---|---|
| S-01 | Minimum liquidity | 20,000 USD | brief | source-reported, unverified |
| S-02 | Maximum token age | 6 h | brief | source-reported, unverified |
| S-03 | Maximum top-10 concentration | 35 % of supply | brief | source-reported, unverified |
| S-04 | Maximum creator share | 5 % of supply | brief | source-reported, unverified |
| S-05 | Quality score cutoff | 80 (out of 100) | brief | source-reported, unverified |
| S-06 | Allocation per entry | 4 % of current marked equity | brief | source-reported, unverified |
| S-07 | Initial price stop | 25 % | brief | source-reported, unverified |
| S-08 | Maximum open positions | 6 positions | brief | source-reported, unverified |
| S-09 | Maximum new entries per window | 3 entries | brief | source-reported, unverified |
| S-10 | New-entry rate window | 1 h | brief | source-reported, unverified |
| S-11 | Execution tolerance | 3 % | brief | source-reported, unverified |
| S-12 | Daily equity loss halt | 10 % of equity | brief | source-reported, unverified |
| S-13 | Staged exit 1 trigger | +100 % | brief | source-reported, unverified |
| S-14 | Staged exit 1 size | 50 % of original position | brief | source-reported, unverified |
| S-15 | Staged exit 2 trigger | +200 % | brief | source-reported, unverified |
| S-16 | Staged exit 2 size | 25 % of original position | brief | source-reported, unverified |
| S-17 | Remainder trail (original version) | 30 % | brief | source-reported, unverified |
| S-18 | Remainder trail (later version) | 25 % | brief | source-reported, unverified |

The brief also lists some non-numeric st1ne conditions, all unverified: revoked mint authority, a
creator-to-exchange emergency exit, no averaging down and no re-entry after a stop.

## 4. Variants to keep separate

Each item becomes its own frozen variant. Do not merge or tune between them.

- **V1 Bramo creator threshold:** creator share at most 5 % (gates.md/BUNDLE) vs kill when creator holds over 25 % (Nov 21 post, article section 14). Source: Bramo note.
- **V2 Bramo entry sell pressure:** NO-GO if 5 min sells exceed buys, a 1x ratio (gates.md: "buys > sells"). Source: Bramo note.
- **V3 Bramo exit sell pressure:** abort if 5 min sells exceed 3x buys. Source: Bramo note.
- **V4 st1ne remainder trail:** 30 % (original) vs 25 % (later version), as separately preregistered versions. Source: brief §6B.
- **V5 Bramo GATE 4 score above 80:** appears only in the embedded Nov 21 post and not in the article's gates.md. Treat as **unverified**. Source: Bramo note.
- **V6 Bramo sizing:** flat 25-unit ticket vs "max 2% risk per trade" (not reconciled in the article). Source: Bramo note.
- **V7 promotional-post claims:** split entry, faster fills and repeated risk checks, each a separate variant and unverified (post not retrieved). Source: brief §6A; Bramo note.
- **V8 st1ne subjective rank:** strategy with vs without the 80/100 score, using preregistered score definitions. Source: brief §6B.

## 5. Data blockers

The availability of every item below is **unverified** until the official API docs are checked (S6).

- **Point-in-time holders/insiders:** without historical snapshots, the concentration and insider gates (B-04–B-06, S-03, S-04, B-21) cannot be replayed honestly. Studies must be marked constrained or use forward collection (brief §5; recon note).
- **Historical RugCheck results:** a present-day score cannot stand in for a past one, so safety gates on past tokens stay untested until flags are collected forward (brief §5).
- **Wallet-list versioning:** `wallets.txt` comes from public leaderboards with no time-versioning described, so the wallet quorum and recent-exit gates (B-07, B-08) risk look-ahead and cannot be backtested as-is (Bramo note; brief §5).
- **Historical executable quotes:** without amount-specific quotes at decision time, fills need a transparent conservative assumption and sensitivity range rather than live-equivalent precision (brief §7).
- **API docs not retrieved:** endpoint schemas, rate limits, terms and historical coverage are unknown, so no provider adapter or data-availability claim can be treated as verified yet (recon note).

## 6. Open items

- Fetch the original X article and the three other X posts, or record that they cannot be retrieved. Until then,
  §3 stays unverified against the originals.
- Check the official API docs (S6).
- Carry out the PumpGrok security and supply-chain audit (brief §3 step 4). It is out of scope for this
  milestone.

## 7. st1ne quality score

Brief §6B gives a subjective cutoff of 80/100 (S-05). The original st1ne post returned HTTP 402. The score cannot be reproduced from the available sources, so the baseline is the screen without the rank.
