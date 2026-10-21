"""What happens to a token watch while nobody is looking.

Specification sections 9 and 18. This is the half of the loop that makes
"runs without constant manual scanning" true: every open watch is
reconsidered on a schedule, and each pass either extends it with a reason,
moves it to a milestone, or archives it with an outcome.

THE BOUNDED-COST RULE, which shapes everything here. Section 18 says a
bounded evaluation using stored data first, and section 73 puts existing
canonical data ahead of any provider call. So a pass:

  * reads the watch and its participation rows -- free, they are ours;
  * asks the market layer ONLY for watches that can act on the answer;
  * and never asks about a watch it is about to archive for being quiet.

An evaluation that costs a provider call per watch would make the watchlist
a bill rather than an asset.

WHAT IT WILL NOT DO. It does not extend forever. Section 9 is explicit --
"do not repeatedly extend forever without a reason" -- so every extension
names its cause and `EXTEND_CAP` bounds how many times a watch may be kept
alive by activity alone. Past the cap only a milestone keeps it open,
because a token that has been interesting for a week without moving is a
different thing from one that just moved.
"""
from __future__ import annotations

import inspect
import time

from data import universe as U

#: How long an extension buys. Shorter than the first watch: by the time a
#: watch is being extended the token is known, so the question is "still?"
#: rather than "at all?", and that is a cheaper question asked more often.
EXTEND_SECONDS = 12 * 3600

#: How many activity-driven extensions a watch may have before only a
#: milestone can keep it open.
EXTEND_CAP = 6

#: Activity newer than this counts as "something is still happening".
RECENT_ACTIVITY = 6 * 3600

#: A milestone buys a longer extension than mere activity, because a token
#: that has doubled is worth following past the next quiet afternoon.
MILESTONE_SECONDS = 48 * 3600

#: The outcome of a hand-added watch archived because its room watch ended
#: (and it reached no milestone): not "quiet", which would be a claim about
#: the market nobody read.
MANUAL_ENDED = "ROOM_WATCH_ENDED"


def _now() -> int:
    return int(time.time())


async def evaluate_due(market_for=None, limit: int = 100,
                       now: int | None = None) -> dict:
    """Reconsider every watch whose time is up.

    `market_for` is injected rather than imported so this module can be
    exercised without a provider and so the caller keeps control of the cost
    -- the same hook arrangement `audit/` uses to reach services.

    Returns counts, never None, so "the pass ran and did nothing" and "the
    pass did not run" stay different answers.
    """
    t = int(now or _now())
    out = {"looked": 0, "extended": 0, "archived": 0, "milestones": 0,
           "market_reads": 0, "errors": 0, "manual_ended": 0}
    for w in U.due_watches(now=t, limit=limit) or []:
        out["looked"] += 1
        try:
            await _evaluate_one(w, market_for, t, out)
        except Exception as e:                               # noqa: BLE001
            out["errors"] += 1
            print("[watch eval]", type(e).__name__, str(e)[:120])
    return out


def market_numbers(reading: dict | None) -> tuple:
    """(market cap, liquidity, 24h volume) from a `market_for` reading.

    THE KEYS `market_for` ACTUALLY RETURNS. This read `mcap` and
    `liquidity`, which no index here produces -- DexScreener, Jupiter and
    GeckoTerminal all answer `marketCap` and `liquidityUsd` -- so every
    reading in production was None, `update_market` never ran, no watch
    ever reached a milestone, `peak_mc` stayed at the opening cap, and the
    probation sample built on it was empty. The test stubbed the same
    wrong keys, which is "when a test seeds a value, check the writer
    produces it" arriving through a fixture again.

    Market cap first and FDV only in its absence -- the order every other
    reader uses, so two screens cannot value one token differently.
    """
    r = reading or {}

    def num(v, *, positive=False):
        try:
            f = float(v)
        except (TypeError, ValueError):
            return None              # missing or unreadable: unknown, not 0
        if f < 0 or (positive and f == 0):
            return None
        return f

    # A cap of 0 is no cap: an index that could not value the token.
    mc = num(r.get("marketCap"), positive=True)
    if mc is None:
        mc = num(r.get("fdv"), positive=True)
    return mc, num(r.get("liquidityUsd")), num(r.get("volume24h"))


async def _evaluate_one(w: dict, market_for, t: int, out: dict) -> None:
    wid = int(w["id"])
    chain, token = w.get("chain"), w.get("token")
    last = w.get("last_activity_ts") or w.get("started_at") or 0
    wallets = w.get("tracked_wallets") or 0
    active = (t - last) <= RECENT_ACTIVITY

    # THE CHEAP DECISION FIRST. A watch nobody has touched, with no tracked
    # wallet on it and no milestone, is archived WITHOUT a market read: the
    # answer cannot change what happens to it, and paying a provider to
    # confirm that a quiet token is quiet is the exact cost this design
    # exists to refuse.
    if not active and not wallets and not w.get("milestone"):
        U.archive_watch(wid, "ARCHIVED_QUIET",
                        "no tracked wallet and no activity in the window")
        out["archived"] += 1
        return

    # A HAND-ADDED WATCH ENDS WITH ITS ROOM'S (`watch_service.manual_ended`).
    # "Activity in the window" was the watch's own start, so a 1h dashboard
    # watch's MANUAL_WATCH row was extended 12h past the room watch that
    # opened it and listed as a watch all that time. Archived here, before
    # any market read: nothing it could answer would keep it. A failed
    # check is not a finding -- the watch is then judged as before.
    try:
        from services import watch_service as _ws
        ended = _ws.manual_ended(w)
    except Exception as e:                                   # noqa: BLE001
        print("[watch eval] seat check failed", type(e).__name__, str(e)[:90])
        ended = False
    if ended:
        outcome = ("WINNER" if w.get("milestone") in ("10x", "20x") else
                   "FADED" if w.get("milestone") else MANUAL_ENDED)
        U.archive_watch(wid, outcome,
                        "its room watch ended; a hand-added watch is not "
                        "extended past it")
        out["archived"] += 1
        out["manual_ended"] = out.get("manual_ended", 0) + 1
        return

    reading = {}
    if market_for is not None:
        try:
            # Awaited when it is a coroutine function. `audit.market.market_for`
            # is async and takes an httpx client, and a test passes a plain
            # function -- supporting both keeps the cost logic in ONE place
            # instead of forking it per caller.
            reading = market_for(chain, token)
            if inspect.isawaitable(reading):
                reading = await reading
            reading = reading or {}
            out["market_reads"] += 1
        except Exception:                                    # noqa: BLE001
            # A failed read is not a finding. The watch keeps its stored
            # numbers and is judged on activity alone this pass, rather than
            # being archived because a provider was down.
            reading = {}

    moved = {}
    mc, liq, vol = market_numbers(reading)
    if mc is not None:
        # `holders` IS NOT PASSED, and that is the honest version of
        # what was already happening: `audit/market` carries no holder
        # count -- no index this bot reads reports one -- so
        # `reading.get("holders")` has always been None, and this line
        # looked like the sweep kept holder counts fresh while writing
        # nothing. A holder list costs a read per token, which is the
        # spray the funnel exists to prevent; it comes from a SCAN, and
        # the dashboard offers one where the column is empty.
        moved = U.update_market(wid, mc=mc, liquidity=liq,
                                volume_24h=vol) or {}
        if moved.get("new_milestone"):
            out["milestones"] += 1

    if moved.get("new_milestone"):
        U.extend_watch(wid, MILESTONE_SECONDS,
                       f"milestone {moved['new_milestone']}")
        out["extended"] += 1
        return

    if active and (w.get("extended_count") or 0) < EXTEND_CAP:
        U.extend_watch(wid, EXTEND_SECONDS,
                       f"{wallets} tracked wallet(s), activity in the window")
        out["extended"] += 1
        return

    # Out of extensions, or quiet. Either way it ends -- with the outcome it
    # earned, which is what makes the archive searchable later.
    outcome = "WINNER" if w.get("milestone") in ("10x", "20x") else (
        "FADED" if w.get("milestone") else "ARCHIVED_QUIET")
    why = ("extension cap reached" if (w.get("extended_count") or 0)
           >= EXTEND_CAP else "no activity in the window")
    U.archive_watch(wid, outcome, why)
    out["archived"] += 1


def evaluate_probation(now: int | None = None, limit: int = 50) -> dict:
    """Section 20: decide about wallets whose seven days are up.

    THE TWO RULES THAT MAKE THIS HONEST, both from the specification and
    both easy to get backwards:

        One loss is never enough.
        One 100x win is never automatically enough.

    So a decision needs a SAMPLE, and a wallet without one stays on
    probation rather than being promoted or retired on a coin flip. That is
    not indecision -- "we do not know yet" is the correct answer to a
    question with four data points, and recording it keeps the wallet being
    observed, which is the only way the sample ever grows.
    """
    t = int(now or _now())
    out = {"looked": 0, "promoted": 0, "retired": 0, "held": 0,
           "dormant_kept": 0, "decisions": []}
    due = U.due_probation(now=t, limit=limit) or []
    # Who among them is dormant, in one read per chain rather than per
    # wallet. A failed read is an EMPTY answer here, and that is safe only
    # because the guard below also refuses retirement on an inadequate
    # sample -- it is not a finding that nobody is dormant.
    dormant: dict = {}
    by_chain: dict = {}
    for w in due:
        by_chain.setdefault(w.get("chain"), []).append(w.get("address"))
    for ch, addrs in by_chain.items():
        try:
            from data import registry as _reg
            for a, why in (_reg.known_dormant(ch, addrs) or {}).items():
                dormant[(ch, a)] = why
        except Exception as e:                               # noqa: BLE001
            print("[probation] dormancy unreadable", type(e).__name__)
    for w in due:
        out["looked"] += 1
        chain, addr = w.get("chain"), w.get("address")
        m = U.metrics(chain, addr, "all") or {}
        sample = int(m.get("sample") or 0)
        winners = int(m.get("winning_tokens") or 0)
        hits = int(m.get("hits_2x") or 0)

        if sample < MIN_SAMPLE:
            # Held, and the clock restarts, so this is not re-asked daily.
            U.set_wallet_status(
                chain, addr, U.PROBATION,
                why=f"insufficient sample ({sample} < {MIN_SAMPLE})",
                evidence={"sample": sample})
            out["held"] += 1
            continue

        # MULTIPLE INDEPENDENT winners, not one big one. A single 100x is a
        # story; two separate winners are evidence.
        if winners >= MIN_WINNERS and hits >= MIN_HITS:
            why = f"{winners} independent winners over {sample} trades"
            ev = {"sample": sample, "winners": winners, "hits_2x": hits,
                  "win_rate": m.get("win_rate")}
            U.set_wallet_status(chain, addr, U.PROMOTED, why=why, evidence=ev)
            out["promoted"] += 1
            out["decisions"].append({"chain": chain, "address": addr,
                                     "to_status": U.PROMOTED, "why": why,
                                     "evidence": ev})
        elif winners == 0 and (chain, addr) in dormant:
            # SPEC SECTION 21: DORMANT WALLETS ARE PERMANENT. Good or bad
            # they stay, classified -- a dormant wallet with no winner is
            # still the population the product exists to study, and a
            # retired one stops being streamed, so its next waking would be
            # missed. Held on probation with the reason written down, never
            # RETIRED, never deleted.
            U.set_wallet_status(
                chain, addr, U.PROBATION,
                why=(f"dormant wallet kept: no winner in {sample} trades, "
                     f"but dormant wallets are never retired "
                     f"({dormant[(chain, addr)]})"),
                evidence={"sample": sample, "winners": 0, "dormant": True,
                          "dormant_why": dormant[(chain, addr)]})
            out["dormant_kept"] += 1
            out["held"] += 1
        elif winners == 0 and sample < MIN_RETIRE_SAMPLE:
            # Retiring stops the stream, so it needs more behind it than
            # holding does. Now that winners are measured from each wallet's
            # own entry, samples are non-zero for the first time; a
            # threshold sized for promotion would retire wallets on eight
            # unlucky trades.
            U.set_wallet_status(
                chain, addr, U.PROBATION,
                why=(f"no winner in {sample} trades -- under the "
                     f"{MIN_RETIRE_SAMPLE} a retirement needs"),
                evidence={"sample": sample, "winners": 0})
            out["held"] += 1
        elif winners == 0:
            why = f"no winner in {sample} trades"
            ev = {"sample": sample, "win_rate": m.get("win_rate")}
            U.set_wallet_status(chain, addr, U.RETIRED, why=why, evidence=ev)
            out["retired"] += 1
            out["decisions"].append({"chain": chain, "address": addr,
                                     "to_status": U.RETIRED, "why": why,
                                     "evidence": ev})
        else:
            U.set_wallet_status(
                chain, addr, U.PROBATION,
                why=f"{winners} winner(s) over {sample} trades -- not yet",
                evidence={"sample": sample, "winners": winners})
            out["held"] += 1
    return out


#: A decision needs this many observed trades behind it. Below it the honest
#: answer is "not yet", and section 20 says so outright.
MIN_SAMPLE = 8
#: Retirement needs this many. More than a promotion: a promoted wallet that
#: was a fluke costs some noise, a retired one that was not costs every
#: alert it would have produced. Never applies to a dormant wallet, which
#: is not retired at any sample (section 21).
MIN_RETIRE_SAMPLE = 12
#: Independent winning tokens, not one winner counted twice.
MIN_WINNERS = 2
#: And at least this many 2x-or-better outcomes, so "winner" is not one
#: token that drifted up a few percent.
MIN_HITS = 2
