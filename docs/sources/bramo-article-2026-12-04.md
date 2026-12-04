# Source note: Bramo article (mirror), retrieved 2026-12-04

Retrieved by the lead via https://teapaw.org/itsbramo/article/2125628138247888904 (HTTP 200, ~23.6k chars).
Header date "Nov 25" (year inferred 2026 from embedded posts dated Nov 15/21, 2026). Paraphrased parameters;
short quotes only. Not verified against the original X article (x.com returned HTTP 402 to the fetcher).

X posts 2128580190146060683 (Bramo promo), 2118660158804959248 (st1ne), 2118428117597667708 (hanako):
HTTP 402 Payment Required; content NOT retrieved. The st1ne baseline (brief 6B) is therefore only the brief
author's transcription and stays unverified.

## Entry gates (article "gates.md" block and bot profiles)
| Gate | Parameter | Article wording | Boundary |
|---|---|---|---|
| SCOUT | min age | skip "under 10 minutes old"; "min age 10 min" | age >= 10 min passes |
| SCOUT | min liquidity | skip "under $20k liquidity" | >= 20,000 USD passes |
| GUARD | LP locked/burned | NO-GO "under 90%"; gates.md ">= 90%" | >= 90% passes |
| BUNDLE | insider+bundled share | NO-GO "own over 20%"; "<= 20%" | <= 20% passes |
| BUNDLE | creator share | NO-GO "holds over 5%"; "dev <= 5%" | <= 5% passes (CONFLICT, see below) |
| BUNDLE | top-10 share | NO-GO "own over 30%"; "<= 30%" | <= 30% passes |
| WHALE | wallet quorum | NO-GO "fewer than 3" listed wallets hold | >= 3 holding, none selling |
| WHALE | recent exit | NO-GO if a listed wallet sold this mint "in the last hour" | any sale in 60 min fails |
| HEAT | heat ratio | heat = vol_5m / (vol_1h / 12); NO-GO "under 3" | >= 3 passes |
| HEAT | sell pressure | NO-GO if 5m sells > buys; gates.md "buys > sells" | ambiguous at equality |
| HEAT | late entry | NO-GO "already up over 300% in the last hour" | <= 300% passes |
Wallet list: wallets.txt compiled from public leaderboards (no time-versioning described).

## Sizing / account
Flat 25-unit ticket ("never sized off the last win"); risk agent also says "max 2% risk per trade" (unreconciled).
MAX_OPEN 4. DAILY_LOSS_HALT -50 realized -> no new buys until next day.

## Exits (polled every 15 s)
Abort if: pool liquidity -30% from entry; any creator-wallet sale; one top-10 holder sells > 5% of supply;
5m sells > 3x buys; price -25% from entry. Take-profit: +50% sell 40%; +150% sell another 40%;
remaining 20% trails at -30% from peak. Time: exit if 6 h without reaching +20%.

## Discrepancies
- Creator threshold: gates.md/BUNDLE say <= 5%; embedded Nov 21 post and article section 14 say "over 25%" -> kill.
  Test both as separate frozen variants.
- Embedded Nov 21 post has "GATE 4 edge: score above 80"; no score gate in the article's own gates.md.
- Sell pressure: entry uses 1x, exit uses 3x.
- Residual after staged exits is 20% (brief said "residual" without the number).
- Promotional performance claims (152 trades/78% green, $101 -> $3,199, $100 -> $8,549, "214 rugs dodged"): unverified.

## Providers named
RugCheck (mint/freeze/LP/holders/insiders), DexScreener (liquidity, volume, buys/sells, token profiles feed),
pump.fun (new launches), Grok Bot/x.ai, X search, wallets.txt.
