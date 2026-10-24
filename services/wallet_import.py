"""Finding new wallets: winner archaeology, the candidate inbox, adoption.

Specification sections 21 (winner archaeology) and 22 (discovery). The
paste-box import (section 5: `import_wallets` and its parser) and the
promotion rule (section 23: `promote_ready`) had no production caller and
were deleted on the 2026-10-09 brief. A candidate becomes a tracked wallet
only when a person presses Track (`track` below).
"""
from __future__ import annotations

import time

from data import engine, universe as U
from data.models import norm_address
from services import wallet_quality as _wq

#: Section 21: how deep archaeology digs. "First 20-50 buyers where data
#: allows" -- the cap is the point, because an unbounded dig on a token with
#: forty thousand holders is a provider bill, not a finding.
FIRST_N = 50

#: Section 22: an early buyer is worth proposing once it was early in this
#: many winners -- somebody was always going to be first once.
MIN_WINNER_APPEARANCES = 2


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------ archaeology --

def excavate(chain: str, token: str, limit: int = FIRST_N) -> dict:
    """Section 21: who got into this winner first.

    FROM STORED TRADES ONLY. "Prefer existing historical data" is the
    instruction, and it is also the only version of this that is affordable:
    the product already holds every trade it has ever seen, and reading them
    costs one query. A provider sweep for the first fifty buyers of every
    10x would be the single most expensive feature in the system.

    The consequence is stated rather than hidden: `source` is `trades` and
    `coverage` says how many buyers this actually found. "The first twenty
    buyers" from our own trade table and the same phrase from a full chain
    read are different claims, and only one of them is being made.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    rows = engine.query(
        "SELECT wallet, MIN(ts) AS ts, SUM(COALESCE(usd,0)) AS usd "
        "FROM trades WHERE chain=? AND token=? AND LOWER(side)='buy' "
        "GROUP BY wallet ORDER BY MIN(ts) LIMIT ?",
        (ch, tok, max(1, min(int(limit), 200)))) or []
    w = U.get_watch(ch, tok) or {}
    buyers = [{"wallet": r["wallet"], "ts": r.get("ts"),
               "usd": r.get("usd"), "mc": w.get("first_mc"),
               "rank": i, "source": "trades"}
              for i, r in enumerate(rows, start=1)]
    n = U.record_buyers(ch, tok, buyers)
    return {"found": n, "requested": limit, "source": "trades",
            "complete": n >= limit}


# ---------------------------------------------------- winner excavation --
#
# THE LOOP'S GROWTH STEP, which existed and was never called. `excavate`
# and `propose_from_winners` had no caller outside the tests, so a token
# that went 10x produced no candidate wallet -- the step the objective names
# as how the wallet universe "grows by itself".

#: The source a wallet found this way carries, everywhere it is recorded.
SOURCE = "WINNER_EXCAVATION"
#: A winner, for this purpose: a confirmed 5x or better, on a pool deep
#: enough that "5x" is not a dust pool doubling twice.
EXCAVATE_MILESTONES = ("5x", "10x", "20x")
EXCAVATE_MIN_LIQ_USD = 25_000.0
EXCAVATE_MIN_MC_USD = 100_000.0
#: The walk's signature budget: calls of 1,000 looking for the launch. The
#: parse pages are the top-traders walk's own (`top_traders.walk_budget`:
#: the newest 600 and the earliest 400 transactions; 900 + 600 above a
#: verified $50M cap), because ONE walk now answers both questions -- who
#: bought first, and who made the most (owner, 2026-10-14: "I need more
#: wallets"). 30 + 6 + 4 = 40 Helius calls at most (45 on the large pool),
#: against 31 for the launch alone plus 20 for a separate traders walk.
#:
#: THE BAR STAYS AT 5x. There is no 3x milestone (`token_watches.milestone`
#: is 2x | 5x | 10x | 20x), so lowering it means 2x -- every watch that
#: doubled once -- and on 2026-10-14 production's Helius counter read 2,749
#: calls, all 2,749 rate-limited, on the key the webhooks share (40
#: background pages an hour = ~1,920 history calls a day). A winner walk is
#: NOT counted in that allowance (like a /scan's walk), so a wider bar would
#: be pure extra load on a key already refusing every call.
EXCAVATE_SIG_CALLS = 30
#: The LAUNCH-ONLY walk's parse pages: the earliest 100 transactions. A
#: winner whose top traders are already recorded -- by an earlier winner
#: walk of the same token (a retry), or by any walk of it in the last
#: `top_traders.REUSE_SECONDS` at the same or a wider pool -- walks only to
#: its launch: <= 30 + 1 = 31 Helius calls (~130 credits), never the full
#: 40-call walk again (the "more wallets" review).
EXCAVATE_LAUNCH_PAGES = 1
#: Seconds between consecutive Helius calls, so a walk runs at no more than
#: 2 a second on the free key's 10 that the wallet webhooks also use.
EXCAVATE_PAUSE_S = 0.5
#: A walk that failed or was refused is tried again after this, never sooner.
EXCAVATE_RETRY_S = 6 * 3600
#: Digs per winner, then GAVE_UP with the reason (`token_watches.
#: excavation_attempts` / `excavation_why`). Uncapped, a winner the key kept
#: refusing was walked every 6h for ever (the "more wallets" review).
#:
#: THE WORST CASE, said: ONE winner per 10-minute pass is 144 walks a day,
#: each up to 40 logical Helius calls (45 at the 100 pool; 31 for a
#: launch-only retry) -- 6,480 a day at the very most -- and each logical
#: call may be up to 6 HTTP requests when the client retries its own 429s.
#: The cap bounds what one winner costs (4 digs: <= 45 + 3 x 45 if every
#: walk is refused before ranking, <= 45 + 3 x 31 once its traders are
#: recorded); the pass bounds the day. A walk is awaited inline on the
#: wallet-alpha loop and holds the one walk slot while it runs.
EXCAVATE_MAX_ATTEMPTS = 4
GAVE_UP = "GAVE_UP"
#: Winners dug per pass, serially: one walk is ~25s at the pause above.
EXCAVATE_PER_PASS = 1
#: Outcomes that are final for a winner: one excavation per token.
DONE = ("OK", "PARTIAL", "UNSUPPORTED", GAVE_UP)
#: SOLANA outcomes where the launch walk actually ran: what "excavated"
#: counts. An EVM PARTIAL is a read of the bot's own stored trades, not a
#: launch walk, and /health counts it apart (`today_counts`).
EXCAVATED = ("OK", "PARTIAL")

_LAST: dict = {}


def last_pass() -> dict:
    """What the last excavation pass did, for /health -- with `today`, the
    day's counts as the pass last read them from the store."""
    return dict(_LAST)


def today_counts(now: int | None = None) -> dict:
    """Today's (UTC) growth from winners, from the store. Counts only; a
    failed read is None with its why -- never zeros.

    * `winners_excavated`: SOLANA winners whose launch walk ran today
      (`token_watches.excavated_at`, outcomes OK / PARTIAL). An EVM
      PARTIAL is a read of the bot's own stored trades, not a launch walk:
      `evm_from_stored_trades`, beside it, never inside it (the review).
    * `traders_from_winners` / `traders_queued`: the (token, wallet) pairs
      ranked and recorded as plays, and put in the backfill's scan line, by
      today's winner walks -- ONE walk per winner, its newest finished one,
      so a winner walked twice is never counted twice. Not a claim that
      each wallet is new to RayTrack (a known wallet's play is updated)."""
    t = int(now or _now())
    day0 = t - t % 86400
    try:
        from services.top_traders_queue import WINNER
        sol: dict = {}
        evm: dict = {}
        for r in engine.query(
                "SELECT chain, excavation, COUNT(*) AS n FROM token_watches "
                "WHERE excavated_at >= ? GROUP BY chain, excavation",
                (day0,)) or []:
            side = sol if r["chain"] == "solana" else evm
            k = str(r["excavation"])
            side[k] = side.get(k, 0) + int(r["n"])
        walks = engine.one(
            "SELECT COUNT(*) AS n, SUM(qualified) AS traders, "
            "SUM(enriched) AS queued FROM discovery_runs WHERE id IN ("
            "SELECT MAX(id) FROM discovery_runs WHERE source='TOPTRADERS' "
            "AND status='done' AND started_at >= ? AND "
            "CAST(token_context AS TEXT) LIKE ? GROUP BY chain, token)",
            (day0, f'%"{WINNER}"%')) or {}
    except Exception as e:                                   # noqa: BLE001
        return {"day_start": day0, "winners_excavated": None,
                "why": f"could not be read ({type(e).__name__})"}
    return {"day_start": day0,
            "winners_excavated": sum(sol.get(s, 0) for s in EXCAVATED),
            "by_state": sol,
            "evm_from_stored_trades": evm.get("PARTIAL", 0),
            "evm_by_state": evm,
            "winner_walks": int(walks.get("n") or 0),
            "traders_from_winners": int(walks.get("traders") or 0),
            "traders_queued": int(walks.get("queued") or 0)}


def due_winners(limit: int = EXCAVATE_PER_PASS,
                now: int | None = None) -> list[dict]:
    """Winners whose first buyers have not been dug for, newest first."""
    t = int(now or _now())
    ms = ",".join("?" for _ in EXCAVATE_MILESTONES)
    done = ",".join("?" for _ in DONE)
    try:
        return engine.query(
            f"SELECT id, chain, token, milestone, latest_mc, peak_mc, "
            f"current_liquidity, excavation, excavation_attempts "
            f"FROM token_watches "
            f"WHERE milestone IN ({ms}) "
            f"AND COALESCE(current_liquidity, 0) >= ? "
            f"AND COALESCE(latest_mc, peak_mc, 0) >= ? "
            f"AND (excavation IS NULL OR (excavation NOT IN ({done}) "
            f"     AND COALESCE(excavated_at, 0) < ?)) "
            f"ORDER BY COALESCE(milestone_at, 0) DESC LIMIT ?",
            (*EXCAVATE_MILESTONES, EXCAVATE_MIN_LIQ_USD, EXCAVATE_MIN_MC_USD,
             *DONE, t - EXCAVATE_RETRY_S, int(limit))) or []
    except Exception as e:                                   # noqa: BLE001
        print("[excavation] due read failed", type(e).__name__, str(e)[:90])
        return []


async def _winner_pool(chain: str, token: str, market_for) -> dict:
    """The winner walk's pool, by the top-traders rule (`top_traders.
    pool_for`: 30, or 100 above a VERIFIED current $50M cap), from ONE read
    of the caller's `market_for` -- the wallet-alpha loop's full chain
    (DexScreener -> Jupiter -> GeckoTerminal, never Helius). No reader (a
    test, a bare call) or a failed read is the 30 pool with its reason,
    never a guess."""
    from services import top_traders as TT
    if market_for is None:
        return TT.default_pool("the winner excavation was handed no market "
                               "reader, so no market cap was read")
    try:
        m = await market_for(chain, token)
        return TT.pool_for(m or None, read_at=_now())
    except Exception as e:                                   # noqa: BLE001
        out = TT.pool_for(None, read_at=None)
        out["why"] = f"market cap could not be read ({type(e).__name__})"
        return out


def _first_buyers(walk: dict, token: str) -> list:
    """The launch's first buy legs, one per wallet, in launch order -- from
    the walk's EARLIEST slice only when the walk left an unread gap between
    its two slices (the newest slice's buyers came after the gap and are not
    "first"); every leg when it read the whole history."""
    from services import top_traders as TT
    cov = walk.get("coverage") or {}
    # The walk made its legs page by page (`walk_solana` holds no raw
    # transactions); one handed back raw transactions is read here.
    made = (walk.get("legs") if walk.get("legs") is not None
            else TT.legs_of(walk.get("txs"), token))
    legs = [l for l in made if l.get("side") == "buy"]
    if cov.get("unread_transactions"):
        early = set(walk.get("earliest_sigs") or ())
        legs = [l for l in legs if l.get("sig") in early]
    seen, first = set(), []
    for leg in sorted(legs, key=lambda l: int(l.get("ts") or 0)):
        if leg["wallet"] not in seen:
            seen.add(leg["wallet"])
            first.append(leg)
    infra = TT._infrastructure([l["wallet"] for l in first])
    return [l for l in first if l["wallet"] not in infra][:FIRST_N]


def _winner_walk_done(chain: str, token: str) -> int | None:
    """The newest FINISHED winner walk of this token (any age): its traders
    are already ranked and recorded, so a retry walks the launch only."""
    try:
        from services.top_traders_queue import WINNER
        row = engine.one(
            "SELECT id FROM discovery_runs WHERE source='TOPTRADERS' AND "
            "chain=? AND token=? AND status='done' AND "
            "CAST(token_context AS TEXT) LIKE ? ORDER BY id DESC LIMIT 1",
            (chain, token, f'%"{WINNER}"%')) or {}
        return int(row["id"]) if row.get("id") else None
    except Exception:                                        # noqa: BLE001
        return None


async def _launch_walk(chain: str, token: str) -> dict:
    """The launch only: the excavation's signature budget and ONE parse page
    of the earliest 100 transactions, under the one walk slot."""
    from services import top_traders as TT
    key = (chain, token)
    TT._ACTIVE.add(key)
    try:
        return await TT.walk_solana(
            token, newest=0, earliest=EXCAVATE_LAUNCH_PAGES,
            sig_budget=EXCAVATE_SIG_CALLS, pause_s=EXCAVATE_PAUSE_S)
    finally:
        TT._ACTIVE.discard(key)


def _launch_outcome(walk: dict) -> tuple[str, str | None, bool]:
    """(state, why, launch_read) of one walk, for the excavation.

    A REFUSAL IS NEVER A BUDGET (the "more wallets" review). `walk_solana`
    sets `coverage.stopped` only when a call was refused; a signature walk
    that ran out of budget leaves it None. So a walk short of the launch is
    PARTIAL (final: history remains beyond the budget) only with no stop;
    refused part way it is FAILED and retried -- reported as "not reached
    within 1,000 signatures", the refusal had lost the first buyers for
    good. Reached, the launch counts as read when the walk read everything
    or parsed its whole EARLIEST slice (`earliest_complete`, parsed first);
    a newest page refused after it costs the traders' completeness, not the
    first buyers."""
    from services import top_traders as TT
    if walk.get("state") != TT.OK:
        return (walk.get("state") or "FAILED", walk.get("why"), False)
    cov = walk.get("coverage") or {}
    stopped = cov.get("stopped")
    if not cov.get("reached_start"):
        if stopped:
            return ("FAILED",
                    f"the signature walk was refused before the launch "
                    f"({stopped}) -- not a budget limit; retried after "
                    f"{EXCAVATE_RETRY_S // 3600}h", False)
        return ("PARTIAL",
                f"the launch was not reached within "
                f"{cov.get('signatures_seen') or 0:,} signatures, so its "
                f"first buyers are not known", False)
    if cov.get("unread_transactions") and not walk.get("earliest_complete"):
        return ("FAILED",
                f"the launch was reached but its first transactions were "
                f"not all parsed ({stopped or 'not read'}), so its first "
                f"buyers are not known yet", False)
    if stopped:
        return ("OK", f"first buyers recorded; a later page was refused "
                      f"({stopped}), so the traders are ranked from what "
                      f"was read", True)
    return ("OK", None, True)


async def excavate_winner(chain: str, token: str, *,
                          market_for=None) -> dict:
    """The first 50 buyers of one winner, from the launch itself -- and its
    TOP TRADERS, from the same walk.

    SOLANA READS THE LAUNCH, NOT OUR TRADE TABLE, FIRST. `trades` holds what
    the bot saw -- tracked wallets' buys, mostly -- so "the first buyers we
    stored" is usually a list of our own wallets that bought later, and
    `record_buyers` keeps the LOWEST rank a wallet was ever given, so a
    stored-first pass would stamp them as buyers #1-#5 for good. The mint's
    own history is walked to its first signature (bounded, paced) and only
    a walk that REACHED it is recorded as first buyers; one that did not is
    PARTIAL and records no buyer, because the earliest slice of a partial
    walk is not the launch. Stored trades are the fallback -- and all there
    is on EVM, where no free source lists a token's first swaps.

    ONE WALK, TWO ANSWERS (owner, 2026-10-14: "I need more wallets"). The
    walk is a top-traders walk (`top_traders.execute`, its own TOPTRADERS
    run asked from `top_traders_queue.WINNER`) with the excavation's
    signature budget, so the token's top traders by P&L -- `rank`'s pool
    rules, the same as /scan's -- are recorded as plays (role trader), join
    All wallets and go into the backfill's scan line (`adopt`), whether or
    not the launch was reached: a partial walk's traders are still the
    traders it read. The first buyers come from that walk's earliest slice,
    which is parsed FIRST (`earliest_first`): one refused newest page no
    longer loses the launch. A winner whose traders are already recorded --
    an earlier winner walk of it finished (a retry), or any walk of it in
    the last `top_traders.REUSE_SECONDS` at the same or a wider pool --
    walks the LAUNCH ONLY (`_launch_walk`, <= 31 calls), with no new run.
    How a walk ends is `_launch_outcome`: a refusal is FAILED (retried),
    never a final PARTIAL.

    Every buyer is recorded as evidence (`winner_buyers`); only wallets that
    were early in ANOTHER winner too become candidates
    (`propose_from_winners`). One appearance is somebody being first.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    out = {"chain": ch, "token": tok, "state": None, "why": None,
           "from_history": 0, "from_trades": 0, "candidates": 0, "calls": 0,
           "traders": 0, "traders_queued": 0, "walk_run_id": None,
           "walk": None, "traders_from_run": None}
    if ch == "solana":
        from services import top_traders as TT, top_traders_queue as Q
        busy = {"state": "BUSY", "why": "another history walk is running"}
        if TT.busy():
            # Not an outcome: nothing was tried, so nothing is recorded and
            # the next pass asks again.
            return {**out, **busy}
        from audit import helius_quota as HQ
        from providers import solana_history as SH
        qk = HQ.label_for(SH._key())
        # Every key the walk can fail over to, never its first alone: with
        # the dedicated key spent and the pool answering (production,
        # 2026-10-24) every winner was skipped as QUOTA while the walk
        # would have run on the pool.
        if HQ.all_blocked(SH._key()):
            # The Helius allowance is used up. Not an outcome either: a
            # refused walk would be recorded and wait EXCAVATE_RETRY_S (6h)
            # past the key's recovery, so nothing is tried or recorded and
            # the pass after the probe digs it.
            out["state"], out["why"] = "QUOTA", HQ.reason(qk)
            return out
        # Traders already recorded? Then the launch is all this needs.
        known = _winner_walk_done(ch, tok)
        if known is None:
            pool = await _winner_pool(ch, tok, market_for)
            recent = TT.recent_run(ch, tok, min_pool=TT.pool_size(pool))
            known = (recent or {}).get("id")
        res: dict = {}
        if known is not None:
            if TT.busy():
                return {**out, **busy}
            out["walk"], out["traders_from_run"] = "launch_only", known
            walk = await _launch_walk(ch, tok)
        else:
            st = TT.start(ch, tok, source=Q.WINNER, fresh=True, pool=pool)
            if st.get("state") == TT.BUSY:
                # Another walk took the slot while the pool was read.
                return {**out, **busy}
            if st.get("state") != TT.OK or not st.get("run_id"):
                out["state"] = "FAILED"
                out["why"] = (st.get("why")
                              or "the top-traders walk did not start")
                return out
            out["walk"], out["walk_run_id"] = "top_traders", st["run_id"]
            res = await TT.execute(st["run_id"], ch, tok,
                                   pause_s=EXCAVATE_PAUSE_S,
                                   sig_budget=EXCAVATE_SIG_CALLS,
                                   keep_walk=True, earliest_first=True)
            walk = res.get("walk") or {}
            if res.get("state") == TT.OK:
                out["traders"] = len(res.get("rows") or [])
                out["traders_queued"] = int(res.get("queued") or 0)
        cov = walk.get("coverage") or res.get("coverage") or {}
        out["calls"] = int(cov.get("provider_calls") or 0)
        state, why, launch_read = _launch_outcome(walk)
        out["state"], out["why"] = state, why or res.get("why")
        if launch_read:
            first = _first_buyers(walk, tok)
            out["from_history"] = U.record_buyers(ch, tok, [
                {"wallet": l["wallet"], "ts": l.get("ts"), "rank": i,
                 "source": "helius"} for i, l in enumerate(first, start=1)])
            _record_plays(ch, tok, first)
    else:
        # EVM: the stored trades are all there is. NOT a Solana fallback: a
        # failed walk is retried after EXCAVATE_RETRY_S, because stored
        # buyers recorded now would keep their wrong low ranks once the
        # walk succeeds.
        stored = excavate(ch, tok)
        out["from_trades"] = stored.get("found") or 0
        out["state"] = "PARTIAL" if out["from_trades"] else "UNSUPPORTED"
        out["why"] = ("no free source lists this chain's first buyers; "
                      "the bot's own stored trades only")
    out["candidates"] = (propose_from_winners(ch, tok) or {}).get(
        "candidates", 0)
    return out


def _record_plays(chain: str, token: str, first: list) -> int:
    """A winner's first buyers as PLAYS (role early_buyer), for Top Traders
    from Plays and its repeat-trader view. ENTRY ONLY: the launch walk
    prices nothing, so realised and return are NULL -- never 0, which would
    read as a buyer that broke even. Only the launch walk's buyers: a
    stored-trades read (EVM) is the bot's own view, not a token's first
    buyers, and is not stored as an early entry."""
    try:
        from data import plays as P
        w = U.get_watch(chain, token) or {}
        ev = {k: v for k, v in {"milestone": w.get("milestone"),
                                "first_mc": w.get("first_mc"),
                                "peak_mc": w.get("peak_mc"),
                                "basis": "the launch read (helius)"}.items()
              if v is not None}
        return P.record(chain, token, P.WINNER_EXCAVATION, [
            {"wallet": l["wallet"], "rank": i, "entry_rank": i,
             "entry_ts": l.get("ts"), "confidence": "entry_only",
             "evidence": {**ev, "first_buy_sol": l.get("sol")}
             if l.get("sol") is not None else ev}
            for i, l in enumerate(first, start=1)],
            role=P.EARLY_BUYER, symbol=w.get("symbol"))
    except Exception as e:                                   # noqa: BLE001
        print("[excavation] plays failed", type(e).__name__, str(e)[:90])
        return 0


async def excavation_pass(limit: int = EXCAVATE_PER_PASS,
                          now: int | None = None, *,
                          market_for=None) -> dict:
    """Dig the next winner(s). Bounded, serial, never raises. `market_for`
    is the wallet-alpha loop's market reader, for the walk's pool."""
    t = int(now or _now())
    out = {"looked": 0, "dug": 0, "recorded": 0, "candidates": 0,
           "traders": 0, "traders_queued": 0, "calls": 0, "states": {},
           "walks": {}, "gave_up": 0, "at": t}
    for w in due_winners(limit, now=t):
        out["looked"] += 1
        try:
            got = await excavate_winner(w["chain"], w["token"],
                                        market_for=market_for)
        except Exception as e:                               # noqa: BLE001
            got = {"state": "FAILED", "why": f"{type(e).__name__}: {e}"[:160]}
        st = got.get("state") or "FAILED"
        why = got.get("why")
        tries = int(w.get("excavation_attempts") or 0) + (st != "BUSY")
        if st not in DONE and st != "BUSY" and tries >= EXCAVATE_MAX_ATTEMPTS:
            # Final, with the reason (EXCAVATE_MAX_ATTEMPTS): the key kept
            # refusing this winner, and walking it every 6h for ever was
            # load the shared key could not afford.
            why = (f"gave up after {tries} attempts, "
                   f"{EXCAVATE_RETRY_S // 3600}h apart; the last was {st}"
                   + (f": {why}" if why else ""))
            st = GAVE_UP
            out["gave_up"] += 1
        out["states"][st] = out["states"].get(st, 0) + 1
        if got.get("walk"):
            # Which walk ran: the full top-traders walk, or the launch only
            # (its traders already recorded).
            out["walks"][got["walk"]] = out["walks"].get(got["walk"], 0) + 1
        out["calls"] += int(got.get("calls") or 0)
        out["recorded"] += int(got.get("from_history") or 0) + int(
            got.get("from_trades") or 0)
        out["candidates"] += int(got.get("candidates") or 0)
        out["traders"] += int(got.get("traders") or 0)
        out["traders_queued"] += int(got.get("traders_queued") or 0)
        if st in ("BUSY", "QUOTA"):
            if st == "QUOTA":
                out["last_why"] = str(got.get("why") or "")[:160]
            continue
        out["dug"] += 1
        engine.execute(
            "UPDATE token_watches SET excavated_at=?, excavation=?, "
            "excavation_attempts=?, excavation_why=?, updated_at=? "
            "WHERE id=?",
            (t, st, tries, str(why)[:300] if why else None, t, int(w["id"])),
            write=True)
        if why:
            out["last_why"] = str(why)[:160]
    # /health's day counts, read here on the pass's clock so the health
    # route reads memory only (`last_pass`).
    out["today"] = today_counts(t)
    _LAST.clear()
    _LAST.update(out)
    return out


def propose_from_winners(chain: str, token: str) -> dict:
    """Section 22: turn early buyers of a winner into CANDIDATES.

    Candidates, not tracked wallets. "Do not instantly track every buyer" is
    explicit, and it is the difference between a curated universe and a list
    of everyone who was in the room.

    A buyer is proposed only if it has appeared early in SEVERAL winners.
    One appearance is a coincidence -- somebody was always going to be first
    -- and a universe built from single appearances is noise with provenance
    attached.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    made = skipped = 0
    for b in U.buyers(ch, tok, limit=FIRST_N):
        addr = b["wallet"]
        if U.get_wallet(ch, addr):
            skipped += 1                       # already ours, in some state
            continue
        # How many OTHER winners has this wallet been early in?
        rows = engine.query(
            "SELECT b.token AS token, b.buy_rank AS rank FROM winner_buyers b "
            "JOIN token_watches w ON w.chain=b.chain AND w.token=b.token "
            "WHERE b.chain=? AND b.wallet=? AND w.milestone IS NOT NULL",
            (ch, addr)) or []
        if len(rows) < MIN_WINNER_APPEARANCES:
            skipped += 1
            continue
        m = U.metrics(ch, addr, "all") or {}
        U.put_candidate(
            ch, addr, found_via_token=tok,
            found_reason=f"{SOURCE}: early in {len(rows)} winners",
            winner_appearances=[{"token": r["token"], "rank": r["rank"]}
                                for r in rows],
            early_entries=len(rows), win_rate=m.get("win_rate"),
            usual_multiple=m.get("usual_win_multiple"),
            trader_type=m.get("trader_type"), sample=m.get("sample") or 0,
            coverage=m.get("coverage"))
        _adopt(ch, addr, tok, len(rows))
        made += 1
    return {"candidates": made, "skipped": skipped}


# ------------------------------------------------- the candidate inbox --
#
# REVIEWED ON THE DASHBOARD, NEVER IN TELEGRAM (.396). The end-of-pass
# announcer posted a card for every pending candidate, and the home group
# read it as spam. A person triages them on the Candidates page: Track or
# Reject. Nothing here sends a message.
#
# NOT a sample from `wallet_metrics`, which is written only for wallets
# already in the universe: `promote_ready` read it, so it never ran and could
# not have (deleted on the 2026-10-09 brief). A candidate's record is the
# quality engine's stored verdict (`data.wallet_verdicts`), filled once its
# history has been read.

#: Three distinct winners in the window is what earns a candidate's history
#: read a place near the front of the queue: two can still be luck or a
#: sniper bot that buys everything.
OFFER_MIN_WINNERS = 3
OFFER_WINDOW_S = 30 * 86400
#: The history-read priority a three-winner candidate with no verdict is
#: raised to (lower is sooner; /walletcheck is 1, Discovery 3).
OFFER_BACKFILL_PRIORITY = 2
#: The evidence that reads as "measured or better" on the inbox: every rung
#: from the ranking gate up, read from the ladder so an appended rung
#: (EXCEPTIONAL) is not silently left out.
OFFER_EVIDENCE = _wq.EVIDENCE_STATES[_wq.EVIDENCE_RANK[_wq.RANKING_GATE]:]

#: The inbox's three views and the stored states each one covers. One
#: column (`state`) decides it; a second `status` column beside it would be
#: two places deciding one fact. OFFERED is .395's state for a card that was
#: sent; those wallets are still undecided.
VIEWS = {"qualified": ("PENDING", "OFFERED", "INSUFFICIENT"),
         "tracked": ("PROMOTED",),
         "rejected": ("REJECTED",)}
#: The most rows one inbox read returns: the export's ceiling
#: (`wallet_export.MAX_ROWS`), so the file is the whole view.
INBOX_MAX = 5000

_LAST_OFFER: dict = {}


def last_offer_pass() -> dict:
    return dict(_LAST_OFFER)


def ripe_candidates(limit: int = 20, now: int | None = None) -> list[dict]:
    """Undecided candidates early in OFFER_MIN_WINNERS distinct winners."""
    t = int(now or _now())
    try:
        return engine.query(
            "SELECT c.id, c.chain, c.address, COUNT(DISTINCT b.token) AS wins "
            "FROM wallet_candidates c "
            "JOIN winner_buyers b ON b.chain=c.chain AND b.wallet=c.address "
            "JOIN token_watches w ON w.chain=b.chain AND w.token=b.token "
            "WHERE c.state IN ('PENDING','OFFERED') "
            "AND w.milestone IS NOT NULL AND b.found_at >= ? "
            "GROUP BY c.id, c.chain, c.address "
            "HAVING COUNT(DISTINCT b.token) >= ? "
            "ORDER BY COUNT(DISTINCT b.token) DESC, c.id ASC LIMIT ?",
            (t - OFFER_WINDOW_S, OFFER_MIN_WINNERS, int(limit))) or []
    except Exception as e:                                   # noqa: BLE001
        print("[candidates] ripe read failed", type(e).__name__, str(e)[:90])
        return []


async def candidate_pass(now: int | None = None) -> dict:
    """Get the three-winner candidates READ, so the inbox can judge them.

    A three-winner candidate with no stored verdict has its history read
    raised in the queue (the backfill worker's own hourly budget paces
    it). Sends nothing and decides nothing: a person does, on the inbox.
    """
    t = int(now or _now())
    out = {"ripe": 0, "waiting": 0, "measured": 0, "below": 0, "at": t}
    rows = ripe_candidates(now=t)
    out["ripe"] = len(rows)
    verdicts = _verdicts(rows)
    for r in rows:
        v = verdicts.get((r["chain"], r["address"]))
        if not v:
            out["waiting"] += 1
            try:
                from services import wallet_backfill as _bf
                _bf.request(r["chain"], r["address"],
                            priority=OFFER_BACKFILL_PRIORITY,
                            reason=f"early in {r['wins']} winners; "
                                   f"waiting for a verdict",
                            requested_by="discovery")
            except Exception:                                # noqa: BLE001
                pass
        elif v.get("evidence_state") in OFFER_EVIDENCE:
            out["measured"] += 1
        else:
            out["below"] += 1
    _LAST_OFFER.clear()
    _LAST_OFFER.update(out)
    return out


def _verdicts(rows: list) -> dict:
    """{(chain, wallet): stored verdict}, one indexed read per chain."""
    by_chain: dict = {}
    for r in rows or []:
        by_chain.setdefault(r["chain"], []).append(r["address"])
    try:
        from data import wallet_verdicts as WV
        return {(ch, w): v for ch, addrs in by_chain.items()
                for w, v in (WV.for_alert(ch, addrs) or {}).items()}
    except Exception:                                        # noqa: BLE001
        return {}


def view_of(state: str | None) -> str:
    for view, states in VIEWS.items():
        if state in states:
            return view
    return "qualified"


def inbox(view: str = "qualified", chain: str | None = None,
          limit: int = 200) -> dict:
    """The dashboard's Candidates inbox. Stored reads only, no provider.

    Each row: the wallet, the token that found it, every winner it was early
    in (with its rank in each), how many, the stored evidence level and
    record, and its state. Sorted by winners, then evidence, so the wallets
    worth a look come first.
    """
    v = view if view in VIEWS else "qualified"
    states = VIEWS[v]
    where = [f"state IN ({','.join('?' for _ in states)})"]
    args: list = list(states)
    if chain:
        where.append("chain = ?")
        args.append(chain)
    try:
        rows = engine.query(
            f"SELECT id, chain, address, state, found_via_token, found_reason, "
            f"early_entries, created_at, updated_at, decided_at, decided_why "
            f"FROM wallet_candidates WHERE {' AND '.join(where)} "
            f"ORDER BY COALESCE(early_entries,0) DESC, created_at DESC "
            # The page asks for at most 500 (its route caps it); the
            # export asks for the whole view, up to the export ceiling.
            f"LIMIT ?", (*args, max(1, min(int(limit), INBOX_MAX)))) or []
        counts = {k: 0 for k in VIEWS}
        for c in engine.query(
                "SELECT state, COUNT(*) AS n FROM wallet_candidates "
                + ("WHERE chain = ? " if chain else "") + "GROUP BY state",
                (chain,) if chain else ()) or []:
            counts[view_of(c["state"])] += int(c["n"] or 0)
    except Exception as e:                                   # noqa: BLE001
        return {"rows": [], "counts": {}, "view": v,
                "error": f"{type(e).__name__}"}
    wins: dict = {}
    addrs = [r["address"] for r in rows]
    for i in range(0, len(addrs), 100):
        part = addrs[i:i + 100]
        for b in engine.query(
                f"SELECT b.chain, b.wallet, b.token, b.buy_rank AS rank, "
                f"w.symbol, w.milestone FROM winner_buyers b "
                f"JOIN token_watches w ON w.chain=b.chain AND w.token=b.token "
                f"WHERE w.milestone IS NOT NULL AND b.wallet IN "
                f"({','.join('?' for _ in part)}) ORDER BY b.found_at DESC",
                tuple(part)) or []:
            wins.setdefault((b["chain"], b["wallet"]), []).append(
                {"token": b["token"], "symbol": b.get("symbol"),
                 "rank": b.get("rank"), "milestone": b.get("milestone")})
    verdicts = _verdicts(rows)
    out = []
    for r in rows:
        key = (r["chain"], r["address"])
        vd = verdicts.get(key) or {}
        ws = wins.get(key) or []
        out.append({
            "id": r["id"], "chain": r["chain"], "address": r["address"],
            "status": view_of(r["state"]), "state": r["state"],
            "trigger_token": r.get("found_via_token"),
            "found_reason": r.get("found_reason"),
            "winners": ws,
            # Distinct winners on record, else the count the proposal
            # carried -- a Discovery candidate has sightings, not winners.
            "hits": len({w["token"] for w in ws}) or int(
                r.get("early_entries") or 0),
            "evidence": vd.get("evidence_state"),
            "trader_quality": vd.get("trader_quality"),
            "realised_usd": vd.get("realised_usd"),
            "history_complete": bool(vd.get("history_complete")),
            "created_at": r.get("created_at"),
            "decided_at": r.get("decided_at"),
            "decided_why": r.get("decided_why"),
        })
    return {"rows": out, "counts": counts, "view": v}


def candidate_by_id(cid: int) -> dict | None:
    try:
        return engine.one("SELECT * FROM wallet_candidates WHERE id=?",
                          (int(cid),))
    except Exception:                                        # noqa: BLE001
        return None


def candidate_by_address(address: str) -> dict | None:
    try:
        return engine.one("SELECT * FROM wallet_candidates WHERE address=? "
                          "ORDER BY id DESC LIMIT 1", (address,))
    except Exception:                                        # noqa: BLE001
        return None


#: found_reason prefix -> wallet_universe.source. Each producer of
#: candidates starts its reason with its own source name, so the curated
#: row keeps which door the wallet came in by; approve() used to stamp every
#: one "discovery", and a /toptraders wallet lost its provenance on the way
#: into the universe.
_SOURCE_BY_REASON = (("TOP_TRADERS", "top_traders"),
                     (SOURCE, "archaeology"))


def universe_source(found_reason: str | None) -> str:
    """The universe source for a candidate, from its found_reason:
    top_traders, archaeology (winner excavation) or discovery (a repeat in
    /scan and Discovery runs, 'seen in N distinct scanned tokens')."""
    r = (found_reason or "").strip().upper()
    for prefix, source in _SOURCE_BY_REASON:
        if r.startswith(prefix):
            return source
    return "discovery"


def approve(cand: dict, by) -> dict:
    """The candidate is PROMOTED on a person's say-so, onto PROBATION.

    The lifecycle every discovered wallet goes through, with who approved
    it recorded. The personal list it lands in is `track`'s job.
    """
    ch, addr = cand["chain"], cand["address"]
    if cand.get("state") == "PROMOTED":
        return {"promoted": False, "why": "already promoted"}
    U.upsert_wallet(ch, addr, source=universe_source(cand.get("found_reason")),
                    found_via_token=cand.get("found_via_token"),
                    found_reason=cand.get("found_reason"))
    U.set_wallet_status(ch, addr, U.PROBATION,
                        why=f"approved by {by}",
                        evidence={"early_entries": cand.get("early_entries")},
                        actor=str(by))
    U.decide_candidate(ch, addr, "PROMOTED", f"tracked by {by}")
    return {"promoted": True}


def track(cand: dict, scope, user_id, by, *, prefs: dict | None = None) -> dict:
    """Track a candidate: the candidate's half of a Track, for the dashboard
    and the Telegram button alike.

    The tracking itself is `services.tracked_wallets.track` -- the SAME call
    /add and the wallet page's Track make -- in `user_id`'s own list in
    `scope`, with tracking switched on so the webhook streams it and its buys
    feed the loop. `prefs` are the Track modal's choices (nickname,
    alerts_on, thresholds); without them (the old Telegram button) alerts
    are left as they were, and nothing is named: a fixed default label was
    written as the name on every Track and replaced the one the owner chose.
    Then the candidate is PROMOTED onto probation, recorded with who.
    Returns {"ok", "outcome", "entry", "address", "webhook_changed"}; the
    caller resyncs the webhook, because only the caller holds an HTTP client.
    """
    from services import tracked_wallets
    p = prefs or {}
    got = tracked_wallets.track(
        cand["address"], scope=scope, user_id=user_id,
        nickname=p.get("nickname"), alerts_on=p.get("alerts_on"),
        thresholds=p.get("thresholds"),
        alerts=None if prefs is not None else tracked_wallets.KEEP,
        canonical_name=bool(p.get("nickname")), by=by)
    if not got.get("ok"):
        return {"ok": False, "outcome": got.get("outcome")}
    approve(cand, by)
    return {"ok": True, "outcome": got["outcome"], "entry": got["entry"],
            "address": got["address"],
            "webhook_changed": got.get("webhook_changed")}


def reject(cand: dict, by) -> bool:
    """Out of the inbox, with who said so. Purged after 14 days."""
    return bool(U.decide_candidate(cand["chain"], cand["address"],
                                   "REJECTED", f"rejected by {by}"))


def _adopt(chain: str, wallet: str, token: str, appearances: int) -> None:
    """A candidate into the discovery pipeline: a sighting, so it is
    OBSERVED and gets a verdict, and a history read at the discovery
    priority, so the verdict has trades to judge. Candidates only -- every
    early buyer of every winner would spend the shared history budget on
    wallets that were simply first once."""
    try:
        from data import registry
        registry.observe(chain, wallet, source=SOURCE, token=token,
                         event_type="early_buyer",
                         evidence={"winner_appearances": appearances})
    except Exception as e:                                   # noqa: BLE001
        print("[excavation] observe failed", type(e).__name__, str(e)[:90])
    try:
        from services import wallet_backfill as _bf
        from services.wallet_discovery import DISCOVERY_BACKFILL_PRIORITY
        _bf.request(chain, wallet, priority=DISCOVERY_BACKFILL_PRIORITY,
                    reason=f"early in {appearances} winners",
                    requested_by="discovery")
    except Exception as e:                                   # noqa: BLE001
        print("[excavation] history request failed", type(e).__name__,
              str(e)[:90])
