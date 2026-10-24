---
paths:
  - "intel/**/*.py"
  - "ai/**/*.py"
---

# The intelligence engine (`intel/`, `ai/`)

Trades, positions, scores, dormancy and connections: deterministic.

### The intelligence engine (`intel/`)

Phase 3, and additive like `data/`: nothing in `audit/` imports it, nothing in
the alert path calls it, and deleting the directory leaves the bot working.
**No model computes a blockchain fact here** — trades come from the readers
below, positions from trades, features from positions, scores from features, each step
readable and testable.

**A token transfer is not a trade.** One routed purchase produces five
transfers, two of them the same token in the same direction; counted as trades
that is five trades, three imaginary, and the wallet appears to have bought
twice what it did. A trade is paired inside ONE transaction — `flows.py` for
the webhook, `providers/evm_pairing.py` for EVM history — and anything unpaired
stays a transfer. Better no trade than a guessed one: a wrong trade poisons a
position, then an average entry, then a win rate, then a smart-money score,
and by then it looks like an opinion rather than a bug.

`intel/decoders.py` and `intel/trades.py` (pool Swap events, signed V3/V4
amounts, a `MIN_CONFIDENCE` gate) had no production caller and were deleted
on the 2026-10-09 brief. If pool-event decoding ever comes back, so do its two
traps: V3/V4 put both legs on one axis and use the **sign** for direction
(read unsigned, -1000 becomes 1.15e77, and V4's convention is the opposite of
V3's), and an unattributable swap must produce no trade at all.

**Scores are independent axes, and two collapses are forbidden**: high activity
is not a bot (rhythm, repetition and hours are — a busy trader and a bot both
make 400 transactions a week), and a large balance is not a verdict on
behaviour. `MIN_SAMPLES` is checked *before* any arithmetic, so a thin wallet
gets `None` — "we cannot say" — never a low score, which reads as a finding.

**Relationships never claim common ownership.** The levels are possible /
likely / strong; `confirmed` does not exist. A shared *exchange* funder is
refused outright rather than scored low, because Binance funds millions of
wallets and a low score reads as a little evidence rather than none. A funder's
fan-out travels with every relationship built from it.

Known gap, stated rather than hidden: nothing yet writes `transactions` rows,
so the automation features have no samples in production and `bot`/`arbitrage`
will return `None` there. The engine is correct; the feed is Phase 4.

## Three scores on the card, and why they are three

`intel/significance.py` scores the BUY (against market cap, liquidity, volume,
wallet worth, position, entry timing). `intel/signal.py` holds wallet quality
and combines the two into the SIGNAL SCORE the card leads with. They are kept
apart because a 60 meaning "good wallet, small buy" and a 60 meaning "unknown
wallet, big buy" are different events, and one number cannot say which.

**A single axis is not a score.** Both modules refuse rather than renormalise
down to one dimension. Measured 2026-09-08: a buy with no market cap, no
liquidity, no volume and no wallet worth scored **75 — "strong"** off the
first-entry dimension alone, and an unpriced buy scored **90 — "exceptional"**
off the signal type alone, which is just the badge at the top of the card with
a number painted on it. `significance.score` needs two dimensions and at least
one that compares the buy to the market or the wallet; `signal_score` returns
None when only `type` survives. Both say which inputs were missing.

**The alert path reads, never builds.** `signal.wallet_quality` calls
`profile.load` and never `profile.build`. `ai/enrich.for_alert` builds the
Claude context **only when a model is actually going to read it** — measured
2026-09-08, `context.build` falls through to `profile.build`, which walks every
trade and position the wallet has: **47 database queries per alert**, on a path
that had already produced its whole card from three. Two now. That is a third
of a millisecond on SQLite and 47 round trips against Postgres, so the test
counts queries rather than reading the source — a source check passes the
moment somebody restores the call.

**A low score never suppresses an alert.** Dormant, Freshie and Whale are
decided before any of this runs and are untouched. A weak buy prints LOW SIGNAL
beside an alert that still went out, because a score that deletes its own
evidence can never be evaluated. `alert_intel` stores what the scorer knew at
alert time and **holds no column that could name a future fact** — outcomes
stay in `alert_performance`, joined on `alert_id`. There is a test that fails
if a column here starts naming one.

`audit/render.py` still imports nothing from `intel/`, `ai/` or `data/`. The
payload carries everything the card needs, `MIN_GRADED` included — that is why
the threshold travels in `quality["trading"]["min_graded"]` rather than being
imported for one integer.

### Wallet verdict dimensions (`services/wallet_quality.assess`)

- **`EVIDENCE_STATES` is APPEND ONLY.** `wallet_verdicts`/`wallet_classes`
  store `evidence_rank` as an index; EXCEPTIONAL went on the end. Readers
  take "measured or better" as `EVIDENCE_STATES[EVIDENCE_RANK[RANKING_GATE]:]`,
  never a hand list (three hand lists missed EXCEPTIONAL).
- **Lifetime is not recent form.** `lifetime_quality` is the trader-quality
  ladder without the form gates; `recent_form` is the 90D word with 7D..1Y
  beside it, never substituted. `trader_quality` (alert names) is unchanged.
  The roster reads lifetime for a SILENT form only (`wallet_roster.
  quiet_route`: lifetime CONSISTENT+ while QUIET / DORMANT-unread);
  CONSISTENT / PROVEN need 40% / 45% of tokens in profit since VERSION 3.
- **`follow`: DO_NOT_FOLLOW has a basis.** `bad_record` / `not_a_trader`
  earn one glance line on the card; `insufficient_evidence` reads "not yet"
  everywhere -- thin data is not a bad record. It never holds an alert back.
- **Anti-lottery, scalpers, cold form (VERSION 4, 2026-10-25).**
  CONSISTENT / PROVEN / EXCEPTIONAL need `ex_top1_nonnegative`: realised
  > 0 AND realised without the best TOKEN (`realised_ex_top1_usd`, the
  ledger's; None with one token) >= $0 -- named in the funnel's `ORDER`.
  `SCALPER_FAST` (median hold < `SCALPER_HOLD_S` over >=
  `SCALPER_MIN_CLOSED` graded) is a concern AND a roster veto (`veto`,
  `veto_sql`'s `_NOT_SCALPER_SQL`, label SCALPER): no automatic promotion,
  a member is warned, never removed. `cold_form` (>= 6 graded in the
  ledger's `FORM_WINDOWS["14d"]`, < 25% won, realised < 0; unmeasured =
  None, never cold) is STORED by `refresh_verdicts` (`cold_14d`,
  `form_14d_*`, in `ALERT_COLUMNS`); 14D is never in `HORIZONS` (the page's
  windows). It is a brake on what is said UNASKED, never a verdict:
  `app._confluence` drops cold wallets from the HOME copy only (rooms that
  track them asked), and `alerts.cold_line` puts ⚠️ on every tracked buy
  card tier. `volume_surge` / `coordinated_buy` are token signals, not a
  wallet's, so the brake does not apply to them.
- **A non-trader is decided only under full coverage** (tracked or
  backfilled, >=3 transfers, 0 trades: `wallet_cleanup.non_traders`). With
  alerted-buys-only coverage "no trade" is "no trade SEEN".

## Dormancy is a comparison, not a threshold

`intel/dormancy.py`. The bug it exists for: a wallet that trades every nine
days, quiet for eleven, was announced as **DORMANT**. Eleven days is its
Tuesday. A fixed threshold cannot tell a wallet that STOPPED from one that is
SLOW, because the same gap means opposite things depending on whose gap it is.

So the current silence is compared against the wallet's **own** history —
episodes (a burst of nine transactions is one waking, not nine), median gap,
longest gap, active days. It costs no API call: `recentTs` is already in the
hit, because it is what the judge's gap walk read.

Three things that were wrong on the way and must not come back:

- **The maximum test cannot override the ratio.** A rigid rhythm has
  `max == median`, so any longer gap "breaks its record" — that scored 70 and
  printed DORMANT over a wallet keeping perfect time. Clearing the maximum
  nudges *within* the band the ratio chose.
- **Thin history is low confidence, not high.** Fewer than `MIN_GAPS` past
  gaps means there is nothing for the current one to be unusual against.
- **Unknown history is not an empty history.** An unreadable wallet is
  `unknown` with a reason, never "no activity".

Trading during the gap **disqualifies** dormancy outright (not a score
adjustment); transfers alone do not, because moving SOL is not trading. The
alert always still fires — detection is untouched, and only the headline and
the score change. `audit/render.py` reclassifies to RE-ENTRY / INFREQUENT
TRADER / ACTIVE ROTATOR from the assessment's own `headline`, so the
vocabulary lives in one module.

### Connections: an exchange is not a relationship

`intel/connections.py`, built on `relations.py` and `funding.py` rather than
beside them. `A → Binance → B` is sharing a bank; a graph that counts it
connects the whole chain to itself.

Two guards, catching different things: `funding.is_exchange` catches the hot
wallets somebody has identified, and `MAX_FANOUT` catches the ones nobody has —
an unlisted address that funded four thousand wallets is an exchange whether or
not it is on a list. The fan-out check is a DB query, so it runs on the ranked
few rather than every candidate; per-candidate it turned a 2-read alert path
into 12.

**Only a WALLET funder links anybody** (owner, 2026-10-14: a 25-wallet
"operator" drawn through fan-out-16 funders -- "real wallet or universal
airdrop wallet or exchange?"). `intel/funder_kind.py` is the ONE classifier,
from stored edges, labels and the owner's `/flag` (`flag_labels`; a flag
reaches `wallet_classifications` only when the flagged wallet alerts):
EXCHANGE (known service, exchange label, fan-out > `EXCHANGE_FAN_OUT` =
`connections.MAX_FANOUT`), PROGRAM (`KNOWN_PROGRAMS`, program labels),
DISTRIBUTOR (airdrop label; uniform small amounts in bursts to wallets MOSTLY
funded first by others; money into wallets >= 5 PERSON-LIKE other funders
created first -- `_person_roots`), CROWD (past `FUNDER_FAN_OUT_MAX`, nothing
else known -- never called a distributor), UNREAD (8+ recipients not all
read), else WALLET. The review's rules, each with its test:
- **A fleet is one operator.** Recipients whose first money was this funder
  were CREATED by it (a bundler's identical dust): WALLET, still linking.
- **No shared LIMIT across a batch** (`_first_edges`: first edge per
  (src, dst) server-side). A heavy funder starved the batch and a
  distributor read as WALLET; unread is UNREAD, never WALLET.
- **The alert path READS kinds** (`funder_kinds`, written by `Memo` in the
  worker's passes; `stored`/`from_stored`, flags overlaid live). It
  classified per funder and per related row: 24 round trips, not 12.
  The budget test seeds a funder of nine. No row under this
  `RULE_VERSION` = "not classified yet", links nobody. Pages use
  `verdicts` (stored first, live where none, never writes).
- **The rebuild** (`services/funder_rebuild`, once per `RULE_VERSION`, own
  thread): `before` STORED at the start; relationships and kinds resume
  from a cursor; the operator pass runs on EVERY pass (a cut never keeps a
  distributor's group); deleted pairs' wallets get their WALLET funders
  redrawn (`wallet_intel.redraw_funders_of`; the incremental
  `forget_funder` too -- a pair has ONE row). The worker runs
  `links_pass` (kick, hold until `ready()`, then the three derivations)
  in `asyncio.to_thread`; /health `linked_funders`, counts only.
`relations.funder_strength(kind=)` refuses every kind but WALLET. The
wallet page's `quality.shared_funders` and the FUNDING list's
`funder_kind` say each funder's kind ("linked through ... -- not counted");
a group's `member_tags` mark recipient farms (non-trader under FULL
coverage, nothing ever sent) and member DISTRIBUTOR / EXCHANGE / PROGRAM
(never CROWD). Stored edges are tracked/backfilled wallets only: a fan-out
is "at least N stored wallets" and WALLET means "no distributor evidence
stored", never verified.

**"Strong" requires two independent KINDS of evidence.** Five wallets sniping
the same five launches co-enter constantly without being related — that is a
pattern in the tokens, not the wallets — so one kind, however often it repeats,
is capped below the strong floor. The levels stop at `strong`; nothing claims a
shared owner.

**Relationship analysis is Stage 4** and is gated on the tier the bot already
computes. Measured: an ordinary alert costs **3** database reads, an escalated
one **12**. The test asserts both, because a single budget cannot express a
staged path.

### The data foundation (moved from the retired `autonomous.md`)

- **`is_exchange` answers about the SOURCE only.** It was set when EITHER
  end was a known service, so a deposit TO Binance looked like an
  exchange-funded wallet and every reader excluding exchange funding threw
  the row away. `repo.service_flags` returns `is_exchange` (src) and
  `dst_is_service` separately; `flags_at` NULL means "written under the old
  meaning, not re-asked yet".
- **The repair has to RUN.** `repo.reconcile_funding_flags` is pure;
  `wallet_intel.reconcile_funding_pass` does a bounded slice per pass on the
  `funding:flags` cursor (`data/cursors.py`) and parks at `MAX(id)` when it
  catches up. `/admin/api/intel/repair/funding-flags` is a forced re-run.
- **`wallet_relationships` had no live writer.**
  `wallet_intel.derive_funding_relationships` is it, on the
  `relations:funding` cursor; `relations.funder_strength` is the ONE curve
  it and `shared_funder` read. A funder above `FUNDER_FAN_OUT_MAX` relates
  nobody. The Data Foundation page (`/intel/foundation`) shows the graph's
  edge, relationship and cluster counts together so an empty graph cannot
  look healthy again.
- **Observation time is not chain time.** `trades.observed_ts`,
  `funding_edges.first_observed`, `wallet_relationships.first_observed` and
  `cluster_members.observed_at` say when THIS bot stored a fact; rows written
  before each column existed keep NULL and are never backdated from `ts`.
