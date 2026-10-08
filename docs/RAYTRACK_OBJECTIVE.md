# RayTrack — the product objective

**`RAYTRACK_PRODUCT_OBJECTIVE_VERSION = 2`** (`config.py`, reported on
`/health` as `product.objective_version`).

This file is the SINGLE canonical statement of what RayTrack is for. There is
no second one. `CLAUDE.md` and `.claude/rules/*.md` say how to work in this
repository; `SOURCE_OF_TRUTH.md` says where each fact lives;
`IMPLEMENTATION_PLAN.md` is historical. This says what the product is trying
to do, and therefore which changes are improvements and which are drift.

When a change cannot be justified against this file, it is not wanted —
however clever it is, and however well it works.

---

## 1. Primary objective

**A self-growing, wallet-first token intelligence system.**

The operator's intended experience, in their own words:

> "I give RayTrack a few hundred useful wallets. RayTrack watches them. It
> watches the tokens they touch. It learns which wallets repeatedly find
> winning tokens. It grows its wallet universe. It alerts me when something
> materially interesting happens. It runs without constant manual scanning."

Every sentence there is a requirement. The last one especially: a system that
needs the operator to keep scanning has failed at its job even if every
individual feature works.

## 2. The core loop

```
SEED / TRACK USEFUL WALLETS
  -> WATCH THEIR BUY / SELL ACTIVITY
  -> WHEN THEY BUY A TOKEN, AUTOMATICALLY WATCH THAT TOKEN
  -> TRACK MC / LIQUIDITY / HOLDERS / VOLUME / AGE / DEX
  -> CHECK OTHER TRACKED WALLETS
  -> CHECK DORMANT / FRESHIE / WHALE ACTIVITY
  -> KEEP TOKEN HISTORY
  -> EVALUATE TOKEN OUTCOME
  -> 2X / 5X / 10X / 20X MILESTONES
  -> IF WINNER: FIND FIRST 20-50 BUYERS
  -> EVALUATE THOSE WALLETS
  -> FIND REPEAT WINNERS
  -> CREATE WALLET CANDIDATES
  -> PROMOTE USEFUL WALLETS
  -> WALLET UNIVERSE GROWS
  -> REPEAT
```

The loop is the product. Any component that does not feed it, or consume from
it, is at best a utility and must not occupy primary navigation or primary
compute.

## 3. The wallet-first principle

**Wallets are the primary tracked domain. Tokens are watched because a wallet
touched them, not because they exist.**

Consequences that are easy to get wrong:

- The wallet-first path must NOT require `/watch` to have been run first. A
  tracked wallet buying an unknown CA is the normal case, not the exception.
- Chain-wide token monitoring is not the product. Scanning every token, or
  every wallet, is not the product.
- A wallet is described by many measured attributes, never reduced to one
  opaque score. "Why is this wallet tracked" must always be answerable with
  evidence: sample size, coverage, independent winners, recency.

## 4. DEX Radar — RETIRED (`.383`)

The radar was the SECOND way a token could enter the system. It is gone:
no worker, no route, no command, no tables. Chain-wide token monitoring is
named in section 1 as a thing this product is NOT, and the radar was that
with a funnel in front of it.

`docs/ARCHIVE_RADAR_AND_DEPLOYMENT_TRACKING.md` holds its architecture and
the measured numbers behind every threshold. The launch-tracking pipeline
("deploy intel") was retired in the same release and for the same reason —
its one table was 844MB of a 2,542MB store.

A token enters the system ONE way now: a tracked wallet buys it, or a
person asks for it by hand.

**The rule the radar was built around outlives it: never provider-spray.**
Anything that looks at many tokens must cost one call for the batch, not
one call per token — a feed that spends a provider call per candidate
costs more than everything else in this product combined. That is why the
radar was cheap, and it is why nothing may replace it with something that
is not.

## 5. Token Watch lifecycle

Sources: `TRACKED_WALLET_BUY`, `MANUAL_WATCH`, `SCAN`. `RADAR_DISCOVERY`
is a legacy, read-only reason (`universe.LEGACY_WATCH_REASONS`): the
retired radar's old watches keep their word, and no new watch can be
opened with it.
The UI must always show WHY a token is watched — the reason is part of the
intelligence, not metadata.

States: `DISCOVERED -> WATCHING -> ACTIVE -> MILESTONE -> WINNER`, plus
`PAUSED` and `ARCHIVED`.

Default 48 hours. No meaningful activity and no milestone: archive. More
tracked wallets buy: extend. 2x/5x: milestone and extend. 10x/20x: milestone
and winner processing.

**ARCHIVED is not DELETED.** History is kept, always. And a watch is never
extended forever without a stated reason — an extension with no cause is how a
bounded system becomes an unbounded one.

## 6. Wallet lifecycle

`SEED -> TRACKING -> PROBATION -> PROMOTED`, with `PAUSED` and `RETIRED`.

Newly discovered wallets begin on PROBATION for 7 days. Afterwards:
insufficient sample keeps probation; repeated strong outcomes promote;
repeated weak performance with enough sample retires.

Two rules that exist because both mistakes are tempting:

- **One loss is never enough to retire.**
- **One 100x is never automatically enough to promote.**

Promotion requires minimum sample, multiple INDEPENDENT winners, repeated
early entry, reasonable coverage, and recent relevance. Every promotion and
retirement records why, on what evidence, from which state.

Retired wallets remain stored, searchable and restorable.

## 7. Command semantics

**`/watch CA`** — watch this token through the same Token Watch system that
the wallet-first path uses. Not a separate mechanism. When a tracked wallet
later buys a manually watched CA, run the double-check: wallet identity and
history, win rate, usual multiple, trader type, other tracked wallets, whale /
freshie / dormant context, token history, early buyers, funding,
clusters, Nansen when enabled, current market state — **through existing
services, not by querying every provider separately.**

**`/watchlist`** — the TOKEN watch list. It does not mean wallets and must not
be repurposed to mean wallets.

**`/scan CA`** — a double-check of existing intelligence. If the CA is already
watched, show that state. If not, it may discover early buyers and open an
observation when justified. It is not a research essay generator.

**`/walletalpha`** — exactly one dedicated wallet-alpha command. Compact
output; everything important in it has a dashboard equivalent.

## 8. Alert philosophy

Alerts are **evidence, never prediction**. No guaranteed forecasts.

Each major alert is self-contained: what happened, the market state, the
wallet's history, why it matters in two to four facts, and the context that
changes its meaning. Unknowns are stated only where material — and a failed
lookup is never printed as a finding.

**One delivery owner per category.** Legacy wallet and deployment alerts
already exist; a second route delivering the same thing to the same
destination is a defect, not a feature. Aggregation is required: five tracked
wallets buying one token is ONE evolving card, not five identical messages.

## 9. Dashboard philosophy

**Minimal UI, maximum useful information — not maximum data.**

Seven primary concepts: HOME, WALLETS, TOKENS, DISCOVERY, SIGNALS,
INVESTIGATE, SYSTEM. Everything else lives in workspaces, tabs, drawers and
detail pages.

Every page answers: what, why, what changed, what can I do, what is unknown.
Backend implementation metadata never appears above actual intelligence.

The goal of any simplification here is **fewer primary concepts, not fewer
capabilities.**

## 10. Autonomous operation philosophy

The system runs without constant manual scanning. The core trigger is
**wallet activity + token radar + watched tokens** — never a model, never the
the engine, never Nansen.

Models stay shadow. The engine is the investigation layer. Nansen is optional
enrichment and the system must work identically with it switched off.

Cost order, always: existing canonical data -> cache -> cheap filter ->
targeted enrichment -> Nansen only when justified.

## 11. What this system must NOT optimize for

Named explicitly, because each one has looked like a good idea before:

- chain-wide token monitoring, or scanning every token or wallet
- provider-heavy universal discovery
- giant alert taxonomies in front of the operator
- a second AI brain, or any hidden duplicate reasoning system
- a second ML pipeline beside the existing learning system
- a second notification system beside the existing ledger
- dashboard complexity, KPI walls, or pages that exist because data exists
- proving success by counting pages, tables, migrations or passing tests

## 12. What success actually means

Not "the pages render" and not "the tests pass". The system succeeds when it
can import several hundred wallets, observe their trades, auto-watch what they
buy, track market state, detect other tracked wallets and whale / freshie /
dormant context, keep history, record milestones, evaluate wallet performance,
identify repeat winners, excavate the first buyers of winners, create and
promote candidates, retire weak wallets, run radar cheaply, alert meaningfully
without spam, survive routine operational failure, stay fast, and keep storage
under control.

Storage is on that list deliberately. On 2026-09-27 an unbounded table filled
a 4.4GB volume, every write began failing, and the operator was shown
"Tracking could not be saved." — a sentence about the one thing that was not
broken. A system that cannot keep its own house is not running autonomously.
