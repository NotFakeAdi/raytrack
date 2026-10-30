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
likely / strong; `confirmed` does not exist. A *service* (exchange, router,
program) as the shared deployer is refused outright rather than scored low,
because a low score reads as a little evidence rather than none.

**Funding links and token transfers were removed entire** (owner,
2026-10-30, the 30 GB volume full: "remove funding links and token
transfers completely ... No trace found"). `token_transfers`,
`funding_edges`, `funder_kinds`, `wallet_clusters` and `cluster_members` are
in `schema.DROPPED_TABLES`; `retention.purge_funding_relationships` clears
the funding relationship kinds, the funding cursors, the moved-out /
airdrop / mint alert rows and `wallets.funder`. Links between wallets are
`same_deployer`, `co_trading` and repeated coordinated buys only. Do not
bring a stored funding or transfer table back without the owner asking.
`test_owner_funding_links_and_token_transfers_are_gone_without_a_trace`
fails on a production file that names one. Live reads that store nothing
stay: /scan's bundle check (holders' funders) and /toptraders' sent-away
check (`top_traders._sent_out`).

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

### Connections: a service is not a relationship

`intel/connections.py`, built on `relations.py` rather than beside it:
co-trading and same-deployer rows (`WEIGHTS`), a same-deployer link refused
when the deployer is a service (`audit/known_services.is_service`, the one
list).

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

- **`wallet_relationships` has one live writer**, the co-trading pass
  (`wallet_intel.derive_cotrading`). The Data Foundation page
  (`/intel/foundation`) shows the relationship counts so an empty graph
  cannot look healthy again.
- **Observation time is not chain time.** `trades.observed_ts` and
  `wallet_relationships.first_observed` say when THIS bot stored a fact; rows written
  before each column existed keep NULL and are never backdated from `ts`.
