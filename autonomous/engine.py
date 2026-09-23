"""The worker that drives the autonomous subsystem, and nothing else.

One bounded pass, repeated. Every pass does the same four things in the same
order, cheapest first, and each of them has a ceiling:

    1. declare the system watchers                  (once per process)
    2. run the watchers that are due                WATCHERS_PER_PASS
    3. triage what they saw                         TRIAGE_PER_PASS
    4. look again at the investigations due         INVESTIGATIONS_PER_PASS

The order is the whole design. Solana alone produces around 55,000 new pools a
day, so triage decides on the EVENT ROW ALONE -- no stored read, no provider
call, no query per event -- and only the few that earn an investigation ever
cost anything. Step 4 is stored reads only in this phase: it calls no provider
at all, which is why `cost_spent` stays at zero and no budget is debited.

What this module owns, and it is deliberately little:

* the clock -- when a pass runs and what it is allowed to do
* the TRIAGE RULES -- which event earns an investigation, and the reason
  written against every one that does not
* GATHERING the cheap evidence, from the modules that own each fact
* HANDING a finding to the alert gate the bot already owns

Everything else belongs to a neighbour and is called, never re-implemented:
`events` normalises and marks, `watchers` holds the registry and its health,
`pool_watcher` turns the stored feed into events and books its own cursor,
`investigations` owns the queue, its checkpoints and its scheduling, and
`decisions` is pure -- evidence in, verdict out. This file adds no second
opinion about any of them, and none at all about wallet money, deployments,
funding, relationships or market data, which have owners outside this package.

Three rules it exists to keep, each of them a bug this codebase has paid for:

**A dropped candidate is never dropped silently.** Every event triage rejects
is marked FILTERED with the rule that rejected it. An engine whose rejections
are invisible cannot be tuned, and nobody can tell "we decided no" from "we
never looked" -- the same sentence this repo keeps relearning about failed
reads.

**Nothing here sends anything.** No Telegram call, no audience, no
subscription, no write to `personal.py`. A verdict of ALERT builds a payload
and hands it to the gate (`ALERT_SINK`, installed by the integration), which
decides delivery, dedupe, cooldown and who hears it. With no gate installed
the verdict is recorded as DECIDED and never as sent, because a performance
row for a card nobody received grades a message that never existed.

**Off means off.** With `AUTONOMOUS_ENGINE=0` the worker idles: no read, no
write, no call. The check is inside the loop, so it takes effect on a running
process rather than at the next redeploy.

Nothing in the product imports this module. `worker` and `health` are the only
two names the integration needs.
"""
from __future__ import annotations

import asyncio
import time

from audit.redact import redact
from data import repo
from data.models import norm_address
from data.repo import safe

from . import contract as c
from . import decisions, events, facts, investigations, pool_watcher
from . import runners, watchers

# ------------------------------------------------------------- the ceilings --
#
# Caps, not targets. The engine is allowed to fall behind -- a backlog is
# visible on /health and costs nothing -- but it is never allowed to spend an
# unbounded amount of one pass on one chain having a busy minute.
WATCHERS_PER_PASS = c._int_env("AUTONOMOUS_WATCHERS_PER_PASS", 12)
SWEEP_ROWS = c._int_env("AUTONOMOUS_SWEEP_ROWS", 200)
TRIAGE_PER_PASS = c._int_env("AUTONOMOUS_TRIAGE_PER_PASS", 200)
# These two are a PAIR, and the pair is the point. Promoting faster than
# looking is a queue that grows for ever -- 25 against 6 added nineteen rows a
# pass on production until five thousand were waiting. They are equal by
# default so the steady state is balanced, and `QUEUE_CEILING` below is the
# safety net rather than the mechanism. Raise one without the other and the
# arithmetic comes back.
PROMOTIONS_PER_PASS = c._int_env("AUTONOMOUS_PROMOTIONS_PER_PASS", 20)
INVESTIGATIONS_PER_PASS = c._int_env("AUTONOMOUS_INVESTIGATIONS_PER_PASS", 20)
# How deep the queue of investigations ALREADY DUE may get before the engine
# stops taking on new ones.
#
# Without it the two ceilings above are a leak with an arithmetic proof: 25
# promotions a pass against 6 looks a pass adds nineteen rows to the queue
# every time, for ever. Measured on production an hour after phase 2 shipped:
# 5,151 open investigations, 4,749 of them due, the oldest waiting 72 minutes
# -- and every new one pushing that further out. The events are not lost when
# this bites; they stay NEW and are triaged on a later pass, and if the
# backlog outlives the triage window they are filtered with that as the
# reason, which is the honest end for a candidate nobody got to in six hours.
QUEUE_CEILING = c._int_env("AUTONOMOUS_QUEUE_CEILING", 400)
# Promotions HELD BACK for the best candidates, whatever the backlog.
#
# Back-pressure alone is all-or-nothing: once the queue is deep, nothing at
# all is promoted -- including a whale buying a token that opened ninety
# seconds ago. A historical backlog then blocks exactly the new work the
# engine exists for, which is the starvation section 23 of the brief names.
# So a slice of every pass is reserved for events above the priority bar, and
# only the rest is subject to the gate. Small on purpose: this is a lane for
# the few, not a way around the ceiling.
RESERVED_FOR_URGENT = c._int_env("AUTONOMOUS_RESERVED_URGENT", 5)
# What counts as urgent. The event priority scale is `pool_watcher`'s -- 0 is
# the floor and about 4 is as urgent as an event gets -- so this is the top
# of it: a whale buy, a strong cluster, a dormant wallet coming back.
URGENT_PRIORITY = float(c._int_env("AUTONOMOUS_URGENT_PRIORITY", 4))
# How many never-started investigations a pass may retire. The other half of
# the ceiling: without an expiry the backlog cannot shrink, so the ceiling
# would deadlock -- new candidates permanently blocked behind old ones nobody
# is ever going to read. Bounded per pass so a huge inherited queue is drained
# over minutes rather than in one statement nobody can see.
EXPIRE_PER_PASS = c._int_env("AUTONOMOUS_EXPIRE_PER_PASS", 60)
# How many wallets one token investigation reads. The buyers are the one
# evidence block whose cost grows with the token's popularity.
BUYERS_PER_LOOK = c._int_env("AUTONOMOUS_BUYERS_PER_LOOK", 25)

# How long one pass may spend LOOKING before it stops and comes back next
# time. A wall-clock budget rather than a count, because a count costs a
# different amount on every backend: twenty looks are 3 seconds against a
# local SQLite file and 32 seconds against Railway's networked volume, and
# the number that is safe for one is an event loop held shut for the other.
# The queue is not harmed by stopping early -- every row keeps its place and
# its clock -- so the honest control is "how long am I allowed to hold the
# loop", which is a question with one answer everywhere.
PASS_BUDGET_S = float(c._int_env("AUTONOMOUS_PASS_BUDGET_S", 10))

POLL_S = float(c._int_env("AUTONOMOUS_POLL_S", 20))
OFF_POLL_S = 60.0                   # how often a switched-off worker re-checks
ERROR_BACKOFF_S = 30.0
# A look that threw is rescheduled rather than failed: the subject did nothing
# wrong, this pass did. `investigations.schedule` clamps it at both ends.
ERROR_RETRY_S = 900
# A finding the gate has not taken yet. Long enough that a missing gate is not
# a busy loop, short enough that installing one is felt within the hour.
GATE_RETRY_S = 1800

# A candidate older than this was not seen in time to be worth anything: a pool
# that opened six hours ago is history, not a signal.
TRIAGE_MAX_AGE_S = c._int_env("AUTONOMOUS_TRIAGE_MAX_AGE_S", 6 * 3600)
# Applied ONLY to an event that carries a liquidity reading. An event with no
# reading is not a pool with no liquidity -- unknown is not zero, and filtering
# on a missing number would reject exactly the launches nothing has priced yet.
MIN_LIQUIDITY_USD = float(c._int_env("AUTONOMOUS_MIN_LIQ_USD", 1000))

# The seam to the alert gate the bot already owns. The integration sets this;
# this module never imports alerts.py, never picks a recipient and never posts.
# A sink is called with one payload and returns the gate's alert id, or
# anything falsy to say it did not go out.
ALERT_SINK = None

# What the engine has done since the process started. Counters, not a table:
# what /health needs is "is it running and is it keeping up", and a write per
# pass to answer that would be the problem.
STATE: dict = {
    "passes": 0, "last_pass_ts": None, "last_pass_ms": None, "last_pass": {},
    "errors": 0, "last_error": None, "started_at": None, "seeded": None,
    "enabled": None, "handed_off": 0, "awaiting_gate": 0,
}

# Which event type is a candidate for WHICH question. A type that is not here
# is not promoted on its own and the event says so in `filtered_why`: a buy is
# a buy, and a transfer is not even that (intel.md, "a token transfer is not a
# trade"). A new type earns a line here rather than a special case in the loop.
PROMOTES = {
    c.POOL_CREATED: c.R_NEW_POOL,
    c.LIQUIDITY_ADDED: c.R_NEW_POOL,
    c.LIQUIDITY_REMOVED: c.R_LIQUIDITY_ANOMALY,
    c.TOKEN_CREATED: c.R_NEW_DEPLOYMENT,
    c.DEPLOYMENT: c.R_NEW_DEPLOYMENT,
    c.WHALE_BUY: c.R_KNOWN_WHALE,
    c.FRESHIE_BUY: c.R_KNOWN_FRESHIE,
    c.DORMANT_REENTRY: c.R_DORMANT_REENTRY,
    c.FUNDING: c.R_UNUSUAL_FUNDING,
    c.CLUSTER_ACTIVITY: c.R_CLUSTER_FORMATION,
    c.COORDINATED_ACTIVITY: c.R_CLUSTER_FORMATION,
    c.BEHAVIOR_CHANGE: c.R_BEHAVIOR_CHANGE,
    c.SMART_MONEY_LIKE_ACTIVITY: c.R_SMART_MONEY_LIKE,
    c.OUTCOME_CHANGE: c.R_OUTCOME_CHANGE,
}

# Whose story it is. A whale buying token X is an investigation of the WALLET;
# a pool opening for X is an investigation of the TOKEN. Backwards, this opens
# one investigation per buyer and none of the thing they all bought.
WALLET_FIRST = frozenset({
    c.WHALE_BUY, c.FRESHIE_BUY, c.DORMANT_REENTRY, c.FUNDING,
    c.CLUSTER_ACTIVITY, c.COORDINATED_ACTIVITY, c.BEHAVIOR_CHANGE,
    c.SMART_MONEY_LIKE_ACTIVITY,
})

# Which module feeds each watcher kind. A kind with no runner is a registered
# watcher with nothing behind it, and health() counts it as exactly that --
# rather than the engine pretending a pass ran.
#
# Every runner has the same signature, `(watcher_row, page_size)`, and returns
# the same dict. One row, one runner, one cursor: a runner is called once for
# each due row of its kind and is scoped BY that row, so two watchers of one
# kind cannot advance each other's position.
RUNNERS = {
    # The pool watcher owns its own cursor and books its own row: one sweep
    # covers all five chains, so it is called with the page size alone.
    c.POOL: lambda w, limit: pool_watcher.sweep(limit),
    c.DEPLOYMENT_W: runners.deployments,
    c.WALLET: runners.wallet,
    c.FUNDING_W: runners.funding,
    c.TOKEN: runners.token,
    c.CLUSTER: runners.cluster,
    c.BEHAVIOR: runners.behaviour,
    c.PERFORMANCE: runners.performance,
}

# The one watcher whose runner books its own row. Everything else is booked by
# this module through `watchers.touch`, so a cursor has one writer -- and this
# set is what stops the engine writing a second, emptier cursor over the one
# the pool sweep just advanced.
SELF_BOOKING = frozenset({c.POOL})

# What a watcher with no runner is told to store. A registered kind nothing
# feeds is not ACTIVE-and-quiet: it is a gap, and `touch` moving it to
# DEGRADED on the second pass is the registry saying so out loud.
NO_RUNNER_WHY = "registered, with nothing implemented to feed it yet"

# What a verdict means for the row. The revisit CLOCK is not here: `decisions`
# returns `next_check_seconds` and `investigations.schedule` clamps it, so a
# third opinion about when to come back would be the drift this package keeps
# writing tests against.
OPEN_FOR = {
    c.MONITOR: c.WATCHING,
    c.WATCH: c.WATCHING,
    # This phase reads the store and nothing else, so INVESTIGATE means "worth
    # a provider read when there is a budget for one", not "read now".
    c.INVESTIGATE: c.EVIDENCE_FOUND,
    c.D_INSUFFICIENT: c.INSUFFICIENT_EVIDENCE,
}
TERMINAL_FOR = {
    c.IGNORE: c.COMPLETED,
    # A capability, not a failure: BNB and Robinhood can name a deployer and
    # can never read its wallet (deploy-intel.md). Looking again changes
    # nothing, so it settles rather than spinning.
    c.BLOCKED: c.COMPLETED,
}

# The market service's words, in this package's vocabulary. PARTIAL means the
# reading is current and a field is missing, which is CURRENT with a None in
# it -- `decisions` already scores a missing number as missing. Mapping it to
# anything worse would read a present pool as an unreadable one.
MARKET_STATES = {"CURRENT": c.CURRENT, "PARTIAL": c.CURRENT,
                 "STALE": c.STALE, "UNAVAILABLE": c.UNAVAILABLE}


def _now() -> int:
    return int(time.time())


def _err(e: Exception) -> str:
    """An exception as one short line, with anything key-shaped scrubbed."""
    return f"{type(e).__name__}: {redact(e)[:120]}"


# -------------------------------------------------------------- the watchers --

async def _run_watchers(m: dict, limit: int) -> None:
    """Run each due watcher once, and book its row with what it found.

    ONE ROW, ONE RUNNER, ONE CURSOR. Every watcher in the registry now has a
    runner scoped to it, and this module is the only thing that writes a
    watcher's position -- through `watchers.touch`, which also owns the health
    rule (a second consecutive failure is DEGRADED, the first pass that works
    is ACTIVE again) and recomputes `next_check` from the row's cadence, so a
    watcher stops being perpetually due the moment it has run.

    The one exception is the pool sweep, which books `pool/all` itself because
    its cursor is a position in a feed it advances row by row. Touching it
    from here as well would be two writers of one cursor.

    ASYNC FOR THE YIELDS, not for concurrency. The runners are ordinary
    functions doing ordinary reads, and on the first pass after a boot all
    eight are due at once: measured on production, 1,123 rows across eight
    sources took 17.7 seconds, and every one of those seconds was the event
    loop held shut. The webhook, the dashboard and the poller are on that
    loop. Yielding between watchers does not make the work faster, it stops
    one slow source from being an outage for everything else.
    """
    for w in watchers.due(limit=limit) or []:
        # Between watchers, not inside one: this is the coarsest yield that
        # still bounds how long anything else waits behind a single source.
        await asyncio.sleep(0)
        wid = w.get("watcher_id")
        kind = w.get("kind")
        runner = RUNNERS.get(kind)
        if runner is None:
            # Registered and unfed, which is a different thing from absent:
            # the registry declares what the engine WANTS to watch, and this
            # says out loud that nothing is behind this one yet rather than
            # leaving an ACTIVE row that looks like it is watching.
            m["no_runner"] += 1
            watchers.touch(wid, error=NO_RUNNER_WHY)
            continue
        got = dict(runner(w, SWEEP_ROWS) or {})
        m["watchers"] += 1
        m["watcher_events"] += int(got.get("emitted") or 0)
        m["watcher_rows"] += int(got.get("read") or 0)
        m["watcher_unknown"] += int(got.get("unknown") or 0)
        if got.get("error"):
            # Printed, never promoted to a verdict: Base's Blockscout refuses
            # at random (evm-chains.md), and a source having a bad minute is
            # not a finding about anything it was watching.
            m["sweeps_failed"] += 1
            print("[autonomous sweep]", kind, str(got["error"])[:160])
        if kind not in SELF_BOOKING:
            watchers.touch(wid, seen=int(got.get("emitted") or 0),
                           cursor=got.get("cursor"), error=got.get("error"))


# --------------------------------------------------------------- the triage --

def _subject(ev: dict) -> tuple[str | None, str | None]:
    """(entity_type, entity_id): the thing this event is about."""
    chain = ev.get("chain") or ""
    if (ev.get("event_type") or "") in WALLET_FIRST and ev.get("wallet"):
        return "wallet", norm_address(chain, ev["wallet"])
    for field in ("token", "contract", "pool"):
        if ev.get(field):
            # `token` and `contract` name the same subject on EVM, so both
            # settle as a token: one asset must not hold two investigations.
            return ("token" if field in ("token", "contract") else "pool",
                    norm_address(chain, ev[field]))
    if ev.get("wallet"):
        return "wallet", norm_address(chain, ev["wallet"])
    return None, None


def _triage(ev: dict, now: int) -> tuple[str | None, str | None]:
    """(reason to promote, why it was filtered) -- exactly one of the two.

    Decided on the event row alone. No stored read, no provider call and no
    query per event: this runs over everything five chains produce, so the cost
    of one lookup here is the cost of the whole feed.
    """
    chain = ev.get("chain")
    if not c.is_chain(chain):
        return None, f"{chain or 'no chain'} is not one of the five chains"
    etype = ev.get("event_type") or ""
    reason = PROMOTES.get(etype)
    if not reason:
        return None, f"no rule promotes {etype or 'an unnamed event'} on its own"
    # A sharper reason the WATCHER already established, taken only when it is
    # a reason this package knows. The watcher saw the evidence -- that this
    # deployer has shipped before, that the move was a liquidity pull -- and
    # writing it there rather than re-deriving it here keeps triage free of
    # stored reads AND keeps "why did we look at this" written exactly once,
    # which matters because it is half the label a later phase trains on.
    hint = ((ev.get("evidence") or {}) if isinstance(ev.get("evidence"), dict)
            else {}).get("reason_hint")
    if hint in c.REASONS:
        reason = hint
    ts = ev.get("ts")
    if ts and now - int(ts) > TRIAGE_MAX_AGE_S:
        return None, (f"{(now - int(ts)) // 3600}h old, past the "
                      f"{TRIAGE_MAX_AGE_S // 3600}h triage window")
    liq = ev.get("liquidity_usd")
    # Only when there IS a reading. A missing one is not a pool with no
    # liquidity, and rejecting it would throw away every launch nothing has
    # priced yet -- the ones worth seeing first.
    if liq is not None and float(liq) < MIN_LIQUIDITY_USD:
        return None, (f"liquidity ${float(liq):,.0f} is under the "
                      f"${MIN_LIQUIDITY_USD:,.0f} floor")
    if not _subject(ev)[1]:
        return None, "the event names no subject to investigate"
    return reason, None


def _triage_events(m: dict, limit: int, room: int, now: int,
                   reserved: int = 0) -> None:
    promoted = urgent = 0
    for ev in events.pending(limit) or []:
        ev_id = ev.get("id")
        try:
            reason, why = _triage(ev, now)
            if reason is None:
                events.mark_filtered(ev_id, why)
                m["filtered"] += 1
            elif promoted >= room and not (
                    urgent < reserved
                    and float(ev.get("priority") or 0) >= URGENT_PRIORITY):
                # Deferred, NOT filtered. Leaving it NEW is the honest record:
                # this pass ran out of room, which is a different sentence from
                # "we decided no", and the next pass picks it up.
                #
                # The exception is the reserved lane: an event at the top of
                # the priority scale is promoted even when the gate is shut,
                # up to `reserved` per pass. `events.pending` already orders
                # priority DESC, so the ones that reach this are the best the
                # queue has.
                m["deferred"] += 1
                continue
            else:
                kind, ident = _subject(ev)
                got = investigations.open_for(
                    kind, ident, ev.get("chain"), reason=reason,
                    trigger_event_id=ev_id,
                    priority=float(ev.get("priority") or 0)) or {}
                if got.get("id"):
                    events.mark_promoted(ev_id)
                    if promoted >= room:
                        urgent += 1
                        m["urgent_promoted"] = urgent
                    promoted += 1
                    m["promoted"] += 1
                    m["joined"] += 0 if got.get("new") else 1
                elif got.get("state") == c.NOT_APPLICABLE:
                    # The queue refused the subject itself, and its reason is
                    # better than any this module could write.
                    events.mark_filtered(ev_id, got.get("why") or
                                         "the queue would not take this subject")
                    m["filtered"] += 1
                else:
                    # The store would not take it. The event stays NEW: that is
                    # our failure, not a verdict about the event.
                    m["unstored"] += 1
            m["triaged"] += 1
        except Exception as e:                                   # noqa: BLE001
            m["errors"] += 1
            print("[autonomous triage]", ev_id, _err(e))


# ----------------------------------------------------------- cheap evidence --
#
# Stored reads only, each from the module that owns the fact, shaped into the
# blocks `decisions.assess` reads. Nothing here computes money, re-derives a
# deployer, or keeps a copy of anything: a second ledger that disagrees with
# the wallet page by a dollar is worse than no ledger at all.
#
# Every block carries the state of its own read. A source that could not be
# read is UNAVAILABLE or NOT_MEASURED and NEVER a zero -- `decisions` scores an
# unknown as unknown, but only if the caller tells it the truth about which it
# was.

@safe({"state": c.UNAVAILABLE, "why": "the market reading could not be read"})
def _market_block(chain: str, token: str) -> dict | None:
    """The newest STORED market reading. Never a fetch."""
    from services import market_state as ms
    from services import wallet_ledger as wl

    row = (wl.market_map(chain, [token]) or {}).get(token) or {}
    # `market_map` spells it `liq_usd` and `market_state` reads
    # `liquidity_usd`. One translation, here, rather than a second market
    # vocabulary living in this package.
    reading = {"ts": row.get("ts"), "price_usd": row.get("price_usd"),
               "mcap_usd": row.get("mcap_usd"),
               "liquidity_usd": row.get("liq_usd"),
               "source": row.get("source")}
    described = ms.describe(reading)
    return {"state": MARKET_STATES.get(described.get("state"), c.UNAVAILABLE),
            "as_of": reading["ts"], "source": described.get("source"),
            "why": described.get("why"),
            "price_usd": reading["price_usd"],
            "mcap_usd": reading["mcap_usd"],
            "liquidity_usd": reading["liquidity_usd"],
            # Nothing stored carries 24h volume, so it is absent rather than
            # zero: `decisions` lists it in `missing` and scores without it.
            "volume_usd": None}


@safe({"state": c.UNAVAILABLE, "why": "the deployment record could not be read"})
def _deployer_block(chain: str, token: str) -> dict | None:
    from data import deploy_store as ds

    deployer = ds.deployer_of(chain, token)
    if not deployer:
        # Never "it has no deployer". No pass has resolved one yet, which is a
        # gap in our reading and not a fact about the token.
        return {"state": c.UNKNOWN,
                "why": "no pass has resolved this token's deployer"}
    summary = ds.deployer_summary(chain, deployer) or {}
    deploys = summary.get("deploys")
    wallet = repo.get_wallet(chain, deployer) or {}
    return {
        "state": c.S_OBSERVED,
        "as_of": _now(),
        "address": deployer,
        # This token's own deployment is in the count, and a row cannot be its
        # own predecessor -- the rule `prior_deployments(before=)` enforces for
        # the same reason.
        "prior_deploys": (max(0, int(deploys) - 1) if deploys is not None
                          else None),
        "kept_deploys": summary.get("kept"),
        "first_deploy": summary.get("first_deploy"),
        # `audit/worth.py` decided this and wrote it; nothing here re-grades a
        # wallet's worth.
        "worth_usd": wallet.get("worth_usd"),
        "worth_kind": wallet.get("worth_kind"),
    }


def _category(row: dict) -> str | None:
    """The buyer's category, in the four words `decisions` knows.

    `wallet_discovery.category_of` is the owner of this judgement and it needs
    a live scan's cohorts, which a stored read does not have. So the label the
    bot ALREADY alerted under is used, and where there is none the size bands
    come from `wallet_discovery` itself rather than from a number written here.
    A wallet with neither is left uncategorised: an unlabelled buyer is an
    unknown one, not an ordinary one.
    """
    from services import wallet_discovery as wd

    labels = " ".join(str(x) for x in (row.get("alert_types") or [])).lower()
    if "whale" in labels:
        return "whale"
    if "dormant" in labels:
        return "dormant"
    if "fresh" in labels:
        return "freshie"
    worth = row.get("worth_usd")
    if worth is None:
        return None
    if worth >= wd.WHALE_USD:
        return "whale"
    if worth >= wd.RICH_USD:
        return "rich"
    return None


@safe(None)
def _buyers_block(chain: str, token: str, limit: int) -> list | None:
    """Who this token taught us about, from the observations already stored.

    A list, so a failed read cannot carry a state of its own the way the other
    blocks do -- it comes back None and is dropped, which `decisions` reads as
    "no buyers were supplied". That is NOT_MEASURED there, never a token whose
    buyers were ordinary.
    """
    from services import wallet_intel as wi

    out, seen = [], set()
    for row in wi.token_wallets(chain, token, limit=limit) or []:
        pos = row.get("position") or {}
        addr = row.get("wallet")
        seen.add(addr)
        out.append({
            "wallet": addr,
            "category": _category(row),
            # What it put in, from the positions the ledger built. None when
            # nothing priced it -- an unpriced buy is not a $0 buy.
            "usd": pos.get("cost_usd"),
            "worth_usd": row.get("worth_usd"),
            "from": "observations",
        })
    # And the buyers this bot RECORDED but never observed.
    #
    # `token_wallets` reads `wallet_observations`, which is populated when a
    # scan or an alert looked at a token -- so on a token nobody has scanned
    # it is empty, and a pool the engine found on its own is exactly that
    # token. Its buyers were in `trades` the whole time. Without this the
    # buyers block came back empty for every autonomously discovered token,
    # and buyers are the largest single contributor to interest: the engine
    # could open an investigation and could never confirm one.
    #
    # Not a second source of truth. The categories come from the same
    # `wallet_discovery` bands through `facts.category`, and `from` says which
    # record each row came out of so a reader can tell a scanned buyer from a
    # recorded one.
    for row in _traded_buyers(chain, token, limit) or []:
        if row["wallet"] in seen:
            continue
        seen.add(row["wallet"])
        out.append(row)
    return out


@safe([])
def _traded_buyers(chain: str, token: str, limit: int) -> list:
    """Buyers of one token from this bot's own trade record, newest first."""
    rows = engine_query_buyers(chain, token, limit)
    known = facts.wallets(chain, [r["wallet"] for r in rows])
    out = []
    for r in rows:
        addr = norm_address(chain, r["wallet"])
        cat = facts.category(known.get(addr) or {}, position_usd=r.get("usd"),
                             at_ts=r.get("ts"))
        out.append({
            "wallet": addr,
            "category": cat.get("category"),
            "usd": r.get("usd"),
            "worth_usd": cat.get("size_usd"),
            "worth_kind": cat.get("worth_kind"),
            "from": "trades",
        })
    return out


def engine_query_buyers(chain: str, token: str, limit: int) -> list:
    """One grouped read: what each wallet put into this token, and when."""
    return repo.engine.query(
        "SELECT wallet, SUM(usd) AS usd, MIN(ts) AS ts FROM trades "
        "WHERE chain=? AND token=? AND side='buy' GROUP BY wallet "
        "ORDER BY MIN(ts) ASC LIMIT ?",
        (chain, norm_address(chain, token), max(1, int(limit)))) or []


@safe({"state": c.UNAVAILABLE, "why": "the funding graph could not be read"})
def _funding_block(chain: str, wallet: str) -> dict | None:
    from intel import funding as fu

    first = fu.first_funder(chain, wallet)
    if not first:
        return {"state": c.NOT_MEASURED,
                "why": "no funding edge is recorded for this wallet -- funding "
                       "is written for tracked wallets and backfills only"}
    src = first.get("src")
    # An exchange is not a relationship (intel.md): money out of a CEX says
    # nothing about who a wallet knows, and counting it as a link makes every
    # customer of one exchange each other's sibling. The edge carries the
    # answer when its writer knew it; `known_services` -- the ONE list, through
    # `intel.funding` -- decides when it does not.
    flag = first.get("is_exchange")
    service = (bool(flag) if flag is not None
               else bool(src and fu.is_exchange(chain, src)))
    return {"state": c.S_OBSERVED, "as_of": _now(),
            "shared_funder": src, "is_service": service,
            "fan_out": fu.fan_out(chain, src) if src else None,
            "usd": first.get("usd"), "funded_at": first.get("ts")}


@safe(None)
def _cluster_block(chain: str, wallet: str) -> dict | None:
    from intel import relations as rel

    rows = rel.clusters_for(chain, wallet) or []
    if not rows:
        return {"state": c.NOT_MEASURED,
                "why": "no cluster has been derived that names this wallet"}
    best = rows[0]
    # `relations.py` stops at possible / likely / strong and this passes its
    # word through untouched. Restating it as a stronger one here would launder
    # a claim that module deliberately refused to make.
    return {"state": c.S_OBSERVED, "as_of": _now(),
            "level": best.get("confidence"), "size": best.get("size"),
            "kind": best.get("kind"), "clusters": len(rows)}


def _evidence(inv: dict) -> dict:
    """The cheap evidence for one investigation, in `decisions`' own shape."""
    chain = (inv.get("chain") or "").strip().lower()
    kind = (inv.get("entity_type") or "").lower()
    ident = norm_address(chain, inv.get("entity_id") or "")
    ev: dict = {"subject": {"type": kind, "id": ident, "chain": chain},
                "gathered_at": _now(), "depth": "stored"}
    if not c.is_chain(chain) or not ident:
        ev["state"] = c.NOT_APPLICABLE
        ev["why"] = "the investigation names no subject on a watched chain"
        return ev
    if kind in ("token", "pool"):
        ev["market"] = _market_block(chain, ident)
        ev["deployer"] = _deployer_block(chain, ident)
        ev["buyers"] = _buyers_block(chain, ident, BUYERS_PER_LOOK)
    elif kind == "wallet":
        ev["funding"] = _funding_block(chain, ident)
        ev["cluster"] = _cluster_block(chain, ident)
        row = repo.get_wallet(chain, ident) or {}
        # The wallet as its own buyer row, so one shape covers both subjects.
        ev["buyers"] = [{"wallet": ident, "category": _category(row),
                         "worth_usd": row.get("worth_usd"), "usd": None}]
    else:
        ev["state"] = c.NOT_APPLICABLE
        ev["why"] = f"nothing cheap is defined for a {kind or 'nameless'} subject"
    # A block that raised is None, and None is dropped rather than passed as an
    # empty dict: `decisions` reads an empty block as "nothing was supplied",
    # which is the truth, while a `{}` with a state would be a claim.
    return {k: v for k, v in ev.items() if v is not None}


# ------------------------------------------------------------ the hand-off --

# What an event TYPE means in a sentence. The verb the card prints, so a
# reader is told what happened rather than which enum matched.
_ACTION_WORDS = {
    c.WHALE_BUY: "bought", c.FRESHIE_BUY: "bought", c.DORMANT_REENTRY: "bought",
    c.BEHAVIOR_CHANGE: "traded", c.FUNDING: "was funded",
    c.CLUSTER_ACTIVITY: "is in a cluster",
    c.COORDINATED_ACTIVITY: "moved with another wallet",
    c.DEPLOYMENT: "deployed", c.TOKEN_CREATED: "was created",
    c.POOL_CREATED: "opened a pool", c.LIQUIDITY_ADDED: "gained liquidity",
    c.LIQUIDITY_REMOVED: "lost liquidity",
    c.OUTCOME_CHANGE: "moved after a signal",
}


@safe({})
def _headline(inv: dict, ev: dict, verdict: dict, market: dict,
              live: bool) -> dict:
    """The event itself, in the order a person reads it.

    Read from the event that TRIGGERED the investigation, because that is the
    thing that happened -- the evidence blocks describe the subject, which is
    a different question. One read, and only when a finding is being handed
    over, which is rare by construction.

    Every figure carries its own state. `entry_mcap` is the cap AT THE EVENT
    and `current_mcap` is the one the market block just read: printing a
    stale reading as "now" is the mixed-basis mistake the wallet page was
    fixed for, so the current cap is carried only when the reading is CURRENT.
    """
    trigger = events.get(inv.get("trigger_event_id")) or {}
    tev = trigger.get("evidence") if isinstance(trigger.get("evidence"),
                                                dict) else {}
    etype = trigger.get("event_type") or ""
    subject = ev.get("subject") or {}
    who = trigger.get("wallet") or trigger.get("deployer") or (
        subject.get("id") if subject.get("type") == "wallet" else None)
    return {
        "who": who,
        "who_is": {"category": tev.get("category") or
                                tev.get("deployer_category"),
                   "groups": tev.get("groups") or tev.get("deployer_groups"),
                   "quiet_days": tev.get("quiet_days") or
                                 tev.get("deployer_quiet_days"),
                   "worth_usd": tev.get("size_usd") or
                                tev.get("deployer_worth_usd"),
                   "worth_kind": tev.get("worth_kind") or
                                 tev.get("deployer_worth_kind"),
                   "size_basis": tev.get("size_basis")},
        "token": trigger.get("token") or (
            subject.get("id") if subject.get("type") != "wallet" else None),
        "symbol": tev.get("symbol"),
        "action": _ACTION_WORDS.get(etype, "was seen"),
        "event_type": etype,
        "amount_usd": trigger.get("usd_value"),
        "entry_mcap_usd": trigger.get("market_cap_usd"),
        "current_mcap_usd": market.get("mcap_usd") if live else None,
        "current_mcap_state": market.get("state") or c.UNAVAILABLE,
        "at": trigger.get("ts"),
        "why": verdict.get("why"),
        "reason": inv.get("reason"),
    }


def _alert_payload(inv: dict, ev: dict, verdict: dict) -> dict:
    """What the gate is handed. Facts and their states -- never a card.

    Shaped for the gate's own recorder (`data/repo.py :: record_alert`), so it
    can write the row without translating anything. The trigger figures are
    carried ONLY when the market reading is CURRENT: a performance number
    computed against a stale price looks like a measurement and is not one, and
    `record_alert` leaves them NULL for exactly that reason.
    """
    market = ev.get("market") or {}
    live = market.get("state") == c.CURRENT
    subject = ev.get("subject") or {}
    wallet = subject.get("id") if subject.get("type") == "wallet" else None
    token = None if wallet else subject.get("id")
    axes = verdict.get("axes") or {}
    return {
        # THE EVENT FIRST. A reader has to be able to see what happened before
        # any of the intelligence that explains it: who, which token, what
        # they did, how much, at what cap, and why we are saying so. This is
        # assembled here rather than in the card because `audit/render.py`
        # imports nothing from this package -- it spells a payload, it does
        # not go and find one.
        "headline": _headline(inv, ev, verdict, market, live),
        "chain": inv.get("chain"),
        "token": token,
        "wallet": wallet,
        "alert_type": f"autonomous_{(inv.get('reason') or 'finding').lower()}",
        "trigger_price": market.get("price_usd") if live else None,
        "trigger_mcap": market.get("mcap_usd") if live else None,
        "trigger_liquidity": market.get("liquidity_usd") if live else None,
        "market_state": market.get("state") or c.UNAVAILABLE,
        "wallets": ([{"wallet": wallet, "labels": [],
                      "worth_usd": (ev.get("buyers") or [{}])[0].get("worth_usd")}]
                    if wallet else []),
        "reason": inv.get("reason"),
        "why": verdict.get("why"),
        "axes": {k: (v or {}).get("value") for k, v in axes.items()},
        "data_state": verdict.get("data_state"),
        "missing": verdict.get("missing"),
        "not_proof": verdict.get("not_proof"),
        "investigation_id": inv.get("id"),
        "investigation_key": inv.get("investigation_key"),
        "evidence": ev,
        "source": "autonomous",
    }


async def _hand_off(inv: dict, ev: dict, verdict: dict):
    """Give the finding to the gate the bot already owns, and nothing else.

    No Telegram call lives here and no audience is chosen here. With no sink
    installed the verdict is recorded as DECIDED and not as sent -- the
    investigation waits, and /health counts it as awaiting the gate, because
    recording an alert nobody received would put a graded performance row
    against a card that never existed.
    """
    sink = ALERT_SINK
    if sink is None:
        STATE["awaiting_gate"] += 1
        return None, "no alert gate is installed to receive it, so nothing was sent"
    got = sink(_alert_payload(inv, ev, verdict))
    if asyncio.iscoroutine(got) or isinstance(got, asyncio.Future):
        got = await got
    if not got:
        return None, "the alert gate did not send this one"
    STATE["handed_off"] += 1
    try:
        return int(got), ""
    except (TypeError, ValueError):
        return None, ""


# ----------------------------------------------------------------- the look --

async def _look(inv: dict, m: dict) -> None:
    """One investigation, one look: gather, assess, checkpoint, act.

    The claim is taken by `investigations.claim`, which is atomic: a second
    worker reading the same due page finds the row already taken and moves on.
    """
    inv_id = inv.get("id")
    if not investigations.claim(inv_id):
        m["contended"] += 1
        return
    # A claimed row that throws before it is scheduled comes back DUE on
    # every pass, forever. Measured on production: six investigations looked
    # at ~once a second for three minutes, because the claim was taken and no
    # path put a clock back on the row. A failed look is still a look: it gets
    # a backoff and a recorded error, never another turn immediately.
    try:
        ev = _evidence(inv)
        verdict = decisions.assess(ev)
    except Exception as e:                                   # noqa: BLE001
        m["errors"] += 1
        investigations.schedule(inv_id, ERROR_RETRY_S, _err(e))
        investigations.settle(inv_id, c.WATCHING, decision=c.D_INSUFFICIENT,
                              why=f"the look failed: {_err(e)}")
        return
    decision = verdict.get("decision")
    why = verdict.get("why") or ""
    seconds = verdict.get("next_check_seconds")
    m["decisions"][decision] = m["decisions"].get(decision, 0) + 1

    investigations.merge_evidence(inv_id, ev)
    investigations.checkpoint(
        inv_id, investigations.OBSERVATION, f"{decision}: {why}"[:300],
        snapshot={"evidence": ev, "decision": decision,
                  "axes": {k: (v or {}).get("value")
                           for k, v in (verdict.get("axes") or {}).items()},
                  "data_state": verdict.get("data_state")})

    if decision == c.ALERT:
        if inv.get("alert_id"):
            # Already handed over once. Saying it again is the notification
            # every ninety seconds about a thing that has not changed.
            investigations.settle(inv_id, c.ALERTED, decision=decision, why=why)
            return
        alert_id, note = await _hand_off(inv, ev, verdict)
        said = f"{why} -- {note}" if note else why
        if alert_id:
            investigations.settle(inv_id, c.ALERTED, decision=decision,
                                  why=said, alert_id=alert_id)
            m["handed_off"] += 1
        else:
            # Scheduled FIRST, then settled: `settle` leaves `next_check_at`
            # alone for a state that is still open, so this ends as CONFIRMED
            # with a clock on it rather than as a row that is due every pass.
            investigations.schedule(inv_id, GATE_RETRY_S, note or why)
            investigations.settle(inv_id, c.CONFIRMED, decision=decision,
                                  why=said)
            m["awaiting_gate"] += 1
        return

    if seconds is not None:
        investigations.schedule(inv_id, int(seconds), why)
        investigations.settle(inv_id, OPEN_FOR.get(decision, c.WATCHING),
                              decision=decision, why=why)
        m["rescheduled"] += 1
        return

    investigations.settle(inv_id, TERMINAL_FOR.get(decision, c.COMPLETED),
                          decision=decision, why=why)
    m["settled"] += 1


# ----------------------------------------------------------------- the pass --

def _cap(budget: dict | None, key: str, default: int) -> int:
    try:
        return max(0, int((budget or {}).get(key, default)))
    except (TypeError, ValueError):
        return default


async def pass_once(budget: dict | None = None) -> dict:
    """One bounded pass. Returns what it did, and never raises out of a row.

    `budget` overrides the per-pass ceilings by name: {"watchers": 2,
    "events": 50, "investigations": 1}. Each step is wrapped on its own, so a
    watcher that throws does not cost the triage its turn and one unreadable
    row does not stop the queue.
    """
    if not c.engine_enabled():
        # Off is a state, not a failure: nothing is read and nothing is
        # written, which is what makes the switch worth having.
        STATE["enabled"] = False
        return {"state": "OFF", "why": "AUTONOMOUS_ENGINE is switched off"}
    STATE["enabled"] = True
    if STATE["started_at"] is None:
        STATE["started_at"] = _now()
    t0 = time.perf_counter()
    now = _now()
    m: dict = {"state": "RAN", "watchers": 0, "watcher_events": 0,
               "watcher_rows": 0, "watcher_unknown": 0, "sweeps_failed": 0,
               "no_runner": 0,
               "triaged": 0, "promoted": 0, "joined": 0, "filtered": 0,
               "deferred": 0, "unstored": 0, "queue_due": 0,
               "backpressure": 0, "reserved": 0, "urgent_promoted": 0,
               "expired": 0, "looks": 0, "out_of_time": 0,
               "contended": 0,
               "rescheduled": 0, "settled": 0, "handed_off": 0,
               "awaiting_gate": 0, "decisions": {}, "errors": 0}

    # One cache for the whole pass, cleared before anything reads. Seven
    # watchers over five chains ask the same few questions about the same
    # wallets, and section 25 asks for exactly one answer per pass rather than
    # one per asker. Cleared rather than expired, so nothing here can answer
    # with a fact from a minute ago.
    facts.new_pass()

    if STATE["seeded"] is None:
        # Once per process. `seed_defaults` is an upsert that leaves running
        # state alone, so this re-declares the same watchers on every boot
        # without rewinding any of them.
        try:
            STATE["seeded"] = watchers.seed_defaults()
        except Exception as e:                                   # noqa: BLE001
            m["errors"] += 1
            print("[autonomous seed]", _err(e))

    try:
        await _run_watchers(m, _cap(budget, "watchers", WATCHERS_PER_PASS))
    except Exception as e:                                       # noqa: BLE001
        m["errors"] += 1
        print("[autonomous watchers]", _err(e))

    # Retire what nobody got to before deciding how much new work to take
    # on, so a pass that clears space can use it in the same pass.
    try:
        m["expired"] = investigations.expire(TRIAGE_MAX_AGE_S,
                                             EXPIRE_PER_PASS, now)
    except Exception as e:                                       # noqa: BLE001
        m["errors"] += 1
        print("[autonomous expire]", _err(e))

    try:
        # Room is what the queue can actually absorb, not a fixed number. An
        # engine that keeps promoting while it is already behind is not being
        # thorough, it is building a backlog it will never read.
        room = _cap(budget, "promotions", PROMOTIONS_PER_PASS)
        try:
            behind = int((investigations.metrics() or {}).get("due_now") or 0)
        except Exception:                                        # noqa: BLE001
            behind = 0
        m["queue_due"] = behind
        gated = max(0, min(room, QUEUE_CEILING - behind))
        # How many promotions the gate WITHHELD, not how deep the queue is.
        # Reporting the queue depth here meant `backpressure: 0` covered both
        # "the gate did not apply" and "the gate applied to an empty queue",
        # which are different states and the first is the common one.
        m["backpressure"] = max(0, room - gated)
        # The reserved lane, and only when the gate actually bit. Even with
        # the gate fully shut the best few candidates get through -- a backlog
        # of old rows must never be the reason a whale buying a
        # ninety-second-old pool is ignored -- but when nothing is being held
        # back there is nothing to make an exception to, and opening the lane
        # anyway would push a pass past the promotion ceiling it shares with
        # the look rate.
        m["reserved"] = RESERVED_FOR_URGENT if gated < room else 0
        _triage_events(m, _cap(budget, "events", TRIAGE_PER_PASS), gated, now,
                       reserved=m["reserved"])
    except Exception as e:                                       # noqa: BLE001
        m["errors"] += 1
        print("[autonomous triage]", _err(e))

    try:
        due = investigations.due(
            limit=_cap(budget, "investigations", INVESTIGATIONS_PER_PASS))
    except Exception as e:                                       # noqa: BLE001
        m["errors"] += 1
        print("[autonomous queue]", _err(e))
        due = []
    for inv in due or []:
        if time.perf_counter() - t0 > PASS_BUDGET_S:
            # Out of time, not out of work. The rest of the page keeps its
            # place in the queue and its own clock; stopping here is what
            # keeps one slow backend from turning a background engine into a
            # stall for the webhook that shares this loop.
            m["out_of_time"] = len(due) - m["looks"]
            break
        try:
            await _look(inv, m)
            m["looks"] += 1
        except asyncio.CancelledError:
            raise
        except Exception as e:                                   # noqa: BLE001
            m["errors"] += 1
            print("[autonomous look]", inv.get("id"), _err(e))
            # The subject did nothing wrong; this pass did. Rescheduled rather
            # than failed, so one bad read does not retire an investigation.
            investigations.schedule(inv.get("id"), ERROR_RETRY_S,
                                    f"the look failed: {_err(e)}")
        # The pass holds the event loop while it runs, and the webhook and the
        # dashboard share it, so each look yields.
        await asyncio.sleep(0)

    m["ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
    STATE["passes"] += 1
    STATE["last_pass_ts"] = _now()
    STATE["last_pass_ms"] = m["ms"]
    STATE["last_pass"] = m
    STATE["errors"] += m["errors"]
    return m


async def worker(stop: asyncio.Event | None = None,
                 poll: float = POLL_S) -> None:
    """The long-lived loop. It idles, it backs off, and it never raises.

    The off switch is checked EVERY iteration rather than at startup, so the
    subsystem can be stopped on a live process by setting AUTONOMOUS_ENGINE=0
    -- a redeploy to switch something off is a redeploy nobody does in the
    minute they need it.
    """
    while not (stop and stop.is_set()):
        if not c.engine_enabled():
            if STATE["enabled"] is not False:
                print("[autonomous] engine off (AUTONOMOUS_ENGINE)")
            STATE["enabled"] = False
            await asyncio.sleep(OFF_POLL_S)
            continue
        try:
            m = await pass_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:                                   # noqa: BLE001
            STATE["errors"] += 1
            STATE["last_error"] = _err(e)
            print("[autonomous]", STATE["last_error"])
            await asyncio.sleep(ERROR_BACKOFF_S)
            continue
        # NEW input only. `looks` is steady-state work over rows that are
        # already queued and already carry their own next_check, so counting
        # it here made every pass "busy" and pinned the loop at one pass a
        # second -- a hot loop the 20s poll exists to prevent. A launch burst
        # arrives as watcher_events or promoted, which is what deserves the
        # immediate second pass.
        busy = (m.get("promoted") or m.get("watcher_events"))
        if busy:
            print(f"[autonomous] events {m['watcher_events']} "
                  f"promoted {m['promoted']} filtered {m['filtered']} "
                  f"looked {m['looks']} in {m['ms']}ms")
        # A busy pass comes straight back: a launch burst is the moment the
        # queue must drain, and waiting a full poll through one would let the
        # triage window close on the events that matter most.
        await asyncio.sleep(1.0 if busy else poll)


# --------------------------------------------------------------- the report --

@safe({"state": c.UNAVAILABLE,
       "why": "the engine's own health could not be read"})
def health() -> dict:
    """What /health and the dashboard say about this subsystem.

    Counts and states, never an address and never a key. Each figure comes from
    the module that owns it -- the queue's lateness from `investigations`, the
    event counts from `events` -- so this page cannot disagree with the tables
    it describes. It reads while the engine is switched off, because this is a
    person asking what the backlog looks like rather than the engine acting on
    its own.
    """
    status: dict = {}
    for w in watchers.all() or []:
        state = w.get("status") or c.UNKNOWN
        status[state] = status.get(state, 0) + 1
    return {
        "enabled": c.engine_enabled(),
        "passes": STATE["passes"],
        "last_pass_ts": STATE["last_pass_ts"],
        "last_pass_ms": STATE["last_pass_ms"],
        "last_pass": STATE["last_pass"],
        "errors": STATE["errors"],
        "last_error": STATE["last_error"],
        "started_at": STATE["started_at"],
        "watchers_seeded": STATE["seeded"],
        # Said plainly, because "decided ALERT" and "sent" are different
        # sentences and this is the one that says which happened.
        "alert_gate": "installed" if ALERT_SINK is not None else "not installed",
        "handed_off": STATE["handed_off"],
        "awaiting_gate": STATE["awaiting_gate"],
        "watchers": status,
        "events": events.counts(24),
        "queue": investigations.metrics(),
    }
