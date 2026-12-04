# ADR 0002: Use Jupiter quotes for internal research only

- Status: accepted (owner decision, 2026-12-05)
- Date: 2026-12-05
- Evidence: `docs/sources/api-docs-2026-12-04.md` (Jupiter section)

## Context

- Jupiter's quote endpoint (`GET https://api.jup.ag/swap/v2/order`, quote-only when `taker` is omitted) gives an
  executable-route estimate (`outAmount`, `inAmount`, `feeBps`) that DexScreener does not. That estimate is the
  most direct read-only input for slippage and fill realism in the paper simulator.
- The Jupiter SDK & API License allows use for internal "informational, comparison, or testing" purposes. It also
  forbids:
  - sharing content obtained through the API with third parties (§3.2(d));
  - use "for competitive analysis or disseminate performance information" (§3.2(f));
  - combining it with scraped content (§3.2(g)).
- These clauses were read from the docs pages recorded in the API note. The full licence was not reviewed by
  counsel. This is the owner's reading, not legal advice.

## Decision

The owner chose option 2: collect Jupiter quotes for internal research only.

- **Quote only.** The application never sends `taker`, never requests or handles a transaction, and stays within
  the keyless rate limit (0.5 req/s, 60 s window). No API key is used.
- **Never in Git.** Raw and derived Jupiter data is written only under `data/internal/`, which is gitignored.
  Jupiter data is never committed, never included in fixtures, and never uploaded to CI or GitHub.
- **Labelled.** Every Jupiter event carries `source = "jupiter"`. Any report whose inputs include a Jupiter event
  is marked `internal_only` and must not be published or shared, including in the README, docs, PRs or the
  weekly receipt.
- **No scraping.** Jupiter data is combined only with official API data. Nothing is scraped.
- **Public results stay Jupiter-free.** Results meant for publication use DexScreener data plus the simulator's
  own cost model.

## Consequences

- Published metrics cannot use Jupiter-derived slippage. Any gap between internal and public cost estimates must
  be stated as a limitation, not hidden.
- If the repository is ever made public, it must contain no Jupiter data and no `internal_only` report. Check this
  before any publication approval.
- Revisit this decision if Jupiter's licence changes, or if the owner obtains written permission.
