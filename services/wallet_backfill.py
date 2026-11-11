"""A bounded history backfill for ANY wallet somebody chooses to investigate.

Until v35 RayTrack knew an untracked wallet only through the buys it alerted
on. It never saw that wallet sell, so realised PnL, win rate, hold time and
every period figure were structurally unavailable, and the page said
`alerted_buys_only` because that was the truth. This module changes the
truth for wallets an operator actually asks about: it reads their past from a
provider, turns it into the same rows the webhook writes for tracked wallets,
and lets the one ledger (`services/wallet_ledger.py`) do the arithmetic.

Rules, each a way this could have gone wrong:

* **Bounded.** A page budget per run (`BACKFILL_MAX_PAGES`) and an age bound
  (`BACKFILL_MAX_DAYS`). Nothing here crawls, and nothing follows a
  counterparty to another wallet.
* **Asked for.** Jobs exist because somebody asked (an explicit investigation
  is priority 1) or because a caller with a reason enqueued one. Nothing
  enqueues every wallet the bot has seen.
* **Idempotent.** Every row it writes has a natural key (trades on
  chain/tx/wallet/token/side), so a page read twice -- a crash mid-page, a provider that
  returns an overlapping page, two providers that both saw the swap -- adds
  nothing the second time.
* **Checkpointed.** `newest_ref` stops a re-run at what it already read;
  `cursor` continues backwards from where the last run stopped.
* **One arithmetic.** Legs are valued by `flows.value_leg` with the native
  price of THAT HOUR, and positions are rebuilt once per touched token at the
  end of a run -- not once per trade, which was quadratic in a busy token.
* **Honest states.** NOT_STARTED, QUEUED, RUNNING, PARTIAL (the page budget
  ran out; more history exists), COMPLETE (history exhausted or the age bound
  reached), FAILED, RATE_LIMITED -- and `reached_start` says which kind of
  COMPLETE, because the ledger's period coverage depends on it.
"""
from __future__ import annotations

import asyncio
import os
import time

import flows
from data import engine
from data.models import Trade, key as cache_key, norm_address
from data.repo import safe

NOT_STARTED, QUEUED, RUNNING = "NOT_STARTED", "QUEUED", "RUNNING"
#: Asked for while the background queue is already past what the
#: hour can read. Not an error and not a failure -- a job that has
#: not been made yet, said as itself rather than as a silent drop.
NOT_QUEUED = "NOT_QUEUED"
PARTIAL, COMPLETE, FAILED, RATE_LIMITED = ("PARTIAL", "COMPLETE", "FAILED",
                                           "RATE_LIMITED")
STATES = (NOT_STARTED, QUEUED, RUNNING, PARTIAL, COMPLETE, FAILED,
          RATE_LIMITED)

# 1 is an operator's own investigation and always goes first; the rest are
# the order the brief set, for callers that enqueue on the bot's behalf.
PRIORITIES = {1: "explicit investigation", 2: "active tracked wallet",
              3: "high-value alert", 4: "candidate (rich/fresh/dormant)",
              5: "normal enrichment"}

CHAINS = ("solana", "ethereum", "base", "bnb", "robinhood")
REFRESH_AFTER = 6 * 3600          # a finished backfill is not re-run sooner
STALE_RUNNING = 15 * 60           # a RUNNING row this old died with its process
MAX_ATTEMPTS = 5
#: Unread gaps a row remembers (`detail.unread_gaps`, newest first): a pass
#: from the top that ran out before an earlier read's mark (see `run`).
UNREAD_GAPS_KEPT = 5
#: The row's `reason` when the wallet page's Recent checkup gave a wallet
#: its first read (`services/wallet_checkup`): its one bounded pass is
#: worded for what it was, never as "a wallet nobody has opened".
CHECKUP_REASON = "recent checkup (dashboard)"
# A PARTIAL backfill used to be final: nothing ever picked it up again, so
# eight wallets sat at "partial" with history the providers could still serve.
# Now it resumes, older each time from its cursor, gently and bounded:
RESUME_AFTER = 10 * 60            # between passes over one wallet
RESUME_UP_TO_PRIORITY = 2         # investigations and tracked wallets resume
SWEEP_EVERY = 30 * 60             # how often an idle worker looks for work
SWEEP_BATCH = 8                   # wallets queued per sweep, at most

#: How deep the background queue may get before the sweep stops adding.
#:
#: The discovery sweep has always been gated this way and says why right
#: where it is gated: "queued while the queue is short -- faster than the
#: allowance reads would only grow a list nobody is served from". The
#: plain sweep was not, so it added eight wallets every half hour whatever
#: was already waiting, while the hour's allowance drains far fewer.
#: Measured on production an hour apart: 341 queued, then 562, with the
#: oldest at 24.8 hours and climbing. A queue that grows without bound is
#: a promise of work that will not happen, and a wallet page that says
#: "queued" because of it is telling somebody to wait for nothing.
#:
#: Roughly ninety minutes of the background allowance. Past it the sweep
#: waits rather than lengthening a line nobody reaches the end of.
BACKGROUND_QUEUE_CAP = 60


def background_queue_cap() -> int:
    """The cap at THIS key's rate: BACKGROUND_QUEUE_CAP is about ninety
    minutes at the shared key's 40 pages an hour, so it scales with the
    hour's allowance like `scan_line_max` -- 180 with
    HELIUS_BACKFILL_API_KEY's 120 (the Oct 15 open item: "raise the history
    queue limit to match the new read speed"). Every reader of the cap calls
    this, never the constant."""
    return max(BACKGROUND_QUEUE_CAP,
               BACKGROUND_QUEUE_CAP * solana_background_pages_per_hour() // 40)

# Discovery's top wallets are read in full over time (.186, asked with a
# screenshot of a run's table: "I need all entries filled dig deep. fix it
# for all ca's in future and past scanned"). Every top wallet of every run is
# queued BY THE RUN ITSELF (`request(scan=True)`, past the background cap and
# inside SCAN_LINE_MAX), and a Discovery read RESUMES (it used to get one
# pass) until it covers the longest record window or hits its own page
# ceiling. What keeps that affordable is the allowance below: background
# Solana reads spend the Helius key the webhook runs on, so they get a fixed
# number of pages an hour and wait for the next hour past it. An
# investigation (priority 1) and a tracked wallet (2) are never held back.
#
# `wallet_discovery.history_sweep` is GONE (the 2026-10-09 brief). It only
# re-queued wallets the cap had refused, and a scan's own wallets are no
# longer refused; under newest-first its fresh timestamps would also have
# pushed old runs ahead of the scan just run. Old runs' never-read Solana
# wallets are still reached by `registry_sweep`, at priority 4.
DISCOVERY_PASS_PAGES = 3          # pages per pass for a Discovery wallet
FIRST_READ_RESERVE = 12           # pages an hour kept for never-read wallets
HELD_BACK_RETRY = 180             # how soon a held-back job asks again


#: The background allowance when history reads have their own Helius key.
DEDICATED_PAGES_PER_HOUR = 120


def solana_background_pages_per_hour() -> int:
    """Helius history pages an hour for reads nobody is waiting on (priority
    3 and below). Each page is two Helius calls: signatures, then parse.

    40 since .195, measured rather than guessed, because CLAUDE.md's gate for
    raising this is Helius's own 429 count: 77 rate limits in 18,901 calls,
    0.4%. At 20 pages this path spent about 960 Helius calls a day against
    that 18,901 -- 5% of what the key already carries -- while 43 Discovery
    wallets sat queued for over an hour each. 40 pages is ~1,900 a day, still
    a tenth of the key's traffic.

    Lower it with BACKFILL_SOLANA_PAGES_PER_HOUR (no deploy needed) if the
    429 count on /health climbs: the same key carries the wallet webhooks,
    and an alert missed costs more than a history page delayed.

    WITH A KEY OF ITS OWN (HELIUS_BACKFILL_API_KEY) the reason for 40 is
    gone: history pages no longer spend the webhook's key, so a burst can only
    slow the backfill. 120 then -- three times the shared rate, ~240 Helius
    calls an hour on that key -- which reads every never-read wallet in days
    rather than weeks. Still a ceiling, and still overridden by the env var:
    a key on a small plan that runs out of credit pauses the backfill (the
    provider reports RATE_LIMITED/FAILED on /health), it does not loop.

    MORE KEYS, MORE PAGES (owner, 2026-10-25: "any possibility to add 5
    helius keys, one gets exhausted it switches to another"). The ring
    already switched on a used-up key, but the hour's allowance stayed 120
    however many keys stood behind it, so extra keys were reserve and
    never speed. Now it is 120 for EACH history-ring key not used up
    (`history_keys_usable`), up to HISTORY_PAGES_CEILING; the env var still
    wins. A key that runs dry drops out of the count on the next read, so
    the allowance falls with the credit left, never past it.

    `BACKFILL_PAGES_PER_KEY` (default 120) is each key's share, and the
    ceiling moves with it (five keys' worth): the owner's "I need them all
    done asap" is a Railway variable, no deploy -- the speed is the credits
    the owner chooses to spend.
    """
    from providers import solana_history as _sh
    per_key = max(1, _int_env("BACKFILL_PAGES_PER_KEY", DEDICATED_PAGES_PER_HOUR))
    ceiling = HISTORY_PAGES_CEILING * per_key // DEDICATED_PAGES_PER_HOUR
    default = (min(ceiling, per_key * max(1, history_keys_usable()))
               if _sh.dedicated() else 40)
    return _int_env("BACKFILL_SOLANA_PAGES_PER_HOUR", default)


#: The most the background allowance grows to, however many keys: five
#: keys' worth (the owner's "5 helius keys").
HISTORY_PAGES_CEILING = 600


def history_keys_usable() -> int:
    """How many keys history reads may spend that are not used up: the
    dedicated history key and every HELIUS_API_KEYS pool key -- never the
    alert key (`helius_quota.ring` keeps history off it). 0 when history
    has no key of its own (it then shares the alert key at 40 pages)."""
    from audit import helius_quota as HQ
    from providers import solana_history as _sh
    if not _sh.dedicated():
        return 0
    try:
        return sum(1 for lab, _v in HQ.ring(_sh._key()) if not HQ.blocked(lab))
    except Exception:                                        # noqa: BLE001
        return 1


def discovery_max_total_pages() -> int:
    """The ceiling across every pass over one Discovery wallet -- opening
    the wallet (an investigation) reads past it."""
    # 3, ONE pass (owner, 2026-10-26: whole bulk scans waiting days): a
    # scanned wallet's first read is a triage of its newest 300
    # transactions, enough to judge most; `promising_sweep` reads the ones
    # that show a profit deeper (to `promising_ceiling()`). Nine pages for
    # every wallet spent ~7 a read and judged ~49 wallets an hour against
    # ~690 arriving.
    return _int_env("DISCOVERY_BACKFILL_MAX_PAGES", 3)


# DORMANT WALLETS GET THE DEEPEST HISTORY THE BUDGET ALLOWS (spec section
# 21). A dormant wallet's whole point is what it did BEFORE it went quiet,
# and nine pages (900 Solana transactions) of a wallet that last traded
# eight months ago often stops short of the trades that made it worth
# watching. So a dormant read, at the same background priority:
#
#   * goes first among background reads of its kind (`next_job`), after
#     never-read wallets (first reads still beat resumes);
#   * reads DORMANT_PASS_PAGES a pass (5, against Discovery's 3);
#   * resumes up to `dormant_ceiling()` (200 pages = ~20,000 Solana
#     transactions, against Discovery's 9), whoever queued it and at EVERY
#     priority -- an opened (1) or tracked (2) dormant wallet used to fall
#     into the generic 60-page rule, so the ceiling did not follow dormancy;
#   * is NOT cut at BACKFILL_MAX_DAYS (the 2026-10-14 brief: "reconstruct
#     as much historical trading history as configured providers allow,
#     including years ago"). `dormant_max_days()` is 0 = no age bound;
#     the bound each read used is stored (`detail.bound_ts`) so coverage
#     never recomputes it from today's setting;
#   * may queue past BACKGROUND_QUEUE_CAP, up to twice it.
#
# WHAT DOES NOT CHANGE: the hourly Helius allowance. Every dormant page is
# still a background page, counted against `solana_background_pages_per_hour`
# (40 pages ~ 48 Helius calls an hour) and the FIRST_READ_RESERVE inside it.
# Helius answers ~35% of the shared key's calls with a rate limit on a bad
# hour, and the same key carries the webhooks, so the priority moves WHICH
# wallet gets the hour's pages, never how many there are. A 200-page
# dormant read costs ~240 Helius calls over its life, spread over at least
# five hours of the background allowance -- the ceiling is what bounds the
# store growth and the time, never an unlimited crawl. On a DAY-budgeted
# provider (Zerion, 300 calls a day: Base and BNB history) a dormant RESUME
# also waits while under half the day is left (`_day_budget_low`), so the
# deep reads never take what scans and investigations need.
DORMANT_REASON = "dormant"        # `reason` prefix that marks a dormant read
DORMANT_PASS_PAGES = 5
#: A dormant resume on a day-budgeted provider runs only while more than
#: this share of the provider's day is left.
DORMANT_DAY_BUDGET_SHARE = 0.5


def dormant_max_total_pages() -> int:
    return _int_env("DORMANT_BACKFILL_MAX_PAGES", 200)


def dormant_ceiling() -> int:
    """The page ceiling of a dormant read at any priority: its own, and
    never below the ordinary one an opened wallet would get."""
    return max(dormant_max_total_pages(), max_total_pages())


def dormant_max_days() -> int:
    """How far back a dormant read goes, in days. 0 (the default) is no age
    bound: the read stops at the wallet's first transaction or the page
    ceiling. `_int_env` cannot express 0, so this reads it itself."""
    try:
        return max(0, int(os.environ.get("DORMANT_BACKFILL_MAX_DAYS") or 0))
    except ValueError:
        return 0


def _bound_for(row: dict | None, now: int) -> int | None:
    """The oldest timestamp this read keeps, or None for no age bound."""
    if is_dormant_job(row):
        days = dormant_max_days()
        return None if days <= 0 else now - days * 86400
    return now - max_days() * 86400


def is_dormant_job(job: dict | None) -> bool:
    return str((job or {}).get("reason") or "").startswith(DORMANT_REASON)


def _day_budget_low(job: dict) -> bool:
    """A dormant RESUME whose provider has a daily call budget (Zerion: 300,
    40 kept for investigations) waits while under DORMANT_DAY_BUDGET_SHARE
    of the day is left: 200 pages a wallet would otherwise spend the whole
    day on one Base wallet. First reads and investigations are not held."""
    if (not is_dormant_job(job) or int(job.get("priority") or 5) < 3
            or job.get("state") != PARTIAL):
        return False
    prov_name = (engine.decode(job.get("detail")) or {}).get("provider")
    try:
        from providers import registry
        prov = registry.PROVIDERS.get(prov_name or "")
        budget = prov.day_budget if prov else None
        left = prov.remaining() if prov else None
    except Exception:                                        # noqa: BLE001
        return False
    return bool(budget and left is not None
                and left < budget * DORMANT_DAY_BUDGET_SHARE)


def pass_pages(job: dict) -> int:
    """Pages one background pass may read for this job, before the hour's
    room and `max_pages()` cut it further (the worker applies both)."""
    if is_dormant_job(job):
        return DORMANT_PASS_PAGES
    if is_promising_job(job):
        return PROMISING_PASS_PAGES
    if job.get("requested_by") == "discovery":
        return DISCOVERY_PASS_PAGES
    if job.get("requested_by") == "registry":
        return REGISTRY_PASS_PAGES
    return max_pages()


_bg_pages: list = []              # (ts, pages) of background Solana reads


def background_room(now: float | None = None) -> int:
    """Pages left in this hour's background Solana allowance."""
    now = now or time.time()
    _bg_pages[:] = [(t, n) for t, n in _bg_pages if now - t < 3600]
    return max(0, solana_background_pages_per_hour() - sum(n for _, n in _bg_pages))


@safe(0)
@safe(0)
def queued_background() -> int:
    """How many reads nobody is waiting on are already queued.

    Priority 3 and below: an investigation (1) and a tracked wallet (2)
    are never held back and never counted against the cap, because they
    are the ones somebody is actually looking at.
    """
    return int(engine.scalar(
        "SELECT COUNT(*) AS n FROM wallet_backfills WHERE state=? "
        "AND COALESCE(priority, 5) >= 3", (QUEUED,), default=0) or 0)


# THE SCAN LINE: what a scan just found, read ahead of the backlog and never
# refused by BACKGROUND_QUEUE_CAP (the 2026-10-09 brief: "when scan is done
# in either telegram or website, find the best wallets based on that
# play"). The cap turned a fresh scan's own wallets away while the line was
# full of older runs' wallets, so the scan somebody had just run was the one
# that never got read.
#
# BOUNDED, because an unbounded exemption is the 589 -> 840 blow-up the cap
# was built to stop. SCAN_LINE_MAX is about a day of reads at 40 pages an
# hour. A scan request that would add to a full line first DROPS the
# line's oldest never-run row (`_make_scan_room`): never a started one
# (deleting it would erase the coverage it read) and never a tracked
# wallet's. A dropped wallet was never read, so it reads "not read", which
# is true. /health counts the drops (providers.backfill.scan_line).
SCAN_LINE_MAX = 300
SCAN_LINE_WHERE = ("state='QUEUED' AND priority=3 "
                   "AND requested_by='discovery'")
_scan_line = {"dropped": 0}

# A WINNER WALK'S TRADERS ARE IN THE SCAN LINE, BEHIND EVERY PERSON (the
# adversarial review of "more wallets"). The winner excavation walks a 5x+
# token's top traders on the alpha loop's clock -- nobody asked -- and
# queued up to ~90 wallets (~160 above a $50M cap) as the NEWEST scan, so a
# /scan somebody ran 15 minutes earlier waited hours behind them, and at
# SCAN_LINE_MAX `_make_scan_room` dropped that person's unread wallets.
# Their rows carry WINNER_REASON at the head of `reason` (after the dormant
# prefix, when there is one) and:
#   * `next_job` sorts them behind every other priority-3 row;
#   * at a full line a winner request drops only ANOTHER winner row, else it
#     is NOT_QUEUED; a person's request drops a winner row first;
#   * a winner request never re-marks a row a person's scan is waiting on.
WINNER_REASON = "winner walk"


def _winner_args() -> tuple:
    """LIKE args matching a winner row's `reason`, dormant or not."""
    return (WINNER_REASON + "%", f"{DORMANT_REASON}: {WINNER_REASON}%")


#: A winner walk's row, as SQL over `wallet_backfills` (`_winner_args`).
WINNER_ROW_SQL = ("(COALESCE(reason,'') LIKE ? OR "
                  "COALESCE(reason,'') LIKE ?)")


def is_winner_row(row: dict | None) -> bool:
    reason = str((row or {}).get("reason") or "")
    return (reason.startswith(WINNER_REASON)
            or reason.startswith(f"{DORMANT_REASON}: {WINNER_REASON}"))


def _strip_winner(reason) -> str:
    """A winner row's reason without the mark (and without the dormant
    prefix, which `request` puts back): what a person's claim keeps."""
    r = str(reason or "")
    if r.startswith(f"{DORMANT_REASON}: "):
        r = r[len(DORMANT_REASON) + 2:]
    if r.startswith(WINNER_REASON):
        r = r[len(WINNER_REASON):].lstrip(": ")
    return r or "history"


def _line_full_why(winner: bool, tail: str) -> str:
    if winner:
        return (f"the scan line is full ({scan_line_max()} waiting) and no "
                f"other winner walk's unread wallet can make room -- a walk "
                f"nobody asked for never pushes out a person's scan; {tail}")
    return (f"the scan line is full ({scan_line_max()} waiting) and every one "
            f"of them has been read before or is tracked; {tail}")


def scan_line_max() -> int:
    """The line's ceiling at THIS key's rate: SCAN_LINE_MAX is about a day of
    reads at 40 pages an hour, so it scales with the hour's allowance (300
    shared, 900 with HELIUS_BACKFILL_API_KEY's 120). Owner, 2026-10-16, on
    Rescan all: "make sure it goes through the top traders as well" -- 68
    contracts' walks are ~2,000 traders, and a line sized for the shared
    key's rate turned most of them away before they were ever judged."""
    return max(SCAN_LINE_MAX,
               SCAN_LINE_MAX * solana_background_pages_per_hour() // 40)


# THE SCAN LINE TOPS ITSELF UP (owner, 2026-10-26, a Discovery page of
# "13 queued · 45 not queued" rows: "a lot of ca's like this where all the
# wallets haven't been checked yet"). A bulk scan's wallets are refused once
# the background line is full, and nothing came back for them: the
# registry sweep only runs under half the cap, which a busy queue never
# is. Every SCAN_REFILL_EVERY this fills the scan line's FREE room -- never
# past `scan_line_max`, never dropping a row -- with never-read Solana
# wallets of recent scans (kept holders and walked traders), newest scan
# first. Solana only: the hour's allowance is the Helius one.
SCAN_REFILL_EVERY = 10 * 60
SCAN_REFILL_BATCH = 300
SCAN_REFILL_DAYS = 14
SCAN_REFILL_BY = "discovery"


def scan_refill(now: int | None = None, batch: int = SCAN_REFILL_BATCH) -> dict:
    """Queue never-read wallets of recent scans into the scan line's free
    room (see SCAN_REFILL_EVERY). {"queued", "room", "why"}."""
    t = int(now or _now())
    room = scan_line_max() - scan_line_waiting()
    if room <= 0:
        return {"queued": 0, "room": room, "why": "the scan line is full"}
    take = min(room, int(batch))
    since = t - SCAN_REFILL_DAYS * 86400
    rows = engine.query(
        "SELECT chain, wallet, MAX(at) AS at FROM ("
        " SELECT w.chain AS chain, w.wallet AS wallet, r.started_at AS at"
        " FROM discovery_wallets w JOIN discovery_runs r ON r.id = w.run_id"
        " WHERE w.excluded = 0 AND w.chain = 'solana' AND r.started_at >= ?"
        " UNION ALL"
        " SELECT p.chain, p.wallet, p.updated_at FROM wallet_plays p"
        " WHERE p.role = 'trader' AND p.chain = 'solana' AND p.updated_at >= ?"
        ") x WHERE NOT EXISTS (SELECT 1 FROM wallet_backfills b"
        " WHERE b.chain = x.chain AND b.wallet = x.wallet)"
        " GROUP BY chain, wallet ORDER BY MAX(at) DESC LIMIT ?",
        (since, since, take)) or []
    queued = 0
    for r in rows:
        got = request(r["chain"], r["wallet"], priority=3,
                      requested_by=SCAN_REFILL_BY,
                      reason="a recent scan's wallet, queued when the line had room",
                      scan=True)
        if (got or {}).get("state") == QUEUED:
            queued += 1
    return {"queued": queued, "room": room, "why": None}


@safe(0)
def scan_line_waiting() -> int:
    """Scan wallets waiting for their read (`SCAN_LINE_WHERE`)."""
    return int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM wallet_backfills WHERE {SCAN_LINE_WHERE}",
        default=0) or 0)


def _make_scan_room(*, winner: bool = False) -> bool:
    """True when the scan line can take one more wallet -- at once when it
    is under SCAN_LINE_MAX, otherwise after dropping its OLDEST row that has
    never run and is neither a tracked nor a dormant wallet's. False when
    nothing could go (every waiting row has run before, or is tracked or
    dormant): the request is then refused out loud rather than growing the
    line past its ceiling.

    A WINNER walk's rows go first (nobody asked for them), and a `winner`
    request may drop nothing else: a person's queued wallet is never pushed
    out by a walk nobody asked for (`WINNER_REASON`).

    SELECT, then DELETE by key: Postgres has no DELETE ... LIMIT. The DELETE
    repeats the never-run guard, so a row the worker claimed in between is
    left alone and the next candidate is tried.
    """
    if scan_line_waiting() < scan_line_max():
        return True
    if _drop_oldest(only_winner=True):
        return True
    return False if winner else _drop_oldest(only_winner=False)


def _drop_oldest(*, only_winner: bool) -> bool:
    """Drop the scan line's oldest droppable row (see `_make_scan_room`),
    a winner walk's only when `only_winner`. True when one went."""
    try:
        import personal
        tracked = sorted(personal.tracked_addresses(None))
    except Exception:                                        # noqa: BLE001
        tracked = []
    skip = (f" AND wallet NOT IN ({','.join('?' * len(tracked))})"
            if tracked else "")
    # NEVER A DORMANT WALLET'S READ (the 2026-10-14 brief: dormant wallets
    # are kept for good, whatever their quality). A scan's dormant holder
    # waiting for its deep read was the line's oldest row like any other,
    # and dropping it left the one wallet that most needs its past unread.
    # A bound parameter, not a literal '%': `engine.to_pyformat` doubles
    # literal percents for Postgres.
    not_dormant = " AND COALESCE(reason,'') NOT LIKE ?"
    dorm = DORMANT_REASON + "%"
    # A dormant winner row is already out (not_dormant), so one pattern.
    only = " AND COALESCE(reason,'') LIKE ?" if only_winner else ""
    only_args = (WINNER_REASON + "%",) if only_winner else ()
    oldest = engine.query(
        f"SELECT chain, wallet FROM wallet_backfills WHERE {SCAN_LINE_WHERE} "
        f"AND started_ts IS NULL AND finished_ts IS NULL{not_dormant}{only}"
        f"{skip} ORDER BY requested_ts ASC, wallet ASC LIMIT 5",
        (dorm, *only_args, *tracked)) or []
    for r in oldest:
        if engine.affected(
                f"DELETE FROM wallet_backfills WHERE chain=? AND wallet=? AND "
                f"{SCAN_LINE_WHERE} AND started_ts IS NULL "
                f"AND finished_ts IS NULL{not_dormant}{only}",
                (r["chain"], r["wallet"], dorm, *only_args)):
            _scan_line["dropped"] += 1
            if only_winner:
                _scan_line["dropped_winner"] = (
                    _scan_line.get("dropped_winner", 0) + 1)
            return True
    return False


# EVERY KNOWN SOLANA WALLET IS READ ONCE. Asked as "have you scored all sol
# wallets? If not do it": the quality engine can only judge a wallet whose
# trades it holds, and until now history was read for Discovery's top wallets,
# investigations and tracked wallets -- so most of the registry had never
# been read and could never be assessed.
#
# BELOW DISCOVERY, ON PURPOSE. Priority 4, so what a scan just found is read
# before the backlog, and queued only while the background line is under
# HALF its cap: the cap refuses new background jobs once full, and a registry
# backlog that filled it would block the wallets a run is waiting on.
#
# BREADTH BEFORE DEPTH. REGISTRY_PASS_PAGES (3 pages, ~300 Solana
# transactions) a wallet, one pass: enough for a first verdict on hundreds of
# wallets instead of a deep read of a few. A wallet worth more is opened
# (priority 1) or is dormant (deeper by its own rule) or proves itself.
# Every page is still a background page under the hourly allowance.
REGISTRY_SWEEP_EVERY = 10 * 60
REGISTRY_SWEEP_BATCH = 12
REGISTRY_PRIORITY = 4
REGISTRY_PASS_PAGES = 3
REGISTRY_REASON = "registry sweep: every known wallet is read once"


def registry_sweep(limit: int = REGISTRY_SWEEP_BATCH) -> int:
    """Queue never-read OBSERVED Solana wallets, most valuable first.

    OBSERVED, not every registry row. Measured on production after the first
    deploy: the `wallets` table holds 41,973 rows (17,547 Solana), and all but
    ~2,659 are counterparties and funders recorded in passing -- never seen in
    a scan or an alert. Reading 15,955 of those would have spent weeks of the
    history budget on wallets nobody looked at. `discovery_count > 0` is the
    set the Wallets page calls OBSERVED, and the one the owner asked about.

    Returns how many were queued. Exchanges and other services are skipped
    -- an exchange is not a trader, and its history is the one read that
    would cost the most and tell us the least.
    """
    room = background_queue_cap() // 2
    if queued_background() >= room:
        return 0
    try:
        from audit.known_services import is_service as _svc
    except Exception:                                        # noqa: BLE001
        _svc = None
    # A wide window: services sit at the top of a worth ordering and are
    # skipped without a row, so a narrow one could be all services.
    rows = engine.query(
        "SELECT w.address AS address FROM wallets w "
        "LEFT JOIN wallet_backfills b ON b.chain=w.chain AND b.wallet=w.address "
        "WHERE w.chain='solana' AND b.wallet IS NULL "
        "AND w.discovery_count > 0 "
        "ORDER BY COALESCE(w.worth_usd, 0) DESC, "
        "COALESCE(w.discovery_count, 0) DESC, COALESCE(w.last_seen, 0) DESC "
        "LIMIT ?", (max(1, int(limit)) * 10,)) or []
    n = 0
    for r in rows:
        if n >= limit or queued_background() >= room:
            break
        addr = r.get("address")
        if not addr or (_svc and _svc("solana", addr)):
            continue
        got = request("solana", addr, priority=REGISTRY_PRIORITY,
                      reason=REGISTRY_REASON, requested_by="registry")
        if got.get("state") == NOT_QUEUED:
            break
        n += 1
    return n


# EVERY DORMANT WALLET'S WHOLE HISTORY, AS FAR AS THE PROVIDERS GO (the
# 2026-10-14 brief: "for dormant wallets reconstruct as much historical
# trading history as configured providers allow, including years ago ...
# never mark partial history complete"). Dormant reads existed only when
# some other producer happened to ask -- a scan, the registry sweep, an
# investigation -- so an EVM wallet dormant-alerted months ago, or one
# known dormant only from a verdict, was never read, and every read made
# before the age bound was lifted stayed cut at 365 days for good.
#
# `dormant_sweep`, every DORMANT_SWEEP_EVERY on its own clock in `worker`,
# over `registry.dormant_population()` (THE definition of a dormant wallet,
# shared with `known_dormant` and the Dormant page):
#   1. marks every dormant wallet's existing read dormant (`reason`), so its
#      next pass has no age bound and the dormant ceiling;
#   2. queues never-read dormant wallets (priority 4, below every scan);
#   3. reopens reads cut at the old age bound (`reopen_dormant`), then
#      resumes reads stopped short of today's dormant ceiling, then retries
#      reads that failed more than a day ago.
# Bounded on every side: DORMANT_SWEEP_BATCH a pass, only while the
# background queue is under HALF its cap (like `registry_sweep`, so a
# dormant backlog never blocks a scan's wallets), exchanges skipped, every
# Solana page still under the hourly allowance, every Zerion resume under
# `_day_budget_low`. What it measured is /health providers.backfill.dormant.
DORMANT_SWEEP_EVERY = 30 * 60
DORMANT_SWEEP_BATCH = 8
DORMANT_SWEEP_PRIORITY = 4
DORMANT_SWEEP_BY = "dormant_sweep"
DORMANT_SWEEP_REASON = "full history"
#: A failed dormant read is retried no sooner than this after it failed.
DORMANT_RETRY_FAILED_AFTER = 86400
_dormant_state: dict = {"measured_at": None, "coverage": None,
                        "queued": 0, "reopened": 0, "resumed": 0,
                        "retried": 0, "marked": 0, "why": None}

#: How each dormant wallet's history stands, one word per wallet: the
#: classes the Dormant page and /health count (`coverage_class`).
COVERAGE_CLASSES = ("full", "partial", "age_bounded", "rereading", "queued",
                    "failed", "not_read")


def coverage_class(cov: dict | None) -> str:
    """One `history_coverage` answer as one of COVERAGE_CLASSES."""
    if not cov:
        return "not_read"
    if cov.get("full"):
        return "full"
    state = cov.get("state")
    if state == NOT_STARTED:
        return "not_read"
    if cov.get("age_bounded"):
        return "age_bounded"
    if cov.get("reopened") and state != COMPLETE:
        return "rereading"
    if state == FAILED:
        return "failed"
    if not cov.get("pages") and state in (QUEUED, RUNNING, RATE_LIMITED):
        return "queued"
    return "partial"


def _dormant_reason(reason) -> str:
    reason = str(reason or "history")
    return (reason if reason.startswith(DORMANT_REASON)
            else f"{DORMANT_REASON}: {reason}")


def _reopen_kind(row: dict, now: int) -> str | None:
    """What `reopen_dormant` would do with this read, or None.

    "age_bound": cut at the old age bound -- re-walked from the newest
    transaction, because the stored cursor points past the crossing
    page's dropped older half (resuming from it would leave a silent gap).
    "resume": PARTIAL, stopped (no resume time) below today's dormant
    ceiling, and not because the provider had nothing older.
    "retry": FAILED for good more than DORMANT_RETRY_FAILED_AFTER ago."""
    detail = row.get("detail") or {}
    if isinstance(detail, str):
        detail = engine.decode(detail) or {}
    state = row.get("state")
    if state == RUNNING:
        return None
    if detail.get("age_bounded"):
        return "age_bound"
    if state == PARTIAL and row.get("next_run_ts") is None:
        if detail.get("more_history") == "unavailable":
            return None
        base = int((detail.get("reopened") or {}).get("base_pages") or 0)
        if int(row.get("pages") or 0) - base >= dormant_ceiling():
            return None
        return "resume"
    if (state == FAILED and int(row.get("attempts") or 0) >= MAX_ATTEMPTS
            and int(row.get("finished_ts") or 0)
            < now - DORMANT_RETRY_FAILED_AFTER):
        return "retry"
    return None


@safe(False)
def reopen_dormant(chain: str, wallet: str, now: int | None = None) -> bool:
    """Put a dormant wallet's stopped read back in the line. True when it
    was re-queued (`_reopen_kind` says which way), False when there was
    nothing to reopen (no read, whole history read, running, waiting its
    turn already, at today's ceiling).

    Always a BACKGROUND read afterwards (priority 4 or below): an old
    investigation's priority 1 would otherwise crawl 200 pages outside the
    hourly allowance. A tracked wallet is still tier 1 at pick time
    (`_tier_sql`). `requested_by` is reset, so a row last queued by the
    tracked refresh is not cut to its one page."""
    chain = (chain or "").lower()
    addr = norm_address(chain, wallet)
    row = get(chain, addr)
    if not row:
        return False
    t = int(now or _now())
    kind = _reopen_kind(row, t)
    if not kind:
        return False
    detail = engine.decode(row.get("detail")) or {}
    priority = max(int(row.get("priority") or 5), DORMANT_SWEEP_PRIORITY)
    reason = _dormant_reason(row.get("reason"))
    if kind == "age_bound":
        cut = coverage_start({**row, "detail": detail})
        for k in ("stopped", "age_bounded", "age_bound_ts", "more_history",
                  "resume"):
            detail.pop(k, None)
        detail["reopened"] = {"at": t, "why": "dormant: age bound lifted",
                              "base_pages": int(row.get("pages") or 0),
                              "cut_at": cut,
                              "newest_ts": row.get("newest_ts")}
        # `oldest_ts` stays: it is what the earlier read proves, and the
        # re-walk only ever moves it older. `newest_ts` is cleared with
        # `newest_ref`, so the walk's first page sets both again -- kept,
        # a walk finding nothing newer would never set the mark, and every
        # later run would re-walk the whole history from the top.
        # PARTIAL with a turn, not QUEUED: the wallet HAS history, so its
        # re-walk is a resume -- after never-read wallets in `next_job` and
        # held back under FIRST_READ_RESERVE, like every other resume.
        return bool(engine.affected(
            "UPDATE wallet_backfills SET state=?, priority=?, reason=?, "
            "requested_by=?, requested_ts=?, next_run_ts=?, reached_start=0, "
            "cursor=NULL, newest_ref=NULL, newest_ts=NULL, attempts=0, "
            "error=NULL, detail=? WHERE chain=? AND wallet=? AND state<>?",
            (PARTIAL, priority, reason, DORMANT_SWEEP_BY, t, t,
             engine.encode(detail), chain, addr, RUNNING)))
    detail.pop("resume", None)
    if kind == "resume":
        return bool(engine.affected(
            "UPDATE wallet_backfills SET priority=?, reason=?, requested_by=?, "
            "next_run_ts=?, detail=? WHERE chain=? AND wallet=? AND state=? "
            "AND next_run_ts IS NULL",
            (priority, reason, DORMANT_SWEEP_BY, t, engine.encode(detail),
             chain, addr, PARTIAL)))
    return bool(engine.affected(
        "UPDATE wallet_backfills SET state=?, priority=?, reason=?, "
        "requested_by=?, requested_ts=?, next_run_ts=?, attempts=0 "
        "WHERE chain=? AND wallet=? AND state=?",
        (QUEUED, priority, reason, DORMANT_SWEEP_BY, t, t, chain, addr,
         FAILED)))


def _rows_for(chain: str, wallets: list) -> dict:
    """{wallet: wallet_backfills row} for many wallets of one chain."""
    out: dict = {}
    for i in range(0, len(wallets), 500):
        part = wallets[i:i + 500]
        for r in engine.query(
                "SELECT * FROM wallet_backfills WHERE chain=? AND wallet IN "
                f"({','.join('?' for _ in part)})", (chain, *part)) or []:
            out[r["wallet"]] = r
    return out


def dormant_sweep(limit: int = DORMANT_SWEEP_BATCH,
                  now: int | None = None) -> int:
    """Mark, queue and reopen dormant wallets' history reads (see above).
    Returns how many reads it put in the line."""
    from data import registry as _reg
    t = int(now or _now())
    try:
        from audit.known_services import is_service as _svc
    except Exception:                                        # noqa: BLE001
        _svc = None
    pop = _reg.dormant_population() or {}
    by_chain: dict = {}
    for (ch, w), info in pop.items():
        if ch in CHAINS and w and not (_svc and _svc(ch, w)):
            by_chain.setdefault(ch, {})[w] = info
    never: list = []
    reopen: dict = {"age_bound": [], "resume": [], "retry": []}
    counts = {k: 0 for k in COVERAGE_CLASSES}
    marked = 0
    for ch, members in by_chain.items():
        wallets = sorted(members)
        rows = _rows_for(ch, wallets)
        # 1. Every existing read of a dormant wallet carries the mark: its
        # next pass has no age bound and the dormant ceiling. `||` is
        # portable; the reason is TEXT on both backends. A promising mark
        # goes in the same write: a dormant read is never also a promising
        # one (`is_promising_job`; the "more wallets" review).
        stale = [w for w, r in rows.items() if not is_dormant_job(r)]
        for i in range(0, len(stale), 500):
            part = stale[i:i + 500]
            marked += engine.affected(
                f"UPDATE wallet_backfills SET reason=? || COALESCE(reason, "
                f"'history'), requested_by=CASE WHEN requested_by=? THEN "
                f"NULL ELSE requested_by END WHERE chain=? AND wallet IN "
                f"({','.join('?' for _ in part)}) AND COALESCE(reason,'') "
                f"NOT LIKE ?", (f"{DORMANT_REASON}: ", PROMISING_BY, ch,
                                *part, DORMANT_REASON + "%")) or 0
        for w in wallets:
            r = rows.get(w)
            cov = history_coverage(r)
            counts[coverage_class(cov)] += 1
            if not r:
                never.append((-(members[w].get("last_ts") or 0), ch, w))
                continue
            kind = _reopen_kind(r, t)
            if kind:
                reopen[kind].append((int(r.get("finished_ts") or 0), ch, w))
    _dormant_state.update(
        measured_at=t, marked=marked,
        coverage={"population": sum(len(m) for m in by_chain.values()),
                  **counts})
    room = background_queue_cap() // 2
    n = 0
    if queued_background() >= room:
        _dormant_state.update(queued=0, reopened=0, resumed=0, retried=0,
                              why=(f"the background line is at half its cap "
                                   f"({room}); nothing queued this pass"))
        return 0
    queued = 0
    for _, ch, w in sorted(never):
        if n >= limit or queued_background() >= room:
            break
        got = request(ch, w, priority=DORMANT_SWEEP_PRIORITY, dormant=True,
                      reason=DORMANT_SWEEP_REASON,
                      requested_by=DORMANT_SWEEP_BY)
        if got.get("state") == NOT_QUEUED:
            break
        n += 1
        queued += 1
    done = {"age_bound": 0, "resume": 0, "retry": 0}
    for kind in ("age_bound", "resume", "retry"):
        for _, ch, w in sorted(reopen[kind]):
            if n >= limit or queued_background() >= room:
                break
            if reopen_dormant(ch, w, now=t):
                n += 1
                done[kind] += 1
    _dormant_state.update(queued=queued, reopened=done["age_bound"],
                          resumed=done["resume"], retried=done["retry"],
                          why=None)
    return n


def dormant_health() -> dict:
    """The dormant history reads on /health: what the last sweep measured
    over the whole dormant population (None until a sweep ran in this
    process -- not measured, never zero), the reads by state now, and the
    limits they run under."""
    try:
        by_state = {r["state"]: int(r["n"]) for r in engine.query(
            "SELECT state, COUNT(*) AS n FROM wallet_backfills WHERE "
            "reason LIKE ? GROUP BY state", (DORMANT_REASON + "%",)) or []}
    except Exception:                                        # noqa: BLE001
        by_state = None
    cov = _dormant_state.get("coverage")
    return {"population": (cov or {}).get("population"),
            "coverage": cov, "measured_at": _dormant_state.get("measured_at"),
            "measured_why": (None if cov else
                             "measured by the dormant sweep, which has not "
                             "run in this process yet -- not zero"),
            "reads_by_state": by_state,
            "last_pass": {k: _dormant_state.get(k) for k in (
                "queued", "reopened", "resumed", "retried", "marked", "why")},
            "ceiling_pages": dormant_ceiling(),
            "pass_pages": DORMANT_PASS_PAGES,
            "max_days": dormant_max_days() or None,
            "age_bound": ("none" if not dormant_max_days()
                          else f"{dormant_max_days()} days"),
            "sweep_every_s": DORMANT_SWEEP_EVERY,
            "sweep_batch": DORMANT_SWEEP_BATCH,
            "day_budget_share": DORMANT_DAY_BUDGET_SHARE}


# PROMISING WALLETS READ DEEPER (owner, 2026-10-14: "I need more wallets").
# Production's roster funnel: 2,656 wallets judged, 813 stuck at
# EARLY_EVIDENCE (5-14 graded positions) and 1,272 histories PARTIAL -- a
# registry read is ONE 3-page pass and a Discovery read stops at 9 pages, so
# a wallet winning so far often never gets the positions a verdict needs.
# The depth goes where it pays: a wallet whose STORED verdict is already
# promising (`promising_sql`: EARLY_EVIDENCE or better with a positive
# realised record, not on the roster, no hard veto -- Worth watching is
# inside it) is marked `requested_by = PROMISING_BY` by `promising_sweep`
# and then:
#   * goes FIRST among background reads (`next_job`), ahead of the
#     registry's first reads -- but after every scan (tier 3) and every
#     investigation / tracked wallet / inbox candidate (tiers 0-2), which
#     the tiers already put first;
#   * reads PROMISING_PASS_PAGES a pass and resumes to `promising_ceiling()`
#     (the 60 pages an opened wallet gets, not Discovery's 9) inside the
#     ordinary age bound: legs older than the price history (CoinGecko demo
#     365 days, Alchemy ~200+) are UNPRICED and cannot grade a position, so
#     reading past it would spend pages for no verdict. A dormant wallet
#     keeps the dormant rule (no age bound, its own ceiling).
# THE HOUR IS NOT WIDENED. Every page is still a background page under
# `solana_background_pages_per_hour`, inside FIRST_READ_RESERVE (the last
# pages of each hour still go to never-read wallets), and promising reads
# may take at most PROMISING_SHARE of the hour (`promising_room`): past it
# they wait together (`_park_promising`) and the rest of the line -- dormant
# reads, the registry -- gets the remainder. Priority moves which wallet
# gets the hour, never how many pages it has.
PROMISING_BY = "promising"
PROMISING_PRIORITY = 4
PROMISING_PASS_PAGES = 5
#: The share of the hourly background allowance promising reads may take.
PROMISING_SHARE = 0.5
PROMISING_SWEEP_EVERY = 30 * 60
PROMISING_SWEEP_BATCH = 12
#: The most promising verdicts one sweep reads (a bound; a cut is said).
PROMISING_SCAN_MAX = 5000
PROMISING_REASON = "promising: a deeper read of a winning record so far"
#: The lowest evidence rung a promising wallet may stand on.
PROMISING_FLOOR = "EARLY_EVIDENCE"
#: What `promising_sweep` calls each promising wallet's read, in the order
#: /health lists them.
PROMISING_KINDS = ("never_read", "mark", "resume", "queued", "scan",
                   "running", "own_depth", "dormant", "complete", "ceiling",
                   "end", "failed")
_promising_pages: list = []       # (ts, pages) of promising Helius pages
_promising_state: dict = {"measured_at": None, "population": None,
                          "queued": 0, "marked": 0, "resumed": 0,
                          "demoted": 0, "dormant_cleared": 0, "cut": False,
                          "why": None}


def _forget_page_budgets() -> None:
    """A fresh store starts a fresh hour. Tests only (`data.store.ON_RESET`):
    in production the two lists are never cleared, only aged out. The
    tokens waiting to be named go too: one test's queue made a later test's
    worker call Helius for real (.567's suite)."""
    _bg_pages.clear()
    _promising_pages.clear()
    _describe_queue.clear()
    _unprofiled.update(at=0.0, rows=[])


def _register_budget_reset() -> None:
    from data import store as _store
    if _forget_page_budgets not in _store.ON_RESET:
        _store.ON_RESET.append(_forget_page_budgets)


_register_budget_reset()


def promising_ceiling() -> int:
    """The page ceiling of a promising read: PROMISING_BACKFILL_MAX_PAGES,
    by default the ordinary ceiling an opened wallet resumes to
    (`max_total_pages`), never below Discovery's."""
    return max(_int_env("PROMISING_BACKFILL_MAX_PAGES", max_total_pages()),
               discovery_max_total_pages())


def promising_pages_per_hour() -> int:
    """Background pages an hour promising reads may take."""
    return max(1, int(solana_background_pages_per_hour() * PROMISING_SHARE))


def promising_room(now: float | None = None) -> int:
    """Pages left in this hour's promising share."""
    now = now or time.time()
    _promising_pages[:] = [(t, n) for t, n in _promising_pages
                           if now - t < 3600]
    return max(0, promising_pages_per_hour()
               - sum(n for _, n in _promising_pages))


def is_promising_job(job: dict | None) -> bool:
    """A read marked promising -- and NOT dormant. A dormant read keeps the
    dormant rule (no age bound, its own ceiling, its own pass), so a
    promising mark that outlived the wallet going dormant is inert: the
    adversarial review found such a read held by `_promising_held`, parked
    by `_park_promising` and charged to the promising share, while the sweep
    counted it "dormant" and never cleared the mark."""
    return ((job or {}).get("requested_by") == PROMISING_BY
            and not is_dormant_job(job))


def _promising_where() -> tuple[str, tuple]:
    """`is_promising_job` as SQL over `wallet_backfills` (and its args)."""
    return ("requested_by=? AND COALESCE(reason,'') NOT LIKE ?",
            (PROMISING_BY, DORMANT_REASON + "%"))


def promising_sql() -> tuple[str, list]:
    """(where, args): a PROMISING wallet, over stored verdicts aliased `v`.

    EARLY_EVIDENCE or better, a positive realised record so far (unknown is
    not a profit), not already on the roster, and none of the HARD vetoes
    (`wallet_roster.HARD_VETO_SQL`, `judge`'s vetoes from the roster's ONE
    set of parts -- never restated here). The roster's "not yet" veto
    (DO_NOT_FOLLOW on insufficient_evidence: one hit in a tiny sample, or
    data too thin to trust) is deliberately NOT one: missing history is not
    negative performance, and a deeper read is exactly what answers "not
    yet". Nor a wallet the OWNER removed from Good Wallets
    (`wallet_roster.REMOVED_SQL`): off the roster, it read as promising
    again and spent Helius pages on a wallet the owner turned down (the
    review). Worth watching (`wallet_roster.watch_sql`) is inside this set.
    Which wallets get pages first -- never whether a wallet is good."""
    from services import wallet_quality as _wq, wallet_roster as _wr
    rungs = list(_wq.EVIDENCE_STATES[_wq.EVIDENCE_RANK[PROMISING_FLOOR]:])
    return (f"v.evidence_state IN ({','.join('?' * len(rungs))}) "
            f"AND v.realised_usd > 0 AND {_wr.HARD_VETO_SQL} "
            f"AND NOT {_wr.ON_ROSTER_SQL} AND NOT {_wr.REMOVED_SQL}", rungs)


def _waiting(row: dict) -> bool:
    """A read that has a turn coming: what `next_job` will pick up."""
    state = row.get("state")
    return (state in (QUEUED, RATE_LIMITED)
            or (state == PARTIAL and row.get("next_run_ts") is not None)
            or (state == FAILED and int(row.get("attempts") or 0)
                < MAX_ATTEMPTS))


def _promising_kind(row: dict | None) -> str:
    """One promising wallet's read as one of PROMISING_KINDS: what the
    sweep does with it ("never_read" queue, "mark" a waiting read, "resume"
    a stopped one) or why it does nothing."""
    if not row:
        return "never_read"
    if is_dormant_job(row):
        return "dormant"              # deeper still, by the dormant rule
    if int(row.get("priority") or 5) <= RESUME_UP_TO_PRIORITY:
        return "own_depth"            # opened or tracked: resumes on its own
    state = row.get("state")
    if state == RUNNING:
        return "running"
    if is_promising_job(row) and _waiting(row):
        return "queued"
    if int(row.get("priority") or 5) == 3 and _waiting(row):
        return "scan"                 # the scan tier reads it first
    if state == PARTIAL and row.get("next_run_ts") is None:
        detail = row.get("detail") or {}
        if isinstance(detail, str):
            detail = engine.decode(detail) or {}
        if detail.get("more_history") == "unavailable":
            return "end"
        if int(row.get("pages") or 0) >= promising_ceiling():
            return "ceiling"
        return "resume"
    if _waiting(row):
        return "mark"
    if state == COMPLETE:
        return "complete"
    return "failed"


# THE EVM RE-READ (the Oct 15 open item: "re-read older Ethereum, Base and
# BNB scan wallets"). Wallets a scan kept on those chains whose history was
# read BEFORE the EVM and stablecoin-pool fixes (.401, Oct 8, through the
# Oct 15 cut) carry a read made by the older code: a stopped or "complete"
# read is never walked again, so the fixes never reached them. Each is
# reopened ONCE from its newest transaction -- stored trades are natural-key
# rows (insert-if-new), so the re-walk only ADDS what the old read missed,
# and the verdict is re-judged when the read lands (`_verdict_after`).
# Bounded like every sweep: EVM_REREAD_BATCH a pass on its own clock, only
# under half the background cap, at the counterparty priority, so Zerion's
# day and the hour's pages stay governed as before. Resumable: the cursor
# (`schema_meta`) is the last (chain, wallet) it reached, in that order
# (the table's own key -- it has no id); at the end it reads DONE and costs
# one row read a pass.
EVM_REREAD_BEFORE = 1792022400           # 2026-10-15 00:00 UTC
EVM_REREAD_CHAINS = ("ethereum", "base", "bnb")
EVM_REREAD_BATCH = 8
EVM_REREAD_EVERY = 30 * 60
EVM_REREAD_BY = "evm_reread"
_EVM_REREAD_KEY = "evm_reread_v1"


def _meta(key: str) -> str | None:
    row = engine.one("SELECT value FROM schema_meta WHERE key=?", (key,))
    return (row or {}).get("value")


def _set_meta(key: str, value: str) -> None:
    engine.execute(
        "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at", (key, value, _now()), write=True)


@safe(0)
def evm_reread_sweep(limit: int = EVM_REREAD_BATCH, now: int | None = None) -> int:
    """Reopen the next `limit` older EVM scan wallets (see above). Returns
    how many were put back in the line; 0 once DONE, or while the line is
    over half its cap."""
    if (_meta(_EVM_REREAD_KEY) or "") == "done":
        return 0
    if queued_background() >= background_queue_cap() // 2:
        return 0
    t = int(now or _now())
    ac, _, aw = (_meta(_EVM_REREAD_KEY + ":cursor") or "|").partition("|")
    marks = ",".join("?" for _ in EVM_REREAD_CHAINS)
    rows = engine.query(
        f"SELECT b.chain, b.wallet, b.priority, b.pages, b.newest_ts, b.detail "
        f"FROM wallet_backfills b WHERE (b.chain > ? OR (b.chain = ? AND b.wallet > ?)) "
        f"AND b.chain IN ({marks}) AND b.state IN (?,?,?) "
        f"AND COALESCE(b.finished_ts, 0) < ? "
        f"AND EXISTS (SELECT 1 FROM discovery_wallets dw WHERE dw.chain = b.chain "
        f"AND dw.wallet = b.wallet AND dw.excluded = 0) "
        f"ORDER BY b.chain, b.wallet LIMIT ?",
        (ac, ac, aw, *EVM_REREAD_CHAINS, COMPLETE, PARTIAL, FAILED,
         EVM_REREAD_BEFORE, int(limit))) or []
    if not rows:
        _set_meta(_EVM_REREAD_KEY, "done")
        return 0
    n = 0
    for r in rows:
        detail = engine.decode(r.get("detail")) or {}
        for k in ("stopped", "more_history", "resume"):
            detail.pop(k, None)
        detail["reopened"] = {"at": t, "why": "EVM re-read after the Oct 15 fixes",
                              "base_pages": int(r.get("pages") or 0),
                              "newest_ts": r.get("newest_ts")}
        # PARTIAL with a turn, pages from 0: a re-walk from the newest
        # transaction, counted against the ceilings like a fresh read (the
        # pages it read before are re-read first, never charged twice).
        n += int(bool(engine.affected(
            "UPDATE wallet_backfills SET state=?, priority=?, requested_by=?, "
            "requested_ts=?, next_run_ts=?, reached_start=0, pages=0, "
            "cursor=NULL, newest_ref=NULL, newest_ts=NULL, attempts=0, "
            "error=NULL, detail=? WHERE chain=? AND wallet=? AND state<>?",
            (PARTIAL, max(int(r.get("priority") or 5), 4), EVM_REREAD_BY, t, t,
             engine.encode(detail), r["chain"], r["wallet"], RUNNING))))
    _set_meta(_EVM_REREAD_KEY + ":cursor", f"{rows[-1]['chain']}|{rows[-1]['wallet']}")
    return n


@safe(dict)
def evm_reread_status() -> dict:
    """/health: where the one-time EVM re-read is (`done`, or the cursor and
    how many it has reopened that are still waiting)."""
    marks = ",".join("?" for _ in EVM_REREAD_CHAINS)
    waiting = int(engine.scalar(
        f"SELECT COUNT(*) AS n FROM wallet_backfills WHERE requested_by=? "
        f"AND chain IN ({marks}) AND state IN (?,?)",
        (EVM_REREAD_BY, *EVM_REREAD_CHAINS, QUEUED, PARTIAL), default=0) or 0)
    return {"state": "done" if _meta(_EVM_REREAD_KEY) == "done" else "running",
            "cursor": _meta(_EVM_REREAD_KEY + ":cursor"),
            "waiting": waiting, "read_before": EVM_REREAD_BEFORE,
            "batch": EVM_REREAD_BATCH, "every_s": EVM_REREAD_EVERY}


def promising_sweep(limit: int = PROMISING_SWEEP_BATCH,
                    now: int | None = None) -> int:
    """Mark, resume and queue promising wallets' history reads (see above),
    best record first. Returns how many reads it moved into the promising
    line. Solana only: the hourly allowance it lives inside is Helius's."""
    t = int(now or _now())
    try:
        from audit.known_services import is_service as _svc
    except Exception:                                        # noqa: BLE001
        _svc = None
    from services import wallet_quality as _wq
    where, args = promising_sql()
    rows = engine.query(
        "SELECT v.wallet AS wallet, v.evidence_state AS evidence_state, "
        "v.graded_positions AS graded_positions, v.realised_usd AS "
        "realised_usd FROM wallet_verdicts v WHERE v.chain='solana' AND "
        f"{where} LIMIT ?", (*args, PROMISING_SCAN_MAX)) or []
    cut = len(rows) >= PROMISING_SCAN_MAX
    rows = [r for r in rows if r.get("wallet")
            and not (_svc and _svc("solana", r["wallet"]))]
    # Best record first: the rung, then the graded sample, then the money.
    rows.sort(key=lambda r: (-_wq.EVIDENCE_RANK.get(r["evidence_state"], 0),
                             -int(r.get("graded_positions") or 0),
                             -float(r.get("realised_usd") or 0),
                             r["wallet"]))
    reads = _rows_for("solana", [r["wallet"] for r in rows])
    counts = {k: 0 for k in PROMISING_KINDS}
    todo: list = []
    for r in rows:
        kind = _promising_kind(reads.get(r["wallet"]))
        counts[kind] += 1
        if kind in ("never_read", "mark", "resume"):
            todo.append((kind, r["wallet"]))
    # A DORMANT read never keeps a promising mark (the "more wallets"
    # review): the dormant rule reads it deeper still, and the mark would
    # hold it to the promising share. `is_promising_job` already ignores it;
    # this clears it, whatever made the wallet dormant after it was marked.
    undormant = engine.affected(
        "UPDATE wallet_backfills SET requested_by=NULL WHERE chain='solana' "
        "AND requested_by=? AND COALESCE(reason,'') LIKE ?",
        (PROMISING_BY, DORMANT_REASON + "%")) or 0
    # A read marked promising whose wallet left the set (a deeper read
    # showed a losing record, or it joined the roster) loses the mark: one
    # more pass at most, under the ordinary one-pass rule. Only on a whole
    # read -- a cut list would demote wallets it never reached.
    demoted = 0
    if not cut:
        keep = {r["wallet"] for r in rows}
        live = (QUEUED, PARTIAL, FAILED, RATE_LIMITED)
        marked = engine.query(
            "SELECT wallet FROM wallet_backfills WHERE chain='solana' AND "
            "requested_by=? AND state IN (?,?,?,?)",
            (PROMISING_BY, *live)) or []
        for m in marked:
            if m["wallet"] not in keep:
                demoted += engine.affected(
                    "UPDATE wallet_backfills SET requested_by=NULL WHERE "
                    "chain='solana' AND wallet=? AND requested_by=? AND "
                    "state IN (?,?,?,?)",
                    (m["wallet"], PROMISING_BY, *live)) or 0
    _promising_state.update(
        measured_at=t, cut=cut, demoted=demoted, dormant_cleared=undormant,
        population={"promising": len(rows), **counts})
    room = background_queue_cap() // 2
    done = {"never_read": 0, "mark": 0, "resume": 0}
    why = None
    n = 0
    for kind, w in todo:
        if n >= limit:
            break
        # requested_ts orders the promising line: best record first, and
        # earlier sweeps' wallets before later ones.
        stamp = t + n
        if kind == "never_read":
            # A NEW background job is held to half the cap, like every
            # sweep's -- a backlog must never block a scan's wallets.
            if queued_background() >= room:
                why = (f"the background line is at half its cap ({room}); "
                       f"never-read promising wallets wait")
                continue
            got = request("solana", w, priority=PROMISING_PRIORITY,
                          reason=PROMISING_REASON, requested_by=PROMISING_BY)
            if got.get("state") == NOT_QUEUED:
                why = got.get("why")
                continue
            moved = 1
        elif kind == "mark":
            moved = engine.affected(
                "UPDATE wallet_backfills SET requested_by=?, reason=?, "
                "priority=?, requested_ts=? WHERE chain='solana' AND wallet=? "
                "AND state<>? AND COALESCE(priority, 5) >= ? "
                "AND COALESCE(reason, '') NOT LIKE ?",
                (PROMISING_BY, PROMISING_REASON, PROMISING_PRIORITY, stamp,
                 w, RUNNING, PROMISING_PRIORITY, DORMANT_REASON + "%")) or 0
        else:
            row = reads.get(w) or {}
            detail = engine.decode(row.get("detail")) or {}
            detail.pop("resume", None)
            moved = engine.affected(
                "UPDATE wallet_backfills SET requested_by=?, reason=?, "
                "priority=?, requested_ts=?, next_run_ts=?, detail=? WHERE "
                "chain='solana' AND wallet=? AND state=? AND "
                "next_run_ts IS NULL",
                (PROMISING_BY, PROMISING_REASON, PROMISING_PRIORITY, stamp, t,
                 engine.encode(detail), w, PARTIAL)) or 0
        if moved:
            done[kind] += 1
            n += 1
    _promising_state.update(queued=done["never_read"], marked=done["mark"],
                            resumed=done["resume"], why=why)
    return n


def _promising_held(job: dict) -> bool:
    """A promising Solana read in an hour whose promising share is spent."""
    return (job.get("chain") == "solana" and is_promising_job(job)
            and int(job.get("priority") or 5) >= 3
            and promising_room() <= 0)


@safe(None)
def _park_promising(until: int) -> None:
    """Hold back every promising read together while the share is spent,
    so the next job `next_job` picks is the rest of the line's."""
    prom, prom_args = _promising_where()
    engine.execute(
        f"UPDATE wallet_backfills SET next_run_ts=? WHERE chain='solana' "
        f"AND {prom} AND COALESCE(priority, 5) >= 3 "
        "AND state IN (?,?,?,?) AND (state=? OR next_run_ts IS NOT NULL) "
        "AND COALESCE(next_run_ts, 0) < ?",
        (until, *prom_args, QUEUED, PARTIAL, FAILED, RATE_LIMITED, QUEUED,
         until), write=True)


def promising_health() -> dict:
    """The promising deep reads on /health, counts only: how many are
    waiting for their turn NOW (a store read), the population as the last
    sweep measured it (None until a sweep ran in this process -- not
    measured, never zero), and the limits they run under."""
    try:
        prom, prom_args = _promising_where()
        rows = engine.query(
            "SELECT state, next_run_ts, attempts FROM wallet_backfills "
            f"WHERE {prom}", prom_args) or []
        by_state: dict | None = {}
        for r in rows:
            by_state[r["state"]] = by_state.get(r["state"], 0) + 1
        queued = sum(1 for r in rows if _waiting(r))
    except Exception:                                        # noqa: BLE001
        by_state, queued = None, None
    pop = _promising_state.get("population")
    return {"queued": queued, "reads_by_state": by_state,
            "population": pop,
            "measured_at": _promising_state.get("measured_at"),
            "measured_why": (None if pop else
                             "measured by the promising sweep, which has "
                             "not run in this process yet -- not zero"),
            "last_pass": {k: _promising_state.get(k) for k in (
                "queued", "marked", "resumed", "demoted", "dormant_cleared",
                "cut", "why")},
            "floor": PROMISING_FLOOR,
            "order": "after every scan; first among background reads",
            "ceiling_pages": promising_ceiling(),
            "pass_pages": PROMISING_PASS_PAGES,
            "pages_per_hour": promising_pages_per_hour(),
            "pages_left_this_hour": promising_room(),
            "sweep_every_s": PROMISING_SWEEP_EVERY,
            "sweep_batch": PROMISING_SWEEP_BATCH}


# A TRACKED WALLET'S NEWEST HISTORY IS RE-READ ON A CLOCK (owner, 2026-10-10:
# a tracked wallet's exits at 2.5x and 0.1x were on the dashboard and no card
# went to the room). The position catch-up (`services/tracked_outcomes.
# position_pass`) announces a sell the webhook missed only if it reaches
# `trades` within POSITION_CATCHUP_WINDOW (6h) of the sale -- and a finished
# backfill was never read again (`next_job` never re-picks COMPLETE; `sweep`
# queues only wallets with no row), so in the steady state nothing brought a
# missed sell into that window. Every TRACKED_REFRESH_EVERY each tracked
# Solana wallet whose last read finished longer ago than that is re-queued
# for its NEWEST page only.
#
# WHAT IT COSTS: one page per wallet per refresh, no holdings read: the
# signatures call (1 credit), and the parse call (100 credits) ONLY when
# something is newer than what the last read stored (`_solana_pages` cuts
# the chunk at that mark before parsing) -- at most
# `tracked_refresh_per_hour()` wallets an hour. Tracked tier (priority 2): never held
# back and never counted against the background allowance, so it cannot
# starve a scan's reads of their pages -- and bounded here instead, so a long
# tracked list cannot crowd the queue: TRACKED_REFRESH_BATCH per pass, the
# least recently read first. On /health (`tracked_refresh_health`) beside
# the allowance it is measured against.
#
# NEWEST PAGE ONLY, and honestly so: a pass that did not reach the newest
# transaction an earlier read stored does not move that mark (`run(refresh=
# True)`), so the gap stays for the next full read instead of being claimed
# as read; a wallet with more than a page of transactions in the interval is
# refreshed only as far back as that page (LIMITATION, on /health).
TRACKED_REFRESH_EVERY = 3 * 3600
TRACKED_REFRESH_PAGES = 1
TRACKED_REFRESH_BATCH = 4         # wallets re-queued per pass, at most
TRACKED_REFRESH_CHECK = 10 * 60   # how often the worker looks
TRACKED_REFRESH_BY = "tracked_refresh"
TRACKED_REFRESH_REASON = "tracked: newest-page refresh"
_refresh_log: list = []           # (ts, wallets re-queued) in the last hour
_refresh_state: dict = {"last_at": None, "last_queued": 0, "overdue": None}


def tracked_refresh_per_hour() -> int:
    """Wallets the tracked refresh may re-queue an hour (one page each).
    TRACKED_REFRESH_PER_HOUR overrides; 0 switches the refresh off
    (`_int_env` reads 0 as unset, so it is parsed here)."""
    try:
        v = int(os.environ.get("TRACKED_REFRESH_PER_HOUR") or 20)
    except ValueError:
        return 20
    return max(0, v)


def _refresh_room(now: float) -> int:
    _refresh_log[:] = [(t, n) for t, n in _refresh_log if now - t < 3600]
    return max(0, tracked_refresh_per_hour()
               - sum(n for _, n in _refresh_log))


def tracked_refresh(now: int | None = None,
                    limit: int = TRACKED_REFRESH_BATCH) -> int:
    """Re-queue tracked Solana wallets whose last history read FINISHED
    more than TRACKED_REFRESH_EVERY ago, for their newest page only
    (`TRACKED_REFRESH_BY`, read by `worker`). Only a read that has stopped
    -- COMPLETE, or PARTIAL with no resume scheduled -- is re-queued: a
    queued, running, retrying or resuming one already reads what is new.
    The least recently read go first, at most `limit` a pass and
    `tracked_refresh_per_hour()` an hour. Returns how many were queued."""
    t = int(now or _now())
    room = min(int(limit), _refresh_room(t))
    try:
        import personal
        tracked = sorted(personal.tracked_addresses("solana") or ())
    except Exception:                                        # noqa: BLE001
        tracked = []
    due: list = []
    for i in range(0, len(tracked), 400):
        part = tracked[i:i + 400]
        marks = ",".join("?" for _ in part)
        due += engine.query(
            "SELECT wallet, finished_ts, priority FROM wallet_backfills WHERE "
            f"chain='solana' AND wallet IN ({marks}) AND (state=? OR "
            "(state=? AND next_run_ts IS NULL)) AND finished_ts IS NOT NULL "
            "AND finished_ts < ?", (*part, COMPLETE, PARTIAL,
                                    t - TRACKED_REFRESH_EVERY)) or []
    due.sort(key=lambda r: (int(r.get("finished_ts") or 0), r["wallet"]))
    _refresh_state.update(last_at=t, overdue=len(due))
    n = 0
    for r in due[:max(0, room)]:
        # `force`: REFRESH_AFTER (6h) equals the catch-up window, so an
        # unforced re-read could never land inside it.
        # The row's OWN priority: `request` only ever lowers it, so asking at
        # 2 promoted the wallet for good (review: untracked later, its scan
        # reads ran tier 1, past the scan-line ceiling, 60 pages deep). The
        # tier is decided live (`_tier_sql`: a tracked wallet is tier 1
        # whatever it stores), so the refresh does not need the promotion.
        got = request("solana", r["wallet"],
                      priority=int(r.get("priority") or 5),
                      reason=TRACKED_REFRESH_REASON,
                      requested_by=TRACKED_REFRESH_BY, force=True)
        if got.get("requeued") or got.get("state") == QUEUED:
            n += 1
    if n:
        _refresh_log.append((t, n))
    _refresh_state["last_queued"] = n
    return n


def tracked_refresh_health() -> dict:
    """The tracked refresh on /health: its clock, its page cost against
    the hourly background allowance it is NOT counted in, and how many
    tracked wallets were overdue at the last look."""
    now = time.time()
    try:
        allowance = solana_background_pages_per_hour()
    except Exception:                                        # noqa: BLE001
        allowance = None
    return {"every_s": TRACKED_REFRESH_EVERY,
            "pages_per_wallet": TRACKED_REFRESH_PAGES,
            "helius_credits_per_refresh": {"nothing_new": 1,
                                           "new_transactions": 101},
            "max_wallets_per_hour": tracked_refresh_per_hour(),
            "queued_last_hour": sum(n for t, n in _refresh_log
                                    if now - t < 3600),
            "background_pages_per_hour": allowance,
            "counted_in_background_allowance": False,
            "overdue_at_last_look": _refresh_state.get("overdue"),
            "last_at": _refresh_state.get("last_at"),
            "limitation": ("newest page only (100 transactions): a wallet "
                           "with more in the interval is refreshed only "
                           "that far back")}


def _held_back(job: dict) -> bool:
    """A Solana read nobody is waiting on, in a spent hour.

    A RESUME is held back earlier than a first read (.196). The hour's pages
    are spent greedily -- measured on .195, all 40 went inside five minutes
    and the next 55 were idle -- and they were going mostly to wallets that
    already have history, because a resume that was never parked is due while
    a first read parked ten minutes ago is not. So 42 wallets with NO history
    sat behind 95 getting deeper, which is backwards: one page on a wallet
    with nothing fills a row of the table, the ninth page on a wallet already
    read fills none. The last `FIRST_READ_RESERVE` pages of each hour belong
    to wallets nobody has read.
    """
    if job.get("chain") != "solana" or int(job.get("priority") or 5) < 3:
        return False
    if job.get("requested_by") == TRACKED_REFRESH_BY:
        return False      # one page on its own clock (TRACKED_REFRESH_EVERY)
    room = background_room()
    if room <= 0:
        return True
    return str(job.get("state") or "") == PARTIAL and room <= FIRST_READ_RESERVE


def _fallback_ok(job: dict) -> bool:
    """Whether a held-back read can go to a provider that is not Helius (.192).

    Measured on production: the Solana allowance is spent within the hour, so
    every Discovery job parked for 600s and the next one parked too -- 51 jobs
    queued, the oldest waiting seven and a half hours -- while Zerion sat at
    0 of its 300 calls for the day and covers Solana. Waiting on a spent
    budget while an idle one goes unused is the thing to fix; the hourly
    allowance exists to protect the key the WEBHOOK runs on, not to stop the
    wallet being read at all.

    Only for a wallet Helius has not checkpointed. A cursor belongs to the
    provider that wrote it (`detail.provider`), so two providers taking turns
    on one wallet would reset each other's place every hour and neither would
    ever reach older history. The queued backlog is never-read wallets, which
    is exactly the case this serves.
    """
    detail = engine.decode(job.get("detail")) or {}
    if detail.get("provider") == "helius" and job.get("cursor"):
        return False
    return bool(_spare_providers(job.get("chain") or ""))


def _spare_providers(chain: str) -> list:
    """Non-Helius history providers with budget to spare right now (.192).

    `usable` in the plan means CONFIGURED, which is not the same as affordable.
    Zerion is 300 calls a day and keeps its last 40 for investigations, and a
    call past that returns RATE_LIMITED -- which the caller records as a failed
    read, burning one of the job's attempts and eventually marking a wallet
    FAILED. A wallet nobody could read today is not a wallet that cannot be
    read; it should go back to waiting for the Helius hour, which is what
    returning nothing here does.
    """
    from providers import registry
    out = []
    for p in registry.plan(chain, "history"):
        if not p["usable"] or p["provider"] == "helius":
            continue
        prov = registry.PROVIDERS.get(p["provider"])
        if prov is None:
            continue
        left = prov.remaining()
        if prov.cooldown_until > time.time():
            continue
        if left is not None and left <= prov.reserve:
            continue
        out.append(p["provider"])
    return out


def _int_env(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name) or default)
        return v if v > 0 else default
    except ValueError:
        return default


def max_pages() -> int:
    return _int_env("BACKFILL_MAX_PAGES", 6)


def max_total_pages() -> int:
    """The ceiling across every pass over one wallet. Past it the backfill
    stays PARTIAL and says more history exists -- never an unlimited crawl."""
    return _int_env("BACKFILL_MAX_TOTAL_PAGES", 60)


def max_days() -> int:
    return _int_env("BACKFILL_MAX_DAYS", 365)


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------------ queue --

@safe(None)
def get(chain: str, wallet: str) -> dict | None:
    return engine.one("SELECT * FROM wallet_backfills WHERE chain=? AND wallet=?",
                      (chain, norm_address(chain, wallet)))


def read_blocker(chain: str) -> str | None:
    """Why NO history read of `chain` can run now, in words -- no provider
    is usable on this plan, or Helius is the only one and its allowance is
    used up (`audit.helius_quota`) -- else None. State only, never a
    request; an unreadable plan is None (unknown is never "blocked").

    The wallet page's history banner reads it (the wallet-pages QA,
    2026-10-15, M2): a QUEUED read promised "the figures fill in as it
    lands; this page re-checks every 10s" right above a Recent checkup
    saying no provider can read the chain -- on production, whenever the
    Helius key or its allowance is out."""
    try:
        from providers import registry
        plan = registry.plan(chain, "history") or []
    except Exception:                                        # noqa: BLE001
        return None
    usable = [p for p in plan if p.get("usable")]
    if not usable:
        return "no history provider can read this chain right now"
    if all(p.get("provider") == "helius" for p in usable):
        try:
            from audit import helius_quota as HQ
            from providers import solana_history as SH
            # EVERY key the history read can fail over to (`all_blocked`:
            # its own, then HELIUS_API_KEYS), the rule `scan_outcome.
            # helius_block` already followed: on 2026-10-24 production had
            # the dedicated key spent and three pool keys answering, and
            # this said "used up" over reads that were still landing.
            if HQ.all_blocked(SH._key()):
                return "the Helius allowance is used up"
        except Exception:                                    # noqa: BLE001
            return None
    return None


def status(chain: str, wallet: str) -> dict:
    """The job as the page and /walletcheck describe it."""
    row = get(chain, wallet)
    if not row:
        return {"state": NOT_STARTED, "chain": chain,
                "wallet": norm_address(chain, wallet),
                "why": "no history backfill has been requested for this wallet"}
    out = dict(row)
    out["detail"] = engine.decode(row.get("detail")) or {}
    out["reached_start"] = bool(row.get("reached_start"))
    out["priority_label"] = PRIORITIES.get(row.get("priority"))
    out["coverage_start_ts"] = coverage_start(out)
    return out


def coverage_start(row: dict | None) -> int | None:
    """From when the backfill makes this wallet's history VISIBLE.

    The oldest transaction it read -- or, when it stopped at the age bound
    rather than at the wallet's own beginning, the bound itself. A PARTIAL
    run covers only what it read. This feeds `_observed_from`, which is what
    decides whether a 60-day figure is a 60-day figure.
    """
    # Whatever a run has READ counts, whatever state the job is in now. A job
    # re-queued to read further (after an inline /walletcheck read) is QUEUED,
    # and treating that as "nothing read" put the page back to
    # `alerted_buys_only` over 200 transactions it had just ingested (v36).
    if not row or not (row.get("pages") or 0) and row.get("state") not in (
            PARTIAL, COMPLETE):
        return None
    detail = row.get("detail") or {}
    if isinstance(detail, str):
        detail = engine.decode(detail) or {}
    # The bound the read ACTUALLY used, stored by `run` since the dormant
    # bound was lifted: recomputing it from today's BACKFILL_MAX_DAYS
    # moved an old cut whenever the setting changed. Legacy rows (no
    # `age_bound_ts`) fall back to the old arithmetic.
    if detail.get("age_bound_ts") and (detail.get("stopped") == "age_bound"
                                       or detail.get("age_bounded")):
        return int(detail["age_bound_ts"])
    if detail.get("stopped") == "age_bound" and row.get("finished_ts"):
        return int(row["finished_ts"]) - max_days() * 86400
    if row.get("oldest_ts"):
        return int(row["oldest_ts"])
    # Read everything, found nothing: the wallet has no history to see, and
    # "empty since forever" is covered from when we looked.
    if row.get("reached_start") and row.get("finished_ts"):
        return int(row["finished_ts"])
    return None


def unread_gaps(d: dict | None) -> list:
    """The stretches a pass from the top left unread (`run` records them in
    `detail.unread_gaps`), from a status/row or a profile backfill dict."""
    if not d:
        return []
    detail = d.get("detail") or {}
    if isinstance(detail, str):
        detail = engine.decode(detail) or {}
    return [g for g in (d.get("unread_gaps") or detail.get("unread_gaps")
                        or []) if isinstance(g, dict)]


def gap_line(g: dict) -> str:
    """One unread gap as every surface prints it (the checkup and
    `history_coverage` share it, so one gap is one line)."""
    from audit.redact import redact

    def utc(ts):
        try:
            return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(int(ts)))
        except (TypeError, ValueError, OverflowError):
            return "an unknown time"
    how = (f"was cut ({redact(str(g['cut_by']))[:120]})" if g.get("cut_by")
           else "ran out of pages")
    return (f"transactions between {utc(g.get('after_ts'))} and "
            f"{utc(g.get('before_ts'))} were never read: a "
            f"{g.get('provider') or 'history'} pass {how} before the newest "
            "transaction an earlier read stored, and no later read covers "
            "that stretch")


def full_history(d: dict | None) -> bool:
    """Was this wallet's WHOLE history read -- to its first transaction,
    not to an age bound or a page ceiling, with no stretch left unread?

    THE ONE PREDICATE. The raw state cannot answer it: an age-bounded read
    is COMPLETE (everything inside the bound was read) and its history is
    still not whole. `wallet_terminal.history_complete` and every coverage
    cell (`history_coverage`) read this, so no surface can call a partial
    read complete. Takes a status/row (with `detail`, decoded or not) or
    the profile's backfill dict (`reached_start`, `age_bounded`,
    `unread_gaps`). An UNREAD GAP is not whole either (the checkup review:
    beside "transactions between ... were never read" the panel said "its
    whole history" and announced a "First bought" whose earlier buy could
    sit in that stretch). Only a dormant RE-WALK re-reads a gap
    (`reopen_dormant`, from the newest transaction to the first): `run`
    drops the gaps recorded before it once it reaches the start. Nothing
    else does, so otherwise a gap stays not whole."""
    if not d:
        return False
    detail = d.get("detail") or {}
    if isinstance(detail, str):
        detail = engine.decode(detail) or {}
    bounded = bool(d.get("age_bounded") or detail.get("age_bounded"))
    return (bool(d.get("reached_start")) and not bounded
            and not unread_gaps({**d, "detail": detail}))


def _day_of(ts) -> str:
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(int(ts)))
    except (TypeError, ValueError, OverflowError):
        return "an unknown date"


def _gaps_said(out: dict) -> dict:
    """Every `history_coverage` sentence names the unread gaps, not only the
    "read to its first transaction" one (the checkup's third review: a read
    short of its start, or age-bounded, printed "read back to ..." with no
    word of a stretch inside it never read, and the checkup leaves earlier
    gaps to this line)."""
    n = len(out.get("gaps") or [])
    if n and "never read" not in str(out.get("why") or ""):
        out["why"] = (f"{out['why']}; {n} stretch"
                      f"{'es were' if n != 1 else ' was'} never read")
    return out


def history_coverage(row: dict | None, *, chain: str | None = None,
                     trades: int | None = None,
                     unpriced: int | None = None,
                     providers: list | None = None) -> dict:
    """How much of one wallet's history is read, in words a cell can print.

    {state, from_ts, to_ts, full, pages, tx_seen, trades_new, more_history,
    bound_ts, why, missing: [..], gaps: [..], trades, unpriced_trades}
    (`gaps`: the unread-gap lines, also in `missing`). `row` is a
    `wallet_backfills` row or a `status()` dict; None means no read was
    ever requested -- "not read yet", never "no history". `trades` /
    `unpriced` are the wallet's recorded trades and how many carry no USD
    (a leg with no native price within 2h is UNPRICED, never $0).
    `providers` is the history plan (`registry.plan(chain, "history")`)
    when the caller has it: with nothing usable the cell names why, with
    the env var, instead of "not read yet".

    Never says "whole" unless `full_history` does. Only describes: no
    arithmetic of its own beyond `coverage_start`.
    """
    missing: list = []
    out = {"state": NOT_STARTED, "from_ts": None, "to_ts": None,
           "full": False, "pages": 0, "tx_seen": 0, "trades_new": 0,
           "more_history": None, "bound_ts": None, "age_bounded": False,
           "reopened": False, "why": "not read yet", "gaps": [],
           "missing": missing, "trades": trades,
           "unpriced_trades": unpriced}
    if trades and unpriced:
        missing.append(f"{unpriced} of {trades} trades unpriced: no native "
                       "price within 2h of the trade")
    unusable = [p for p in (providers or []) if not p.get("usable")]
    if providers is not None and len(unusable) == len(providers):
        names = "; ".join(f"{p.get('provider')}: {p.get('why') or 'unavailable'}"
                          for p in unusable) or "none configured"
        nobody = (f"no provider can read {chain or 'this chain'}'s history "
                  f"on this plan ({names})")
    else:
        nobody = None
    if not row:
        if nobody:
            out["why"] = nobody
            missing.append(nobody)
        else:
            missing.append("history not read yet")
        return out
    detail = row.get("detail") or {}
    if isinstance(detail, str):
        detail = engine.decode(detail) or {}
    state = row.get("state") or NOT_STARTED
    full = full_history({**row, "detail": detail})
    # Every unread gap is missing history, whatever else the read says
    # (`gaps`: the lines, so a caller that names gaps itself can tell them
    # apart).
    gaps = [gap_line(g) for g in unread_gaps({**row, "detail": detail})]
    out["gaps"] = gaps
    missing.extend(gaps)
    reopened = detail.get("reopened") or {}
    out.update(
        state=state, from_ts=coverage_start({**row, "detail": detail}),
        to_ts=row.get("newest_ts") or reopened.get("newest_ts"), full=full,
        pages=int(row.get("pages") or 0), tx_seen=int(row.get("tx_seen") or 0),
        trades_new=int(row.get("trades_new") or 0),
        more_history=detail.get("more_history"),
        bound_ts=detail.get("bound_ts"),
        age_bounded=bool(detail.get("age_bounded")),
        reopened=bool(reopened))
    frm = out["from_ts"]
    if full:
        out["why"] = "read to its first transaction"
        return _gaps_said(out)
    if gaps and row.get("reached_start") and not detail.get("age_bounded"):
        n = len(gaps)
        out["why"] = (f"read to its first transaction, but {n} stretch"
                      f"{'es were' if n != 1 else ' was'} never read")
        return _gaps_said(out)
    if detail.get("age_bounded"):
        cut = _day_of(frm) if frm else "the age bound"
        out["why"] = (f"read back to {cut}, where the age bound cut it; "
                      "older history exists")
        missing.append(f"history before {cut}")
        return _gaps_said(out)
    if reopened and state in (QUEUED, RUNNING, PARTIAL, RATE_LIMITED):
        out["why"] = ("was cut at the old age bound; re-reading from the "
                      "newest transaction to the first"
                      + (f" (back to {_day_of(frm)} so far)" if frm else ""))
        missing.append("history before "
                       + (_day_of(frm) if frm else "the old bound"))
        return _gaps_said(out)
    if state == FAILED:
        out["why"] = f"read failed: {row.get('error') or 'no reason recorded'}"
        missing.append("history: the read failed")
        return _gaps_said(out)
    if state == RATE_LIMITED:
        nxt = row.get("next_run_ts")
        out["why"] = ("rate limited; retries"
                      + (f" at {time.strftime('%Y-%m-%d %H:%M', time.gmtime(int(nxt)))} UTC"
                         if nxt else " later"))
        missing.append("history: waiting on a rate-limited provider")
        return _gaps_said(out)
    if state in (QUEUED, RUNNING) and not out["pages"]:
        out["why"] = "queued" if state == QUEUED else "reading now"
        missing.append("history not read yet")
        return _gaps_said(out)
    if nobody and not out["pages"]:
        out["why"] = nobody
        missing.append(nobody)
        return _gaps_said(out)
    back = f"read back to {_day_of(frm)}" if frm else "partly read"
    resume = str(detail.get("resume") or "")
    if detail.get("more_history") == "unavailable":
        out["why"] = (f"{back}; the provider returned nothing older, so the "
                      "first transaction is not confirmed")
        missing.append("history before " + (_day_of(frm) if frm else "it")
                       + " (unconfirmed)")
    elif "ceiling" in resume:
        out["why"] = f"{back}; {resume}"
        missing.append("history before " + (_day_of(frm) if frm else "it"))
    else:
        out["why"] = (f"{back}; older history exists"
                      + ("; continues automatically"
                         if row.get("next_run_ts") else ""))
        missing.append("history before " + (_day_of(frm) if frm else "it"))
    return _gaps_said(out)


@safe({"state": FAILED, "why": "the store would not take the request"})
def request(chain: str, wallet: str, *, priority: int = 5,
            reason: str | None = None, requested_by: str | None = None,
            force: bool = False, dormant: bool | None = None,
            scan: bool = False, winner: bool = False) -> dict:
    """Queue (or re-prioritise) a backfill. Returns the job's status.

    Asking again never creates a second job. A queued job is raised to the
    more urgent priority; a finished one is re-queued only when it is older
    than REFRESH_AFTER (or `force`), so pressing the button twice costs one
    backfill, not two.

    `dormant` marks a dormant wallet's read (see DORMANT_REASON). None asks
    the registry (`known_dormant`) at EVERY priority -- an opened or
    tracked dormant wallet used to miss the mark, and with it the lifted
    age bound and the dormant ceiling. A caller that already knows (a
    Discovery run, before its sightings are written) says so.

    `scan` is a wallet a scan just found (a /scan or Discovery run's kept
    holders, a top-30 walk's traders). It is NOT refused by the background
    cap; the scan line's own ceiling bounds it instead (SCAN_LINE_MAX).
    Nothing else changes: the priority, REFRESH_AFTER and the hourly
    allowance are the same as any background read's.

    `winner` (with `scan`) is a trader a WINNER walk found -- nobody asked
    (`WINNER_REASON`): its row sorts behind every person's scan, it may
    drop only another winner row from a full line, and it never re-marks a
    row a person's scan is already waiting on.
    """
    chain = (chain or "").lower()
    if chain not in CHAINS:
        return {"state": FAILED, "why": f"{chain} is not a supported chain"}
    addr = norm_address(chain, wallet)
    if not addr:
        return {"state": FAILED, "why": "no wallet address"}
    now = _now()
    row = get(chain, addr)
    # The exemption holds only for a row the scan line COUNTS (below).
    scan = (bool(scan) and not force and int(priority) == 3
            and requested_by == "discovery")
    winner = bool(winner) and scan
    if (winner and row and not is_winner_row(row) and _waiting(row)
            and int(row.get("priority") or 5) <= 3):
        # A person's scan (or an opened / tracked wallet) is already
        # waiting on this read: a walk nobody asked for leaves it exactly
        # as it is -- marked, it would sort behind every other scan.
        return {**status(chain, addr), "requeued": False,
                "why": "already waiting for a read somebody asked for"}
    if winner:
        reason = f"{WINNER_REASON}: {reason or 'history'}"
    elif row and is_winner_row(row):
        # A person's scan (or a promotion) claims a winner walk's row: it
        # stops being a winner row. Anything else keeps the mark.
        if scan or int(priority) < 3:
            reason = reason or _strip_winner(row.get("reason"))
        else:
            reason = row.get("reason")
    if dormant is None and not is_dormant_job(row):
        try:
            from data import registry as _reg
            dormant = bool(_reg.known_dormant(chain, [addr]))
        except Exception:                                    # noqa: BLE001
            dormant = False
    # The mark survives a later request that does not know (a re-queue by
    # a sweep, an investigation): dormancy is permanent, the reason text
    # is just where it is kept.
    if dormant or is_dormant_job(row):
        dormant = True
        reason = str(reason or (row or {}).get("reason") or "history")
        if not reason.startswith(DORMANT_REASON):
            reason = f"{DORMANT_REASON}: {reason}"
        if requested_by == PROMISING_BY:
            # Never both: a dormant read keeps the dormant rule
            # (`is_promising_job`).
            requested_by = None
    cap = background_queue_cap() * (2 if dormant else 1)
    # THE CAP LIVES HERE, SO EVERY PRODUCER OBEYS IT.
    #
    # Gating the sweeps one at a time left the one that is not a sweep:
    # a discovery run queues its top wallets directly, with no regard for
    # how long the line already is. Measured on production while the
    # sweep gate was live, the queue still climbed 589 -> 697.
    #
    # Only a NEW background job is refused. An existing row is still
    # re-prioritised below -- that is how opening a wallet promotes one
    # -- and priority 1 and 2 (an investigation, a tracked wallet) are
    # never refused, because they are what the room is being kept for.
    #
    # REFUSED OUT LOUD, with a state of its own. A request that silently
    # evaporated would leave the page saying "queued" about a job that
    # does not exist, which is the failure this whole change is about.
    #
    # A SCAN'S OWN WALLET IS NOT REFUSED (the 2026-10-09 brief): the scan
    # line has its own ceiling, checked where the row would join it. The
    # exemption holds only for a row the line COUNTS (`SCAN_LINE_WHERE`:
    # priority 3, requested by Discovery -- `scan`, worked out above), so
    # that ceiling always bounds it.
    if (not row and int(priority) >= 3 and not force and not scan
            and queued_background() >= cap):
        return {"state": NOT_QUEUED, "chain": chain, "wallet": addr,
                "why": (f"{queued_background()} background reads are "
                        f"already waiting; this one is not queued yet")}
    if not row and scan and not _make_scan_room(winner=winner):
        return {"state": NOT_QUEUED, "chain": chain, "wallet": addr,
                "why": _line_full_why(winner, "this one is not queued yet")}
    if not row:
        engine.execute(
            "INSERT INTO wallet_backfills(chain,wallet,state,priority,reason,"
            "requested_by,requested_ts,next_run_ts) VALUES(?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,wallet) DO NOTHING",
            (chain, addr, QUEUED, int(priority), reason, requested_by, now,
             now), write=True)
        return status(chain, addr)
    state = row.get("state")
    best = min(int(row.get("priority") or 5), int(priority))
    if state == RUNNING:
        return status(chain, addr)
    fresh = (row.get("finished_ts") or 0) > now - REFRESH_AFTER
    if state == COMPLETE and fresh and not force:
        return {**status(chain, addr), "requeued": False,
                "why": "backfilled recently; it is not read again for "
                       f"{REFRESH_AFTER // 3600}h"}
    # RE-QUEUEING IS ALSO QUEUEING, and the cap missed it.
    #
    # The check above only guards a NEW row, so a finished or partial
    # wallet re-requested by a discovery run walked straight past it back
    # into QUEUED. Measured on production with the cap live: COMPLETE
    # fell 698 -> 498 and PARTIAL 790 -> 581 while QUEUED climbed 697 ->
    # 840. The queue was not being fed by new wallets at all by then --
    # it was recycling ones it had already read.
    #
    # A PROMOTION IS NOT A RE-QUEUE. Priority 1 and 2 pass, which is what
    # opening a wallet does, and is the whole point of keeping room.
    if (int(priority) >= 3 and not force and not scan
            and state in (COMPLETE, PARTIAL, FAILED)
            and queued_background() >= cap):
        return {**status(chain, addr), "requeued": False,
                "why": (f"{queued_background()} background reads are "
                        f"already waiting; this one keeps what it has")}
    # A scan re-queueing a wallet it has read before JOINS the scan line, so
    # it obeys the line's ceiling too. A row already in the line is only
    # re-stamped, and a tracked or opened one (priority 1-2) never joins it.
    in_line = (state == QUEUED and int(row.get("priority") or 5) == 3
               and row.get("requested_by") == "discovery")
    if (scan and best == 3 and not in_line
            and not _make_scan_room(winner=winner)):
        return {**status(chain, addr), "requeued": False,
                "why": _line_full_why(winner, "this one keeps what it has")}
    engine.execute(
        # A request that is not itself a refresh clears the refresh marker:
        # `worker` reads `requested_by` to cut a run to one page, and a full
        # read asked for later with no requester kept "tracked_refresh".
        "UPDATE wallet_backfills SET state=?, priority=?, reason=COALESCE(?, "
        "reason), requested_by=CASE WHEN ? IS NOT NULL THEN ? "
        f"WHEN requested_by = '{TRACKED_REFRESH_BY}' THEN NULL "
        "ELSE requested_by END, requested_ts=?, "
        "next_run_ts=?, attempts=CASE WHEN state IN ('COMPLETE','PARTIAL') "
        "THEN 0 ELSE attempts END WHERE chain=? AND wallet=?",
        (QUEUED, best, reason, requested_by, requested_by, now, now, chain,
         addr), write=True)
    return {**status(chain, addr), "requeued": True}


# WHO GETS THE HOUR, IN ORDER (.402). Asked as "tracked wallets and inbox
# candidates jump to the front": 0 an investigation, 1 a tracked wallet, 2 a
# qualified inbox candidate, 3 a /scan or Discovery wallet (holders, top-30
# traders, winners' early buyers), 4 the rest -- counterparties the registry
# sweep reads once. Worked out when a job is PICKED, not stored: a wallet
# tracked or offered after it was queued moves up at once, and its stored
# priority -- what the hourly allowance reads -- is untouched. This moves
# WHICH wallet gets the hour, never how much.
TIERS = {0: "investigation", 1: "tracked", 2: "candidate",
         3: "scan/discovery", 4: "counterparty"}


def _tier_sql() -> tuple[str, tuple]:
    """The tier as a SQL expression over `wallet_backfills`, and its args."""
    try:
        import personal
        # ponytail: tracked addresses bound inline; join a table if the
        # tracked set ever nears SQLite's 32k-variable limit.
        tracked = sorted(personal.tracked_addresses(None))
    except Exception:                                        # noqa: BLE001
        tracked = []
    try:
        from services.wallet_import import VIEWS
        qualified = tuple(VIEWS["qualified"])
    except Exception:                                        # noqa: BLE001
        qualified = ()
    is_tracked = (f"wallet IN ({','.join('?' * len(tracked))})"
                  if tracked else "0=1")
    is_candidate = (
        "EXISTS (SELECT 1 FROM wallet_candidates c WHERE "
        "c.chain=wallet_backfills.chain AND c.address=wallet_backfills.wallet "
        f"AND c.state IN ({','.join('?' * len(qualified))}))"
        if qualified else "0=1")
    return (f"CASE WHEN COALESCE(priority, 5) <= 1 THEN 0 "
            f"WHEN {is_tracked} THEN 1 WHEN {is_candidate} THEN 2 "
            f"WHEN priority = 2 THEN 1 WHEN priority = 3 THEN 3 ELSE 4 END",
            (*tracked, *qualified))


@safe(None)
def next_job(now: int | None = None) -> dict | None:
    """The most urgent job that is due: QUEUED, or a retry whose time came.

    A RUNNING row older than STALE_RUNNING belongs to a process that died
    mid-run; it is picked up again rather than left RUNNING forever.

    A RATE_LIMITED row is due again whatever its attempts (.402). A 429 is
    the key being busy, not the wallet being unreadable, and counting it
    against MAX_ATTEMPTS dropped 132 wallets from the queue for good on
    production. Its backoff still doubles, capped at an hour.
    """
    now = now or _now()
    tier, tier_args = _tier_sql()
    prom, prom_args = _promising_where()
    return engine.one(
        "SELECT * FROM wallet_backfills WHERE "
        "((state=? AND COALESCE(next_run_ts,0)<=?) OR (state=? AND attempts<? AND "
        "COALESCE(next_run_ts,0)<=?) OR (state=? AND COALESCE(next_run_ts,0)<=?) "
        "OR (state=? AND started_ts<?) "
        "OR (state=? AND next_run_ts IS NOT NULL AND next_run_ts<=?)) "
        # A first read before a resume at the same priority: on .186's first
        # boot, 36 old partial reads took the hour's whole allowance and the
        # run somebody had just scanned waited behind them.
        # Then a dormant wallet before an ordinary one (section 21: they
        # get the deepest history the hour allows). `reason` is TEXT on
        # both backends, so a prefix LIKE is portable; `detail` is JSONB
        # on Postgres and could not carry the mark.
        #
        # NEWEST SCAN FIRST (the 2026-10-09 brief), right after the stored
        # priority: priority-3 requests inside one 10-minute bucket are one
        # scan, and the newest bucket goes first, so the scan somebody just
        # ran no longer waits behind every older run's wallets. Inside a
        # bucket the order below still holds. Tiers 0-2 (investigation,
        # tracked, candidate) still come before every scan. Integer
        # division on both backends: `requested_ts` is an integer column.
        #
        # A PROMISING read first inside its tier (owner, 2026-10-14: "I
        # need more wallets"), AHEAD of the first-read rule: a promising
        # wallet is nearly always a resume, and behind every never-read
        # registry wallet it would never get its turn. Never ahead of a
        # scan -- that is the tier, above -- and the last pages of each hour
        # still go to never-read wallets (FIRST_READ_RESERVE holds resumes
        # back), and promising reads stop at their share (`promising_room`).
        # A dormant read is never promising (`_promising_where`).
        #
        # A WINNER walk's traders behind EVERY other scan (the "more
        # wallets" review), before the newest-bucket rule: nobody asked for
        # them, and as the newest bucket they read ahead of a /scan run 15
        # minutes earlier.
        f"ORDER BY {tier} ASC, priority ASC, "
        f"CASE WHEN priority = 3 AND {WINNER_ROW_SQL} THEN 1 ELSE 0 END ASC, "
        "CASE WHEN priority = 3 THEN -(COALESCE(requested_ts, 0) / 600) "
        "ELSE 0 END ASC, "
        f"CASE WHEN {prom} THEN 0 ELSE 1 END ASC, "
        "CASE WHEN state=? THEN 1 ELSE 0 END ASC, "
        "CASE WHEN reason LIKE ? THEN 0 ELSE 1 END ASC, "
        "requested_ts ASC LIMIT 1",
        (QUEUED, now, FAILED, MAX_ATTEMPTS, now, RATE_LIMITED, now, RUNNING,
         now - STALE_RUNNING, PARTIAL, now, *tier_args, *_winner_args(),
         *prom_args, PARTIAL, DORMANT_REASON + "%"))


@safe(None)
def _park(job: dict, until: int) -> None:
    """Hold back every background Solana read the hour refuses, together.

    Parking only the job asked about (before .402) made the queue take
    turns: each parked job had its own three-minute timer, so the hour's
    next free pages went to whichever timer ran out first, not to the most
    urgent job -- and the hour is spent within minutes of opening. Parked
    together, they all come due at once and `next_job`'s order decides.

    With pages still left (held back by FIRST_READ_RESERVE) only resumes
    wait; first reads may use the reserve. With another provider able to
    take a held-back read (`_fallback_ok`), only this job waits, so the
    rest of the line can still go to it.
    """
    if _spare_providers("solana"):
        engine.execute("UPDATE wallet_backfills SET next_run_ts=? WHERE "
                       "chain=? AND wallet=?",
                       (until, job["chain"], job["wallet"]), write=True)
        return
    states = ((PARTIAL,) if background_room() > 0
              else (QUEUED, PARTIAL, FAILED, RATE_LIMITED))
    # A PARTIAL with no resume time has stopped for a stated reason; parking
    # would schedule it, so only rows that already have a turn are moved.
    engine.execute(
        "UPDATE wallet_backfills SET next_run_ts=? WHERE chain='solana' "
        "AND COALESCE(priority, 5) >= 3 "
        f"AND state IN ({','.join('?' * len(states))}) "
        "AND (state=? OR next_run_ts IS NOT NULL) "
        "AND COALESCE(next_run_ts, 0) < ?",
        (until, *states, QUEUED, until), write=True)


def _claim(chain: str, addr: str, now: int) -> bool:
    return bool(engine.affected(
        "UPDATE wallet_backfills SET state=?, started_ts=?, "
        "attempts=attempts+1, error=NULL WHERE chain=? AND wallet=? AND "
        "(state IN (?,?,?,?) OR (state=? AND started_ts<?))",
        (RUNNING, now, chain, addr, QUEUED, FAILED, RATE_LIMITED, PARTIAL,
         RUNNING, now - STALE_RUNNING)))


# ----------------------------------------------------------------- writer --

def write(chain: str, wallet: str, read: dict, *, source: str,
          prices: dict | None = None) -> dict:
    """Canonical rows in, durable rows out. Returns counts and touched tokens.

    `read` is `flows.read`'s shape. Trades go in with `record_trade` (not
    `ingest_trade`): the position is rebuilt ONCE per touched token by the
    caller, instead of once per trade.
    """
    from data import repo
    prices = prices or {}
    addr = norm_address(chain, wallet)
    trades = 0
    touched: set = set()
    for leg in read.get("legs") or []:
        mint = leg.get("mint")
        if not mint or not leg.get("qty"):
            continue
        usd, basis = flows.value_leg(leg, prices.get(int(leg.get("ts") or 0)))
        if basis and chain != "solana":
            basis = basis.replace("sol_price", "native_price")
        qty = float(leg["qty"])
        token = norm_address(chain, mint)
        stable = float(leg.get("usd_quote") or 0.0)
        trade = Trade(
            chain=chain, tx_hash=leg["sig"], wallet=addr, token=token,
            side=leg["side"], qty=qty, usd=usd,
            price_usd=(round(usd / qty, 12) if usd and qty else None),
            quote_symbol=("USD" if stable and not leg.get("sol") else
                          ("SOL" if chain == "solana" else "native")),
            ts=int(leg.get("ts") or 0), venue=leg.get("venue"),
            source=source)
        n = repo.record_trade(trade, slot=leg.get("slot"), usd_basis=basis,
                              # Delivered to another wallet (`flows.
                              # destination_buy`): the replay takes it
                              # straight back out of this wallet's bag.
                              recipient=leg.get("recipient"))
        if not n and leg.get("recipient"):
            # Stored before, by a reader that could not name the recipient
            # (Solscan, Zerion): named now, so the payer's bag closes. The
            # position is rebuilt with every touched token by the caller.
            # One UPDATE, only for a delivered buy already stored, in the
            # backfill worker -- never in the webhook's `_record_leg`.
            repo.attach_recipient(trade, leg["recipient"])
        if n:
            trades += 1
        touched.add(token)
        if leg.get("symbol"):
            repo.upsert_token(chain, token, symbol=leg["symbol"])
    return {"trades": trades, "touched": touched}


def rebuild_positions(chain: str, wallet: str, tokens) -> int:
    """Rebuild each touched position once, through the one accounting path.

    Capped like the webhook's (`repo.LIVE_REBUILD_MAX_ROWS`): a busy
    wallet's backfill touches exactly the pairs too big to rebuild inline
    -- those are marked due and the worker rebuilds them. `run` calls this
    in a thread (2026-10-28): even capped, on the loop it waited for the
    store lock behind every other reader."""
    from data import repo
    n = 0
    for token in tokens or ():
        repo.apply_trade_to_position(Trade(chain=chain, tx_hash="rebuild",
                                           wallet=wallet, token=token,
                                           side="buy", qty=1.0),
                                     max_rows=repo.LIVE_REBUILD_MAX_ROWS)
        n += 1
    return n


async def _name_tokens(chain: str, tokens) -> int:
    """Symbols for the tokens a run touched that the store cannot name.

    Solana only (Zerion and Etherscan hand symbols back with the history).
    One batched call; a failure leaves the tokens unnamed, never renamed.
    """
    if chain != "solana" or not tokens:
        return 0
    toks = list(tokens)[:400]
    marks = ",".join("?" for _ in toks)
    # Named AND sized: a token with a symbol but no supply cannot have its
    # trades put on a market-cap scale, which is every Entry/Exit MC dash.
    done = {r["address"] for r in engine.query(
        f"SELECT address FROM tokens WHERE chain=? AND address IN ({marks}) "
        f"AND symbol IS NOT NULL AND supply IS NOT NULL", (chain, *toks)) or []}
    return await _describe_tokens(chain, [t for t in toks if t not in done])


async def _describe_tokens(chain: str, missing: list) -> int:
    """Symbol, decimals and supply for `missing`, 200 mints per Helius call.
    Stops at the first failed call; what was read is kept."""
    if not missing:
        return 0
    from data import repo
    from providers import solana_history
    n = 0
    for i in range(0, len(missing), 200):
        r = await solana_history.assets(missing[i:i + 200])
        if not r.ok:
            break
        batch = []
        for mint, a in (r.data or {}).items():
            fields = {k: v for k, v in (("symbol", a.get("symbol")),
                                        ("decimals", a.get("decimals")),
                                        ("supply", (repr(a["supply"])
                                                    if a.get("supply") else None)))
                      if v is not None}
            if fields:
                batch.append((mint, fields))
        # The writes in a thread: on the loop, one waited 264 s for the
        # store's lock at .572's boot and froze the whole bot.
        n += await asyncio.to_thread(_upsert_tokens, chain, batch)
    return n


def _upsert_tokens(chain: str, batch: list) -> int:
    from data import repo
    for mint, fields in batch:
        repo.upsert_token(chain, mint, **fields)
    return len(batch)


SUPPLY_CATCHUP = 2000       # tokens per process start, 200 per Helius call
DESCRIBE_EVERY = 900        # seconds between passes over unnamed tokens
DESCRIBE_QUEUE_EVERY = 60   # at most this often for tokens a page asked for
PROFILE_EVERY = 600         # seconds between passes over wallet profiles
PROFILE_BATCH = 15          # wallets profiled per pass
_describe_queue: set = set()


def want_described(chain: str, tokens) -> int:
    """Ask for tokens to be named and sized, later, by the worker.

    For pages: a GET never calls a provider, so a token shown as a bare
    address is queued here and named on the worker's next pass (one Helius
    DAS call per 200). Solana only -- EVM scans carry their own symbols.
    Bounded, so a page cannot grow it without limit.
    """
    if chain != "solana":
        return 0
    before = len(_describe_queue)
    for t in tokens or []:
        if t and len(_describe_queue) < 2000:
            _describe_queue.add(t)
    return len(_describe_queue) - before


#: THE "NO PROFILE YET" LIST, READ RARELY (owner, 2026-10-29: "slow").
#: `incremental.unprofiled` groups EVERY trade against the profiles table:
#: 210 s on production, every PROFILE_EVERY, and on the event loop -- the
#: whole bot froze for it. It is asked for UNPROFILED_BATCH wallets at most
#: every UNPROFILED_EVERY_S and each pass takes its few off the front.
UNPROFILED_BATCH = 500
UNPROFILED_EVERY_S = 6 * 3600
_unprofiled = {"at": 0.0, "rows": []}


def _unprofiled_batch(limit: int) -> list:
    """The next `limit` wallets with trades and no profile, from the list
    read at most every UNPROFILED_EVERY_S (refilled early once used up)."""
    now = time.time()
    if not _unprofiled["rows"] and now - _unprofiled["at"] >= UNPROFILED_EVERY_S:
        from intel import incremental
        _unprofiled["rows"] = list(incremental.unprofiled(limit=UNPROFILED_BATCH) or [])
        _unprofiled["at"] = now
    take, _unprofiled["rows"] = (_unprofiled["rows"][:limit],
                                 _unprofiled["rows"][limit:])
    return take


def profile_pass(limit: int = PROFILE_BATCH) -> dict:
    """Build the wallet profiles the scorers read. Costs no provider call.

    `intel/incremental.py` has had `refresh`, `dirty` and `stale_profiles`
    since the intelligence engine landed, all tested, with no caller but a
    dashboard button (.198). So `wallet_profiles` was empty in production and
    `intel/signal.py :: wallet_quality` returned None for practically every
    wallet -- the SIGNAL SCORE's strongest axis, absent on every alert for
    want of anything that ran.

    First profiles before refreshes, for the same reason the history reads
    put a never-read wallet before a resume: a wallet with no profile at all
    has no score, and a wallet with a six-hour-old one has a slightly stale
    score. Bounded per pass because `profile.build` walks a wallet's whole
    trade and position history -- local reads, but not free ones.
    """
    from intel import incremental
    built = refreshed = 0
    fresh = _unprofiled_batch(limit)
    for row in fresh:
        if incremental.refresh(row["chain"], row["wallet"], force=True):
            built += 1
    room = max(0, limit - len(fresh))
    for row in (incremental.stale_profiles(limit=room) if room else []):
        if incremental.refresh(row["chain"], row["wallet"]):
            refreshed += 1
    return {"built": built, "refreshed": refreshed}


async def describe_pass(limit: int = 400, *, sweep: bool = True) -> int:
    """Name and size what pages asked for, then -- with `sweep` -- any Solana
    token the store references without a symbol (discovery runs, sightings,
    trades)."""
    todo = list(_describe_queue)[:limit]
    for t in todo:
        _describe_queue.discard(t)
    if sweep and len(todo) < limit:
        # In a thread: a DISTINCT over three tables, and the event loop
        # carries the webhook (the store-lock record).
        rows = await asyncio.to_thread(
            engine.query,
            "SELECT DISTINCT x.token FROM ("
            "  SELECT token FROM discovery_runs WHERE chain='solana' "
            "  UNION SELECT token FROM wallet_observations WHERE chain='solana' "
            "  UNION SELECT token FROM trades WHERE chain='solana') x "
            "LEFT JOIN tokens k ON k.chain='solana' AND k.address=x.token "
            "WHERE x.token IS NOT NULL AND (k.symbol IS NULL OR k.supply IS NULL) "
            "LIMIT ?", (limit - len(todo),))
        rows = rows or []
        todo += [r["token"] for r in rows if r["token"] not in todo]
    return await _name_tokens("solana", todo) if todo else 0


async def supply_catchup(limit: int = SUPPLY_CATCHUP) -> int:
    """Once per process: supply for Solana tokens already in the ledger.

    Wallets backfilled before supplies were kept have trades in tokens with
    no supply on record, so their Entry and Exit MC stay dashes forever
    otherwise. Bounded (ten calls at most) and skipped entirely without a
    Helius key.
    """
    # In a thread: a DISTINCT over every trade, 13 s holding the store lock
    # at boot -- and it ran ON the event loop (/health, 2026-10-27).
    rows = await asyncio.to_thread(
        engine.query,
        "SELECT DISTINCT t.token FROM trades t LEFT JOIN tokens k "
        "ON k.chain=t.chain AND k.address=t.token WHERE t.chain='solana' "
        "AND (k.supply IS NULL) LIMIT ?", (int(limit),)) or []
    return await _describe_tokens("solana", [r["token"] for r in rows])


def _need_prices(read: dict) -> list:
    out = [int(l["ts"]) for l in read.get("legs") or []
           if l.get("usd") is None and not l.get("unpriced") and l.get("sol")]
    return out


# ---------------------------------------------------------------- holdings --

async def snapshot_holdings(chain: str, wallet: str, *, priority: int = 1,
                            skip: set | tuple = (),
                            fill_prices: bool = False) -> dict:
    """Read what the wallet holds NOW, once, and let every feature reuse it.

    Stored twice, both as side effects of one call: as a portfolio entry the
    wallet page reads (`backfill` / `portfolio`), and as `prices` rows so the
    ledger values the positions it holds with a reading that has an age.

    `skip` drops providers from the plan for this read. Used when the Helius
    hour is spent: Alchemy's portfolio answers Solana priced in one call, and
    a read from the second-choice provider beats no read at all.

    `fill_prices` (the Good-wallet filters' balance read, 2026-11-12): on
    Solana, every held token the provider left UNPRICED is asked of
    Jupiter in batches (`_fill_prices`, free) before it is stored -- a
    rugged token's price is what makes the bag it sits in a loss
    (OPEN_LOSSES). A token Jupiter does not price stays unpriced.
    """
    from providers import alchemy, registry, solana_history, solscan, zerion
    tried = []
    reused = _reuse_walletcheck_read(chain, wallet)
    if reused:
        return reused
    for p in registry.plan(chain, "holdings"):
        if p["provider"] in skip:
            tried.append({"provider": p["provider"], "state": "skipped",
                          "why": "its budget for this hour is spent"})
            continue
        if not p["usable"]:
            tried.append({"provider": p["provider"], "state": "unavailable",
                          "why": p["why"]})
            continue
        if p["provider"] == "helius":
            r = await solana_history.holdings(wallet)
        elif p["provider"] == "solscan":
            r = await solscan.portfolio(wallet, priority=priority)
        elif p["provider"] == "alchemy":
            r = await alchemy.holdings(chain, wallet, priority=priority)
        else:
            # `more` used to be guessed here as "the page came back full",
            # which said a wallet holding exactly 100 tokens had more and
            # a wallet whose cursor was never followed did not. The
            # provider reads its own `next` link and follows it now, so
            # the flag is the provider's answer rather than this line's
            # arithmetic over it.
            r = await zerion.positions(chain, wallet, priority=priority)
        tried.append({"provider": p["provider"], "state": r.state,
                      "why": r.why or None})
        # PARTIAL is pages read before a refusal: real rows, and honestly
        # not the whole set -- which is what `more` carries into
        # `complete`. Dropping it would throw away a priced portfolio and
        # move on to the next provider for an answer already in hand.
        if not (r.ok or r.state == "partial"):
            continue
        rows = [x for x in (r.data or {}).get("rows") or [] if x.get("qty")]
        filled = (await _fill_prices(chain, rows)
                  if fill_prices and chain == "solana" else 0)
        # In a thread, like every store write `run` makes (owner,
        # 2026-10-28: "40-50 seconds" page loads): on the loop it waited
        # for the store lock behind a 16s rebuild and every request froze.
        got = await asyncio.to_thread(_persist_snapshot, chain, wallet, rows,
                                      r.provider,
                                      more=bool((r.data or {}).get("more")))
        return {**got, "tried": tried, "prices_filled": filled}
    return {"state": "unavailable", "tried": tried}


#: Tokens priced per read: Jupiter's search answers `JUP_BATCH` (8) mints a
#: call, so this is at most 8 calls a wallet -- a wallet holding hundreds of
#: dead tokens keeps the rest unpriced (a floor, said as one).
FILL_PRICES_MAX = 64


async def _fill_prices(chain: str, rows: list) -> int:
    """Price, in place, the held tokens a holdings read left unpriced, from
    Jupiter's batch reader (`audit.market.jupiter_markets`: a mint it does
    not price is absent and stays unpriced -- never $0). Returns how many it
    priced; a refused call prices nothing and raises nothing."""
    want = [x for x in rows if not x.get("native") and x.get("token")
            and x.get("price_usd") is None and x.get("qty")][:FILL_PRICES_MAX]
    if not want:
        return 0
    try:
        import httpx
        from audit import market as _market
        async with httpx.AsyncClient() as client:
            got = await _market.jupiter_markets(
                client, list(dict.fromkeys(x["token"] for x in want)))
    except Exception as e:                                   # noqa: BLE001
        print("[wallet_backfill] price fill", type(e).__name__, str(e)[:90])
        return 0
    n = 0
    for x in want:
        price = (got.get(x["token"]) or {}).get("priceUsd")
        if price:
            x["price_usd"] = float(price)
            x["usd"] = float(price) * float(x["qty"])
            n += 1
    return n


# A /walletcheck read this recent is the same fact: reading it again would be
# the second provider call for one question inside a minute.
REUSE_READ_FOR = 15 * 60


def _reuse_walletcheck_read(chain: str, wallet: str) -> dict | None:
    """The priced portfolio /walletcheck just read, reused instead of re-read.

    /walletcheck on Solana reads Helius DAS for the whole priced list and
    keeps it in the durable wallet profile. The backfill it triggers needs the
    same list seconds later; asking Helius again would double the cost of
    every investigation for an identical answer. Only a COMPLETE list with
    quantities is reused -- the card's top-twelve would reconcile the rest as
    sold.
    """
    if chain != "solana":
        return None
    try:
        from data import cache as _cache
        e = _cache.get_entry(chain, "enrich", "wallet_profile",
                             cache_key(chain, wallet))
    except Exception:                                        # noqa: BLE001
        return None
    # `is None`, not `or`: `0 or 1 << 30` made a read taken this second
    # look like the oldest one there is.
    if not e or e.get("status") != "ok" or e.get("age") is None             or e["age"] > REUSE_READ_FOR:
        return None
    p = e.get("payload") or {}
    hold = p.get("holdings")
    if not isinstance(hold, list) or not p.get("holdingsComplete")             or any(x.get("qty") is None for x in hold):
        return None
    rows = [{"token": x.get("mint"), "native": bool(x.get("native")),
             "symbol": x.get("symbol"), "qty": x.get("qty"),
             "price_usd": x.get("price"), "usd": x.get("usd")} for x in hold]
    got = _persist_snapshot(chain, wallet, rows, "helius", more=False,
                            reused=True)
    return {**got, "tried": [{"provider": "helius", "state": "reused",
                              "why": "the portfolio /walletcheck read "
                                     f"{e.get('age')}s ago"}]}


def _token_keys(chain: str, token) -> tuple:
    """Both spellings of one token address, or nothing for the native coin.

    `norm_address` lower-cases on EVM and leaves Solana's case alone
    (`data-store.md`), and a provider answers in whatever case it likes.
    The reconciliation this feeds declares a bag SOLD when it is absent,
    so a case mismatch would be a claim the data does not support --
    carrying both costs a string and removes the question.
    """
    if not token:
        return ()
    raw = str(token)
    try:
        return tuple({raw, norm_address(chain, raw)})
    except Exception:                                        # noqa: BLE001
        return (raw,)


def _persist_snapshot(chain: str, wallet: str, rows: list, provider: str, *,
                      more: bool, reused: bool = False) -> dict:
    """Store one holdings read where every feature reads it: the portfolio the
    page shows, the `prices` rows the ledger values positions with, and the
    token names. One read, three consumers."""
    from data import cache as _cache
    from data import repo
    now = _now()
    priced = [x for x in rows if x.get("usd") is not None]
    total = sum(float(x["usd"]) for x in priced)
    native = next((x for x in rows if x.get("native")), None)
    payload = {
        "positions": [{"mint": x.get("token"), "symbol": x.get("symbol"),
                       "qty": x.get("qty"), "usd": x.get("usd"),
                       "price": x.get("price_usd"),
                       "native": bool(x.get("native"))}
                      for x in sorted(rows, key=lambda x: -(x.get("usd")
                                                            or 0))[:200]],
        "usdKnown": len(priced) == len(rows) and bool(rows),
        "usdTotal": total if priced else None,
        "pricedTokensUsd": total if priced else None,
        "solOnlyUsd": (native or {}).get("usd"),
        "positionCount": len(rows), "unpricedCount": len(rows) - len(priced),
        "pricedAt": now, "source": provider, "reused": reused,
        "complete": (not more and len(rows) <= 200),
        # THE IDENTITY SET, WHICH IS A DIFFERENT QUESTION FROM THE LIST.
        # `complete` means "the 200 positions above are everything", and
        # the page's "(its largest holdings)" note depends on it. The
        # ledger's reconciliation needs something narrower: whether we
        # know every token the wallet holds, so that a bag the ledger
        # still counts and the wallet does not hold can be called sold.
        # Addresses only, so a 2,000-token wallet costs a list of strings
        # rather than a second copy of the portfolio. Both spellings are
        # kept because `books` is keyed the store's way and the provider
        # answers its own -- and a mismatch here would print "sold or
        # sent" about a bag the wallet is still holding.
        "heldComplete": not more,
        "heldTokens": sorted({t for x in rows[:2000]
                              for t in _token_keys(chain, x.get("token"))}),
    }
    _cache.put(chain, "backfill", "portfolio", cache_key(chain, wallet),
               payload)
    for x in rows:
        tok = x.get("token")
        if tok and x.get("price_usd"):
            engine.execute(
                "INSERT INTO prices(chain,token,ts,price_usd,source,"
                "confidence) VALUES(?,?,?,?,?,?) ON CONFLICT "
                "(chain,token,ts,source) DO NOTHING",
                (chain, norm_address(chain, tok), now,
                 float(x["price_usd"]), f"{provider} holdings", "medium"),
                write=True)
        if tok and x.get("symbol"):
            repo.upsert_token(chain, tok, symbol=x["symbol"])
    # AND THE WALLET'S OWN WORTH, which this function has built the
    # evidence for since it was written and never wrote down.
    #
    # `wallets.worth_usd` had exactly one real writer -- `data/record.py`,
    # from an alert -- and it stores the total ONLY when every holding
    # priced (`usdTotal if usdKnown else None`). A portfolio where nine
    # of eleven tokens priced is a perfectly good FLOOR, and it was
    # thrown away for not being exact. That is why the Rankings page
    # showed "not priced" for wallets this bot had read the holdings of:
    # not a missing read, a discarded answer.
    #
    # THROUGH `audit.worth.reading`, which is the one place that decides
    # what a wallet is worth, and `_persist_snapshot` already builds the
    # exact payload shape it expects. `worth_kind` is what makes the
    # floor safe to store: the page prints "at least" for it.
    got = None
    try:
        from audit import worth as _worth
        from data import repo as _repo
        got = _worth.reading(payload)
        if got.get("usd") is not None and got.get("kind") in ("exact", "floor"):
            _repo.upsert_wallet(chain, wallet, worth_usd=float(got["usd"]),
                                worth_kind=got["kind"],
                                position_count=len(rows))
    except Exception as e:                                   # noqa: BLE001
        # The snapshot is still good; only the rollup is not.
        print("[wallet_backfill] worth not stored", type(e).__name__,
              str(e)[:120])

    return {"state": "ok", "provider": provider, "positions": len(rows),
            "usd_total": payload["usdTotal"], "at": now,
            "worth_usd": (got or {}).get("usd"),
            "worth_kind": (got or {}).get("kind"),
            "reused": reused}


# ----------------------------------------------------------------- history --

#: The most signatures one Solana page may pass over (failed ones included)
#: while it gathers PARSE_CHUNK successful transactions (`_solana_pages`).
PAGE_SIGNATURES_MAX = 10_000


async def _solana_pages(row: dict, budget: int, prices_for,
                        priority: int = 5):
    """Yield (read, oldest_ts, cursor, done) per page from Helius.

    ONE SIGNATURES CALL FEEDS FIVE PAGES. This asked Helius for 100
    signatures and then parsed those 100, so every page cost two calls --
    and `getSignaturesForAddress` serves up to a thousand in one. The
    signatures for five pages are fetched together now and handed out a
    parse-chunk at a time, which takes the Solana history path from 2
    calls per 100 transactions to 1.2. That matters more here than
    anywhere else in the process: this is the key the wallet webhooks run
    on, and the hourly allowance above was sized against its 429 count.

    A PAGE IS STILL 100 TRANSACTIONS, deliberately. Every budget in this
    module -- the hourly room, the Discovery per-pass pages, the total
    ceiling -- was measured in pages of 100, and making a page bigger
    would change all of them silently. This changes what a page COSTS,
    not what it is.

    The cursor yielded is the oldest signature of the chunk just read,
    never the end of the fetched block: a pass that stops with signatures
    still buffered must resume where the reading stopped, or the rest of
    the block is history nobody ever comes back for.
    """
    from providers import solana_history
    wallet = row["wallet"]
    newest_ref = row.get("newest_ref")
    # Phase A: what is new since the last run, newest first, until we meet
    # the newest transaction a previous run already read.
    before, phase = None, "new" if newest_ref else "old"
    if not newest_ref and row.get("cursor"):
        before = row["cursor"]
    from_top = before is None        # `run`'s `from_top`, said by the reader
    pages = 0
    buf: list = []          # signatures fetched and not yet parsed, newest first
    exhausted = False       # the last block came back short: there is no more
    while pages < budget:
        # A PAGE IS UP TO PARSE_CHUNK *SUCCESSFUL* TRANSACTIONS (.564; owner,
        # 2026-10-28: "dont know why bot isn't able to read this wallet and
        # others"). It was 100 SIGNATURES, failed ones included, and failed
        # ones are never parsed: a whale that other bots name in their failing
        # transactions (995 of its newest 1,000 measured, ~2,000 an hour) spent
        # its whole page budget on 2,200 signatures -- about an hour of its
        # history, 32 trades. Passing a failed signature costs only its share
        # of a signatures call (a credit per block); the parse is the 100-
        # credit call, and a page still parses at most PARSE_CHUNK. A page
        # stops at PAGE_SIGNATURES_MAX signatures, so a wallet that is nothing
        # but noise cannot run a pass away.
        chunk: list = []
        n_live = 0
        while (n_live < solana_history.PARSE_CHUNK
               and len(chunk) < PAGE_SIGNATURES_MAX):
            if not buf:
                if exhausted:
                    break
                br = await solana_history.signature_block(wallet, before=before)
                if not br.ok:
                    yield {"error": br}
                    return
                buf = (br.data or {}).get("sigs") or []
                exhausted = not (br.data or {}).get("more")
                if not buf:
                    exhausted = True
                    break
                before = buf[-1].get("signature")
            x = buf.pop(0)
            chunk.append(x)
            if not x.get("err"):
                n_live += 1
            if phase == "new" and newest_ref and x.get("signature") == newest_ref:
                break           # the mark: nothing past it is new
        if not chunk:
            return
        live = [x["signature"] for x in chunk if not x.get("err")]
        # Phase A: the newest transaction an earlier read stored, and every
        # one after it in the chunk, is already in the ledger -- and was
        # parsed anyway (100 credits a parse) only to be dropped at the
        # mark below. Cut there BEFORE parsing: a tracked wallet's 3-hourly
        # refresh (TRACKED_REFRESH_EVERY) with nothing new then costs the
        # signatures call alone. `seen` still counts the chunk, as before.
        known_at = None
        if phase == "new" and newest_ref:
            sigs = [x.get("signature") for x in chunk]
            if newest_ref in sigs:
                known_at = sigs.index(newest_ref)
                fresh = set(sigs[:known_at])
                live = [s for s in live if s in fresh]
        pages += 1
        if live:
            pr = await solana_history.parse_page(live)
            if not pr.ok:
                yield {"error": pr}
                return
            txs = (pr.data or {}).get("txs") or []
        else:
            txs = []
        read = {"legs": []}
        seen_ref = known_at is not None
        for tx in txs:
            if newest_ref and tx.get("signature") == newest_ref:
                seen_ref = True
                break
            got = flows.read(tx, {wallet})
            for k in read:
                read[k].extend(got[k])
        ts = [int(t.get("timestamp") or 0) for t in txs if t.get("timestamp")]
        # None means "there is nothing older", which is only true with the
        # buffer drained AND the block short.
        nxt = (chunk[-1].get("signature") if (buf or not exhausted) else None)
        yield {"read": read, "oldest": min(ts) if ts else None,
               "newest": max(ts) if ts else None,
               "newest_sig": txs[0].get("signature") if txs else None,
               "cursor": nxt, "phase": phase, "seen": len(chunk),
               "from_top": from_top,
               # Phase A met what an earlier read stored (or history ended):
               # nothing between this page and that mark is unread.
               "caught_up": phase == "new" and bool(seen_ref or not nxt)}
        if phase == "new" and (seen_ref or not nxt):
            # Caught up with what was already read: continue OLDER from the
            # stored cursor, unless the start was already reached.
            if row.get("reached_start") or not row.get("cursor"):
                return
            # A new point in history, so the buffer belongs to the old one.
            phase, before = "old", row["cursor"]
            buf, exhausted = [], False
            continue
        if not nxt:
            return


async def _zerion_pages(chain: str, row: dict, budget: int,
                        priority: int = 5):
    from providers import zerion
    wallet = row["wallet"]
    cursor = row.get("cursor") if not row.get("newest_ref") else None
    newest_ts = int(row.get("newest_ts") or 0)
    phase = "new" if row.get("newest_ref") else "old"
    from_top = cursor is None        # `run`'s `from_top`, said by the reader
    pages = 0
    while pages < budget:
        r = await zerion.transactions(chain, wallet, cursor=cursor,
                                      priority=priority)
        pages += 1
        if not r.ok:
            yield {"error": r}
            return
        items = r.data.get("items") or []
        caught_up = False
        if phase == "new" and newest_ts:
            keep = []
            for x in items:
                ts = zerion._ts((x.get("attributes") or {}).get("mined_at"))
                if ts and ts <= newest_ts:
                    caught_up = True
                    break
                keep.append(x)
            items = keep
        read = zerion.normalise(chain, wallet, items)
        yield {"read": read, "oldest": read.get("oldest_ts"),
               "newest": read.get("newest_ts"),
               "newest_sig": ((items[0].get("attributes") or {}).get("hash")
                              if items else None),
               "cursor": r.data.get("next"), "phase": phase,
               "seen": len(items), "from_top": from_top,
               # Met the stored mark (or history ended): what `run(refresh=)`
               # needs to move it -- the Solana reader always said so, the
               # EVM readers never did, so an EVM refresh never caught up.
               "caught_up": phase == "new" and bool(
                   caught_up or not r.data.get("next"))}
        if phase == "new" and (caught_up or not r.data.get("next")):
            if row.get("reached_start") or not row.get("cursor"):
                return
            phase, cursor = "old", row["cursor"]
            continue
        cursor = r.data.get("next")
        if not cursor:
            return


async def _etherscan_pages(chain: str, row: dict, budget: int,
                           priority: int = 5):
    """Pages by BLOCK: each page is the newest 1,000 of each list below `end`.

    Three lists (normal, token, internal) do not page in step, so a page only
    trusts the window all three fully cover -- from the newest of their
    oldest rows -- and the next page ends just below it. A swap is never
    split across a page boundary, which is what would turn one trade into a
    lone transfer out and a lone transfer in.
    """
    from providers import etherscan, evm_pairing
    wallet = row["wallet"]
    start, end, phase = 0, None, "old"
    if row.get("newest_ref") and row.get("reached_start"):
        # Everything inside the bound was read before: only what is newer.
        start, phase = int(row.get("newest_block") or 0) + 1, "new"
    elif row.get("cursor"):
        try:
            end = int(row["cursor"])
        except ValueError:
            end = None
    # Said by the reader, not guessed from the stored cursor: one that does
    # not parse starts at the newest block (`run`'s `from_top`).
    from_top = end is None
    pages = 0
    while pages < budget:
        lists = {}
        for action in ("txlist", "tokentx", "txlistinternal"):
            r = await etherscan.account(chain, action, wallet,
                                        startblock=start, endblock=end)
            if not r.ok:
                yield {"error": r}
                return
            lists[action] = r.data or []
        pages += 1
        full = [l for l in lists.values() if len(l) >= etherscan.PAGE]
        floor = max((min(int(x.get("blockNumber") or 0) for x in l)
                     for l in full), default=0)
        keep = {k: [x for x in v if int(x.get("blockNumber") or 0) >= floor]
                for k, v in lists.items()}
        moves = etherscan.as_moves(chain, wallet, keep["txlist"],
                                   keep["tokentx"], keep["txlistinternal"])
        read = evm_pairing.pair(chain, wallet, moves, source="etherscan")
        blocks = [m["block"] for m in moves if m.get("block")]
        yield {"read": read, "oldest": read.get("oldest_ts"),
               "newest": read.get("newest_ts"),
               "newest_sig": max(moves, key=lambda m: m.get("block") or 0)
               ["hash"] if moves else None,
               "newest_block": max(blocks) if blocks else None,
               "cursor": str(floor - 1) if full and floor > 0 else None,
               "phase": phase, "seen": len(moves), "from_top": from_top,
               # A "new" page that did not fill covered everything newer.
               "caught_up": phase == "new" and not (full and floor > 0)}
        if not full or floor <= 0:
            return
        end = floor - 1


async def _solscan_pages(row: dict, budget: int, priority: int = 5):
    """Pages by TIME: swaps and transfers below `before`, aligned like Etherscan.

    Two lists that page independently are trusted only over the window both
    fully cover, so a swap and the transfers it made never land on different
    sides of a page boundary.
    """
    from providers import solscan
    wallet = row["wallet"]
    newest_ts = int(row.get("newest_ts") or 0) if row.get("newest_ref") else 0
    phase = "new" if newest_ts else "old"
    before = None
    if phase == "old" and row.get("cursor"):
        try:
            before = int(row["cursor"])
        except ValueError:
            before = None
    # A cursor that does not parse starts at the newest (`run`'s `from_top`).
    from_top = before is None
    pages = 0
    while pages < budget:
        a = await solscan.defi_activities(wallet, before_ts=before,
                                          priority=priority)
        if not a.ok:
            yield {"error": a}
            return
        t = await solscan.transfers(wallet, before_ts=before,
                                    priority=priority)
        if not t.ok:
            yield {"error": t}
            return
        pages += 1
        swaps, moves = list(a.data or []), list(t.data or [])
        full = [l for l in (swaps, moves) if len(l) >= solscan.PAGE]
        floor = max((min(int(x.get("block_time") or 0) for x in l)
                     for l in full), default=0)

        def keep(x):
            ts = int(x.get("block_time") or 0)
            return ts >= floor and (not newest_ts or ts > newest_ts)

        caught_up = bool(newest_ts) and any(
            int(x.get("block_time") or 0) <= newest_ts for x in swaps + moves)
        swaps, moves = [x for x in swaps if keep(x)], [x for x in moves if keep(x)]
        read = solscan.normalise(wallet, swaps, moves)
        top = max(swaps + moves, key=lambda x: int(x.get("block_time") or 0),
                  default=None)
        yield {"read": read, "oldest": read.get("oldest_ts"),
               "newest": read.get("newest_ts"),
               "newest_sig": (top or {}).get("trans_id"),
               "cursor": str(floor - 1) if full and floor > 0 else None,
               "phase": phase, "seen": len(swaps) + len(moves),
               "from_top": from_top,
               "caught_up": phase == "new" and bool(caught_up or not full)}
        if phase == "new" and (caught_up or not full):
            if row.get("reached_start") or not row.get("cursor"):
                return
            phase, newest_ts = "old", 0
            try:
                before = int(row["cursor"])
            except ValueError:
                return
            continue
        if not full or floor <= 0:
            return
        before = floor - 1


def _alchemy_block(item: dict) -> int:
    try:
        return int(item.get("blockNum") or "0x0", 16)
    except (TypeError, ValueError):
        return 0


def _alchemy_cursor(raw) -> dict | None:
    """The stored Alchemy checkpoint, or None for "start at the newest".

    Rows written before pagination hold the literal "more", which names no
    place in history; reading it as a fresh start re-reads the newest page
    once (idempotent writes make that harmless) and then pages properly.
    """
    if not raw:
        return None
    try:
        c = engine.decode(raw) if not isinstance(raw, dict) else raw
    except Exception:
        return None
    if not isinstance(c, dict) or not isinstance(c.get("dirs"), dict):
        return None
    return c


async def _alchemy_pages(chain: str, row: dict, budget: int,
                         priority: int = 5):
    """Pages by `pageKey`, both directions held in step by BLOCK.

    THE BUG THIS REPLACES: it read the newest 1,000 transfers each way,
    stored the literal cursor "more", and on resume ignored it -- so every
    resume paid for the same newest page and a wallet with deeper history
    sat PARTIAL forever, re-reading itself. `alchemy.transfers` always
    took a `page_key`; nothing passed one.

    Alchemy filters one side per request, so "from" and "to" page
    independently and cover different stretches of time. Pairing a page
    of each as it came would split a swap whose two legs fell on different
    sides of a boundary into a lone transfer out and a lone transfer in --
    the failure `_etherscan_pages` aligns against. So a page only releases
    transfers ABOVE the floor both unfinished lists fully cover; the rest
    wait in a buffer, and only the direction that limits the window is
    fetched next.

    The cursor is JSON: per direction, the page key to fetch again (the
    oldest page with transfers not yet released, else the next page) and
    whether it is finished, plus `below`, the floor already released. A
    resume refetches from those keys and drops everything above `below`.
    It ends (cursor None) only when both directions are finished and the
    buffers are drained -- the clean stop the old code never reached.
    """
    from providers import alchemy, evm_pairing
    wallet = row["wallet"]
    start, phase, saved = None, "old", None
    if (row.get("newest_ref") and row.get("reached_start")
            and row.get("newest_block")):
        # Everything inside the bound was read: only what is newer.
        start, phase = int(row["newest_block"]) + 1, "new"
    else:
        saved = _alchemy_cursor(row.get("cursor"))
    # The legacy literal "more" (or any cursor that does not parse) starts
    # at the newest: said by the reader (`run`'s `from_top`).
    from_top = saved is None
    below = (saved or {}).get("below")
    dirs = {}
    for d in ("from", "to"):
        s = ((saved or {}).get("dirs") or {}).get(d) or {}
        # `again`: this key re-reads a page part of which an earlier pass
        # already released, so its transfers above `below` are dropped.
        # A plain next-page key is never filtered: its transfers were
        # never released, whatever block they sit at.
        dirs[d] = {"next": s.get("key"), "done": bool(s.get("done")),
                   "again": bool(s.get("again")) and below is not None,
                   "buf": []}            # [(block, item, key that fetched it)]

    def floor():
        lows = [min(b for b, _, _ in st["buf"]) for st in dirs.values()
                if not st["done"] and st["buf"]]
        return max(lows) if lows else None

    def cursor():
        if all(st["done"] and not st["buf"] for st in dirs.values()):
            return None
        out = {}
        for d, st in dirs.items():
            if st["buf"]:
                out[d] = {"key": st["buf"][0][2], "done": False,
                          "again": True}
            else:
                out[d] = {"key": st["next"], "done": st["done"]}
        return engine.encode({"below": f, "dirs": out})

    pages, f = 0, below
    top = {"ts": None, "block": None, "hash": None}   # a "new" pass's newest
    while pages < budget:
        cut = floor()
        want = [d for d, st in dirs.items() if not st["done"] and (
            not st["buf"] or min(b for b, _, _ in st["buf"]) == cut)]
        for direction in want:
            st = dirs[direction]
            used = st["next"]
            r = await alchemy.transfers(chain, wallet, direction=direction,
                                        page_key=used, from_block=start,
                                        priority=priority)
            if not r.ok:
                yield {"error": r}
                return
            for x in r.data.get("items") or []:
                b = _alchemy_block(x)
                if st["again"] and b > int(below):
                    continue              # released by an earlier pass
                st["buf"].append((b, x, used))
            st["again"] = False
            st["next"] = r.data.get("next")
            # A key handed back unchanged would page forever.
            if not st["next"] or st["next"] == used:
                st["done"], st["next"] = True, None
        pages += 1
        # Released: everything if every list is finished, else what lies
        # above the floor all unfinished lists cover.
        unfinished = [st for st in dirs.values() if not st["done"]]
        if unfinished and any(not st["buf"] for st in unfinished):
            f_now = None                  # a list with nothing bounds nothing
            release = []
        else:
            f_now = floor()
            release = []
            for st in dirs.values():
                keep = []
                for entry in st["buf"]:
                    if f_now is None or entry[0] > f_now:
                        release.append(entry[1])
                    else:
                        keep.append(entry)
                st["buf"] = keep
        if f_now is not None:
            f = f_now
        moves = alchemy.as_moves(chain, wallet, release)
        read = evm_pairing.pair(chain, wallet, moves, source="alchemy")
        nxt = cursor()
        page = {"read": read, "oldest": read.get("oldest_ts"),
                "newest": read.get("newest_ts"),
                "newest_sig": None, "newest_block": None,
                "cursor": nxt, "phase": phase, "seen": len(moves),
                "from_top": from_top,
                # A "new" pass with nothing left to page read all that is
                # newer than the stored block.
                "caught_up": phase == "new" and not nxt}
        best = max(moves, key=lambda m: m.get("block") or 0, default=None)
        if best:
            page["newest_sig"] = best.get("hash")
            page["newest_block"] = best.get("block")
        if phase == "new":
            # Only the LAST page of an incremental pass may move the
            # checkpoint: one that ran out of pages halfway and still
            # advanced `newest_block` would skip the stretch it never read.
            if best and (top["block"] is None or (best.get("block") or 0)
                         > top["block"]):
                top = {"ts": read.get("newest_ts"),
                       "block": best.get("block"), "hash": best.get("hash")}
            if nxt:
                page.update(newest=None, newest_sig=None, newest_block=None)
            else:
                page.update(newest=top["ts"], newest_sig=top["hash"],
                            newest_block=top["block"])
        yield page
        if not nxt:
            return


def _pages_for(provider: str, chain: str, row: dict, budget: int, prices_for,
               priority: int = 5):
    """The right page generator, carrying THE JOB'S priority.

    It did not carry one, and the two halves of that were wrong in opposite
    directions. A /walletcheck investigation runs at priority 1 and is the
    one thing `Provider.reserve` exists to let through -- but Solscan,
    Etherscan and Alchemy saw the default 5, so an operator's own
    investigation was refused as soon as a daily quota neared its reserve.
    Zerion had the mirror image: `transactions` defaulted to EXPLICIT, so
    every background discovery crawl spent the reserve that was being kept
    for investigations.

    The priority is on the job row (`wallet_backfills.priority`) and always
    was; nothing read it past `run`.
    """
    if provider == "helius":
        return _solana_pages(row, budget, prices_for, priority)
    if provider == "solscan":
        return _solscan_pages(row, budget, priority)
    if provider == "zerion":
        return _zerion_pages(chain, row, budget, priority)
    if provider == "etherscan":
        return _etherscan_pages(chain, row, budget, priority)
    return _alchemy_pages(chain, row, budget, priority)


# -------------------------------------------------------------------- run --

async def investigate(chain: str, wallet: str, *, wait: float = 20.0,
                      pages: int = 2) -> dict:
    """An explicit investigation: read the wallet's past NOW, briefly.

    /walletcheck calls this before it reads the stored record, so the card it
    sends describes a wallet whose history was just read. At most `pages`
    pages inline and at most `wait` seconds; a run still going when the wait
    ends keeps going (shielded), and whatever is left past the inline budget
    is re-queued for the worker at priority 1 -- bounded by its own budget,
    never a crawl. A wallet backfilled in the last few hours is not re-read.
    """
    chain = (chain or "").lower()
    job = request(chain, wallet, priority=1, reason="/walletcheck",
                  requested_by="telegram")
    if job.get("state") != QUEUED:
        return job
    task = asyncio.ensure_future(run(chain, wallet, pages=pages))
    try:
        got = await asyncio.wait_for(asyncio.shield(task), timeout=wait)
    except asyncio.TimeoutError:
        return status(chain, wallet)
    if got.get("state") == PARTIAL:
        request(chain, wallet, priority=1, reason="/walletcheck (continue)",
                requested_by="telegram", force=True)
    return got


async def run(chain: str, wallet: str, *, pages: int | None = None,
              skip: set | tuple = (), refresh: bool = False) -> dict:
    """One bounded pass over one wallet. Safe to call again at any time.

    `pages` narrows the page budget below `BACKFILL_MAX_PAGES` for an inline
    read; it can never widen it.

    `skip` drops providers from both plans for this pass (`.192`). The worker
    passes {"helius"} when the hour's background Solana allowance is spent, so
    the read goes to a provider whose own budget is idle instead of the job
    waiting another hour. See `_fallback_ok`.

    `refresh` is the tracked refresh's newest-page pass (TRACKED_REFRESH_
    EVERY): no holdings read, no resume scheduled, its pages kept out of the
    wallet's depth ceiling (`detail.refresh`), and the newest-read mark
    moved only when the pass met it -- a page that stopped short of what an
    earlier read stored leaves a gap, and a mark past a gap would claim it
    read.
    """
    budget = min(pages, max_pages()) if pages else max_pages()
    from providers import prices as _prices, registry
    addr = norm_address(chain, wallet)
    now = _now()
    if not get(chain, addr):
        request(chain, addr, priority=5, reason="run without a request")
    # In a thread: a write waits for the store's one lock, and on the loop
    # that wait froze every dashboard request (/health 2026-10-29: 2-4 s
    # stalls here, several an hour).
    if not await asyncio.to_thread(_claim, chain, addr, now):
        return status(chain, addr)
    row = get(chain, addr) or {}
    detail = engine.decode(row.get("detail")) or {}
    prior_provider = detail.get("provider")
    priority = int(row.get("priority") or 5)
    t0 = time.time()

    holdings = ({"state": "skipped", "why": "tracked refresh: newest page "
                 "only"} if refresh else
                await snapshot_holdings(chain, addr, priority=priority,
                                        skip=skip))
    counts = {"trades": 0}
    touched: set = set()
    tried = []
    provider_used = None
    oldest = row.get("oldest_ts")
    newest = row.get("newest_ts")
    newest_ref = row.get("newest_ref")
    newest_block = detail.get("newest_block")
    cursor = row.get("cursor")
    reached_start = bool(row.get("reached_start"))
    stopped = None
    pages = 0
    seen = 0
    error = None
    limited = False
    # Helius answered "max usage reached" (or was skipped for it): the
    # account's allowance, kept apart from any later provider's failure so
    # the row's why says so and it waits for the key's next probe.
    quota_hit = None
    caught_up = False
    # This pass's own span (the row's oldest/newest are every pass's): the
    # wallet page's Recent checkup asks how far back THIS read reached.
    run_oldest = run_newest = None
    # The newest transaction an earlier read stored -- the mark a pass that
    # starts at the top must meet, or what lies between is never read.
    mark_ts = row.get("newest_ts")
    # Did THIS pass start at the newest transaction? Etherscan and Alchemy
    # read "new" only once a read reached its start; before that they page
    # OLDER from the stored cursor, and that pass's oldest time is always
    # before the mark -- the Recent checkup's third review: an Ethereum
    # checkup read only older history and was COMPLETE over two new trades
    # it never saw. Decided from the pages the reader actually handed back.
    from_top = False
    # None for a dormant read: no age bound (`dormant_max_days`, 0 = none).
    bound = _bound_for(row, now)
    failed = None

    for p in registry.plan(chain, "history"):
        if p["provider"] in skip:
            tried.append({"provider": p["provider"], "state": "skipped",
                          "why": "its budget for this hour is spent"})
            continue
        if not p["usable"]:
            tried.append({"provider": p["provider"], "state": "unavailable",
                          "why": p["why"]})
            continue
        prov = p["provider"]
        # A checkpoint belongs to the provider that wrote it: Zerion's cursor
        # is a URL, Helius's a signature, Etherscan's a block.
        mine = detail.get("provider") == prov
        job = {**row, "wallet": addr, "newest_block": newest_block,
               "cursor": cursor if mine else None,
               "newest_ref": newest_ref if mine else None,
               "newest_ts": newest if mine else None,
               "reached_start": reached_start if mine else False}
        got_any = False
        failed = None
        new_cursor = job["cursor"]
        async for page in _pages_for(prov, chain, job, budget - pages,
                                     None, priority):
            if "error" in page:
                failed = page["error"]
                break
            if not got_any:
                # Its first page: a "new" phase starts at the newest, and so
                # does an "old" one with no cursor to resume from -- or with
                # one its reader could not parse (the legacy Alchemy "more",
                # a non-integer Etherscan / Solscan cursor: the fourth
                # review), which is why each reader says so itself.
                from_top = (bool(page["from_top"]) if "from_top" in page
                            else (page.get("phase") == "new"
                                  or not job["cursor"]))
            got_any = True
            pages += 1
            seen += page.get("seen") or 0
            caught_up = caught_up or bool(page.get("caught_up"))
            read = page["read"]
            # Keep only what is inside the age bound. Older history exists
            # and is deliberately not read: the bound is the contract. A
            # dormant read has none (`_bound_for`): its past is the point.
            if (bound is not None and page.get("oldest")
                    and page["oldest"] < bound):
                read["legs"] = [x for x in read.get("legs") or []
                                if (x.get("ts") or 0) >= bound]
                stopped = "age_bound"
            px = await _prices.native_prices(chain, _need_prices(read))
            # OFF THE LOOP (owner, 2026-10-28: pages took "40-50 seconds").
            # Each row waits for the store's one lock; on the loop a page
            # waited 34s behind the All wallets rebuild's read, and every
            # dashboard request and webhook delivery waited with it.
            got = await asyncio.to_thread(write, chain, addr, read,
                                          source=f"{prov}_backfill", prices=px)
            for k in counts:
                counts[k] += got[k]
            touched |= got["touched"]
            if page.get("oldest") and (run_oldest is None
                                       or page["oldest"] < run_oldest):
                run_oldest = page["oldest"]
            if page.get("newest") and (run_newest is None
                                       or page["newest"] > run_newest):
                run_newest = page["newest"]
            if page.get("newest") and (not newest or page["newest"] > newest):
                newest = page["newest"]
                newest_ref = page.get("newest_sig") or newest_ref
                if page.get("newest_block"):
                    newest_block = page["newest_block"]
            if page.get("oldest") and (not oldest or page["oldest"] < oldest):
                oldest = (page["oldest"] if bound is None
                          else max(page["oldest"], bound))
            if page.get("phase") == "old":
                new_cursor = page.get("cursor")
                if not new_cursor:
                    reached_start = True
                    stopped = stopped or "history_start"
            if stopped == "age_bound":
                break
            if refresh and page.get("caught_up"):
                # A newest-pages pass is done once it meets what an earlier
                # read stored. Read on and the generator turns to OLDER
                # history from the stored cursor -- pages a refresh then
                # throws away (it never moves that cursor). One page (the
                # tracked refresh) never got here; a checkup's several did.
                break
        tried.append({"provider": prov, "state": failed.state if failed
                      else "ok", "why": failed.why if failed else None})
        if failed and (failed.meta or {}).get("quota"):
            quota_hit = failed
        if failed and not got_any:
            limited = limited or failed.state == "rate_limited"
            error = failed.why
            continue                      # the next provider in the plan
        provider_used = prov
        cursor = new_cursor
        detail["provider"] = prov
        if failed:
            error = failed.why
            limited = failed.state == "rate_limited"
        break

    refresh_error = None
    if refresh:
        # A newest-page pass never moves the older-history checkpoint.
        cursor = row.get("cursor")
        if not caught_up:
            # Stopped short of the newest transaction an earlier read
            # stored: the mark (and whose mark it is) stays where it was,
            # so the next full read covers the gap.
            newest, newest_ref = row.get("newest_ts"), row.get("newest_ref")
            newest_block = (engine.decode(row.get("detail")) or {}).get(
                "newest_block")
            if prior_provider:
                detail["provider"] = prior_provider
        if provider_used is None:
            # A refresh that could not read leaves the finished read as it
            # was -- never FAILED over a complete history, never a retry
            # loop: the next refresh is TRACKED_REFRESH_EVERY away.
            refresh_error = ((quota_hit.why if quota_hit else error)
                             or "no provider could read this wallet's history")
            error, limited = row.get("error"), False
    elif (provider_used and mark_ts and newest and newest > mark_ts
          and not caught_up and stopped not in ("age_bound", "history_start")
          and (run_oldest is None or run_oldest > mark_ts)):
        # AN UNREAD GAP, SAID (the review of Recent Checkup, item 2). A pass
        # that started at the top -- a resume's newest pages, or another
        # provider reading without this one's mark -- ran out before the
        # mark an earlier read stored, and still moved the mark to the top:
        # what lies between is never read (the next pass meets the new mark
        # and turns to older history). Recorded, newest first and bounded,
        # so nothing downstream claims that stretch was read.
        gaps = [g for g in (detail.get("unread_gaps") or [])
                if isinstance(g, dict)]
        detail["unread_gaps"] = [{
            "after_ts": int(mark_ts),
            "before_ts": int(run_oldest or newest), "at": now,
            "provider": provider_used,
            # Cut by a failure, or out of pages: two different sentences.
            "cut_by": failed.why if failed else None}, *gaps][
                :UNREAD_GAPS_KEPT]
    # Only Helius pages spend the Helius allowance (.192). Charging Zerion's
    # to it would close the hour on the very fallback that exists to survive
    # the hour being closed.
    if (chain == "solana" and priority >= 3 and pages and not refresh
            and provider_used == "helius"):
        _bg_pages.append((time.time(), int(pages)))
        if is_promising_job(row):
            # And against the promising share of that hour.
            _promising_pages.append((time.time(), int(pages)))
    await asyncio.to_thread(rebuild_positions, chain, addr, touched)
    await _name_tokens(chain, touched)
    elapsed = round(time.time() - t0, 2)
    if provider_used is None and not refresh:
        # A used-up Helius allowance is RATE_LIMITED with its own reason
        # whatever the fallbacks answered after it -- never FAILED as a
        # finding about the wallet.
        state = RATE_LIMITED if (limited or quota_hit) else FAILED
        error = ((quota_hit.why if quota_hit else error)
                 or "no provider could read this wallet's history")
    elif stopped in ("age_bound", "history_start") or reached_start:
        state = COMPLETE
    else:
        state = PARTIAL
    # Stopping at the age bound IS reaching the start, for everything inside
    # the bound: the next run reads only what is newer, never past the bound.
    if stopped == "age_bound":
        reached_start = True
        # Kept for good, unlike `stopped`: a later incremental run stops for
        # no reason at all, and the history is still cut at the bound.
        detail["age_bounded"] = True
        # WHERE it was cut, as the read saw it: `coverage_start` used to
        # recompute this from today's BACKFILL_MAX_DAYS.
        detail["age_bound_ts"] = bound
    if not refresh:
        # The bound this pass used; None = no age bound (a dormant read).
        detail["bound_ts"] = bound
    reopened_at = int((detail.get("reopened") or {}).get("at") or 0)
    if not refresh and state == COMPLETE and reopened_at:
        # A RE-WALK THAT REACHED THE START RE-READ EVERY OLDER GAP (the
        # checkup's third review). `reopen_dormant` cleared the mark and
        # the cursor, so the walk read from the newest transaction at its
        # reopening down to the first, page after page from its own cursor;
        # every stretch recorded before it lies inside that (or past an age
        # bound the row then names as missing history itself). Kept, the
        # wallet read as "not whole history" for good -- never VERIFIED,
        # young-wallet windows refused. A gap recorded since (a resume's
        # top pages short of the walk's own mark) is newer and stays.
        gaps = unread_gaps({"detail": detail})
        kept = [g for g in gaps if int(g.get("at") or 0) > reopened_at]
        if len(kept) < len(gaps):
            detail["unread_gaps"] = kept
            detail["reopened"] = {**detail["reopened"],
                                  "gaps_reread": len(gaps) - len(kept)}
    attempts = int(row.get("attempts") or 1)
    retry = now + min(3600, 120 * (2 ** max(0, attempts - 1)))
    # Asked again no sooner than the key is: every skip before its next
    # probe would be another pass that reads nothing.
    quota_at = int((quota_hit.meta or {}).get("retry_at") or 0) \
        if quota_hit else 0
    if quota_at:
        retry = max(retry, quota_at)
    # Whether there is more, said explicitly. A PARTIAL resumes until the
    # history starts, the pass reads nothing new (the provider has no more),
    # or the total page ceiling -- and each of those is a different sentence.
    resume_at = None
    total_pages = int(row.get("pages") or 0) + int(pages or 0)
    if refresh:
        # The newest page only: what the stopped read said about older
        # history (and whether it resumes) still holds.
        detail["refresh"] = {"at": now, "pages": pages, "seen": seen,
                             "caught_up": caught_up, "error": refresh_error,
                             "oldest_ts": run_oldest, "newest_ts": run_newest,
                             "from_top": from_top, **counts}
    elif state == PARTIAL:
        if not seen:
            detail["more_history"] = "unavailable"
            detail["resume"] = "stopped: the last pass read nothing new"
        elif is_dormant_job(row):
            # A dormant wallet reads deeper than a Discovery one, whoever
            # queued it (DORMANT_REASON) and at EVERY priority -- an opened
            # dormant wallet used to fall to the generic 60-page rule below.
            # The hourly allowance still paces the background ones. Pages a
            # reopened read (`reopen_dormant`) had read before it was
            # reopened are not counted twice: it re-walks them first.
            ceiling = dormant_ceiling()
            base = int((detail.get("reopened") or {}).get("base_pages") or 0)
            detail["dormant_depth"] = ceiling
            if total_pages - base >= ceiling:
                detail["more_history"] = "exists"
                detail["resume"] = (f"older history exists; stopped at the "
                                    f"{ceiling}-page ceiling for a dormant "
                                    "wallet (DORMANT_BACKFILL_MAX_PAGES)")
            else:
                resume_at = now + RESUME_AFTER
                detail["more_history"] = "exists"
                detail["resume"] = "continues automatically (dormant: read deepest)"
        elif is_promising_job(row) and priority > RESUME_UP_TO_PRIORITY:
            # A promising wallet reads on to the depth an opened wallet gets
            # (`promising_ceiling`), inside the age bound; the hour and its
            # promising share pace it (`promising_sweep`).
            ceiling = promising_ceiling()
            detail["promising_depth"] = ceiling
            detail["more_history"] = "exists"
            if total_pages >= ceiling:
                detail["resume"] = (f"older history exists; stopped at the "
                                    f"{ceiling}-page ceiling for a promising "
                                    "wallet (PROMISING_BACKFILL_MAX_PAGES)")
            else:
                resume_at = now + RESUME_AFTER
                detail["resume"] = ("continues automatically (promising: "
                                    "read deeper)")
        elif row.get("requested_by") == EVM_REREAD_BY and priority > RESUME_UP_TO_PRIORITY:
            # The one-time EVM re-read walks back as deep as the read it
            # replaces (`detail.reopened.base_pages`), at least a Discovery
            # wallet's ceiling -- one bounded pass would re-read only the
            # newest pages and never reach what the old code mis-read.
            ceiling = max(discovery_max_total_pages(), int(
                (detail.get("reopened") or {}).get("base_pages") or 0))
            detail["more_history"] = "exists"
            if total_pages >= ceiling:
                detail["resume"] = (f"re-read to the depth of the earlier read "
                                    f"({ceiling} pages); opening it reads further")
            else:
                resume_at = now + RESUME_AFTER
                detail["resume"] = "continues automatically (EVM re-read)"
        elif row.get("requested_by") == "discovery" and priority > RESUME_UP_TO_PRIORITY:
            # A Discovery top wallet keeps reading, older each pass, until its
            # history covers the longest record window (the age bound) or it
            # reaches its own ceiling; the hourly allowance paces the spend.
            if total_pages >= discovery_max_total_pages():
                detail["more_history"] = "exists"
                detail["resume"] = (f"stopped at the {discovery_max_total_pages()}-page "
                                    "ceiling for a Discovery wallet; opening it reads further")
            else:
                resume_at = now + RESUME_AFTER
                detail["more_history"] = "exists"
                detail["resume"] = "continues automatically"
        elif priority > RESUME_UP_TO_PRIORITY and str(
                row.get("reason") or "").endswith(CHECKUP_REASON):
            # A Recent checkup's first read: a person pressed the button on
            # the open page, so "nobody has opened" was false -- and opening
            # it again queues nothing for a PARTIAL row (the review, item 9).
            detail["more_history"] = "exists"
            detail["resume"] = ("stopped: one bounded pass for a recent "
                                "checkup; Backfill history reads further")
        elif priority > RESUME_UP_TO_PRIORITY:
            # A discovery or sweep read gets one bounded pass. Resuming every
            # one of them would spend the Helius key on wallets nobody has
            # opened; opening the wallet re-queues it as an investigation.
            detail["more_history"] = "exists"
            detail["resume"] = ("stopped: one bounded pass for a wallet nobody "
                                "has opened; opening it reads further")
        elif total_pages >= max_total_pages():
            detail["more_history"] = "exists"
            detail["resume"] = (f"stopped at the {max_total_pages()}-page "
                                "ceiling; more history exists")
        else:
            resume_at = now + RESUME_AFTER
            detail["more_history"] = "exists"
            detail["resume"] = "continues automatically"
    elif state == COMPLETE:
        detail["more_history"] = ("beyond the age bound" if
                                  detail.get("age_bounded") else "none")
        detail.pop("resume", None)
    if quota_at and resume_at:
        resume_at = max(resume_at, quota_at)
    if not refresh:
        detail.update({"stopped": stopped or ("page_budget"
                                              if state == PARTIAL else None),
                       "holdings": holdings})
    detail.update({"tried": tried, "elapsed_s": elapsed,
                   "newest_block": newest_block,
                   # `caught_up`: this pass met the newest transaction an
                   # earlier read stored, so nothing between is unread (the
                   # wallet page's Recent checkup reads it).
                   # `at` says WHICH pass this is (a checkup whose claim was
                   # refused must not read the previous pass as its own);
                   # `oldest_ts`/`newest_ts` are this pass's own span;
                   # `from_top` whether it started at the newest transaction
                   # (only such a pass can say what is new).
                   "last_run": {"at": now, "pages": pages, "seen": seen,
                                "caught_up": caught_up,
                                "oldest_ts": run_oldest,
                                "newest_ts": run_newest,
                                "from_top": from_top, **counts}})
    # In a thread like the page writes above: the pass's close waits for
    # the store lock too.
    await asyncio.to_thread(
        engine.execute,
        "UPDATE wallet_backfills SET state=?, finished_ts=?, next_run_ts=?, "
        "provider=?, cursor=?, newest_ref=?, pages=pages+?, tx_seen=tx_seen+?, "
        "trades_new=trades_new+?, oldest_ts=?, newest_ts=?, reached_start=?, "
        "holdings_ts=COALESCE(?, holdings_ts), error=?, detail=?, "
        # A pass that made progress is not a failed attempt; without this a
        # wallet resumed five times would be refused as "out of retries".
        "attempts=CASE WHEN ? IN ('PARTIAL','COMPLETE') THEN 0 ELSE attempts END "
        "WHERE chain=? AND wallet=?",
        (state, _now(), retry if state in (FAILED, RATE_LIMITED) else resume_at,
         provider_used or row.get("provider"), cursor, newest_ref,
         0 if refresh else pages, seen,
         counts["trades"], oldest,
         newest, 1 if reached_start else 0,
         holdings.get("at") if holdings.get("state") == "ok" else None,
         error, engine.encode(detail), state, chain, addr), write=True)
    return status(chain, addr)


# ----------------------------------------------------------------- worker --

async def worker(poll: float = 5.0, stop: asyncio.Event | None = None) -> None:
    """Most urgent job first. Idle costs one indexed query.

    Serial for every provider with a DAY quota: two backfills in parallel
    would spend the day's Zerion calls twice as fast for nothing a human
    would notice. Only Solana reads on the Helius pool run side by side
    (`readers()`), still inside the hour's page allowance.
    """
    last_sweep = 0.0
    last_describe = 0.0
    last_describe_sweep = 0.0
    last_profile = 0.0
    last_registry = 0.0
    last_refresh = 0.0
    last_dormant = 0.0
    last_promising = 0.0
    last_scan_refill = 0.0
    last_evm_reread = 0.0
    try:
        if n := await supply_catchup():
            print(f"[backfill] recorded supply for {n} tokens")
    except Exception as e:                                   # noqa: BLE001
        print("[backfill] supply catch-up:", type(e).__name__)
    # PARTIAL rows written before resumption existed have no resume time and
    # would never be picked up -- the eight on /health. Scheduled once per
    # process; a row that already stopped for a stated reason carries a
    # `resume` note and is left alone.
    # IN A THREAD (.557): each UPDATE walks wallet_backfills, and on the
    # event loop they froze the whole bot 13-22 s after every deploy
    # (/health loop stalls at app.py backfill_worker, 2026-10-28).
    try:
        await asyncio.to_thread(
            engine.execute,
            "UPDATE wallet_backfills SET next_run_ts=? WHERE state=? AND "
            "next_run_ts IS NULL AND COALESCE(detail,'') NOT LIKE ?",
            (_now(), PARTIAL, '%"resume"%'), write=True)
    except Exception as e:                                   # noqa: BLE001
        print("[backfill] could not schedule old partials:", type(e).__name__)
    # Discovery reads that stopped after their one pass (before .186) carry
    # that as their reason; they resume under the new rule.
    try:
        await asyncio.to_thread(
            engine.execute,
            "UPDATE wallet_backfills SET next_run_ts=? WHERE state=? AND "
            "requested_by='discovery' AND COALESCE(detail,'') LIKE ?",
            (_now(), PARTIAL, '%one bounded pass%'), write=True)
    except Exception as e:                                   # noqa: BLE001
        print("[backfill] could not resume discovery partials:", type(e).__name__)
    inflight: set = set()
    while not (stop and stop.is_set()):
        # The registry, below a scan's wallets and under half the cap (see
        # registry_sweep), so every known Solana wallet is read once. A
        # scan queues its own wallets (`request(scan=True)`); there is no
        # past-runs sweep any more (the 2026-10-09 brief).
        if time.time() - last_registry >= REGISTRY_SWEEP_EVERY:
            last_registry = time.time()
            try:
                # In a thread, like the dormant sweep below: it reads the
                # registry and writes the queue, and the loop carries the
                # webhook and every page.
                if queued := await asyncio.to_thread(registry_sweep):
                    print(f"[backfill] registry sweep queued {queued}")
            except Exception as e:                           # noqa: BLE001
                print("[backfill registry sweep]", type(e).__name__, str(e)[:100])
        # Every dormant wallet's whole history (DORMANT_SWEEP_EVERY), on its
        # own clock beside the registry's and under the same half-cap gate.
        # In a thread: it reads the whole dormant population, and the
        # event loop carries the webhook.
        if time.time() - last_dormant >= DORMANT_SWEEP_EVERY:
            last_dormant = time.time()
            try:
                if queued := await asyncio.to_thread(dormant_sweep):
                    print(f"[backfill] dormant sweep queued {queued}")
            except Exception as e:                           # noqa: BLE001
                print("[backfill dormant sweep]", type(e).__name__,
                      str(e)[:100])
        # The one-time EVM re-read (EVM_REREAD_EVERY), its own clock, in a
        # thread, under the half-cap gate inside it.
        if time.time() - last_evm_reread >= EVM_REREAD_EVERY:
            last_evm_reread = time.time()
            try:
                if queued := await asyncio.to_thread(evm_reread_sweep):
                    print(f"[backfill] EVM re-read reopened {queued}")
            except Exception as e:                           # noqa: BLE001
                print("[backfill evm re-read]", type(e).__name__, str(e)[:100])
        # Promising wallets read deeper (PROMISING_SWEEP_EVERY), on their
        # own clock, in a thread: one read of the stored verdicts.
        if time.time() - last_promising >= PROMISING_SWEEP_EVERY:
            last_promising = time.time()
            try:
                if queued := await asyncio.to_thread(promising_sweep):
                    print(f"[backfill] promising sweep queued {queued}")
            except Exception as e:                           # noqa: BLE001
                print("[backfill promising sweep]", type(e).__name__,
                      str(e)[:100])
        # Names and supplies for tokens pages showed as bare addresses
        # (hardening follow-up: "first seen needs a token name I can
        # navigate to"). ON ITS OWN CLOCK, not the idle branch (owner,
        # 2026-10-26, a Wins & losses table of addresses: "naming error"):
        # with a scan backlog the queue was never idle, so nothing had been
        # named since the bulk scans began. What a page asked for goes
        # within DESCRIBE_QUEUE_EVERY; the store sweep every DESCRIBE_EVERY.
        # The sweep is a DISTINCT over three tables (trades among them), so
        # a page's ask must not run it: with a page open that was every
        # minute, not every DESCRIBE_EVERY as written (2026-10-27).
        sweep_due = time.time() - last_describe_sweep >= DESCRIBE_EVERY
        if ((_describe_queue and time.time() - last_describe >= DESCRIBE_QUEUE_EVERY)
                or sweep_due):
            last_describe = time.time()
            if sweep_due:
                last_describe_sweep = last_describe
            try:
                if named := await describe_pass(sweep=sweep_due):
                    print(f"[backfill] named/sized {named} tokens")
            except Exception as e:                           # noqa: BLE001
                print("[backfill describe]", type(e).__name__, str(e)[:100])
        # The scan line's free room, topped up with recent scans' never-read
        # wallets (SCAN_REFILL_EVERY), in a thread: one indexed read.
        if time.time() - last_scan_refill >= SCAN_REFILL_EVERY:
            last_scan_refill = time.time()
            try:
                got = await asyncio.to_thread(scan_refill)
                if got.get("queued"):
                    print(f"[backfill] scan refill queued {got['queued']}")
            except Exception as e:                           # noqa: BLE001
                print("[backfill scan refill]", type(e).__name__, str(e)[:100])
        # Tracked wallets' newest page, on its own clock and at the top, not
        # in the idle branch: a queue that is never empty (a scan backlog)
        # would otherwise never refresh anybody (TRACKED_REFRESH_EVERY).
        if time.time() - last_refresh >= TRACKED_REFRESH_CHECK:
            last_refresh = time.time()
            try:
                if queued := tracked_refresh():
                    print(f"[backfill] tracked refresh queued {queued}")
            except Exception as e:                           # noqa: BLE001
                print("[backfill tracked refresh]", type(e).__name__,
                      str(e)[:100])
        job = None
        try:
            # A thread, like `_claim`: a 5.9 s loop stall was this read
            # waiting for a free read connection (/health 2026-10-29).
            job = await asyncio.to_thread(next_job)
        except Exception:                                    # noqa: BLE001
            job = None
        if not job:
            # The scorers' third axis, built while nothing is waiting (.198).
            # No provider call, so it is safe in the idle slot; bounded per
            # pass because it walks each wallet's history locally.
            if time.time() - last_profile >= PROFILE_EVERY:
                last_profile = time.time()
                try:
                    # In a thread: profile builds walk whole histories, and
                    # on the loop this pass froze the bot 210 s (.571 /health).
                    got = await asyncio.to_thread(profile_pass)
                    if got["built"] or got["refreshed"]:
                        print(f"[backfill] profiles built {got['built']} "
                              f"refreshed {got['refreshed']}")
                except Exception as e:                       # noqa: BLE001
                    print("[backfill profiles]", type(e).__name__, str(e)[:100])
            # GATED ON DEPTH, like the cap in `request` and for the
            # identical reason. Without it this was the half that grew the
            # queue past anything the allowance could reach.
            if (time.time() - last_sweep >= SWEEP_EVERY
                    and queued_background() < background_queue_cap()):
                last_sweep = time.time()
                try:
                    if queued := sweep():
                        print(f"[backfill] sweep queued {queued}")
                except Exception as e:                       # noqa: BLE001
                    print("[backfill sweep]", type(e).__name__, str(e)[:100])
            await asyncio.sleep(poll)
            continue
        skip: set = set()
        if _day_budget_low(job):
            # A deep dormant resume on Zerion's day budget waits for the
            # next day's calls rather than taking a scan's or an
            # investigation's (`_day_budget_low`). Just this job, an hour.
            try:
                engine.execute("UPDATE wallet_backfills SET next_run_ts=? "
                               "WHERE chain=? AND wallet=?",
                               (_now() + 3600, job["chain"], job["wallet"]),
                               write=True)
            except Exception:                                # noqa: BLE001
                pass
            await asyncio.sleep(poll)
            continue
        if _promising_held(job):
            # The promising share of this hour is spent: every promising
            # read waits together, and the rest of the line goes on.
            _park_promising(_now() + HELD_BACK_RETRY)
            await asyncio.sleep(poll)
            continue
        if _held_back(job):
            if _fallback_ok(job):
                # The hour's Helius allowance is spent, so this pass goes to
                # the provider whose budget is not (.192). Zerion's history
                # is classified and carries the USD value AT THE TIME on
                # every transfer, which is what an entry price needs.
                skip = {"helius"}
            else:
                # Nothing else can answer: the job waits and anything more
                # urgent goes first meanwhile. Three minutes, not ten (.196):
                # a job parked for ten is a job that is not due when the
                # reserve frees up, which is how first reads ended up behind
                # resumes that were never parked at all.
                _park(job, _now() + HELD_BACK_RETRY)
                await asyncio.sleep(poll)
                continue
        async def one(job: dict, skip: set) -> None:
            done = None
            refresh = job.get("requested_by") == TRACKED_REFRESH_BY
            try:
                pages = None
                if refresh:
                    # The newest page and nothing else (TRACKED_REFRESH_EVERY).
                    pages = TRACKED_REFRESH_PAGES
                elif (job.get("chain") == "solana" and not skip
                        and int(job.get("priority") or 5) >= 3):
                    pages = max(1, min(background_room(), max_pages(),
                                       pass_pages(job)))
                    if is_promising_job(job):
                        pages = max(1, min(pages, promising_room()))
                elif skip:
                    # Not Helius pages, so not the Helius allowance. Zerion's
                    # own daily budget and its reserve are what bound this.
                    pages = DISCOVERY_PASS_PAGES
                done = await run(job["chain"], job["wallet"], pages=pages,
                                 skip=skip, **({"refresh": True} if refresh
                                               else {}))
            except asyncio.CancelledError:
                raise
            except Exception as e:                           # noqa: BLE001
                print("[backfill]", type(e).__name__, str(e)[:160])
                crashed(job["chain"], job["wallet"], e, refresh=refresh)
            # JUDGED AS SOON AS ITS HISTORY LANDS (the 2026-10-09 brief). A
            # scan's wallet used to wait for the 10-minute verdict sweep,
            # whose 600-wallet window it might not even be in, before it
            # could be called good. Here, not inside `run()`: the inline
            # /walletcheck read must not pay for a verdict on top of its read.
            if (done or {}).get("state") in (PARTIAL, COMPLETE):
                await _verdict_after(job["chain"], job["wallet"])

        # SEVERAL HELIUS READS AT ONCE (owner, 2026-10-27: "can i speed up
        # wallet process"). With 6,000 pages an hour allowed, one-at-a-time
        # reading reached ~1,900: each page is two Helius round trips and
        # the reader waited on every one. A Solana read on the Helius pool
        # runs beside up to `readers()` - 1 others; everything else -- a
        # Zerion fallback (`skip`), an EVM provider -- still runs alone, as
        # the docstring's day-quota rule asks. `run` claims its
        # row before its first await, and the `sleep(0)` lets it, so
        # `next_job` never hands out a wallet already being read.
        if (job.get("chain") == "solana" and not skip and readers() > 1):
            task = asyncio.create_task(one(job, skip))
            inflight.add(task)
            task.add_done_callback(inflight.discard)
            await asyncio.sleep(0)
            while len(inflight) >= readers():
                await asyncio.wait(set(inflight),
                                   return_when=asyncio.FIRST_COMPLETED)
        else:
            if inflight:
                await asyncio.wait(set(inflight))
            await one(job, skip)
        await asyncio.sleep(0.5)
    if inflight:
        await asyncio.wait(set(inflight))


def readers() -> int:
    """How many Solana Helius reads may run at once (`BACKFILL_READERS`,
    default 3, 1..8). 1 is the old one-at-a-time worker. Read at call time,
    so a Railway variable needs no code change."""
    return max(1, min(8, _int_env("BACKFILL_READERS", 3)))


def crashed(chain: str, wallet: str, e: BaseException, *,
            refresh: bool = False) -> None:
    """A pass that RAISED inside `run`: put the row it claimed back.

    ONE handler for both callers -- the worker and the wallet page's Recent
    checkup, which calls `run` itself. The checkup had none (the review,
    item 11): `_claim` set RUNNING and nothing reset it, so for
    STALE_RUNNING the worker and the tracked refresh skipped the wallet,
    its page said the history read was running, and the next checkup waited
    90s to say "the backfill worker is reading this wallet" -- false.

    An ordinary pass is FAILED and retried in 10 minutes, as the worker
    always did. A NEWEST-PAGES pass (`refresh`) over a finished read goes
    back to that finished state (COMPLETE when it reached the start, else a
    stopped PARTIAL) with the error in `detail.refresh`: FAILED made the
    next pick a full normal pass over a complete history. Whatever state
    the row is in: a raise BEFORE the claim left it QUEUED, and the worker
    would pick it again at once, for ever. Never raises."""
    from audit.redact import redact
    why = f"{type(e).__name__}: {redact(e)[:160]}"
    now = _now()
    addr = norm_address(chain, wallet)
    try:
        if refresh:
            row = get(chain, addr) or {}
            detail = engine.decode(row.get("detail")) or {}
            detail["refresh"] = {"at": now, "pages": 0, "seen": 0,
                                 "caught_up": False, "error": why}
            engine.execute(
                "UPDATE wallet_backfills SET state=?, finished_ts=?, "
                "next_run_ts=NULL, detail=? WHERE chain=? AND wallet=?",
                (COMPLETE if row.get("reached_start") else PARTIAL, now,
                 engine.encode(detail), chain, addr), write=True)
            return
        engine.execute(
            "UPDATE wallet_backfills SET state=?, error=?, finished_ts=?, "
            "next_run_ts=? WHERE chain=? AND wallet=?",
            (FAILED, why, now, now + 600, chain, addr), write=True)
    except Exception as e2:                                  # noqa: BLE001
        print("[backfill] crashed", type(e2).__name__, str(e2)[:100])


async def _verdict_after(chain: str, wallet: str) -> None:
    """Refresh one wallet's stored verdict -- and so its good-wallet roster
    membership, which `refresh_verdicts` updates in the same step -- right
    after a read finished. Cheap when nothing new arrived (`stale()` finds
    no new evidence). Never raises: the sweep is still the catch-up."""
    try:
        from services import wallet_evaluator as WE
        await asyncio.to_thread(WE.refresh_verdicts, [(chain, wallet)],
                                limit=1)
    except Exception as e:                                   # noqa: BLE001
        print("[backfill] verdict", type(e).__name__, str(e)[:120])


def sweep(limit: int = SWEEP_BATCH, now: int | None = None) -> int:
    """Queue wallets worth reconstructing that have never been read.

    The providers' free quotas were configured and spending nothing, because
    a backfill only ever started when somebody opened a wallet. This is the
    missing caller, bounded on every side: a handful of wallets per sweep,
    only ones with no backfill row at all (a PARTIAL resumes on its own), in
    priority order --

      2  wallets somebody is personally tracking
      3  EVM wallets an alert named in the last day

    Solana wallets an alert named are NOT swept by default: Solana history is
    read through the Helius key, which also carries the webhook and has run
    out once already. `BACKFILL_SWEEP_SOLANA=1` opts in.
    """
    now = now or _now()
    cands: list[tuple[str, str, int, str]] = []
    try:
        import personal
        cands += [("solana", a, 2, "tracked by somebody")
                  for a in sorted(personal.tracked_addresses("solana"))]
    except Exception:                                        # noqa: BLE001
        pass
    solana_ok = os.environ.get("BACKFILL_SWEEP_SOLANA", "").strip() == "1"
    rows = engine.query(
        "SELECT e.chain, e.wallet, MAX(e.ts) AS ts FROM watch_events e "
        "LEFT JOIN wallet_backfills b ON b.chain=e.chain AND b.wallet=e.wallet "
        "WHERE e.ts>? AND b.wallet IS NULL GROUP BY e.chain, e.wallet "
        "ORDER BY ts DESC LIMIT ?", (now - 86400, limit * 4)) or []
    cands += [(r["chain"], r["wallet"], 3, "named by an alert in the last day")
              for r in rows if r["chain"] != "solana" or solana_ok]
    n = 0
    for chain, wallet, priority, why in cands:
        if n >= limit:
            break
        if chain not in CHAINS:
            continue
        addr = norm_address(chain, wallet)
        if not addr or get(chain, addr):
            continue
        request(chain, addr, priority=priority, reason=why,
                requested_by="sweep")
        n += 1
    return n


# ---------------------------------------------------------------- metrics --

@safe({})
def _parse_stats() -> dict | None:
    try:
        from providers import solana_history as _sh
        return dict(_sh.PARSE_STATS)
    except Exception:                                        # noqa: BLE001
        return None


def metrics(window: int = 86400) -> dict:
    """Queue health: depth, age, latency, retries, failures, stale rows."""
    now = _now()
    by_state = {r["state"]: r["n"] for r in engine.query(
        "SELECT state, COUNT(*) AS n FROM wallet_backfills GROUP BY state")
        or []}
    by_priority = {int(r["priority"]): r["n"] for r in engine.query(
        "SELECT priority, COUNT(*) AS n FROM wallet_backfills WHERE state=? "
        "GROUP BY priority", (QUEUED,)) or []}
    # Everything still waiting for a turn, by who it is for -- the order
    # `next_job` serves (.402). A rate-limited row is waiting, not failed.
    tier, tier_args = _tier_sql()
    by_tier = {TIERS.get(int(r["tier"]), str(r["tier"])): r["n"]
               for r in engine.query(
        f"SELECT {tier} AS tier, COUNT(*) AS n FROM wallet_backfills WHERE "
        "state IN (?,?) OR (state=? AND next_run_ts IS NOT NULL) "
        "OR (state=? AND attempts<?) GROUP BY 1 ORDER BY 1",
        (*tier_args, QUEUED, RATE_LIMITED, PARTIAL, FAILED, MAX_ATTEMPTS))
        or []}
    oldest = engine.one("SELECT MIN(requested_ts) AS t FROM wallet_backfills "
                        "WHERE state=?", (QUEUED,)) or {}
    done = engine.query(
        "SELECT started_ts, finished_ts, requested_ts, state, attempts FROM "
        "wallet_backfills WHERE finished_ts>=? AND started_ts IS NOT NULL",
        (now - window,)) or []
    run_s = sorted(max(0, (d["finished_ts"] or 0) - (d["started_ts"] or 0))
                   for d in done)
    wait_s = sorted(max(0, (d["started_ts"] or 0) - (d["requested_ts"] or 0))
                    for d in done)

    def pct(xs, q):
        return xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))] if xs else None

    failed = sum(1 for d in done if d["state"] in (FAILED, RATE_LIMITED))
    stale = engine.one("SELECT COUNT(*) AS n FROM wallet_backfills WHERE "
                       "state=? AND started_ts<?", (RUNNING,
                                                    now - STALE_RUNNING)) or {}
    hour_cut = now - 3600
    return {
        # THE HOUR'S CAPACITY (the Oct 15 open item): the background
        # allowance, the queue's cap at that rate, and the pages the
        # background has read in the last hour (this process's count).
        "pages_per_hour": solana_background_pages_per_hour(),
        # How many history keys stand behind that allowance (120 each).
        "history_keys": history_keys_usable(),
        "pages_last_hour": sum(n for t, n in list(_bg_pages) if t >= hour_cut),
        # Successful transactions sent to the enhanced parse, and how many
        # came back (this process): a gap is transactions it would not read.
        "parse": _parse_stats(),
        "queue_cap": background_queue_cap(),
        "evm_reread": evm_reread_status(),
        "queue_depth": by_state.get(QUEUED, 0),
        "queued_by_priority": {PRIORITIES.get(k, str(k)): v
                               for k, v in sorted(by_priority.items())},
        "waiting_by_tier": by_tier,
        # The scan line and its ceiling. `dropped_since_start` counts
        # never-read scan rows taken off a full line by this process.
        "scan_line": {"waiting": scan_line_waiting(), "max": scan_line_max(),
                      "dropped_since_start": _scan_line["dropped"],
                      # Of those, winner walks' rows (nobody asked for
                      # them; they go first, `_make_scan_room`).
                      "dropped_winner_rows_since_start":
                          _scan_line.get("dropped_winner", 0)},
        # Dormant wallets' whole-history reads (`dormant_sweep`): coverage
        # over the whole dormant population as the last sweep measured it.
        "dormant": dormant_health(),
        # Promising wallets' deeper reads (`promising_sweep`): how many wait
        # for their turn, and the population the last sweep measured.
        "promising": promising_health(),
        "oldest_queued_s": (now - oldest["t"]) if oldest.get("t") else None,
        "by_state": by_state,
        "finished_24h": len(done),
        "run_p50_s": pct(run_s, 0.5), "run_p95_s": pct(run_s, 0.95),
        "wait_p50_s": pct(wait_s, 0.5), "wait_p95_s": pct(wait_s, 0.95),
        "retries_24h": sum(max(0, (d["attempts"] or 1) - 1) for d in done),
        "failure_rate_24h": round(failed / len(done), 3) if done else None,
        "stale_running": stale.get("n") or 0,
    }
