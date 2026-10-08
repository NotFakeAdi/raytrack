"""Bringing wallets in, and finding new ones.

Specification sections 5 (import), 21 (winner archaeology), 22 (discovery)
and 23 (promotion). One module because they are one pipeline seen from two
ends: an operator hands the product wallets, and the product hands itself
more.

SECTION 4'S WARNING IS OBEYED HERE. "Do NOT automatically inherit the old
useless 84/89-style default population if those records are not explicit
user-approved wallets." `import_legacy_registry` exists and takes an
explicit decision with an explicit status; nothing calls it at boot.
"""
from __future__ import annotations

import re
import time

from data import engine, universe as U
from data.models import norm_address
from services import wallet_quality as _wq

#: The five chains, and no others.
CHAINS = ("solana", "ethereum", "base", "bnb", "robinhood")

#: Section 21: how deep archaeology digs. "First 20-50 buyers where data
#: allows" -- the cap is the point, because an unbounded dig on a token with
#: forty thousand holders is a provider bill, not a finding.
FIRST_N = 50

#: Section 22: what makes an early buyer worth proposing. Deliberately
#: several conditions rather than one score -- a wallet is a candidate
#: because of things that can each be pointed at.
MIN_WINNER_APPEARANCES = 2
MIN_CANDIDATE_SAMPLE = 5

def _looks_like_chain(word: str) -> bool:
    """Is this token trying to be a chain name rather than an address?

    Short, alphabetic and not address-shaped. Used only to choose a better
    REJECTION MESSAGE, never to accept anything -- so a wrong guess costs a
    less helpful sentence and nothing else.
    """
    w = (word or "").strip()
    return bool(w) and w.isalpha() and len(w) <= 16


_SOLANA = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
_EVM = re.compile(r"^0x[0-9a-fA-F]{40}$")


def _now() -> int:
    return int(time.time())


def valid_address(chain: str, address: str) -> bool:
    """Is this a plausible address on this chain?

    Shape only. It cannot know whether an address exists, and pretending
    otherwise would be a claim the data does not support -- but it can stop
    a pasted column header or a truncated address becoming a row that
    silently never matches anything.
    """
    a = (address or "").strip()
    if (chain or "").lower() == "solana":
        return bool(_SOLANA.match(a))
    return bool(_EVM.match(a))


def parse(text: str, default_chain: str | None = None) -> dict:
    """Read `chain,address[,name]` or bare addresses into rows and reasons.

    Returns `{"rows": [...], "rejected": [...]}` and never raises on input:
    this is fed by a paste box, so malformed lines are the normal case and
    each one comes back with the reason it was refused rather than being
    dropped silently. A silent drop on an import of four hundred wallets is
    a wallet the operator believes is tracked and is not.
    """
    rows, rejected, seen = [], [], set()
    for lineno, raw in enumerate((text or "").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [p.strip() for p in re.split(r"[,\t;]", line) if p.strip()]
        if not parts:
            continue
        # A HEADER ROW IS THE COMMONEST LINE IN A PASTED CSV, and it must
        # not come back as an error -- an import of four hundred wallets
        # that reports one failure sends the operator looking for a problem
        # that is not there.
        if parts[0].lower() in ("chain", "address", "wallet", "account"):
            continue
        chain, address, name = None, None, None
        if len(parts) == 1:
            chain, address = default_chain, parts[0]
        elif parts[0].lower() in CHAINS:
            chain, address = parts[0].lower(), parts[1]
            name = parts[2] if len(parts) > 2 else None
        elif _looks_like_chain(parts[0]):
            # Named a chain, just not one of the five. Say THAT, rather
            # than "no chain given": the operator gave one and it is the
            # answer they need.
            rejected.append({"line": lineno, "text": line[:80],
                             "why": f"unsupported chain '{parts[0].lower()}'"
                                    f" -- supported: {', '.join(CHAINS)}"})
            continue
        else:
            chain, address = default_chain, parts[0]
            name = parts[1] if len(parts) > 1 else None
        if not chain:
            rejected.append({"line": lineno, "text": line[:80],
                             "why": "no chain in the line and none selected"})
            continue
        if chain not in CHAINS:
            rejected.append({"line": lineno, "text": line[:80],
                             "why": f"unsupported chain '{chain}'"})
            continue
        if not valid_address(chain, address):
            rejected.append({"line": lineno, "text": line[:80],
                             "why": f"not a valid {chain} address"})
            continue
        key = (chain, norm_address(chain, address))
        if key in seen:
            rejected.append({"line": lineno, "text": line[:80],
                             "why": "duplicate in this import"})
            continue
        seen.add(key)
        rows.append({"chain": chain, "address": address, "name": name})
    return {"rows": rows, "rejected": rejected}


def import_wallets(text: str, default_chain: str | None = None, *,
                   status: str | None = None, source: str = "import",
                   added_by: int | None = None) -> dict:
    """Import a list. Idempotent, and honest about what it did.

    `added` and `already_present` are counted separately because they are
    different answers to "did my import work", and an operator who pastes
    the same file twice should be told it changed nothing rather than shown
    a success that implies four hundred new wallets.
    """
    parsed = parse(text, default_chain)
    added = already = failed = 0
    for row in parsed["rows"]:
        existing = U.get_wallet(row["chain"], row["address"])
        ok = U.upsert_wallet(row["chain"], row["address"], name=row["name"],
                             source=source, status=status or U.SEED,
                             added_by=added_by)
        if not ok:
            failed += 1
        elif existing:
            already += 1
        else:
            added += 1
    return {"added": added, "already_present": already, "failed": failed,
            "rejected": parsed["rejected"],
            "parsed": len(parsed["rows"])}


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
# THE LOOP'S GROWTH STEP, which existed and was never called. `excavate`,
# `propose_from_winners` and `promote_ready` had no caller outside the
# tests, so a token that went 10x produced no candidate wallet -- the step
# the objective names as how the wallet universe "grows by itself".

#: The source a wallet found this way carries, everywhere it is recorded.
SOURCE = "WINNER_EXCAVATION"
#: A winner, for this purpose: a confirmed 5x or better, on a pool deep
#: enough that "5x" is not a dust pool doubling twice.
EXCAVATE_MILESTONES = ("5x", "10x", "20x")
EXCAVATE_MIN_LIQ_USD = 25_000.0
EXCAVATE_MIN_MC_USD = 100_000.0
#: The walk's budget: signature calls of 1,000 looking for the launch, then
#: ONE parse page of its first 100 transactions -- 31 Helius calls at most.
EXCAVATE_SIG_CALLS = 30
EXCAVATE_PAGES = 1
#: Seconds between consecutive Helius calls, so a walk runs at no more than
#: 2 a second on the free key's 10 that the wallet webhooks also use.
EXCAVATE_PAUSE_S = 0.5
#: A walk that failed or was refused is tried again after this, never sooner.
EXCAVATE_RETRY_S = 6 * 3600
#: Winners dug per pass, serially: one walk is ~16s at the pause above.
EXCAVATE_PER_PASS = 1
#: Outcomes that are final for a winner: one excavation per token.
DONE = ("OK", "PARTIAL", "UNSUPPORTED")

_LAST: dict = {}


def last_pass() -> dict:
    """What the last excavation pass did, for /health."""
    return dict(_LAST)


def due_winners(limit: int = EXCAVATE_PER_PASS,
                now: int | None = None) -> list[dict]:
    """Winners whose first buyers have not been dug for, newest first."""
    t = int(now or _now())
    ms = ",".join("?" for _ in EXCAVATE_MILESTONES)
    done = ",".join("?" for _ in DONE)
    try:
        return engine.query(
            f"SELECT id, chain, token, milestone, latest_mc, peak_mc, "
            f"current_liquidity, excavation FROM token_watches "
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


async def excavate_winner(chain: str, token: str) -> dict:
    """The first 50 buyers of one winner, from the launch itself.

    SOLANA READS THE LAUNCH, NOT OUR TRADE TABLE, FIRST. `trades` holds what
    the bot saw -- tracked wallets' buys, mostly -- so "the first buyers we
    stored" is usually a list of our own wallets that bought later, and
    `record_buyers` keeps the LOWEST rank a wallet was ever given, so a
    stored-first pass would stamp them as buyers #1-#5 for good. The mint's
    own history is walked to its first signature (bounded, paced) and only
    a walk that REACHED it is recorded as first buyers; one that did not is
    PARTIAL and records nothing, because the earliest slice of a partial
    walk is not the launch. Stored trades are the fallback -- and all there
    is on EVM, where no free source lists a token's first swaps.

    Every buyer is recorded as evidence (`winner_buyers`); only wallets that
    were early in ANOTHER winner too become candidates
    (`propose_from_winners`). One appearance is somebody being first.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    out = {"chain": ch, "token": tok, "state": None, "why": None,
           "from_history": 0, "from_trades": 0, "candidates": 0, "calls": 0}
    if ch == "solana":
        from services import top_traders as TT
        if TT.busy():
            # Not an outcome: nothing was tried, so nothing is recorded and
            # the next pass asks again.
            out["state"], out["why"] = "BUSY", "another history walk is running"
            return out
        key = (ch, tok)
        TT._ACTIVE.add(key)
        try:
            walk = await TT.walk_solana(
                tok, newest=0, earliest=EXCAVATE_PAGES,
                sig_budget=EXCAVATE_SIG_CALLS, pause_s=EXCAVATE_PAUSE_S)
        finally:
            TT._ACTIVE.discard(key)
        cov = walk.get("coverage") or {}
        out["calls"] = int(cov.get("provider_calls") or 0)
        if walk.get("state") != TT.OK:
            out["state"] = walk.get("state") or "FAILED"
            out["why"] = walk.get("why")
        elif not cov.get("reached_start"):
            out["state"] = "PARTIAL"
            out["why"] = (f"the launch was not reached within "
                          f"{cov.get('signatures_seen') or 0:,} signatures, "
                          f"so its first buyers are not known")
        else:
            seen, first = set(), []
            for leg in sorted((l for l in TT.legs_of(walk.get("txs"), tok)
                               if l.get("side") == "buy"),
                              key=lambda l: int(l.get("ts") or 0)):
                if leg["wallet"] not in seen:
                    seen.add(leg["wallet"])
                    first.append(leg)
            infra = TT._infrastructure([l["wallet"] for l in first])
            first = [l for l in first if l["wallet"] not in infra][:FIRST_N]
            out["from_history"] = U.record_buyers(ch, tok, [
                {"wallet": l["wallet"], "ts": l.get("ts"), "rank": i,
                 "source": "helius"} for i, l in enumerate(first, start=1)])
            _record_plays(ch, tok, first)
            out["state"] = "OK"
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
                          now: int | None = None) -> dict:
    """Dig the next winner(s). Bounded, serial, never raises."""
    t = int(now or _now())
    out = {"looked": 0, "dug": 0, "recorded": 0, "candidates": 0,
           "calls": 0, "states": {}, "at": t}
    for w in due_winners(limit, now=t):
        out["looked"] += 1
        try:
            got = await excavate_winner(w["chain"], w["token"])
        except Exception as e:                               # noqa: BLE001
            got = {"state": "FAILED", "why": f"{type(e).__name__}: {e}"[:160]}
        st = got.get("state") or "FAILED"
        out["states"][st] = out["states"].get(st, 0) + 1
        out["calls"] += int(got.get("calls") or 0)
        out["recorded"] += int(got.get("from_history") or 0) + int(
            got.get("from_trades") or 0)
        out["candidates"] += int(got.get("candidates") or 0)
        if st == "BUSY":
            continue
        out["dug"] += 1
        engine.execute(
            "UPDATE token_watches SET excavated_at=?, excavation=?, "
            "updated_at=? WHERE id=?", (t, st, t, int(w["id"])), write=True)
        if got.get("why"):
            out["last_why"] = str(got["why"])[:160]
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
# NOT `promote_ready`, which never ran and could not have: it read the
# candidate's sample from `wallet_metrics`, written only for wallets already
# in the universe. A candidate's record is the quality engine's stored
# verdict (`data.wallet_verdicts`), filled once its history has been read.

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


def promote_ready(limit: int = 25) -> dict:
    """Section 23: promote candidates that have earned it.

    The criteria are ALL required, and each is pointed at in the recorded
    reason. A candidate that meets three of four stays a candidate -- there
    is no aggregate score here to paper over the missing one, deliberately.
    """
    out = {"looked": 0, "promoted": 0, "held": 0}
    for c in U.candidates("PENDING", limit=limit):
        out["looked"] += 1
        appearances = int(c.get("early_entries") or 0)
        sample = int(c.get("sample") or 0)
        if appearances >= MIN_WINNER_APPEARANCES and \
                sample >= MIN_CANDIDATE_SAMPLE:
            U.upsert_wallet(c["chain"], c["address"],
                            source=universe_source(c.get("found_reason")),
                            found_via_token=c.get("found_via_token"),
                            found_reason=c.get("found_reason"))
            U.set_wallet_status(
                c["chain"], c["address"], U.PROBATION,
                why=f"early in {appearances} winners over {sample} trades",
                evidence={"appearances": appearances, "sample": sample},
                actor="discovery")
            U.decide_candidate(c["chain"], c["address"], "PROMOTED",
                               "criteria met; entering probation")
            out["promoted"] += 1
        else:
            out["held"] += 1
    return out
