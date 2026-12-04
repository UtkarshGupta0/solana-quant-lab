# ADR 0001: Write an original implementation rather than reuse PumpGrok code

- Status: proposed (awaiting independent review)
- Date: 2026-12-04
- Evidence: `docs/brief.md`, `docs/sources/recon-2026-12-04.md` (recon note),
  `docs/sources/bramo-article-2026-12-04.md` (Bramo note), `docs/source-audit.md`

## Context

- The brief asks us to test the trading hypotheses in several posts and an article, and in the PumpGrok repository
  (brief §1). Brief §3 step 5 asks us to choose between an original implementation based on public data and
  documented concepts, and reuse of compatible code with attribution, licence notices and compliance. It prefers an
  original lightweight implementation where appropriate. It also forbids copying copyrighted article text, entire
  prompts or upstream source unless the applicable terms are met.
- At pin `285db9ead4acd051cdfc8a3a0f3cb103296cf625`, PumpGrok is licensed under GNU AGPL-3.0,
  "Copyright (c) 2026 Spectrum Web Co LLC" (recon note). The recon note records the decision input: write an
  original implementation and do not copy source, prompts or skill text.
- The recon note also records that PumpGrok contains a live-execution path aimed at an external signer
  (`src/pumpgrok/execution/live/`). This project must have no signing, broadcast or wallet capability (brief §1,
  §10).
- Third-party licence obligations inside PumpGrok (for example its vendored engine history) have not been checked.
  They are **unverified**.
- The licences of the Bramo article (original and teapaw mirror) and of the X posts are **not retrieved/unknown**.
  The X posts returned HTTP 402, and the Bramo note records no licence for the mirror (Bramo note).

## Decision

- Build an original implementation. No PumpGrok source code, prompts, agent or seat definitions, or skill text is
  copied, vendored, translated or adapted into this repository.
- Strategy parameters from the article and posts are recorded as paraphrased, attributed, source-reported
  hypotheses (see `docs/source-audit.md` §3). Quotes stay short. No article text is reproduced at length.
- PumpGrok is used only as read-only reference material, as described in the recon note. None of its code is run,
  installed or imported.

## Alternatives considered

1. **Reuse PumpGrok code under AGPL-3.0 with compliance.** We would bring selected modules in with their licence
   and copyright notices, attribute them, and take on the AGPL-3.0 obligations for the combined work. Rejected
   because:
   - it would tie this repository's licensing to AGPL-3.0 before the project has chosen a licence (out of scope
     here);
   - third-party licence obligations inside PumpGrok are unverified;
   - the code is built toward live execution, which this project excludes (recon note; brief §1);
   - the brief prefers an original lightweight implementation (brief §3 step 5).
2. **Run PumpGrok unmodified as an external tool.** Rejected. The brief forbids executing downloaded scripts
   merely because an article links them (brief §3 step 2), and the runtime must be our own deterministic,
   testable software (brief §2, §4).

## Consequences

- We write and test every component ourselves. This costs more engineering time, and our results cannot be
  presented as a reproduction of PumpGrok's behaviour.
- This repository's own licence choice is not constrained by PumpGrok's AGPL-3.0. That choice is still an open
  decision, outside this ADR.
- Fidelity to the sources depends on paraphrased parameters that have not been checked against the original X
  sources. Every baseline therefore stays labelled source-reported and unverified (source audit §1, §3).
- Reviewers should check new code and docs for verbatim upstream code, prompts, skill text or long article
  quotes. If reuse is ever proposed, it needs a new ADR that supersedes this one and includes a licence-compliance
  review.
- If the licences of the article or posts become known, revisit how much of their text, if any, may be quoted.
