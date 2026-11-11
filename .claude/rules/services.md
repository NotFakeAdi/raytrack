---
paths:
  - "services/**/*.py"
  - "data/followup.py"
  - "data/tracking.py"
---

# Services: scan diffs, follow-ups, tracking

One implementation per operation, shared by Telegram and the web.

### Scan diffs and follow-ups: the two "what changed" engines

`services/scan_diff.py` stores a snapshot per **(chat_id, chain, token)** and
the next `/scan` reports what moved. Scoped by chat because two rooms have
looked at the same contract at different times, and "changed since the last
scan" means nothing if the last scan was somebody else's.

**A difference is not a change.** A position move needs BOTH 25% and $25.
Either test alone is wrong on real tokens: percentage alone reports a $12 dust
position tripling, dollars alone reports a whale trimming 2% of a large bag.
Two scans under `min_seconds` apart are treated as one — everything that moved
is the market moving. The token's own move leads the section, because a
position that grew 30% while the token grew 30% is a wallet that did nothing.
So both tests are on the QUANTITY (`uiAmount`; the $25 is that token change
at the scan's price), never on dollars that move with the chart, and
`_holders` reads the keys a scan row really carries (`positionUsd`,
`uiAmount`, `buys`+`sells`, `usdTotal` only when `usdKnown`): it read
`usd`/`scores`, which no scan writes, and the diff never fired in production.
Holder counts are diffed only when neither side is a floor (`ownersCapped`).

**Compare, THEN capture.** `for_scan` reads the previous snapshot before
writing the new one. The other order diffs a scan against itself and reports
nothing every time, which renders as "no changes" and is wrong rather than
absent.

`data/followup.py` answers what the WALLET did, which is the half a chart
cannot show. It reads rows the bot already wrote and **never fetches** — a
follow-up engine that read a chain would multiply the API cost by six per
alert.

**`unknown` is not `holding`.** On EVM the sweep sees buys crossing watched
pools and nothing else, so silence is silence; on Solana the token account's
own history is read, so silence is evidence. `basis` says which, on every row.
Getting this backwards would have the card claim it watched something it did
not.

**Only meaningful changes are SENT; every checkpoint is RECORDED.** A channel
that pings six times per alert to say "still holding" is a channel people mute,
and a muted channel loses the follow-ups that mattered.

The share sold is a **quantity** ratio. Proceeds over cost produced "sold 240%
of what it put in" about a wallet that sold most of a position after the token
tripled — that figure is a return, not a share. `tracking_service` computes it
the same way for the same reason.

**A follow-up never re-tells a buy (the $Dacity "ADDED" cards, 2026-10-21:
"looks like it's not reading the right buys").** `observe` judges the add
on the buys the room was NOT already told (`_told` / `_was_told`): the
signatures an earlier checkpoint of THIS alert counted (`told_buys` in its
detail; a checkpoint QUEUED, `significant=1`, counts -- a backlog observes
1h and 24h in one sweep), and what a LATER card in the same room told --
its own swaps (`told_sigs` on that alert) and buys after it once it has
follow-ups of its own. EXACTLY those: "any later card silences the period"
dropped a $20k add only the backfill stored because a $150 top-up came
later. The figure stays the whole since the alert; when the room heard part
of it, line 1 is the news ("ADDED $150 MORE") and the Buys row the whole.
Buys nobody priced, or swaps a top-up stored no row for (`clips_unstored`
on its alert), make it "AT LEAST". The share sold is over the alert's OWN
buy (`buy_qty` frozen on the alert, never "the latest buy near the alert",
which became one clip: "SOLD 168%" for 56%); over 100%, or over a bag with
unstored swaps, it is "share unknown" -- and an unknown-share sale is still
sent. The Alert detail page says "at least" from the same detail
(`added_floor`). Sells are still judged on the whole (an EXITED is re-sent
at 24h -- not yet fixed). `test_owner_dacity_added_*`.

**And nothing is sent to a room that did not ask.** `due()` joins `tracking`;
`observe()` does not. That split is the whole of the change made on
2026-09-09: every checkpoint is still recorded for every alert, so the history
and the dashboard timelines are complete, and only the *interruption* needs a
subscription behind it. The gate is a JOIN rather than a check in the worker
because two things call `due()` and a filter the caller has to remember is a
filter that is missing from one of them within a month.

## Tracking: an alert is a signal, not a subscription

`services/tracking_service.py`, and it exists because those two were the same
thing here and should never have been. Every alert used to schedule **six**
market reads and up to six Telegram replies whether anybody wanted them or
not — which is both the noise people mute and a provider bill nobody chose.

Work is in three tiers and only the third costs money:

| Tier | What | When |
|---|---|---|
| Free | Rows the bot already wrote — wallet events, position events, every follow-up checkpoint | always |
| Cheap | One passive market read per alert per horizon, batched per token | `repo.perf_horizons()`, **two** horizons now, not six |
| Paid | A tracking check that selected a TOKEN event | only for a token somebody asked about |

Measured 2026-09-09: 6 → 2 passive reads per alert, and 6 → 0 automatic
replies. The default subscription selects only wallet events, so it costs
**zero** provider calls for its whole life.

**The vocabulary lives in one module.** Which intervals exist, which events
exist, what a threshold defaults to, when the next check falls due — all in
`tracking_service`, because tracking is reachable from an inline keyboard, a
dashboard form and a scheduler, and three copies of "what does 15m mean" is
three chances for a subscription to be checked on a cadence nobody chose. The
dashboard fetches it from `/tracking/vocabulary` rather than keeping a list;
`audit/render.py` gets each event's display name **on the event**, the same
way `MIN_GRADED` rides in the alert payload.

**A /watch turns tracking ON (owner, 2026-11-06: "after I do /watch the
notifications are off keep them on").** A /watch is the room asking, so
this is not the unasked follow-up `wants` gates. `tracking_service.
follow_watch` is the ONE rule. Both paths reach it: `watch_service.start`
(the dashboard) and the Telegram `audit.command.start_watch`, through the
hook `watch_tracking_on` that commands.py sets, because audit/ imports no
service. It turns on `DEFAULTS`, the owner's preset: every wallet event,
1h + 6h, cost zero. It runs for the watch's own end (`NO_END`, "Until I
stop", for an endless watch, on `cardkit.NO_END_S`). A live subscription
keeps its choices and only gains time. A PAUSED or STOPPED one on an
EXTENDED watch is left alone. Every unwatch calls `end_with_watch`: /unwatch,
the Stop and Unwatch-all buttons, and `watch_service.stop` / `stop_all` /
`stop_everywhere`. Read the chain BEFORE the removal, or the last room's
entry is gone. Wallet digests (`wallet_tracking`) keep their own 14-day cap
and no "Until I stop", through `duration_seconds(names=, ceiling=)`.

**A checkbox that cannot fire must not exist.** The brief asked for a
`transfer` event. It is deliberately absent: RayTrack records no token
transfers (removed entire, owner 2026-10-30), so the box would be a control
that never does anything -- the "never print a claim the data does not
support" rule wearing a different hat.

**Two ceilings, and the second was not obvious.** `MIN_INTERVAL_SEC` (5m) and
`MAX_ACTIVE_PER_CHAT` (25) were not enough on their own: measured after the
first cut, a 5m subscription with a price threshold would take **288** market
reads over 24h — more than the entire bot spent per day before any of this.
So `MARKET_MIN_INTERVAL_SEC` (30m) throttles the paid half while the cadence
still governs the free half at full speed, and the panel **says so** rather
than quietly doing less than the form implied.

**Idempotency is the constraint's job, not the verb's.** `UNIQUE (chat_id,
chain, token)` means POST and PATCH both land on `enable()` and both upsert.
Pressing Save twice, or from two dashboard tabs, updates one subscription
rather than creating a second that double-sends every check — and it is the
constraint that guarantees it, because there are two front ends and only one of
them can be checked by reading a file.

**A watch has no length limit, and a bare `/watch CA` has NO END** (owner,
2026-11-06; it was 6h by default, 14 days at most). "No end" is a clock
`cardkit.NO_END_S` (100 years) ahead, so every `until > now` reader keeps it
live untouched; `cardkit.endless(left)` is the ONE reading, and every card
(`render._left_words`, `watch_started`, `watch_already`, `watch_list`) and the
dashboard's `Countdown` (`NO_END_S`, held to cardkit by a test) say "no end",
never "36500d". `parse_duration` takes any length ("300d"), past no end is no
end, and `NO_END_WORDS` ("forever") ask for it. The per-chat ceiling
(`MAX_PER_CHAT` 10) still holds. `test_owner_watch_has_no_day_limit_*`.

**Watching ≠ tracking.** Watching is "tell me when a wallet trips a signal
here"; tracking is "keep checking and tell me what happens after". A token can
be watched with tracking off, and that is the default. Neither implies the
other, and the watchlist prints both.

The Telegram form's draft lives in memory keyed by the MESSAGE, not in the
database. A form somebody abandoned must not become a subscription, and one
that survived a redeploy would be a subscription nobody pressed Save on.
Losing a draft to a restart costs one re-open; the other failure costs
provider calls forever.

### One scan ledger, one market state (`.165`)

`discovery_runs` is THE scan history: a Telegram `/scan` writes it through the
`audit.command.record_scan` hook (`wallet_discovery.record_scan`, local reads
only, after the card is sent; failed/timed-out scans recorded as FAILED), a
dashboard run through the POST route. `source` is TELEGRAM or DASHBOARD;
`telegram_id` is the identity, the username only a label. The legacy `scans`
table had no writer and is dropped (`schema.DROPPED_TABLES`). Discovery reads the top 50 holders
and keeps TOP WALLETS only, by the owner's categories (`.182`,
`wallet_discovery.category_of`): size from dollars -- whale $100K+, rich
$20K-$100K, the largest of the wallet, stablecoins or any holding
(`size_tier`) -- crossed with behaviour (dormant, freshie): whales, rich,
dormant rich, dormant whales, dormants, freshies, freshie rich, freshie
whales. The page SHOWS four groups (`.183`, `GROUP_ORDER`, `groups_of`):
Whales, Rich, Dormants, Freshies -- a wallet is listed under every group
its category names (a dormant whale under Whales AND Dormants), the
combination kept as the row's label. The owner rejected eight tiles as
"looking bad"; do not bring the combinations back as tiles.
/scan's classifier uses the same bands (`richUsd` 20000). The rest
are `NOT_NOTABLE` rows, never counted as excluded and never enriched. Every
read (`results`) applies today's rule to what each stored row proves; stored
rows are never rewritten. Per-window records (7/30/120/360D) come from
`run_records`, read from the ledger.

Market data on every surface goes through `services/market_state.describe`:
CURRENT (young and complete) / PARTIAL / STALE / UNAVAILABLE, with age,
source and missing fields. Never decide "LIVE" from age alone, and keep the
watch's own state (`watch_state`) apart from `market_state`.

### Discovery reliability: outcomes, Rescan all, live progress (master prompt 2026-10-14, section 3)

- **One outcome vocabulary** (`services/scan_outcome.py`, pure):
  PROVIDER_RATE_LIMITED / QUOTA_OR_KEY / TIMEOUT / INVALID_ADDRESS /
  UNSUPPORTED_CHAIN / EMPTY / PARTIAL / INTERNAL_ERROR / COMPLETE, each with
  `retryable`. Stored on the run (`stages.outcome`) by `run_pipeline` AND
  `record_scan` (the Telegram path classifies its error text), and on each
  re-scan row (`discovery_queue.outcome`). `SUCCESS` = COMPLETE, EMPTY --
  PARTIAL is never success. `combine` = the CONTRACT's (holders read, walk
  failed -> PARTIAL). The owner's Helius sentence (`HELIUS_MESSAGE`) only on
  Helius evidence (the client's exception type or words, or the quota
  state), never a key value; a keyless provider's 401/403 is a refusal
  (retryable), Helius's is QUOTA_OR_KEY (permanent until the env var is set).
- **A failed read is not a finding.** `audit/scan` raises a refused holder
  page as itself (it was "No holders found. Check the mint address.");
  only a list that ANSWERED empty is EMPTY (done, not failed).
  `run_pipeline` refuses a malformed address and a used-up Helius allowance
  (`helius_block`, quota state only, never the probe) BEFORE a run opens;
  wraps the holder read in `scan_timeout_s` (600s); a store write that did
  not land is read back and closed FAILED, never left RUNNING.
- **Stale runs are closed honestly** (`close_interrupted`): at boot every
  holder scan older than the process; on the re-scan worker's idle tick
  (`app._STALE_SWEEP_S`) any past `max(STALE_SCAN_S, timeout + 300)`.
  Walks close their own (`STALE_RUNNING`, `top_traders_queue.settle`).
- **Rescan all is ONE persistent job** (`discovery_jobs` + `discovery_queue.
  job_id`): `create_job` skips unsupported chains, bad addresses, rows
  already live and contracts whose latest holder scan finished inside
  `fresh_seconds()` (6h) with a STORED COMPLETE/EMPTY and no walk owed
  (unknown is not complete), counting each reason; a second press JOINS the
  ACTIVE job. Rows run as `RESCAN_SOURCE` (stored DASHBOARD, `rescan_job`
  in the context): holders, then a walk asked as `top_traders_queue.RESCAN`
  -- claimed after every person's ask, never ahead of one, traders behind
  every person's scan in the backfill line. `finish`: retryable failures
  back off BASE*2^(n-1) (<= 900s), FAILED after `MAX_ATTEMPTS`; a Helius
  quota refusal goes back QUEUED with no attempt (the worker claims no
  Solana row while `helius_block`; walk asks requeue, `_requeue_for_quota`).
  `recover` puts a dead process's RUNNING rows back. `cancel` keeps rows
  (CANCELLED + reason); `retry` re-queues failed/cancelled/partial; `clear`
  never deletes the ACTIVE job's rows ("stop" cancels them). `finalize`
  freezes the summary on the idle tick.
- **Progress is computed, never stored** (`job_status`, from the rows and
  their walks on every read): queued / running / paused / completed /
  partial / failed / cancelled; processed of total, success / partial /
  failed / skipped by reason, holders, traders (each walk once), ETA only
  from OBSERVED throughput after `ETA_MIN_SAMPLES`, the blocker (Helius
  first, then a backoff). It rides `/discovery/queue` -- the page's one
  poll, `live` tier while anything moves -- with `scans_running` (holder
  runs RUNNING now, so a single "Run holder scan" survives a reload) and
  `fresh_seconds`. `ScanProgress.tsx` fetches nothing.
- **A contract says its last try** (`recent_contracts` ->
  `_attach_last_attempt`): a NEWER holder scan that failed or is running,
  beside the older finished result the row shows.
- **Track D (2026-10-14): PRESERVE OLD DATA, honest outcomes, one
  sentence** (`test_owner_a_failed_or_refused_rescan_never_replaces_...`,
  `..._malformed_paged_and_unsaved_scans_...`, `..._every_scan_outcome_says_...`).
  - A contract's row is its newest holder scan that READ holders
    (`_HAS_HOLDERS`, `gid` in `_contract_groups`); a newer DONE scan with no
    holders (Base's "returned no holders -- worth asking again") is a LAST
    TRY beside it, never the row. `good_scans_of` is the one read of "the
    saved result" (run page `preserved_run_id`, the POST route, the job's
    failures); it is None when it failed -- said as neither kept nor missing.
    `recent_contracts(chain=, token=)` is the page's read-back of one row.
    Each row carries `found` {holders, traders, good, traders_why}
    (`_attach_found_counts`, 2026-10-15): what `run_check` would count for
    its run -- kept holders, the token's traders (`_discovery_trader_rows`,
    `_discovery_traders`' one query) unless notable-only, good = on the
    roster over both -- in one holder read, one trader read and one
    `_verdict_states`; traders None with its why while the walk has not
    answered; a failed read attaches nothing. A test holds it to
    `run_check`.
  - MALFORMED_RESPONSE (`audit.answers.MalformedResponse`, a JSON decode
    error, `httpx.DecodingError`; never a bare KeyError -- that IS ours)
    and NOT_SAVED (`analyse` checks `_persist`'s count; a final write that
    did not land; no run opened) are their own codes, retryable, never
    success. The EVM holder reader keeps a later page's refusal / the clock
    as `HolderPage.partial_why` -> `stats.holdersPartial` -> PARTIAL; Solana
    pages are unsorted, so a refused page fails the whole read (a top 50
    over some pages is the top of a sample). `record_scan` closes like
    `run_pipeline` (analysis raised -> FAILED at once; read-back).
  - `scan_outcome.sentence` is the ONE line per outcome (what happened /
    what was kept / the action): a key only on key or quota evidence, by
    env var NAME; the Helius advice only on Helius evidence; `gave_up` (a
    job row that ENDED) names the job's Retry, a waiting row "the job will
    retry". Readers attach it (`with_sentence`); it is never stored, so a
    wording change reaches old rows. Beside it rides `fact` (`act=False`:
    what happened and what was kept, no action) for a reader that says
    the action itself -- Discovery's row on a chain refused NOW. The page shows it; the raw why only in
    collapsed Technical details.
  - **The review's rules (each with a `test_review_trackd_*`).** A key the
    provider REFUSED ("invalid api key", a keyed 401/403) is never "not
    set": `_KEY_INVALID` before `_KEY_MISSING`, the action "check the key".
    A store that refused a write inside `analyse` (`store_failure`: locked,
    full, read-only, connection gone -- never a bare OperationalError, a
    bad statement is ours) is NOT_SAVED via `analysis_failed`, whose whys
    `classify` reads back the same way. `sentence(job_live=)`: a row the
    job gave up on while the job still runs points at its own Rescan and
    the Retry "once the job has finished" (the route 409s while ACTIVE).
    `severity` (critical key/quota, high not saved / ours, medium worth
    retrying, low permanent) rides `with_sentence` and `_explain` -- it is
    the state AT the try; what refuses a scan NOW is `blocked_now()` (the
    Helius allowance used up, else the key not set; state only, never a
    request; a chain absent = not read), served on `/discovery/contracts`.
    `never_read_contracts` (`_failed_only_newest`, the same read as
    `retryable_failed_contracts`) serves the contracts whose every scan
    failed on `/discovery/contracts` (`never_read`: actionable rows, then
    the permanent ones -- listed, so the severity tiles count what is shown). A failed / quota-held walk says `_walk_said`'s
    sentence (`sentence` + `outcome`), and `_outcome`'s line names a failed
    walk by its word, never the exception; Scan History's rows carry the
    sentence. The job's ETA counts the contract in flight (what is left of
    the observed time) and is ON HOLD (`eta_state`, why in `eta_basis`)
    while one runs past `max(2 x per, per + 10s)`.
- **The adversarial review's rules (each with a `test_review_discovery_*`).**
  - A provider refusal is never a verdict: `_PROVIDER_DOWN` / a 5xx status /
    `ExplorerDown` / an httpx transport error are PROVIDER_RATE_LIMITED
    (label "provider refused"), checked BEFORE the address words -- the EVM
    holder refusal says "not a token with no holders", and a bare "not a
    token" filed Base's routine Blockscout refusal INVALID_ADDRESS,
    permanent. "That contract does not answer on <chain>" is the explorer
    answering 404: INVALID_ADDRESS. A status (5xx, 401/403, 429) counts
    only right after a word naming HTTP, a status, an error, a refusal or a
    provider (`_STATUS_CTX`): our own "top 500 holders: KeyError" read
    "provider refused" and held its chain.
  - A walk a refusal cut short (`coverage.stopped`) is PARTIAL: `walk_links`
    adds `stopped` (a text test, decoding only the flagged walks), `combine`
    and `run_outcome` read it; a Rescan ask never reuses such a walk
    (`recent_run(complete_only=)`, `start(complete_only=)` for
    `BULK_ORIGINS`).
  - Rescan all also takes `retryable_failed_contracts` (no finished scan,
    newest holder scan FAILED retryably -- the quota-refused /scans), ONE
    set (`rescan_all_items`) for the press and the button's count (the
    contracts route's `failed_only`, so a ledger of failed scans only can
    press it); `create_job`'s `failed_only` is OF THE ADDED, never of the
    asked. `_recent_reliable` reads the CONTRACT
    outcome: FRESH_COMPLETE skips, WALK_OWED ("top traders still being
    walked") skips, a retryable EMPTY (the EVM "returned no holders") never
    counts as reliable. A press with nothing to do opens NO job (`job_id`
    None).
  - Provider-aware cooldown: a row ending PROVIDER_RATE_LIMITED / TIMEOUT
    holds its CHAIN until its `next_at` (`cooling_chains`, read inside
    `claim_next`); a row that gave up keeps the backoff it would have waited.
    The hold is the job's blocker when no row is backing off
    (`cooling_detail`: the give-up's words, `retry_at`) -- a contract that
    gave up is FAILED, so no waiting row carried the reason.
  - Cancel stops the row in flight (`finish` -> CANCELLED when its job is
    CANCELLED; `claim_next` never claims a cancelled job's row). No row is
    ever left QUEUED under a cancelled job: `cancel` marks the JOB before its
    rows, `finish` settles by a conditional UPDATE after its write (never a
    read before it), and `recover` CANCELs a cancelled job's RUNNING / QUEUED
    rows instead of putting them back. Retry: only
    `retryable` failures and cancelled rows; a PARTIAL row gets only what it
    is missing -- its walk (`top_traders_queue.reask`, the run's own request
    row back to QUEUED) or its holders; 409 while another job is ACTIVE;
    stamps `discovery_jobs.resumed_at`, and elapsed / ETA count from it
    (`timed_from`). A job ends on the last row OR walk it waited for
    (`walk_links` `finished_at`); a resumed one only on what ended after the
    resume, else its end is unknown (no "took"). `job_status.retryable` is
    the button's N.
  - `finish` stores a REDACTED why (it is served); the worker passes the
    classified why. `POST /discovery/queue` runs `create_job` in a thread;
    the worker's idle `finalize` / sweep too. A queued walk's `position` is
    `claim_next`'s order (people first) and its why is the quota while
    `helius_block("walk")`.

### Bulk scan: chains, cancel, the instant ping (2026-10-25)

A paste resolves its chain PER ADDRESS (`discovery_queue.bulk_chain`:
base58 is Solana whatever the hint; an 0x address takes what
`audit.evm.resolve_chain` read, else an EVM hint, else stored evidence).
`cancel_batch(job_id=None)` is THE cancel of a paste (no id = the newest
running BULK job; never a Rescan job): POST `/discovery/cancel-batch`,
Telegram `/cancelscan [id]` (admin-only, like bulk scans) and BulkScan's
"Cancel queued scans". `bulk_alpha_hit` -> `app._bulk_alpha_ping`: a
bulk-scanned token a Good member (meeting the rule today) or a tracked
wallet holds -- among the holders THAT run read -- is said at once to
the pasting chat, else the home group, once per token per batch (recorded
in the job meta first); `render.bulk_alpha_ping`.

### Winner excavation (`.394`)

`wallet_import.excavation_pass` runs on the wallet-alpha clock: a watch at
5x+ with liquidity >= $25K and cap >= $100K is dug ONCE
(`token_watches.excavation`), one per pass. Solana reads the LAUNCH first,
never `trades`: stored buyers are mostly our own tracked wallets that
bought later, and `record_buyers` keeps the lowest rank, so a stored-first
pass would stamp them #1 for good. Every buyer is evidence
(`winner_buyers`); only wallets early in ANOTHER winner become candidates
(`propose_from_winners`).
- **One walk, two answers (owner, 2026-10-14: "I need more wallets").**
  The walk is a TOP-TRADERS walk: `excavate_winner` opens a TOPTRADERS run
  asked from `top_traders_queue.WINNER` (`start(fresh=True)`, pool from
  ONE read of the loop's `market_for` -> `pool_for`; none handed = 30 with
  why) and runs `top_traders.execute(sig_budget=30, keep_walk=True,
  pause_s=0.5)`: <= 30 signature + 6 + 4 parse = 40 Helius calls (45 at
  the 100 pool), against 31 + a separate 20-call walk. Its traders are
  `rank`ed, recorded as plays (role trader), join All wallets
  (`_discovery_traders` reads `ALL_WALLETS_ORIGINS`) and the scan line
  (`adopt`) even when the launch was not reached; the first buyers come
  from the walk's EARLIEST slice only (`_first_buyers`: `earliest_sigs`
  when the walk left an unread gap). The bar stays 5x: there is no 3x
  milestone (2x | 5x | 10x | 20x) and on 2026-10-14 every Helius call on
  the shared key was rate-limited.
- **The review's rules (each with a `test_review_more_wallets_*`).**
  How a walk ends is `_launch_outcome`: `coverage.stopped` is set ONLY by
  a refusal, so short of the launch with a stop -> FAILED (retried), with
  no stop -> PARTIAL (final, history beyond the budget) -- a refusal was a
  final "not reached within 1,000 signatures". The launch slice is parsed
  FIRST (`walk_solana(earliest_first=True)`, `earliest_complete`): a
  refused newest page costs the traders' completeness, not the buyers.
  Traders already recorded (a finished winner walk of the token, any age
  -- `_winner_walk_done`; or `recent_run` at >= the pool) -> LAUNCH ONLY
  (`_launch_walk`: newest 0, earliest 1, <= 31 calls, no run). Digs are
  counted (`token_watches.excavation_attempts`/`excavation_why`); at
  `EXCAVATE_MAX_ATTEMPTS` (4) -> GAVE_UP, final, with the reason. Worst
  case stated at the constant: 144 walks a day x 40 (45) calls, each up
  to 6 HTTP requests. A winner walk's traders sort BEHIND every person's
  scan and never push one out (`wallet_backfill.WINNER_REASON`, see
  `providers.md`), and winner walks are out of default Scan History,
  `_contract_groups` and the ops "scans" check
  (`top_traders_queue.not_winner_walk`; the TOPTRADERS filter and
  `run(id)` still show them). /health `state.winner_excavation.today`:
  `winners_excavated` = SOLANA OK/PARTIAL only (`evm_from_stored_trades`
  beside it), `traders_from_winners` / `traders_queued` from each
  winner's NEWEST finished walk (never summed across retries), `walks`
  on the pass; None before the first pass, not zero.

**Candidates are triaged on the DASHBOARD, never in Telegram (`.396`).**
`wallet_alpha_alerts.announce_pass` (deleted on the 2026-10-09 brief) used to post a card for every PENDING
candidate each pass; once delivery worked the home group read it as spam.
NEW_WALLET_CANDIDATE is in `producers.NOT_WIRED`, the card function is gone,
and `/walletalpha` shows a count pointing at the page. The inbox is
`wallet_import.inbox` (`GET /admin/api/candidates?status=qualified|tracked|
rejected`, mapped from the ONE `state` column -- no second status column);
Track/Reject are `POST /admin/api/candidates/{wallet}/track|reject`.
`wallet_import.track` is the candidate half for the dashboard and the
old `wc|t|<id>` Telegram button: it tracks through `tracked_wallets.track`
(below) in the owner's list in a tracking room, then PROMOTES onto
PROBATION; the route resyncs the webhook. With no modal body it leaves
alerts as they were and writes NO name (a default label shadowed the
nickname). `candidate_pass`
only raises the history read of 3-winner candidates with no verdict.
`promote_ready` was deleted (the 2026-10-09 brief): it read `wallet_metrics`,
which exists only for wallets already in the universe, so it never ran. `retention.prune_stale_candidates` deletes
undecided rows untouched 14 days and REJECTED rows 14 days after rejection;
`winner_buyers` keeps the evidence, so a wallet can come back. NEVER a
dormant wallet's row (the 2026-10-14 brief: a bad dormant is never
deleted by any pass): `registry.dormant_among` per chain, and a dormancy
source that could not be read keeps the whole batch (`prune_wallet_plays`
and the machine-retirement floor in `data/universe.py` do the same).

### Dormant wallets: one population, two named sides (the 2026-10-14 brief)

`registry._dormant_evidence` is THE definition (alert type, Discovery
category/groups, watch tag, alert_intel dormancy check, the verdict's
sticky `dormant_first_at`, `wallet_classes.dormant`); `known_dormant`,
`dormant_among` and `dormant_population` all read it, so what the Dormant
page lists is what retirement, cleanup, retention and the deep history read
protect. `services/dormant.split` covers the whole population (wallets with
no graded sighting join with nothing graded), names the sides
`SPLIT_LABELS` (Good / Proven Dormants, Bad / Unproven Dormants) -- the
ledger's "good" is GOOD-ROSTER MEMBERSHIP (`_roster_of`), never the
form-based trader quality, which no dormant wallet can reach (the quiet
route review: a roster dormant sat on Bad / Unproven) -- and puts
`wallet_backfill.history_coverage` on every examined row plus a per-side
`coverage` summary -- two batched reads per chain inside the 10-minute
cache, no new clock. A population-only row has `last_sighting_ts` None
(it never re-entered) and its newest evidence in `last_evidence_ts`.

### Top Traders from Plays

A PLAY is why RayTrack found a wallet, never whether it is good: one
`wallet_plays` row per (chain, wallet, token, source), written ONLY by
`data/plays.record` -- `/toptraders` (role `trader`, full record on the
token, entry/exit quality, consistency, `strong`) and the winner excavation
(role `early_buyer`, entry only: P&L NULL, never 0). The verdict beside
it is the stored `wallet_verdicts` row, read at request time. The rank on a
token is never the verdict: `top_traders.promote_pass` proposes a candidate
only for a STRONG play whose wallet's own record is >= MEASURED and not
POOR, and stamps `proposed_at` so the same play never proposes twice (a
rejected wallet returns only on a NEW strong play). A candidate's
`found_reason` starts with its source name; `wallet_import.universe_source`
reads it, so approval keeps `top_traders` / `archaeology` / `discovery`.
**A copyable play (2026-10-25):** `top_traders.copyable_play` refuses a
play that sold more than `UNBACKED_SELL_RATIO` (1.15x) what it bought on
the token (an airdrop or a transfer in) or bought under `MIN_COPY_BUY_USD`
($50); `strong_of` names it and the realised / return-% turns of `rank`
skip it, so `promote_pass` never proposes one (it reads `strong`).
`wallet_cleanup.scheduled_preview` classifies daily but never over a
person's unapplied preview (apply only takes the NEWEST run).

**Every /scan and Discovery run also walks its token's top 30 (`.399`).**
`wallet_discovery.request_top_traders` is the ONE entry, called by
`record_scan` (a thread: always QUEUED) and `run_pipeline` for DASHBOARD
and RESCAN runs -- a job-less bulk re-scan from the queue records
NOT_REQUESTED; a Rescan-all job's contract walks as `RESCAN`, queued behind
every person's ask (the master prompt 3.4: "walk top traders with the pool
rule"), one walk at a time as always, reused inside REUSE_SECONDS. EVM is
UNSUPPORTED on the run; `SCAN_TOP_TRADERS=0` is OFF. Started on the loop
when the slot is free (paced, `BACKGROUND_PAUSE_S`), else QUEUED in
`top_traders_requests` and drained ONE at a time (`top_traders_queue`):
when a walk ends (`execute`'s finally -> `after_walk`, a gap later), from
the wallet-alpha loop, and by a thread's `kick`. Never two walks; never
dropped; every queued ask for the walked token rides the one walk. The
link is both ways: the run's `stages.top_traders` + the request row, and
the walk's token context (`set_token` MERGES it -- a bare context erased
who asked). `discovered_wallets` merges the linked tokens' trader plays
(by TOKEN, not walk id) into ONE row per wallet, `found_as` holder |
trader | holder+trader (+watch, see the roster section); the filter is
inclusive and is applied after the cached (chain, order) list, so it never
multiplies the cache.

**Scan modes: notable / traders / both (owner, 2026-10-11).**
`wallet_discovery.SCAN_MODES` is the one vocabulary (`scan_mode_of` parses
a word, `modes_vocabulary` feeds `/discovery/vocabulary`). DECISION: no
word = "both" = today's behaviour exactly -- the holder card / run plus the
background walk; the /scan card is byte-identical at 30. "notable" = the
holders only, the link NOT_REQUESTED "notable holders only, as asked", no
card line. "traders" = the walk ALONE, a TOPTRADERS run asked from
`SCAN_TRADERS` (Telegram, `commands._toptraders_start`, shared with
/toptraders: one scan spent) or `DISCOVERY_TRADERS` (`start_traders_scan`
-> `top_traders.begin`, 422 EVM / 409 BUSY) -- never a holder-less
discovery run (every latest-run reader would read "0 holders"). An unknown
second word gets the usage before a scan is spent. `stages.scan_mode` is
stored; `scan_mode_of_run` reads it (walk = traders; legacy: NOT_REQUESTED
= notable, else both). A traders-mode walk's traders join All wallets
(`_discovery_traders` adds walks whose context says `*_TRADERS`); a typed
/toptraders walk stays out. LIMITATION: a traders ask while a walk runs is
BUSY, not queued; no Telegram follow-up reports the outcome (the run page
does; good wallets are still announced by the roster digest).
**The pool: 30, or 100 above a VERIFIED $50M cap.** `top_traders.pool_for`
is the one pure decision (CURRENT `market_state` reading with price and
cap; GeckoTerminal's FDV stand-in, stale, no price, no reading -> 30 with
`why`). /scan decides it from its own `market_for` reading in the card hook
(`scan_top_traders(market=, read_at=)`) and `record_scan` walks at THAT
decision (card and walk never disagree); Discovery from `token_summary`
(`mcap_is_fdv`, `market_source`); typed walks via ONE `read_pool`. The
pool rides the link, the request row (`top_traders_requests.pool`) and the
walk's context; `recent_run(min_pool=)` never answers a 100 ask with a 30
walk; queued riders walk at the widest pool (`widest_pool`, read BEFORE
`start`); `result()` / the panels print the walk's own `candidate_cap`,
`realised_cap` and `pool.why`, never the constant.
**One verdict view, provenance, honest outcome.** `_verdict_states` is the
ONE read of "good" for found wallets (roster label/reason for GOOD,
`wallet_roster.judge` for NOT_GOOD, `_not_judged_why` otherwise): All
wallets, the walk panel (`_walk_block`) and `run_check` all call it. Rows
carry `verdict_label/reason`, evidence, coverage, `first_seen/last_seen`
(the `wallets` row), the play's `discovery_run_id`/`found_via`, and -- on
the PAGE slice only -- `found_from` (each entry with its `run_id`).
`run_check` adds `mode`, inclusive `by_role`, `overlap`, `insufficient`
(failed / read with no trades / "NOT YET"), `pending`, `walk`
(`_walk_status`, shared with `top_traders_of`) and `outcome` {code, text,
parts}: GOOD_FOUND > PENDING > NO_CANDIDATES > INSUFFICIENT_HISTORY >
NONE_HOLDERS / NONE_TRADERS / NONE_BOTH -- never a NONE_* while anything
is unprocessed, and waiting is never "not good".

**Scan -> good wallets is ONE path (the 2026-10-09 brief).** A scan's kept
holders and walked traders are read in the backfill's scan line (see
`providers.md`) and judged when their read lands. Each `discovered_wallets`
row carries `verdict_state` GOOD (on the `wallet_roster` table -- so the
count is the Good wallets tab's, never a second reading of the verdicts) /
NOT_GOOD (a verdict, not on the roster) / NOT_JUDGED with `verdict_why`
(not read yet / read, no trades / read, waiting for its verdict / read
failed -- a failed read is never a finding), and `group` (`groups_of` of
the scan-time category; a trader no scan kept has none). `verdict` and
`group` filter after the cache like `found_as`; each filter's counts
(`verdict_counts` keyed by `verdict_state`, `found_counts`,
`tracked_count`) are over the rows the OTHER filters keep -- the whole set
with none set (the 2026-10-14 UX pass:
`test_ux_all_wallets_counts_each_filter_over_the_rows_the_others_keep`);
`verdict_counts` is None when found-as TRACKED cannot be read (never three
zeros). Page rows carry `tracked` (None unreadable), `sells` (0 = buys
only; None with no position row) and -- for a `limit` up to the route's
cap, never the export's -- `win_records` {90d, all} from
`wallet_overview.window_records`, the Good list's and the wallet page's
record (the review: the verdict's STORED 90D disagreed with the page it
opened; a failed read is `records_error`, rows None);
`wallet_export.gather_discovered` passes both (its `**_ignored`
would otherwise swallow them). `run(id)["wallet_check"]` (`run_check`,
stored reads only) counts one run: found = kept holders + traders not
already holders; read / waiting / failed / not_queued add up to found;
judged; good, up to `RUN_CHECK_NAMED` (50) named. Waiting is never "not
good". Each named good wallet carries `role` (traders when found among the
token's traders, `also_holder` when the scan kept it too -- once, never
twice) with `trader` (`_trader_figures`: total / realised / open bag /
return %, unknown kept unknown) or, for a holder, `position_usd` and
`worth_usd` from the scan; ordered traders by P&L then holders by position.
Discovery's run page leads with exactly these (the 2026-10-14 report).
- **No candidate from repeat sightings.** `_propose_repeat_discoveries`
  (top holder in 3 tokens -> candidate, no record checked) is gone; a found
  wallet is good by its verdict, and leftover PENDING rows age out (14d).
- **Each scan once in Scan History.** With no `source` filter, `_run_where`
  leaves out a TOPTRADERS walk linked to a scan (`top_traders_requests.
  walk_run_id`) and every WINNER walk (`not_winner_walk`); a typed
  /toptraders walk stays, the TOPTRADERS filter
  lists every walk, and a walk still opens by id on its run page
  (`/admin/discovery?run=`; an old Top traders `?run=` link redirects).
- **"The latest run of a contract" is its latest HOLDER SCAN** (the
  2026-10-10 "empty" report: MAX(id) picked the scan's own walk -- "Scans
  2", "not ranked", a page of no holders). `recent_contracts` /
  `all_scanned_contracts` share `_contract_groups`: newest non-TOPTRADERS
  run per (chain, token), `scans` counts those, `walks` sits beside; a
  contract only ever walked falls back to its walk (`walk_only`). The user
  page and live feed (`query_service._NOT_WALK`) count scans, not walks.
  `run(id)` says `kind`; a walk carries `asked_by_run` + `walk_counts`, and
  `top_traders_of(walk id)` returns the walk's OWN rows (it was None).
  `run_check(walk id)` checks the walk's OWN ranked rows (a typed walk has
  no `top_traders_requests` row: "0 found" sat above 30 traders); an
  unfinished/failed walk has no check (None, no panel), never 0. The walk
  tile is "No P&L" (`no_pnl`); `below_cut` = with a P&L - ranked.
- **Every latest-run reader leaves walks out**, Nansen too: `nansen/worker.
  candidates` has `COALESCE(source,'DASHBOARD')<>'TOPTRADERS'` (a walk's
  NULL holders_read was refused as "read 0 holders" and the marker blocked
  the real scan's enrichment for good).
- **Top 30 by TOTAL P&L on the token (the same report: $QI's 68 traders
  ranked 2).** `rank` sorts by `total_usd` = realised + unrealised, where
  unrealised is the open bag at `_token_facts`' `mark` minus its cost --
  only when the WHOLE bag carried a priced cost. Neither half known ->
  counted, not ranked. Every row keeps `realised_usd`, `unrealised_usd`,
  `total_usd`, `pnl_basis` apart; `strong_of` still needs a realised exit
  (a paper gain is never strong). A walk stored before has no basis and
  every surface says realised. The review's rules, each with its test:
  - **The pool is EXACTLY N unique wallets** (master prompt 2026-10-14,
    section 5; it was the UNION of three top-N cuts, up to N + 60 under a
    "top 30" heading). `top_traders.interleave` takes the best
    not-yet-taken wallet of the TOTAL, then REALISED, then RETURN-%
    ranking, round after round, until N (fewer only when the rankings hold
    fewer); `kept_for` names the ranking that took it, shown in total
    order; `by_total` + `realised_extra` + `return_extra` = the pool, and
    the walk stores `pool_rule` "interleaved" (`POOL_RULE`). Realised takes
    turns because cut by total alone, 35 paper-gain holders pushed out 10
    real +100% sellers ("Strong plays: 0"). The return ranking (the
    2026-10-14 report: "top traders based on pnl $ and pnl %") ranks
    `return_pct` only where `return_cost_usd` -- the priced cost the return
    is OVER, what its sales took out -- is >= `pct_min_cost_usd()`
    (`TOPTRADERS_PCT_MIN_COST_USD`, $250): by % alone a $5 buy sold at 50x
    fills every slot. Unknown return is never ranked; infrastructure is
    excluded before any ranking. Only a realised PROFIT and a POSITIVE
    return take the realised / return turns (the Discovery review: in
    strict turns a $-80 seller was "top realised P&L"); a ranking with
    nothing positive left gives its turns away. Every surface states the
    COUNT the pool holds, "up to" the cap when fewer (`pool_sentence(...,
    count)`, the card's "3 in turn ... (up to 30)", `poolWords`). A walk
    adds at most N wallets to the scan line. A walk stored BEFORE has no `pool_rule` (`pool_rule_of` -> "union"
    when `by_total` is stored) and every surface keeps its old words for it
    (`pool_sentence`, the /toptraders card note, the Discovery panel); an
    interleaved walk's panel reads "N of top 30". The /scan card's "top 30
    traders" line is unchanged -- it is now exactly true.
  - **The mark is `_mark_of`**: the MEDIAN price of the newest
    `MARK_TRADES` (5) priced trades of >= `TOPTRADERS_MARK_MIN_USD` ($5) by
    non-infrastructure wallets, within `MARK_WINDOW_S` (1h) of the newest.
    Never one trade: a trade's USD is the fee payer's lamport change, rent
    and tips included (a 0.004 SOL buy implied 2x). Every surface says what
    a bag was valued at and when (`mark_usd`/`mark_ts`, `_mark_words`).
  - **Tokens sent out leave the bag** (`legs_of` reads the fee payer's
    outbound non-trade movement from the transaction in hand,
    `_sent_out`, as a `transfer_out` row -> `replay`'s pro rata branch;
    nothing is stored). Never priced, never a trade, never a mark; a wallet
    seen only sending is not a trader. LIMITATION: an unchecked SPL
    transfer names no mint, so the walk never sees it.
  - **No realised figure is two facts** (`realised_state`): "none" (never
    sold) or "unknown" (sold, no sale priced; `realised_why`). Every
    surface says "realised unknown" for the second, never "nothing".
  - **`wallet_plays`**: `MARKED` is the newest walk's, never COALESCEd, and
    a row carrying a total takes realised/return from the SAME walk
    (`plays.WITH_TOTAL`). A finished walk retires the mark of every play of
    the token it did not rank (`plays.retire_marks`: unrealised NULL, total
    = realised, evidence says why; `pnl_state` `open_unmarked`).
- **A partial walk is never "top 30" (the 2026-10-15 Cali report: "Top
  traders — 30 of top 30" over $1-$30 traders of a $268K token, from the
  newest 1,000 of at least 10,000 transactions).** Each `test_cali_*`:
  - `top_traders.scope_of(coverage)` is THE words (`headline` "Most
    profitable in N of [at least] M transactions read (...)", `caveat`,
    `seen_floor`, `launch`); `result()`, `_walk_block`, `_walk_counts`,
    `recent_run` (-> `scan_top_traders` -> the /scan card line), the play's
    evidence (`walk_scope`, `_SCOPE_KEYS` -> the Top traders tab) and
    `pool_sentence` read it. A complete walk keeps every old word; the /scan
    line is byte-identical then (the card suite holds it).
  - **The size floor** `rank_min_size_usd()` ($100,
    `TOPTRADERS_RANK_MIN_SIZE_USD`): `trader_stats.size_usd` = max(priced
    in, priced out + held at the mark); under it COUNTED (`dust`), ranked by
    none of the three; `below_cut` excludes dust. Said on the card's fold,
    the panel and the note.
  - **The launch search** `launch_sig_calls()` (20, signatures only, 1
    credit each): a walk short of the first signature keeps walking
    signatures so its earliest slice IS the launch; parse budget unchanged;
    `coverage.launch_search`; an explicit `sig_budget` (the winner
    excavation) gets none. `walk_budget` `max_calls` 40 / 45.
  - **Read the full history** (`ask_full_history`, POST `/discovery/runs/
    {id}/top-traders/full-history`, `id` = the walk or its scan): ONE
    `top_traders_queue.FULL_HISTORY` row keyed on the PARTIAL WALK (`depth`
    full, the walk's own pool), never linked into the walk's stages
    (`_link` skips it); `start_one` walks the deepest rider asked
    (`walk_budget(depth=FULL)`: `deep_sig_calls` 50, `deep_parse_pages`
    120), from the walk's own door; `start(depth=FULL)` reuses only a
    COMPLETE walk (`recent_run(full_only)`). The cost is said first
    (`full_history_estimate`, a floor as "at least ... at most"); refused
    (409, the reason on the control) while `helius_block("walk")`, while one
    is queued / running, on a walk that IS a full read. When it lands
    `_relink_deepened` moves every scan the partial walk answered to it
    (`deepened_from` on the link), unless a refusal cut it short.
### One Track (owner sections 39-43)

`services/tracked_wallets.py` is THE Track: Telegram `/add`, the dashboard
modal (`POST /admin/api/wallets/{chain}/{address}/track`) and the candidate
inbox all call `track()` and write the same `personal` entry (categories
`alerts_on`, per-wallet USD `thresholds`, `tracked_since`). An admin's /add
in a tracking room IS the owner's Track; anyone else's /add elsewhere is
`save()` -- their own list, exactly as before. An explicit name from the
dashboard or an admin is the canonical nickname; a member's never is.
- **Every `personal` reader walks `_lists()`, a snapshot, never `_db`.**
  Writers hold `_lock`; readers (workers, the webhook loop) do not, and a
  concurrent /add mid-walk raised "dictionary changed size", which
  `wallet_terminal.tracked_of` swallowed to None: a tracked wallet judged
  untracked. A test fails on any other function iterating `_db`.
- **Rooms come from configuration, never a typed id.**
  `personal.tracking_rooms()` = `CHAT_IDS` + `config.GODFATHER_CHAT_ID`;
  the routes 400 on anything else, and `wallet_tracking` (the scheduled
  digest) refuses and never sends to a stored typed room.
- **Only categories that can fire are offered** (`trackprefs.ALERT_KINDS`):
  buy, sell, new position, heavy DCA, large position change -- all decided
  in `app.evaluate` from what it already read (`trackprefs.signals`), gated
  per recipient in `alerts.deliver`. Token transfers out, airdrops and
  mints are neither recorded nor alerted (removed entire, owner
  2026-10-30). EVM is save-only.
- **Bars are dollars per category**; an unpriced leg falls back to the SOL
  bar and is never $0. An entry with no `alerts_on` is a pre-category list
  and keeps its old behaviour (`legacy_alerts`).
- **Tracked Wallet Performance** (`performance()`, `GET /tracked-wallets`)
  is the ONE ledger batched per chain, cached 45s, no provider call; a
  wallet with no trades has None, never $0. Accumulated buy size is the
  ledger's `invested_usd` per open position (lifetime priced buys,
  `invested_floor` when a buy was unpriced); DCA adds carry their dollars
  (`dca_usd_7d`, priced adds only, `*_floor` when one was not). The payload
  carries `generated_at` (the BUILD time, kept by a cached read) and
  `cache_ttl_s`; the page prints both, and every sum over priced positions
  says its coverage (`valued_positions` / `unvalued_positions`, "at least").

### Tracked confluence and distribution (`.397`)

`services/confluence.py` is the ONE rule for "several tracked wallets moved
one token together"; the old CONVICTION cluster (`db.cluster_for`,
`alerts.cluster`) and its SOL-sized knobs are gone. It reads the durable
`trades` table (USD, so a USDC-paid buy is never $0) for live webhook trades
only -- a history backfill must never fabricate a confluence -- inside
`confluence_window_min`, counts a wallet only past `confluence_min_usd`, and
counts operator-linked wallets ONCE (`token_intel.crowd`). Buys need 2
independent wallets, sells (`TRACKED DISTRIBUTION`) 3. The dedup key carries
the window bucket and the tier (independent count, capped at 5), so a
member's DCA sends nothing and a card goes again only when the tier rises.
It runs from the webhook loop AFTER `_record_leg` (the trade must already be
in `trades`); the home copy goes through ops delivery as
MULTIPLE_WALLET_BUY / TRACKED_DISTRIBUTION and names only wallets tracked in
a home room or in the universe -- a DM list's wallet never appears there.
Solana only: nothing streams EVM tracked wallets.
- **Sized on what each wallet KEPT** (`kept`): bought minus sold
  back inside the window, the USD pro rata on quantity. The per-wallet
  floor, `combined_usd` and the combined bar all read `net_usd`; the card
  row shows the gross `usd` with "sold back N%" (`moved_back`). A $1,000
  buy sold 90% back is $100 kept -- under the floor.
- **Covering vs cooldown are two key sets, never one.** `covering_keys`
  (this bucket and the last) CARRIES the trade: the member's single card
  is suppressed "carried by the confluence card". `cooldown_keys` (buckets
  b-2 .. b-ceil(cooldown/window), `CONFLUENCE_COOLDOWN_MIN`, default 240)
  only means "not news yet": NOT `covered`, so the member's own card rules
  still apply. The home dispatch returns `COOLDOWN` with the home rooms as
  `cooling`, and `app._confluence` skips those rooms per room too -- their
  earlier per-room row is a skip (sent_at NULL), so `db.notified_any` alone
  would re-send there. In buckets: the quiet is "about" the cooldown.
- **Materiality from the bag** (`attach_bags`, ONE `positions` read per
  leg, before `evaluate`, only once the candidates reach the floor): a
  seller whose KNOWN share is under `data.followup.SIGNIFICANT['sold_pct']`
  is `light` (imported, never restated); a buyer whose KNOWN growth is under
  `CONFLUENCE_MIN_ADD_PCT` (0 = off, the default; the owner picks a bar) is
  `light`. Unknown share or growth always counts -- `positions` folds
  trades only, so a bag sent away reads larger than it is. "first buy on
  record" only when every recorded buy is in the window; never "new
  position".
- **The 💡 line** (`alerts._crowd_why`) only when there is no 🔗 line (one
  WHY): "K of N consistent or better" from the stored verdicts, first buys
  on record / bags up N%+, sells "K of N sold {sold_pct}%+ of their bag"
  (known shares only; `sold_pct` rides in the payload). Positive counts
  only, whole clauses while they fit.

### The good-wallet roster (`.399`)

`services/wallet_roster.py` is THE definition of a good wallet (`is_good` /
`judge`), from STORED verdict columns only: trader quality CONSISTENT+ or
lifetime PROVEN+ or the QUIET ROUTE, vetoed by DO_NOT_FOLLOW, POOR or
`not_a_trader`; no verdict is UNKNOWN -- never added, never warned.
`judge` decides PROMOTION and a member's warning, NEVER removal (below).
`wallet_roster` is a CATEGORY over the one wallet store (one row per
PROMOTED wallet), never a second wallet list. `refresh_verdicts` calls
`observe` after each write, compared against the ROSTER TABLE (a previous
verdict may be in an older rules vocabulary). The roster TABLE is what
"good" means everywhere a count is shown: All wallets' GOOD rows, a run's
wallet check and the Good wallets tab all read it. A scan's wallet joins it
as soon as its read lands (`wallet_backfill._verdict_after`), not when the
10-minute sweep reaches it. Traps:
- **MEMBERSHIP IS PERMANENT (owner, 2026-10-14, master prompt 6.2: "NEVER
  automatically remove a promoted wallet").** Membership is distinct from
  today's quality. No sweep, rules wave, `build`, cleanup, retention or
  dormancy pass deletes a roster row: `observe` on a member whose verdict
  no longer meets the rule returns LAPSED and `repo.roster_lapse` stores
  the warning on the row (`lapsed_at` = the FIRST pass that found it under
  the rule, kept across passes; `lapsed_label` / `lapsed_why` = `judge`'s
  word and why, kept current) -- no event, no card; `repo.roster_meets`
  clears it when the rule is met again. `build` counts `lapsed` and
  `held_out`, and its `removed` is always 0. `warnings(row)` is the ONE
  reading (the Good row's `good_warnings`, the wallet page's
  `quality.roster.warnings`): "no longer meets the rule since <date>: <why>"
  or, for a member still meeting it in a WEAK / FLAT quarter, "recent form
  weak/flat" -- nothing invented for an unread form. An ALERT reads
  `roster_label` NULL for a lapsed member (`V.for_alert`): a card says what
  the wallet is today. The funnel compares the replay with members meeting
  the rule (`lapsed_at IS NULL`) and says `roster_lapsed` apart.
  `test_refresh_verdicts_promotes_a_wallet_and_never_takes_it_off_the_roster`,
  `test_owner_a_member_under_the_rule_is_kept_with_its_warning_...`.
  **ONE EXCEPTION: BOT BEHAVIOUR (owner, 2026-11-04: "eliminate all wallets
  which have a bot behaviour ... 5-7% gain buyers, and bot shows 80%
  winrate").** `wallet_quality` BOT_LIKE (median winning trade under
  `BOT_MEDIAN_WIN_PCT` +15%, >= 10 graded, >= 5 wins) is a veto (`VETO_BOT`,
  "BOT-LIKE", in `veto_sql`), and a MEMBER carrying it or SCALPER_FAST
  (`BOT_CONCERNS`) is removed by `remove_bot` -- from `observe` and `build`
  -- through `repo.roster_remove_manually(silent=True)` as actor
  `BY_BOT_RULE`: no card, the manual row keeps what it took, the rule never
  re-adds it, Add back works, and an added-back wallet is never removed by
  it again. /health `wallet_roster.removed_as_bots`; the Good page marks
  them "by the bot rule" (`BOT_RULE`), never "by you". VERSION 5's wave
  takes roster members first (`sweep_verdicts`' ORDER BY).
  `test_owner_bot_like_wallets_are_eliminated_from_good_wallets`.
  **THE FILTERS (owner, 2026-11-12, after hand-checking Good wallets on
  GMGN).** `wallet_quality.filter_concerns` adds four concerns, each a veto
  (`veto` + `veto_sql`'s `_NOT_FILTERED_SQL`) that REMOVES a member
  (`RULE_CONCERNS` -> `remove_by_rule`): HIGH_FREQUENCY (> 20 trades a day
  it traded, the 90 days to its OWN last trade; bot rule), SMALL_APES
  (fewer than half its newest apes -- first buy + buys inside 10 min --
  at $1K under a $500K cap / $3K above; an unknown cap judged only where
  both floors agree; an unpriced ape is no size), OPEN_LOSSES (held bags'
  unrealised loss >= 50% of realised; ONLY over a book a COMPLETE balance
  read under a day old reconciled -- `ledgers(held_by=)` -- so a bag sent
  away is never a loss) and EMPTY_WALLET (worth < $1K from a read <= 2
  days old); the last three by `BY_FILTER_RULE` ("filter rule", the Good
  page's "by the filters"). Unread is never a concern. `iter_wallets` and
  `context_for` hand assess the stored read (`wallet_terminal.portfolios`).
  `services/wallet_conviction.py` keeps those reads fresh on the
  wallet-alpha clock: Solana members, then wallets good but for a balance
  filter, read older than 12h, 15 a pass, `snapshot_holdings(fill_prices=
  True)` (Jupiter prices what DAS left unpriced, so a rug is valued, never
  $0 by default; Zerion never asked), then `V.expire` + `refresh_verdicts`
  (observe removes). A failed read touches nothing; /health
  `wallet_roster.conviction`, `removed_by_filters`. VERSION 6.
  `hard_veto` now applies every veto BEHIND a "not yet" DO_NOT_FOLLOW
  (it returned None and disagreed with `HARD_VETO_SQL`).
  `test_owner_good_wallet_filters_pace_apes_open_losses_and_an_empty_wallet`.
  The adversarial review's rules, each with a `test_review_roster_*`:
  - `lapsed_basis` says what `lapsed_at` IS: NULL = the pass that found it
    (a start date), `added_back` = added back already under the rule --
    "under the rule when added back", `since` None. Every reader handing
    `warnings` a row selects `LAPSE_COLS`.
  - A warning is said on EVERY surface that calls a member good:
    `_verdict_states` carries `verdict_warnings` (All wallets, a run's
    `good_wallets[].warnings`, the walk panel), `trader_counts`
    `good_under_rule`, the dormant split keeps it on the Good / Proven side
    with `roster_warnings` and a "roster: ..." decided-by line, and the Good
    / discovered / dormant-split exports have a warning column
    (`warning_text`).
  - The card: an added row whose roster row is lapsed NOW (`under_rule`,
    `_card_rows`) is "added back · under the rule" (or "promoted · under
    the rule now"), its word only as "was X"; the meta is "N on Good
    Wallets, M under the rule" (`lapsed_count`), never "N good now" over
    lapsed members.
- **Only the OWNER removes a wallet, and the rule never puts it back.**
  `remove` / `restore` are the ONE implementation (dashboard POST
  `/wallets/{chain}/{address}/roster/remove|restore`, a 409 with the
  service's sentence on a refusal). `repo.roster_remove_manually` is one
  transaction: the roster row goes, `wallet_roster_manual` (one row per
  wallet, its CURRENT state: `removed` 1/0, who/when/note of each side, and
  the label/reason/entered_at it took -- nothing destroyed) and a REMOVED
  event (kind `manual`, `actor` "dashboard") are written. `repo.roster_join`
  (every automatic promotion) refuses a wallet with `removed`=1 inside the
  same transaction as its INSERT, and `build` holds those out
  (`held_out`); `_verdict_states` calls one NOT_GOOD `REMOVED_LABEL`, never
  "joining the roster". `restore` (only a wallet removed by hand) judges
  now: good -> today's word; under the rule -> the word it had plus the
  warning from the start; an ADDED event kind `manual`. The wallet's
  verdict, trades, registry row and discovery records are never touched.
  Manual events are exempt from `retention.prune_roster_events`.
  `test_owner_a_wallet_removed_by_hand_stays_off_through_every_sweep_...`.
  The review's rules: the manual row keeps the roster row's warning
  (`lapsed_*`) and the FIRST promotion's `entered_at` (a second removal
  never overwrites it); `restore` under the rule reuses the kept warning's
  start, else `LAPSED_ADDED_BACK`. A store that did not answer is
  `unavailable` -> 503 (a refusal stays 409); the routes run the
  transaction in `asyncio.to_thread` and evict the wallet's cached pages.
  A removed wallet is out of every "not on the roster" list too
  (`wallet_roster.REMOVED_SQL` in `watch_sql` and `promising_sql`: no
  Worth watching row, no promising Helius pages), and the funnel counts a
  removed wallet the replay calls good as `held_out_by_owner`, out of
  `replayed_not_on_roster` and `agrees` (`_removed_keys`).
- **The quiet route (owner, 2026-10-14, the funnel's counterfactual B:
  "Good / Proven Dormants").** `quiet_route(v)` = `is_silent` (QUIET, or
  an UNKNOWN 90 days on a wallet DORMANT now or at an assessment inside
  the form's window: the sticky `dormant_last_at` against the row's
  `assessed_at`, `recently_dormant` -- one trade turning DORMANT into
  ACTIVE must not demote it before a 90-day form exists) AND lifetime
  CONSISTENT+; `judge` applies it AFTER the vetoes and after the trader /
  lifetime-PROVEN routes, `route` "quiet", reason "lifetime CONSISTENT
  record, dormant (recent form QUIET); ...". Labels claim only the record
  (review): "PROVEN DORMANT" = the LIFETIME route (PROVEN+) while DORMANT;
  "CONSISTENT · DORMANT" = the quiet route while DORMANT; "CONSISTENT ·
  QUIET" = the quiet route while activity is QUIET (never ACTIVE);
  otherwise "LIFETIME <word>" (card and dashboard lower-case them; the
  owner's page names "Good / Proven Dormants" stay). Silence
  only -- a WEAK / FLAT quarter never qualifies; a one-hit record is capped
  below CONSISTENT on both ladders, so it never gets here. The vetoes are
  the STORED follow verdict's (computed from trader quality): a quiet
  wallet on PARTIAL data whose follow says "not yet" stays out (the funnel
  counts them, `dormancy.silent_vetoed`). The rule is expressed ONCE, in
  Python: every consumer reads the roster ROW (`ON_ROSTER_SQL`, so Worth
  watching never lists a quiet-route wallet) or calls `judge`; anything
  that hands `judge` a row must select `activity_state`, `dormant_last_at`
  and `assessed_at` too (`build`'s `_VERDICT_COLS`, `V.ALERT_COLUMNS`,
  `wallet_discovery._VERDICT_COLS`, the funnel's `_VCOLS` / `scenario`
  row, which passes the STORED mark and the replay's time) or a DORMANT
  wallet with unread 90 days is judged not good and the build warns it
  (it removed it before permanent membership).
  A stored row `judge` calls GOOD with no roster row yet (between a deploy
  and the wave/build) is NOT_JUDGED "good on the new rules, joining the
  roster at the next pass" on every found-wallet surface, never NOT_GOOD.
  The Dormant page's Good / Proven side is roster MEMBERSHIP
  (`dormant._roster_of`; `judge` over the replay only if the table will not
  answer), and an alert's good WHO word / `verdict_name` reads
  `roster_label` (joined into `V.for_alert`, same one read) -- a waking
  lifetime / quiet-route wallet is "Consistent dormant wallet" / GOOD
  DORMANT BUY, its LIFETIME word, never its trader quality.
  `test_owner_a_proven_dormant_...`, `..._lucky_one_hit_...`.
- **The silent baseline.** Changes are `silent=1` while any verdict the
  sweep can reach is on an older `wallet_verdicts.VERSION` (a rules-change
  wave) or before `build` reconciled the roster at this VERSION
  (`schema_meta` `wallet_roster_baseline`). Without it the first run named
  every wallet already good. A wave counts only REACHABLE verdicts
  (registry + trades), or a straggler would hold it silent for ever.
  VERSION 3 (2026-10-14) is the 40% / 45% profitable-token line: its
  promotions are silent events, no card
  (`test_owner_the_rules_change_re_judges_..._silently`).
- **Announced only when delivery ACCEPTED it** (`wallet_alpha_alerts.
  roster_update`: sent, folded or held for a digest -- not observe mode,
  not OFF, not every send failing); otherwise PENDING with the why on
  /health. The dispatch subject is the window's own, so a second update
  inside the 3-minute coalescing bucket is never "folded" unseen.
- One card per `ROSTER_DIGEST_MIN`, netted (added and removed inside the
  window is nothing), three entries (CARD SYSTEM v3) shared by the kinds
  below, one first to each kind that has any, so a removal is never
  pushed off.
- **PROMOTIONS AND MANUAL REMOVALS ONLY (master prompt 6.2, SUPERSEDES the
  four kinds below for new events).** `pending()` and /health's `pending`
  read `ANNOUNCED_SQL` -- every ADDED, and a REMOVED only with `kind`
  manual -- so an automatic DEMOTED / went-quiet event left pending by the
  old rules is never carded, never counted in "−N", never marked announced
  (it stays in the change log as it was; `removed_as` / `legacy_quiet`
  still read old rows). 🟢 "added back" is the owner's re-addition; 🔴
  "removed manually · was <word> · <note>" (the note a tail, dropped
  whole when it does not fit). A window whose changes the card may not say
  is marked said (`NETTED`). The silent baseline still prevents floods.
  `test_owner_the_home_card_names_promotions_and_manual_removals_only`.
  The history of the old kinds follows.
- **Four kinds, one card (owner, 2026-10-14: "distinguish newly
  discovered, promoted, demoted").** PROMOTED 🟢 (an ADDED event, with
  where it was found -- `_sources`, the first `found_from` entry of a
  `DISCOVERY_KINDS` kind -- and the stored win rate); DEMOTED 🔴 (a
  REMOVED event; `judge`'s bare "trader quality X — CONSISTENT or better
  is the line" is printed as "recent form weak/flat" when the 90-day form
  is the failed gate, else no reason ("now promising" says it) -- a good
  form is never named as the reason). Since the quiet route EVERY new
  removal is DEMOTED: a good wallet leaving silent and unvetoed had its
  LIFETIME fall, and `judge`'s why says so ("lifetime PROMISING, under
  CONSISTENT, no recent form" / "recent form unread"; the card shortens
  it while it fits); counted in "−N". `observe` stores the classification
  on the event (`wallet_roster_events.kind`, promoted / demoted, written by
  `repo.record_roster_event`) and the card and `recent()` read it
  (`removed_as`), never today's verdict. QUIET 💤 is RETIRED for new
  events and kept for rows with NO `kind` (written by `.429`):
  `legacy_quiet` = unvetoed, silent, and not good or good BY the quiet
  route -- what `.429` called "went quiet" plus wallets the quiet route
  took back -- never in the head's "−N", worded as gone quiet, and the
  change log says "Went quiet" for it. `prepare` nets the window's changes
  against the roster NOW (`against_roster`): a pending REMOVED whose
  wallet a silent wave re-added is dropped (and an ADDED whose wallet is
  gone), never carded as "now promising · was consistent"
  (`test_a_good_wallet_whose_lifetime_fell_while_quiet_stays_warned_never_carded`,
  `test_a_pending_quiet_removal_from_before_the_quiet_route_...`); NEW 👁️
  (below). Do NOT wire
  WALLET_PROMOTED / WALLET_RETIRED / NEW_WALLET_CANDIDATE for these: they
  ride this one card (`producers.NOT_WIRED`, the `.396` candidate spam).
- **NEW = first judged since the last accepted card, found by a scan or a
  play.** `wallet_verdicts.first_assessed_at` is written by the INSERT half
  of `V.put` only (a re-assessment, TTL or VERSION wave never moves it) and
  is NULL on every row from before the column -- NO DATA_BACKFILL from
  `assessed_at` (every old wallet would read "new"). `discovered(since,
  until)` is ONE tiered read (roster table / `watch_sql` / not good, best
  first, `DISCOVERED_MAX`; past it the count is "at least") plus
  `found_from` per chain, keeping `DISCOVERY_KINDS` (scan, discovery,
  top_traders, early_buyer -- an alert or tracking sighting is not a
  discovery). The card shows a COUNT on the sub line ("37 newly judged ·
  4 worth watching") and names at most `DISCOVERED_TOP` worth watching;
  never one card per wallet. Discoveries ALONE send a card only when one
  is worth watching; otherwise NOTHING and the cursor (`schema_meta`
  `wallet_roster_discovered_at`) stays, so the count rides the next card.
  The cursor moves to the read's end only when delivery ACCEPTED the card
  that carried it; unset it reads 0 (only this release writes the
  column); a fresh store's `build` seeds it, so a rebuilt volume never
  calls every verdict new. Read only on a LIVE baseline. /health
  `new_verdicts_since_card` is a ceiling (before the provenance filter).
  `found_from` swallows a failed source read, so a count can only be
  under, never over (LIMITATION).
- **Win rate on the card is stored, never replayed**: `refresh_verdicts`
  writes `win_rate_pct` (lifetime) and `win_rate_90d_pct` + `graded_90d`
  through `wallet_overview._win_record` -- the Good list's rule, so a
  refused 90D or under `WIN_RATE_MIN_GRADED` graded is NULL, never 0%.
  The card prints "62% of 13 won in 90d", short "62% won in 90d", or the
  lifetime "61% of 44 won" / "61% won" -- each tail only while the line
  fits LINE_MAX (`_with_tails` takes alternatives), so a long name keeps
  its money and drops the rest to the dashboard.
- **Worth watching is a research list, never a second "good"** (owner,
  2026-10-10: "it shows only one? earlier it was showing 50 ish"; off the
  Good wallets page since the 2026-10-11 spec -- its own page, More ->
  Worth watching, and the mixed `GOOD_OR_WATCH` label is gone).
  `wallet_roster.watch_sql()`: evidence >= `WATCH_FLOOR` (MEASURED), stored
  `realised_usd > 0` (unknown is not a profit), `VETO_SQL` (judge's vetoes,
  NULL-safe) and NOT on the roster -- the two lists never overlap. Never
  announced AS GOOD, never in the "+N", never counted as good; since the
  2026-10-14 spec the roster card's NEW section names the best NEWLY
  JUDGED ones under "worth watching" (👁️), and that is all. A veto added
  to `judge` goes in `veto_sql`'s parts too (`VETO_SQL` and the promising
  read's `HARD_VETO_SQL` share them); the tier test and
  `test_review_more_wallets_promising_reads_take_their_vetoes_from_the_roster`
  hold them together.
- **How a wallet was found never decides good** (same spec). `judge` /
  `is_good` / `watch_sql` read stored verdict columns only -- no
  `found_as`, `found_reason`, play, candidate or registry source; a test
  judges a scan holder and a rejected /toptraders candidate with the same
  trades and holds them to one word. A REJECTED candidate keeps its row
  (provenance) and is on Good only if its verdict passes `is_good`; adding
  a rejection veto would make triage, not quality, decide -- ask the owner
  first, and it would go in `judge` AND `VETO_SQL`.
- **Good is grouped by how a wallet was found -- display only** (the
  2026-10-14 report). `wallet_overview.found_groups` is the ONE decision:
  top trader (a `wallet_plays` trader row; its best play by the walk's
  total, "#rank of" the walk's `qualified`, `plays` = distinct tokens),
  notable holder (`discovery_wallets` excluded=0 in a run with `notable`
  set, never a TOPTRADERS run), else other; both ways = top trader,
  `also_holder`. `members("GOOD")` reads the roster whole (`GROUPED_MAX`,
  `truncated` when cut), groups, sorts Top traders -> Notable holders ->
  Other (stable: `order` holds inside), counts `groups`, THEN slices the
  page and reads the page's window records (`_attach_records`). A failed
  group read is `groups_error` and an ungrouped list, never "other".
  `grouped=False` skips it (the roster route's count). `judge` never reads
  any of it.
- **The Top traders page is `good_top_traders`** (HIDDEN since the master
  prompt of 2026-10-14, section 6 -- off the Wallets strip, still routed;
  a top trader is a SOURCE: All wallets' Found as filter and Good
  wallets' Top traders section, whose rows say "top trader on $X (#3 of
  30)") = `members(GOOD,
  found="top_traders", order="pnl", horizon="30d")` (best play total desc,
  unknown last) + `trader_counts`: over every trader play, distinct tokens
  and wallets, judged by `_verdict_states` -- good / not good / checking
  (in the reading line, or read and awaiting a verdict) / not_read (never
  queued: nothing is checking it) / no_verdict (read failed or no trades:
  nothing to judge). Each said apart; never a second "good".
- **The Good list's win rate is `wallet_overview.window_records`** (the
  30D/60D/90D selector): the page's wallets in ONE `wallet_ledger.ledgers`
  batch per chain (+ `wallet_quality.coverage_for` + `horizons`), cached
  `RECORD_TTL` (600s) per (chain, wallet) with every window in the entry,
  under a per-chain build lock (the top_wallets lesson). It is the POSITION
  win rate (graded completed positions closed in the window, realised > 0;
  never the sell-based `win_rate`), copied, no arithmetic of its own. A
  window the ledger refuses is INSUFFICIENT with its why; fewer than
  `WIN_RATE_MIN_GRADED` (= `CONCERN_MIN_POSITIONS`) graded is INSUFFICIENT;
  no trade is NOT MEASURED; an empty book (`ledger` is @safe({})) is
  UNAVAILABLE; a failed batch is `record=None` + `record_error`. Only with
  `horizon=`: `/wallets/roster` and a list without one replay nothing. The
  export flattens the same records (`gather_characteristic(horizon=)`).
  Sorting by win rate is page-only; a server sort would replay the roster.
- **Why so few are good is MEASURED before any rule moves** (owner,
  2026-10-14: "only 2 wallets out of those 2k ... doesnt seem right").
  `services/roster_funnel.py`: one pass over every stored verdict at the
  EARLY_EVIDENCE floor (most evidence first, `ROSTER_FUNNEL_MAX`, a time
  budget; a cut is said), replayed through `wallet_quality.iter_wallets`,
  every condition judged ALONE by `wallet_quality._check` over the real gate
  tables and every verdict by `evidence_state` / `trader_quality` /
  `follow_verdict` + `judge` -- no arithmetic of its own; `self_check`
  counts drift from `assess`. Counterfactuals are COPIES of the gate dicts
  (`evidence_state(gates=)` / `trader_quality(gates=)`) and
  `judge(quiet=False)`; real callers pass none. A and B went LIVE
  (2026-10-14) and are LOST checks now (`A_profitable_tokens_back` 40/45 ->
  50/55, `B_without_quiet_route`, `E1_without_A_and_B`: `lost` = good only
  by that decision); C, D, `E2_C_and_D` are still what-ifs. `good.by_route`
  splits good-now by `judge`'s route; the dormancy section counts the quiet
  route's own verdicts (`good_by_quiet_route`, `silent_vetoed` by veto:basis)
  and `self_check.dormancy_vs_quiet_route` holds `silent_not_good_unvetoed`
  and a quiet-route wallet outside the form-only subset at 0 (DOC_VERSION
  2). A failed ledger read is UNREAD, never a failed gate. A daemon
  thread (`kick`, wallet-alpha loop) once after `ROSTER_FUNNEL_BOOT_DELAY_S`,
  then daily; `schema_meta` `roster_funnel`; /health `state.roster_funnel`
  and GET `/wallets/roster/funnel` (registered BEFORE `/wallets/{chain}/
  {address}`, which swallowed it) -- COUNTS ONLY, "not measured yet in this
  process" (+ the previous process's stored pass) before the first, never
  zeros. Measured: 3,000 wallets / 145K trades in ~5 s (+0.1 s a batch).
  The adversarial review's rules, each with its test: the conditions are
  the WHOLE ladder up to the rung (`_quality_ladder`, `_evidence_ladder`;
  lifetime drops `form_`), the measured rung is read from
  `QUALITY_GATES["CONSISTENT"]["evidence"]`, never typed; the veto is
  `wallet_roster.veto` (judge's ONE rule); `silent_not_good_unvetoed` (was
  `would_be_good_if_quiet_judged_lifetime`, before the route went live) is
  held at 0;
  same-chain batches of `ROSTER_FUNNEL_BATCH` (20 -- a batch's fetchall
  holds the store's one lock beside the webhook's writes) walked in GLOBAL
  evidence order, and a book over `ROSTER_FUNNEL_MAX_TRADES` (by its stored
  `evidence_mark` count) is never read; a failed coverage / context read
  (`iter_wallets`' `read`) and a refused book are counted apart, in no
  tally; a raised pass retries in `RETRY_S`; every cut reason is kept;
  /health carries the exception's NAME only.
- **Run check now** (`services/wallet_check.py`, POST `/wallets/check`):
  never-read observed SOLANA wallets, newest sighting first, up to
  `QUEUE_MAX` and only into the scan line's FREE room (never via
  `_make_scan_room`'s drop), then one `sweep_verdicts(by="check")` in a
  thread, waited `WAIT_S`. Cooldown in `schema_meta` (`wallet_check`),
  claimed BEFORE the work. `sweep_verdicts` holds `_sweep_lock` (a second
  caller gets `busy`, no work) and records itself (`wallet_verdict_sweep`,
  with the CLOCK's last time carried across a press); the alpha loop sleeps
  `wallet_evaluator.SWEEP_EVERY`, the number the page prints. `status()`
  is stored reads + config only, also served on the roster read.
- **Run recent checkup** (`services/wallet_checkup.py`, owner section 9,
  2026-10-14; POST / GET `/wallets/{chain}/{address}/checkup`): one
  wallet's activity since its last COMPLETE checkup. The read is the
  backfill's own pass, `run(pages=CHECKUP_PAGES, refresh=True)` on a
  finished read (the tracked refresh's newest-pages path: stops at the
  stored mark, `run` breaks on `caught_up` instead of turning to older
  history), a bounded pass otherwise -- never a second history reader or
  Helius client. The Helius quota is asked BEFORE any call
  (`helius_quota.blocked`): BLOCKED with `HQ.reason`, no request, the
  probe not spent -- also while Zerion is usable if the mark is Helius's
  (it pages from the top and never meets it). ONE checkup at a time
  (`MAX_RUNNING`) and `CHECKUP_PAGES_PER_HOUR` (30) Helius pages an hour
  for all of them (a read is cut to the room; past it a 429 says when):
  refresh pages count in neither the background hour nor the tracked
  refresh's cap. Figures are the LEDGER's (`book_for` + `records_from`,
  the page's own reads): the realised change is two ledger totals,
  unrealised only when no open bag is unpriced on either side; a first
  checkup that did not read has NO change ("the chain was not read").
  The verdict is re-judged with `refresh_verdicts(defer_roster=True)` --
  written with NO evidence mark, so it stays due and the next ordinary
  pass (the sweep takes it first) runs `observe`; no roster event; the
  result says "now meets the Good rule — the roster pass decides" / "no
  longer meets ... membership unchanged". Never run it through the
  worker (`_verdict_after` updates the roster). The adversarial review's
  rules, each with a `test_review_checkup_*`:
  - **The checkpoint** (`read_ts` when it read, `through_ts` the newest
    trade, the snapshot) moves on COMPLETE (`ok_at` too), on a FIRST
    checkup's partial read (a `baseline`) and past an UNREAD GAP
    (`rebased`, named once) -- never on BLOCKED / BUSY / FAILED /
    INTERRUPTED / a plain PARTIAL. The printed period starts at the last
    checkpoint's `read_ts`; the trade window after its `through_ts` (or
    at `read_ts` when it held no trade).
  - **COMPLETE** = met the mark; or, with no mark, reached the start with
    nothing failing; after `reopen_dormant` cleared the mark, only once
    the read reached back past the last `read_ts` (or the re-walk
    finished). A pass from the top that ran out before an earlier read's
    mark records the stretch in `wallet_backfills.detail.unread_gaps`
    (`run`, with `cut_by` when a failure cut it); a gap since the last
    checkpoint makes it PARTIAL with the gap leading `missing`.
  - Whatever failed in the pass is the why (a quota trip part way named
    with its retry time); BUSY (the worker reading it, or `run` refusing
    the claim -- told apart by `last_run.at` / `refresh.at`) is its own
    state, "not checked". A raise inside `run` goes through
    `wallet_backfill.crashed` (the worker's handler too): a refresh back
    to its finished state, an ordinary pass FAILED and retried. Served
    exception text is `redact`ed. A checkup's first read is
    `CHECKUP_REASON` and its resume says so.
  - The panel prints every `missing` line but the banner's, the history
    read and when it ran, and "First buy on record" unless
    `coverage.history.full`.
  The second review's rules, each with a `test_review2_checkup_*`:
  - **No money change over older history.** Older trades recorded since
    the last checkup (`recorded.older`: resume passes, a Backfill press,
    this read's own older pages) leave the realised AND unrealised change
    out with why; the period's own realised is `activity.realised_usd`.
  - **Read back to the mark's time = met it** (`reached_mark`, nothing
    failing): another provider's mark is one `run` never compares against.
    Short of it, the why names the mismatch; a read the hourly cap cut
    (`fetch.capped`) names the cap -- never "more happened since".
  - **A gap is named once.** The checkpoint snapshot keeps every gap its
    checkup weighed (`gaps_seen`, by identity: a pass's gap is stamped
    after its checkup's `read_ts`); the next checkup skips them, and the
    history's older gaps live in `coverage.history.why`, never in
    "not covered".
  - `CHECKUP_PAGES_PER_HOUR=0` only switches the reads off: the press
    runs, BLOCKED from the store (only a spent cap is a 429).
  The third review's rules, each with a `test_review3_checkup_*`:
  - **Only a read from the TOP says what is new.** `run` stores
    `last_run.from_top` / `refresh.from_top` (its first page was a "new"
    phase, or an "old" one with no cursor to resume from). Etherscan and
    Alchemy page OLDER from the cursor until a read reached its start, and
    that pass's oldest time is always before the mark: "read back past
    the mark" made an Ethereum checkup COMPLETE over two new trades it
    never read. `reached_mark`, `reached_back` and a first read's "reached
    the start" all need `from_top` and nothing failing; an older-history
    pass is PARTIAL "continued this wallet's older history ... so nothing
    after X was read".
  - **Read back past the last checkpoint's `read_ts` = the period is
    covered** (`reached_back`), whatever the mark: a Helius refresh never
    moves another provider's mark, so comparing with that frozen time
    alone kept every later checkup PARTIAL.
  - **A next read is promised only when one is scheduled**
    (`next_run_ts`); otherwise the why says which stretch was not read. A
    refresh leaves a finished read finished.
  - A wallet the owner REMOVED that meets the rule is "removed by you, so
    it stays off until you add it back" -- never "the roster pass decides".
  The fourth review's rules, each with a `test_review4_*`:
  - The manual-removal table not answering (`removed_known` False) is
    "could not tell whether you removed it", never "the roster pass
    decides".
  - A fresh store forgets the process-wide page budgets
    (`data.store.ON_RESET` <- `wallet_backfill._forget_page_budgets`): the
    full suite reached the worker test with 49 of 40 pages spent.
  The fifth review's rules, each with a `test_review5_checkup_*`:
  - A refresh short of the mark leaves NO backfill gap (round 4's backfill
    clipping was undone, `providers.md`). The checkup keeps that stretch on
    its OWN row (`wallet_checkups.stretches`, written by `checkup_finish(
    stretches=)`; None = untouched, so a checkup that raised erases
    nothing) when its checkpoint moves past it (baseline / rebased; a kept
    checkpoint re-reads the period). Every later checkup carries it: it
    rides the describer's gaps on a COPY (`_coverage`), so `full` is False
    ("First buy on record") and the history line names it.
  - Cleared ONLY by the checkup's own read (`fetch.read_down_to`): a pass
    that MET the mark read down to THAT mark -- never its oldest time (a
    resume turns older from the cursor after meeting it); a refresh that
    did not meet it (it never turns older) down to its oldest; nothing
    failing, inside the age bound. A worker read the checkup cannot verify
    leaves it named (LIMITATION: a tracked refresh that met the mark and
    moved it leaves the stretch for good -- less claimed, never more).
    Merged past `STRETCHES_KEPT` ("some transactions"), never dropped.
- **All wallets lists /watch wallets** (`discovered_wallets`, `found_as`
  "watch"): `_watch_wallets` groups the permanent WATCH_ALERT sightings
  (alert rows are pruned, sightings never), merged into the holder/trader
  row ("holder+watch", "trader+watch") or alone ("watch", worth NOT read,
  never $0). `found_as` is "+"-joined in `FOUND_PARTS` order; the filter is
  part membership; `found_counts` is inclusive.
- **TRACKED is a role on the same filter** (master prompt section 6:
  "a visible source/role filter (holder / top trader / watch / tracked
  ...)"): `found_as=tracked` lists the rows whose (chain, wallet) somebody
  tracks now (`_tracked_pairs`, `personal.tracked_addresses(chain)` per
  listed chain, read per page -- never part of `found_as`, never cached);
  `tracked_count` is its chip. Unreadable -> no rows + `error`, count None,
  and the export's meta `complete` False with the error -- never "nobody
  is tracked".
- **All wallets is built ONCE at a time (`.567`; owner, 2026-10-29:
  "every fucking opening category is slow").** Every request that found
  the list cold built it -- the page's poll too -- and /health caught five
  30 s+ builds at once holding all six read connections, so every OTHER
  page starved (Good wallets 53-105 s). `discovered_wallets` builds under
  `_BUILD_LOCK` (`_build_discovered`, never called without it; a waiter
  re-checks the cache and is served the build), `keep_warm` (the follow-up
  worker, after the rescore pass) builds the default list at boot and every
  `WARM_EVERY_S` while it was read inside `WARM_WHILE_READ_S`, and a press
  calls `expire_discovered` (due, kept: served while one rebuild runs),
  never `_DISCOVERED_CACHE.clear()` -- except the manual roster
  remove/restore, whose rows must say REMOVED on the next read. A new
  heavy cached list gets the same single flight, or it starves the pool.
  `test_owner_all_wallets_builds_once_however_many_ask`. Good wallets'
  default page has the same warm-up (`.569`, `wallet_overview.keep_warm`:
  members(GOOD, by evidence, 30d, first 50) at boot and every
  `WARM_EVERY_S` while a person read it -- the warm's own read never counts;
  81 s cold after .567's restart).

### Tracked-wallet cards: the record, the thread, exits, transfers

Reported with a tracked BUY card: "I wanna see this tracking alert on
dashboard ... it didnt show", and of a ~12x: no word when the wallet "sold
any, or it took profits, or transferred".
- **Every room's fate is a `tracked_alerts` row** (`data/tracked_alerts.py`,
  the one writer), written by `alerts.deliver` beside `db.notifications`
  (which stays: the dedup and the confluence read it). Claim per room, then
  SENT with the Telegram message id and `reply_to`, or SUPPRESSED / FAILED
  with exactly the `notify_skip` reason. Drops before a card is built (the
  token cooldown, the sell-card cooldown, "carried by the confluence card",
  muted) go through `alerts.suppress` -- these returns used to be silent.
  A leg under the alert floor writes NOTHING: it can never alert, and a
  row per room per dust swap (into the never-pruned `notifications`) was
  ~2,000 rows a day for one volume bot. Kinds:
  buy / add / new_position / dca / large_change (per room, from what fired:
  `trackprefs.card_kind`), sell / trim / take_profit / exit (from the ledger),
  confluence (one row per member, ONE message id; distribution rows are
  "sell"). The home group's ops copy is recorded from the
  message id ops delivery returned (`app._record_home_crowd`).
- **The thread.** A sell / trim / take_profit / exit REPLIES
  to the room's ENTRY card for THIS bag (`rooms_for(since=` the bag's
  open`)`), else to `tracked_alerts.anchor(since=)` (any card about this
  bag), else stands alone -- never under a closed bag's card. An add /
  dca / large_change buy replies only to such an entry card; a first buy
  starts the thread. `allow_sending_without_reply=True` always.
- **Position updates go wherever the wallet is tracked** (owner,
  2026-10-10: "there was no alert sent about position update when this
  wallet exited, or tp'd etc. only was on dashboard, send the update where
  its being tracked as well in form of reply cards"). Take profit / trim /
  full exit (`exit`) are `trackprefs.POSITION_KINDS`: ON for every entry never SHOWN the box
  (sells on or off -- the old "exit only where sells are on" kept a
  sells-off legacy list from ever hearing its wallet close a bag), OFF
  only where its person left it unticked. `clears_position`: the room got
  this bag's entry card -> a reply no dollar bar holds back except an exit
  bar somebody SET (`min_exit_usd`, wallet or room); it did not -> a
  standalone card at the exit bar (a defaulted exit: an explicit sell bar
  first), sized by `position_size` = max(cost of what left, proceeds /
  stored value) -- a 0.1x exit of $168 is $168, not its $22. A sell taking
  >= $10 of cost out of an open bag is never under the alert floor
  (`trackprefs.under_floor`). The sell cooldown, mute, pause and unticks
  hold as before. `NO_ENTRY_CARD` now gates only a defaulted follow-up that
  is NOT a position update (none reaches `deliver` today).
- **Two triggers, one card, one event id.** The live webhook
  (`app.evaluate`) and the CATCH-UP (`tracked_outcomes.position_pass`,
  worker clock, `run(client=)`) both build `alerts.sell_card` and go
  through `alerts.deliver` under `sell:{sig}:{wallet}`. The catch-up takes
  sells from the last 6h (chain time) whose event id has NO row in
  any room (`tracked_alerts.handled`; a failed read sends nothing), never a
  trade the webhook stored (`LIVE_SOURCE`: decided live, dust included),
  never one stored in the last 5 min; 10 sent / 100 examined a pass;
  threads bounded by `until` = the sale + `CARD_LAG`, capped just before
  the pair's NEXT ledger row (`bag_around(...)["next_ts"]`: a re-buy carded
  within 2 min of the sale won the range); the bag from
  `wallet_ledger.bag_around(in_order=True)`; the balance read NOW only when
  the sale is the pair's newest row. The dust floor gets the LIVE inputs
  (`_floor_inputs`: stable-paid proceeds as `usd_quote`, SOL-paid as SOL at
  the SOL price; an unread price falls back to dollars). "held" runs to the
  sale (`position_change(at=)`), a card 10+ min late
  ends "⏱ Xh late" (the trade card, `cards.md`), and a partial with later
  rows of the pair reads
  "kept N% after this sale · traded again since", never "Still holds". A
  SENT row is never
  downgraded (`tracked_alerts.record` guards the upsert) and an event's own
  card never cools it (`sell_cooldown`): a late webhook copy of a caught-up
  sale flipped its row to SUPPRESSED. Rows carry `detail.via`; /health
  `tracked_outcomes.positions_*`. Why: an exit the SWAP-only webhook never
  delivered reached the ledger only by the history backfill, which never
  alerts -- the dashboard showed it, the room never heard. The ROOT fix is
  the tracked feed carrying every type (below); the backfill's TRACKED
  REFRESH (`wallet_backfill.tracked_refresh`, every 3h, newest page only)
  is the safety net that brings a still-missed sell into the 6h window.
- **A sell is read from the ledger**, never `db.position` (pruned after 7d,
  SOL-only cost) and never the stored `positions` row (trades only, and
  `opened_ts` is the first buy EVER): `app._ledger_bag` is ONE read of the
  wallet's trades plus transfers out in the token, folded by
  `intel.positions.replay` into the bag before (every other row) and after
  the leg, with `opened_ts` = when the CURRENT bag opened and crumbs under
  `EXIT_DUST` a closed bag. `trackprefs.position_change` classifies --
  FULL EXIT (open before, flat after, and the chain READ and holds no
  more: a failed balance read is None from `enrich.holdings`, never 0.0,
  and then it is TAKE PROFIT / TRIM / SELL "balance unread"), TAKE
  PROFIT / TRIM (realised on this sell > 0 / < 0; multiple = (realised + cost
  out) / cost out), else plain SELL with "realised unknown". A realised delta
  of exactly 0 is the ledger having stored the sale UNPRICED, not a
  break-even: unknown, never $0. A leg the ledger already had (backfill raced
  the webhook) is never its own "before". Exit / take profit / trim are the
  `exit` category. The balance is read at `confirmed`, no older than the
  transaction's slot (`minContextSlot`): at the default `finalized` it was
  the balance from BEFORE the trade.
- **The cooldown is for buy noise.** `cooling(mint)` drops buys only (as
  SUPPRESSED "token cooldown (N min)"); sells and exits are exempt, and only
  a buy card starts the cooldown. Sells have their own, per room + wallet +
  token: one sell card per `trackprefs.SELL_COOLDOWN_MIN` (a wallet
  unwinding in eight swaps paged eight times), SUPPRESSED with why; a FULL
  EXIT always goes, and a sell never cools a buy.
- **The tracked wallets have their own webhook, EVERY type.** The main one
  is SWAP-only and shared with watched pools; `commands.
  sync_transfers_webhook` keeps a second (tracked wallets only,
  `transfer_feed.TYPES` = `["ANY"]` -- it was `["TRANSFER"]`, and a sell
  Helius does not type as SWAP reached neither webhook: owner, 2026-10-10 --
  `PUBLIC_URL/helius?feed=transfers`, URL KEPT so no second webhook is born,
  same auth header). `sync_webhook` syncs it FIRST, then the main one from
  `commands.main_webhook_addresses()`: the watched pools only while the
  tracked one is SYNCED (a swap is delivered and billed once), the pools
  PLUS the tracked wallets when it is not (OFF, UNSUPPORTED, ERROR, UNKNOWN)
  or when no pool is watched (Helius never gets an empty list) -- one list
  GET serves both. `app.hook` reads legs from EVERY delivery; one
  signature is recorded and alerted once whichever feed lands first
  (`db.mark_seen(sig)`), and the watched-token pass runs for the MAIN feed
  only, under its own mark (`watch:{sig}`) -- keyed on the signature alone,
  a tracked feed that won the race silenced the pool's watch card. Helius
  bills 100 credits per EDIT, so it is PUT only when the fingerprint
  (addresses, secret AND types) changed -- the switch to ANY is one edit --
  and the live webhook is compared after a restart; a refusal is
  UNSUPPORTED with Helius' redacted words. /health `transfers_webhook`
  (name kept) adds `types`, `main_webhook` and `tracked_wallets_on`. A
  webhook list Helius did not return (429, JSON
  5xx) is ERROR -- never "none exists": that recorded REMOVED for a live
  webhook and POSTed duplicates. Syncs and removals run under one lock, a
  list read before it is re-read before anything is created or "not there"
  is concluded, and a duplicate at Helius is deleted (keep the first).
  `TRACK_TRANSFERS=0` is OFF. State lives in
  `transfer_feed` (on /health as `transfers_webhook`, never the key or
  URL). It carries the tracked wallets' trades; their token transfers are
  not stored (removed 2026-10-30).
  Three review traps on that feed: only SWAP and UNKNOWN legs from it reach
  the alert path (`transfer_feed.LIVE_TRADE_TYPES` -- an NFT_SALE or an
  ADD_LIQUIDITY has the shape of a buy and never alerted before); it asks
  for `txnStatus: success` (a sniper's failed attempts are not billed);
  and "unchanged" holds only while Helius still LISTS it -- deleted out of
  band, an in-memory SYNCED kept the tracked wallets off BOTH webhooks. The
  backfill's tracked refresh asks at the row's OWN priority (`request`
  only lowers it: a refresh at 2 promoted a wallet for good), is never held
  back or charged to the background hour, and any later request that is
  not a refresh clears its `requested_by` marker -- or a full read asked
  for afterwards ran as one page.
- `track()` stores `alerts_offered` (what the vocabulary offered) whenever
  the person chose categories; `describe()` sends `alerts_effective`
  (`kinds_on`, limited to what is offered) and the Track modal pre-fills
  from it -- pre-filled from the raw `alerts_on`, saving an old list for a
  rename turned its follow-ups off.

### The trade replay and follow simulator (`services/wallet_replay.py`, 2026-10-21)

GET `/admin/api/wallets/{chain}/{address}/replay?token=&stake=`
(`dashboard/routes_replay.py`) -- the wallet page's lead card.
- **Off the loop, cached, no provider.** `submit` runs `build` in the
  module's own pool (`WORKERS`); the route waits `WAIT_S` and otherwise
  answers `computing` while the build finishes into the caches (the base
  per wallet `BASE_TTL`, one build per wallet at a time; a chart per token,
  short-lived while its candles are being fetched; the simulation per
  stake). The trades are the ledger's own `load` + `transfers_out` +
  `_transfer_rows`, folded by `intel.positions.replay(snapshots=False)`.
- **The chart reads STORED candles only** (`data.candles.series`, one
  LIMITed read on the table's key) over `token_candles.plan`'s window. Its
  state is `token_candles.read(need=)`: an uncovered window is put on the
  want-list and says `fetching` only when the list took it; a covered
  holding window is `ok` even while the opening day's 1h candles (the
  outcome cells') are still queued. Uncovered, the stored range overlapping
  most of the window is drawn and said `part`.
- **The simulator follows only what has a price.** A stake per PRICED buy
  at the wallet's fill; at each PRICED sell the same share of the bag
  (`qty_before`/`qty_after`; under `EXIT_DUST` left = a full exit); open
  bags marked on the curve at the last fill, at the end at the newest
  stored price under 24h (the ledger's unrealised rule). Not followed, and
  COUNTED: unpriced buys, unpriced sells (that share stays), transfers out
  (not a sale -- the next sell's share is of the smaller bag, so the
  follower still leaves when the wallet does), sells with nothing to
  mirror (no priced buy before it in that bag) and the wallet's crumbs
  sold after the follower already sold out (`sells_after_exit`), each
  worded for itself. Win rate over closed copied round trips only (None
  with none). `_lines` is the one place the basis and gaps are worded.
- **The review's rules (each with a `test_owner_next_level_*`).**
  - **No token is dropped for a missing price.** A bag the follower would
    still hold with no stored price under 24h keeps its realised P&L and
    its stake and counts at $0: P&L / Return / Worth are FLOORS (`floor`,
    `open_floor`, `floor_cost_usd`, `lines.floor`; the tiles say "at
    least", the by-token row `floor`). Leaving it out whole biased the
    headline upward -- those bags are mostly dead bags nothing samples --
    and a wallet that sold 99% of its only token got no simulation.
  - **The drawdown says its basis** (`lines.drawdown`, the tile "Drawdown
    at trades"): the curve is valued at copied trades and now,
    open bags at their last fill between them, so a fall while held is
    not seen.
  - The market and symbol reads are CHUNKED by `wallet_ledger.MAX_TOKENS`
    (each keeps its first 400; the newest tokens lost their price). The
    single-wallet `wallet_ledger.ledger` still slices to the cap
    (LIMITATION, its own fix).
  - The chart counts what it DRAWS: `unpriced` after the `MARKERS_MAX`
    cut (`unpriced_dropped` apart), transfers out capped at `MOVES_MAX`
    (`moves_total`, `moves_dropped`); a clipped finer read
    (`clipped_from`) is shaded and said on the page.

### The Pulse: the dashboard's live feed (`services/pulse.py`, 2026-10-21)

An in-memory ring (`RING_MAX` 500, a `deque`) of what the bot ALREADY did,
read by GET `/admin/api/pulse` and the stream `/admin/api/pulse/stream`
(`dashboard/routes_pulse.py`, newline-delimited JSON, Bearer header only).
- **`publish` is an O(1) append that reads, writes and awaits nothing and
  never raises** (the 2026-10-21 outage came from store work on a hot
  path). It is called ONLY after a send landed, each through a wrapped hook
  that swallows everything: `alerts.deliver` (a tracked card, once per card
  however many rooms; a crowd card is NOT published there), `app._pulse_watch`
  inside `app._send_watch_card` (the ONE delivery of all three watch paths)
  after `datarecord.watch_alert`, with the card's enrichment,
  `app._pulse_crowd` when the home copy reached a room or a room's own
  confluence card landed (a later room MERGES into the shown event), and
  `tracked_outcomes._pulse_rung` after a rung reply landed.
- **The adversarial review's rules (each with a `test_review_pulse_*`):**
  - A watch event wears the CARD's WHO badges (`render.hit_tiers` /
    `who_tiers`, one rule for the card and the feed): a whale only over
    money the card can show (`worth.is_whale`), the dormant badge swapped
    when the wallet's own rhythm says Re-entry. A quiet-window top-up
    (`kind` "dca") is "topped up" -- never a second wake, never top. The
    warm replay decides the same from the stored rows (`_stored_badges`:
    worth exact/floor, `alert_intel.dormancy_class`, `payload.kind`), and a
    sighting's rooms are ONE event (same wallet, token, kind, size within
    `WARM_SAME_SIGHTING_S`; only the first room's row has the event id).
  - A crowd keeps ONE card's facts together (`CARD_FACTS`: independent,
    card_n, usd, usd_floor -- the card that said the most, live and warm);
    "linked ones counted once" only from that card's own wallets vs its
    count, never members merged across rooms; `members_n` is the union's
    whole count (`members_floor` past `MEMBERS_KEEP`: "at least").
  - Ids are the PROCESS's counter: the page keys every event (boot, id)
    (`lib/pulsefeed.ts`), drops an older boot's live copies, REPLACES a held
    copy whole (never a spread-merge: an unpriced buy inherited another
    token's "$31.5K"), forgets `told` and re-reads on a new `hello.boot`;
    the stream ignores an `after` sent with another boot.
  - An unread roster is `cats.good.n` None and said (`good_error`), an
    unread price `outcome_error`; a failed `warm_up` retries after
    `WARM_RETRY_S` (`retry_at`, said), and the page offers Retry only past
    it. Readers copy each event under `_LOCK` (`_merge` writes on the loop).
    The chain is `_chain_of` (`chains.chain_for`), never `x or "solana"`.
- **Every read is in the GET's worker thread** (`asyncio.to_thread`):
  `warm_up` (the record of the day before boot, two
  newest-first LIMITed reads, "at least" when cut), `good_set` (the roster,
  cached `GOOD_TTL_S`; unreadable = None, never "nobody is good"), and
  `_fold` -- ONE batched `repo.latest_snapshots` (called through
  `__wrapped__` so a failed read is SAID, not the @safe `{}` that would read
  as "no price since"). The stream reads nothing: it presents with the
  CACHED roster set.
- **`present` is the ONE wording** (category, tier, title, subtitle) for
  live and record events; `CATS` is the page's segment vocabulary. An
  outcome is a number only when both prices are known and the stored one is
  NEWER than the event; a rung's is "since entry" (the wallet's fill),
  everything else "since" the alert's price. "Today" is the viewer's day
  (`tz`), and a ring that cannot cover it says "since hh:mm".

### The smart-money map (`services/token_map.py`, 2026-10-21)

GET `/tokens/{chain}/{token}/smart-money` (`dashboard/routes_map.py`, one
include line): `asyncio.to_thread(token_map.get)`, cached per token
`CACHE_TTL_S` (a failed build `FAIL_TTL_S`), single-flight (a second caller
waits for the running build), forgotten on a store reset. Stored reads only
(~21 for a token, counted by the test), nothing written or queued, never a
provider.
- **Who:** the newest `TRADER_SCAN_MAX` traders of the token (more = said)
  plus the newest holder scan's owners; good = the `wallet_roster` TABLE
  over EVERY trader (one subquery), tracked = `personal.tracked_addresses`
  over every trader, dormant = `registry.dormant_among` over the pool. A
  source that will not answer is in `unread` and decides nobody out.
- **Money is the ONE ledger:** `wallet_ledger.ledger` with this token's
  trades prefetched (the `tracked_outcomes._rebuild` pattern) -- never a
  second replay. Status: trimmed / exited by QUANTITY (moved out when a
  delivered buy took more than sales); alerted buys only = "bought", its open
  P&L "if still held"; a P&L whose part is unknown (no price < 24h) is
  None with `pnl_why`, never $0. `x_now` / `x_exit` are price ratios
  against the average entry, never a peak.
- **The adversarial review's rules (each a `test_review_map_*`).**
  "Holding" is the WALLET PAGE's rule, `wallet_terminal._holding_verified`
  (tracked, or backfilled WITH a current balance read), and each book is
  reconciled with `ledger(held=)` as `book_for` does: the map links to that
  page and the two never disagree (`NOT_HELD` is out). A trim whose holding
  is not verified is unseen (dotted), never in Holding. A PARTLY priced set
  of sales is "priced sells only", kept out of the strip's total. A wallet
  that sold more than its recorded buys (`unbacked_sells`) is `OVERSOLD`,
  holding unknown -- never "Out". No book and not in the scan is `UNREAD`,
  never "held at the scan"; a failed coverage read joins `unread`. Reads
  are bounded by the TOKEN (tracked = one DISTINCT over the token's
  traders). The layout starts from the previous
  positions, so a size change only nudges a bubble; only a left click
  navigates (the bubble is a real link).
- **No links are drawn**: the funder lines went with the funding tables
  (owner, 2026-10-30). The bubbles are the wallets alone.
