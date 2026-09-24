---
paths:
  - "nansen/**/*.py"
  - "providers/nansen.py"
  - "dashboard/nansen_api.py"
---

# Nansen (phase 5): optional, paid, and never the source of truth

`providers/nansen.py` knows URLs. `nansen/` knows what the answers mean. A
provider module that starts making judgements is a provider you cannot
replace, so the split is enforced by the fact that `providers/nansen.py`
imports only `nansen.contract` (a leaf).

**Two switches, not one.** Every other provider answers the moment a key is
present, which is right for a free tier and wrong for a paid API: a key left
in the environment must not start spending. `NANSEN_ENABLED=1` is the second
switch and the default is off. With it off nothing opens a socket, and a
test asserts that by removing the socket constructor.

## What was actually verified (2026-09-24, against the live docs)

Not from memory, not from an SDK example. Re-verify before trusting this.

| Thing | Value |
|---|---|
| Base | `https://api.nansen.ai` |
| Auth | header `apikey` (+ `Content-Type: application/json`), POST + JSON body |
| Live family | `/api/v1/` |
| Historical family | `/api/v1beta1/` — a DIFFERENT family, not a version alias |
| Rate limits | free 15/s · 300/min; pro 75/s · 1,500/min; some per-endpoint caps |
| 429 | `Retry-After`, `X-Nansen-RateLimit-Scope`, `X-RateLimit-*`, `X-Request-Id` |
| Credits | `X-Nansen-Credits-Cost` per response — absent when rejected before pricing |
| Chains | `ethereum` `solana` `base` `bnb` `robinhood` — all five of RayTrack's |
| Robinhood from | 2026-04-30 |
| Pagination | `{page, per_page}` in, `is_last_page` out |

**The net flow path is SINGULAR: `/api/v1/smart-money/netflow`.** The docs
page is titled "Netflows". Nothing in a response tells you the plural is
wrong; the call simply 404s.

**Smart Money takes `chains` (an array); Token God Mode and Profiler take
`chain`.** Assuming either is a 400 that reads as an outage. It is recorded
per endpoint in `ENDPOINTS`, which is the only place a path or a parameter
name lives.

**`bnb` happens to match and `bsc` would not.** `CHAINS` is written down
rather than derived by lower-casing, and a chain outside it is UNSUPPORTED.

## The point-in-time rule, which is the one that can destroy Phase 4

Nansen's historical endpoints genuinely reconstruct a past state and resolve
labels as of the requested date. But the as-of is a **calendar day** and
RayTrack's T0 is a **second**. Asking for T0's own day returns a state
computed at the END of that day, so a T0 at 09:00 UTC gets fifteen hours of
future. The numbers would not look wrong — they would look good.

So `pit.as_of_for(t0)` anchors to the day **strictly before** T0's UTC day
and records the staleness that buys. Nothing else picks an as-of date; a
transport or a call site choosing one is how look-ahead arrives from
somebody who was only fixing a timeout.

**Knowledge time is always retrieval time**, for both families. A
point-in-time endpoint tells you what was true in March; it does not tell
you that you knew it in March. So `usable_for_training` allows a
reconstructed day in the MARKET world and refuses it in KNOWLEDGE, and
refuses a CURRENT_ONLY answer in both. A refusal keeps its reason: "the
layer was off" and "this would have been look-ahead" need different answers
and a column of nulls says neither.

## The rules that stop it becoming the truth

- **Nothing found is UNKNOWN.** An unlabelled wallet is a wallet Nansen has
  not labelled. Read as "clean" it becomes a reason to trust an address,
  which is a claim neither source made. A provider failure is ERROR — a
  fact about the provider, never about the subject.
- **It never overrides a scan axis.** `scan.with_nansen` appends evidence
  and leaves the STATE and the sample alone, so coverage and the verdict
  cannot move. `ASSESSMENT_VERSION` is 3 = v2 plus optional outside
  evidence; with the layer off a v3 reading gives v2's verdict, asserted by
  a test.
- **Nothing is blended.** `nansen_reconciliations` has no winner column and
  no averaged value. `CONFLICT` is separate from `DISAGREE`: a number can
  be split the difference and a claim cannot.
- **§19: a label never sets `funding_edges.is_exchange`.** RayTrack's
  canonical claim that an ADDRESS is a service is the funding allowlist;
  the edge flag is directional and means the money came FROM a service.
  `repo.service_flags` was fixed once for exactly this conflation.
- **A timeframe is part of a fact's identity.** The net flow endpoint
  returns four windows on one record; they are stored as four facts. There
  is no "the" net flow.
- **Credits, never dollars.** The provider quotes a credit cost per call and
  that is stored. The credit-to-dollar rate belongs to a plan this process
  cannot read, so a dollar figure would be invented. A cost never quoted is
  NULL, not 0.0 — zero over a hundred calls is a claim that they were free.

## Traps

- **`asyncio.run` opens a socketpair on Windows.** A no-socket test must
  build the event loop BEFORE swapping the constructor, or it tests asyncio.
- **EVM fixture addresses must look like EVM addresses.** `norm_address`
  lower-cases only `0x`-prefixed ones, so `"eR" + "c"*42` inserted with
  `.lower()` will never be found again. Same class as the base58 trap.
- **A label lives in `wallet_classifications`, with a SOURCE on it.** There
  is no `wallets.label` and no `wallets.is_exchange`.
- **Nothing runs on the scan path.** `nansen/worker.py` buys facts on its
  own budget; `nansen/evidence.py` is sync, read-only and knowledge-bounded,
  and is what the assessor reads. A scan assessed before its enrichment
  arrives has no Nansen evidence, which is UNKNOWN and not worth fixing by
  making a Telegram card wait on a provider.
- **Every GET route is free.** `POST /caselab/run` is the only route that
  can spend, which is why it is a POST: opening a page must never cost a
  credit.

## What the first live calls found (2026-09-24), which the docs do not say

**Credit costs are MEASURED, per call, from `x-nansen-credits-cost`:**

| Endpoint | Credits |
|---|---|
| `tgm/flow-intelligence` | 1 |
| `tgm/holders` | 5 |
| `smart-money/netflow` | 5 |
| `v1beta1/historical-top-holders` | 25 |
| `profiler/address/labels` | **100** |

**Labelling one wallet costs twenty holder pages.** `tgm/holders` returns
`address_label` for every holder on the page for 5 credits; the per-wallet
labels endpoint costs 100 for one. That is why `enrich` prefers holders and
why the per-wallet path is a last resort, and it is not in the docs.

**The free tier grants 10 credits a DAY** (`x-nansen-plan-notice`), resetting
midnight UTC. One holder call is half of it. `NANSEN_DAY_CREDITS` therefore
defaults to 10 rather than unlimited: an install nobody configured must not
be able to spend past the free grant.

**`x-nansen-credits-remaining` exists** and is the real budget signal — it
survives a restart and counts credits spent elsewhere. `gate.note_balance`
records it from every response.

**"Insufficient credits" is a 403, which `core` classifies as UNSUPPORTED —
a plan refusal. It is not one.** "You cannot afford this" and "your plan
does not serve this chain" need different actions. `providers/nansen.py`
re-classifies it as RATE_LIMITED, puts the provider in cooldown, and tells
the gate to stop. The API rate-limits credit FAILURES on their own counter
(`x-ratelimit-limit-credit-fails-minute: 10`), so a caller that keeps trying
while broke gets throttled for being unable to pay — and an affordable
endpoint is then blocked by an unaffordable one. Hence the gate refuses an
unaffordable call BEFORE making it.

**Verified working against the live API:** `tgm/holders` (ethereum and
solana), `smart-money/netflow` (the singular path), `tgm/flow-intelligence`,
and `v1beta1/tgm/historical-top-holders` with `as_of_date`. Every field the
adapter reads was present in every response.
