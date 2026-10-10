# Alert ownership — who delivers what

Specification sections 29, 30 and 31. Section 31 is marked CRITICAL, and
this is the table it asks for.

**The failure this prevents:** the legacy wallet-alert path already sends a
Telegram card when a judge sees a whale, a fresh wallet or a dormant
re-entry. The wallet-first engine observes the SAME trades. Switch on a
second route without deciding who owns what, and the operator gets two cards
for one buy — from two systems that each believe they are the only one.

**The rule:** exactly one delivery owner per category. Where a new route
would replace an old one, parity is proved BEFORE the switch, never after.

---

## Legacy — live today, unchanged by RayTrack 2.0

| Category | Producer | Delivers to | Owner |
|---|---|---|---|
| `WHALE_BUY` | `audit/watch.py` judges → `app.py` card | Telegram alert rooms | **legacy wallet-alert** |
| `FRESHIE_BUY` | as above | Telegram alert rooms | **legacy wallet-alert** |
| `DORMANT_REENTRY` | as above | Telegram alert rooms | **legacy wallet-alert** |
| `LARGE_SELL` | DECLARED, no producer: it needs a hit of kind `'sell'` and no judge makes one (`producers.NOT_WIRED`) | — | **legacy wallet-alert** |
| `CONVICTION` | top-up on a held position | Telegram alert rooms | **legacy wallet-alert** |
| system / self-heal / QA | `ops/` | ops destinations | **ops** |

Nothing in RayTrack 2.0 touches any of these. No category above gains a
second producer.

## Wallet-first — declared, not yet dispatching

All ten are `DECLARED`: routeable and configurable, with the dashboard
saying "no producer yet" rather than offering a switch that cannot fire.

| Category | Computed by | Dispatches? | Duplication risk |
|---|---|---|---|
| `TRACKED_WALLET_BUY` | `wallet_alpha.observe_trade` | **no** | **Overlaps `WHALE_BUY` et al. on the same trade** — see below |
| `MULTIPLE_WALLET_BUY` | `services/confluence` (tracked confluence) | **yes**, home copy | none — it replaced the legacy CONVICTION cluster card |
| `TOKEN_MILESTONE` | `watch_evaluator` | **no** | none |
| `WINNER_DISCOVERED` | watch reaching 10x | **no** | none |
| `EARLY_BUYER_DISCOVERED` | `wallet_import.excavate` | **no** | none |
| `NEW_WALLET_CANDIDATE` | `wallet_import.propose_from_winners` | **no** | none |
| `WALLET_PROMOTED` | `wallet_lifecycle_events` | **no** | none |
| `WALLET_RETIRED` | as above | **no** | none |
| `WALLET_ROSTER_UPDATE` | `services/wallet_roster` (good-wallet roster changes) | **yes**, one periodic Home card | none — nothing legacy reports roster membership |
| `MID_TERM_SIGNAL` | nothing yet (§28) | **no** | none |
| `LONG_TERM_SIGNAL` | nothing yet (§28) | **no** | none |

### Why they are DECLARED and not LIVE

Because of what happened the last time this was asserted rather than
derived. Nineteen categories were marked LIVE because the underlying
intelligence existed — while nothing outside `ops/` called
`delivery.dispatch`, so all nineteen were routeable and permanently silent.
`producers.registry()` now derives the state from `WIRED`, and a test
compares both directions.

The wallet-first engine genuinely computes all ten. It **sends nothing**:
`observe_trade` returns a decision and leaves delivery alone, precisely so
that a single owner can be assigned deliberately.

### The one real overlap, and how it must be resolved

`TRACKED_WALLET_BUY` and `WHALE_BUY` can describe the same trade.

They are not the same statement. `WHALE_BUY` says *a judge classified this
buyer as a whale*. `TRACKED_WALLET_BUY` says *a wallet you chose to track
bought this* — and carries what the legacy card cannot: the wallet's win
rate, its usual multiple, how many other tracked wallets are in the token,
and the total tracked capital.

Before any producer is wired for it, one of these must be true:

1. The card says something the legacy card does not, AND the legacy card is
   suppressed for tracked wallets — one buy, one card, the better one; or
2. The categories are routed to different destinations by the operator, who
   is then choosing to receive both; or
3. `TRACKED_WALLET_BUY` is delivered only for wallets whose buy the legacy
   path did NOT alert on (no judge fired), making them disjoint by
   construction.

**Option 3 is the safest and needs no suppression logic.** Option 1 is the
better product and needs a parity test first: every trade that produced a
legacy card must produce exactly one wallet-first card, proven on real
traffic before the legacy path is switched off.

Until one is chosen and tested, nothing dispatches. A silent category is a
recoverable state; two cards per buy trains the operator to mute the
channel, and a muted channel loses the alerts that mattered.

## Tracked confluence (owner sections 44-46)

Several tracked wallets buying -- or selling -- one token inside a window is
ONE fact with ONE decider, `services/confluence.py`, run on the webhook path
after the trade is recorded (`app._confluence`). It has two delivery owners
that never overlap:

| Audience | Path | Kind / category |
|---|---|---|
| each room whose lists track the wallets (alerts on) | `alerts.deliver` | `confluence` / `distribution` |
| the home group (no opt-in; routes seeded on first use) | `ops/delivery.dispatch` | `MULTIPLE_WALLET_BUY` / `TRACKED_DISTRIBUTION` |

A room the home copy already reached gets no second card, and a member's
own single buy/sell card is not sent in a room the confluence card covers.
The legacy CONVICTION cluster (`db.cluster_for`, `alerts.cluster`) and the
lifetime-count MULTIPLE_WALLET_BUY pass are retired.

## Destinations (§30)

Unchanged: Telegram alert rooms, the admin DM, and Discord where actually
implemented. Authorization still lives in `notification_destinations`, and
no arbitrary chat id can be added. The wallet-first categories inherit that
machinery rather than introducing a second one.
