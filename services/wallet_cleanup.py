"""The wallet population cleanup: classify everyone, change nothing until
a person applies it, and never delete.

THE ASK (section 33). ~2,600 wallets had accumulated -- tested traders,
one-trade tourists, exchanges, linked sub-wallets -- and every ranking read
all of them. This puts each wallet in ONE class with the reason:

    notable / proven / measured   the evidence ladder reached that rung
    poor                          enough graded positions, expectancy <= 0
    recent                        too new to judge (first seen < RECENT_DAYS)
    insufficient                  not enough record to judge -- UNKNOWN,
                                  never read as poor
    infrastructure                exchange / router / machinery
    non_trader                    moves tokens and never trades, seen while
                                  RayTrack could see every trade (tracked or
                                  backfilled); "self-transfer only" when every
                                  counterparty is in its own operator group
    linked                        a member of an operator group that is not
                                  the member the group is counted through

TWO STEPS, AND ONLY THE SECOND CHANGES ANYTHING. `preview` classifies the
whole population and stores the class, the reason and the PROPOSED flag on
`wallet_classes`, plus a run row with counts per class and examples. It
never writes `ranking_flag`. `apply` takes the newest preview -- refusing a
stale or superseded one -- and changes ONLY the ACTIVE / EXCLUDED ranking
flag, recording who ran it. Nothing here deletes a wallet, a trade or an
observation; an EXCLUDED wallet is still in the store, still on its page,
and back in the rankings the day a preview proposes ACTIVE again.

DORMANT WALLETS ARE NEVER EXCLUDED OR CHANGED BY THIS (section 21, which
overrides cleanup). Dormant is the quality engine's characteristic OR
`registry.known_dormant` (generous on purpose: wrongly keeping a wallet
costs a row). A dormant wallet is classified like any other so the counts
are honest, but its proposed flag is NULL and `apply` skips it by
construction (`dormant=0` is in the UPDATE's WHERE).

BOUNDED AND CHUNKED. The quality engine's batched path
(`wallet_quality.iter_wallets`, 100 wallets per batch) does the reading;
each batch is followed by a short pause so the single store lock is handed
to the webhook and the workers between batches. The dashboard route runs it
on a thread and returns at once; the run row says how far it got.

No provider call, ever: every input is a stored row.
"""
from __future__ import annotations

import threading
import time

from data import engine
from data import retention as _retention
from data.models import norm_address
from data.repo import safe

DERIVATION_VERSION = 1

CLASSES = ("notable", "proven", "measured", "poor", "recent",
           "insufficient", "infrastructure", "linked", "non_trader")
#: The classes a preview proposes to leave out of rankings. `insufficient`
#: and `recent` are NOT here: missing history is not negative performance.
EXCLUDE_CLASSES = ("infrastructure", "poor", "linked", "non_trader")
ACTIVE, EXCLUDED = "ACTIVE", "EXCLUDED"

#: First seen this recently and not yet measured: too new to judge.
RECENT_DAYS = 14
#: A wallet with at least this many token transfers or funding hops, not
#: one recorded trade, and coverage that would have SEEN a trade, is a
#: non-trader. Fewer is too little to say anything about.
NON_TRADER_MIN_TRANSFERS = 3
#: The population's ceiling. Production is ~2,600; past this the run says
#: it was capped rather than silently classifying a sample.
MAX_POPULATION = 20000
#: Pause between batches, so 2,600 wallets do not hold the one lock.
CHUNK_PAUSE_S = 0.05
#: A preview older than this is refused by apply: the population moved.
PREVIEW_TTL_S = 24 * 3600
EXAMPLES_PER_CLASS = 5
#: Runs kept (`data/retention.prune_cleanup_runs`).
RUNS_KEEP = _retention.CLEANUP_RUNS_KEEP

_lock = threading.Lock()


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------ population --

def population(limit: int = MAX_POPULATION) -> tuple[dict, bool]:
    """{chain: [address, ...]} -- every wallet the registry knows plus every
    wallet with a recorded trade -- and whether the cap cut it short."""
    out: dict = {}
    n = 0
    capped = False
    for sql in ("SELECT chain, address AS wallet FROM wallets "
                "ORDER BY last_seen DESC LIMIT ?",
                "SELECT chain, wallet FROM trades GROUP BY chain, wallet "
                "ORDER BY MAX(ts) DESC LIMIT ?"):
        for r in engine.query(sql, (int(limit) + 1,)) or []:
            if not r.get("chain") or not r.get("wallet"):
                continue
            a = norm_address(r["chain"], r["wallet"])
            bucket = out.setdefault(r["chain"], {})
            if a in bucket:
                continue
            if n >= limit:
                capped = True
                break
            bucket[a] = True
            n += 1
    return {c: list(v) for c, v in out.items()}, capped


def _first_sightings(chain: str, part: list) -> dict:
    """{wallet: (source, evidence, observed_at)} -- the FIRST observation of
    each wallet in the batch, which is what discovery is credited to."""
    marks = ",".join("?" for _ in part)
    rows = engine.query(
        f"SELECT o.id, o.wallet, o.source, o.evidence, o.observed_at "
        f"FROM wallet_observations o JOIN (SELECT wallet, MIN(observed_at) "
        f"AS t FROM wallet_observations WHERE chain=? AND wallet IN ({marks}) "
        f"GROUP BY wallet) f ON f.wallet=o.wallet AND f.t=o.observed_at "
        f"WHERE o.chain=? ORDER BY o.id", (chain, *part, chain)) or []
    out: dict = {}
    for r in rows:
        if r["wallet"] not in out:
            out[r["wallet"]] = (r.get("source"),
                                engine.decode(r.get("evidence")) or {},
                                r.get("observed_at"))
    return out


def _all_sources(chain: str, part: list) -> dict:
    """{wallet: {source: first time}} -- EVERY discovery source each wallet
    in the batch came through, not only the first.

    A wallet first scanned and later confirmed by /toptraders used to count
    for /scan alone; discovery effectiveness's any-sighting view reads this.
    Discovery sightings need their evidence (TELEGRAM is /scan, DASHBOARD a
    Discovery run), so those rows are read whole; every other source is one
    grouped read. A wallet with a NOTABLE play (`wallet_plays`: a strong
    top-trader play or a winner's early buy) also came through PLAYS.
    """
    from services import discovery_effectiveness as de
    marks = ",".join("?" for _ in part)
    out: dict = {}

    def add(w, src, t):
        got = out.setdefault(w, {})
        if src not in got or (t and (got[src] is None or t < got[src])):
            got[src] = t
    for r in engine.query(
            f"SELECT wallet, source, MIN(observed_at) AS t FROM "
            f"wallet_observations WHERE chain=? AND wallet IN ({marks}) "
            f"AND source <> 'WALLET_DISCOVERY' GROUP BY wallet, source",
            (chain, *part)) or []:
        add(r["wallet"], de.source_of(r.get("source"), {}), r.get("t"))
    for r in engine.query(
            f"SELECT wallet, evidence, observed_at FROM wallet_observations "
            f"WHERE chain=? AND wallet IN ({marks}) AND "
            f"source='WALLET_DISCOVERY'", (chain, *part)) or []:
        add(r["wallet"], de.source_of("WALLET_DISCOVERY",
                                      engine.decode(r.get("evidence")) or {}),
            r.get("observed_at"))
    for r in engine.query(
            f"SELECT wallet, MIN(found_at) AS t FROM wallet_plays WHERE "
            f"chain=? AND wallet IN ({marks}) AND (strong=1 OR "
            f"role='early_buyer') GROUP BY wallet", (chain, *part)) or []:
        add(r["wallet"], "PLAYS", r.get("t"))
    return out


def _strong_plays(chain: str, part: list) -> dict:
    """{wallet: distinct strong-play tokens}. A strong play is a watched
    token that reached a milestone (2x+) or closed a WINNER, a token
    winner archaeology recorded the wallet as an early buyer of, or a
    token it made a STRONG top-trader play on."""
    marks = ",".join("?" for _ in part)
    seen: dict = {}
    for r in engine.query(
            f"SELECT w.wallet, w.token FROM token_watch_wallets w JOIN "
            f"token_watches t ON t.chain=w.chain AND t.token=w.token "
            f"WHERE w.chain=? AND w.wallet IN ({marks}) AND "
            f"(t.milestone IS NOT NULL OR t.outcome=?)",
            (chain, *part, "WINNER")) or []:
        seen.setdefault(r["wallet"], set()).add(r["token"])
    for r in engine.query(
            f"SELECT wallet, token FROM winner_buyers WHERE chain=? AND "
            f"wallet IN ({marks})", (chain, *part)) or []:
        seen.setdefault(r["wallet"], set()).add(r["token"])
    # A STRONG top-trader play is a strong play too (`wallet_plays`).
    for r in engine.query(
            f"SELECT wallet, token FROM wallet_plays WHERE chain=? AND "
            f"wallet IN ({marks}) AND strong=1", (chain, *part)) or []:
        seen.setdefault(r["wallet"], set()).add(r["token"])
    return {w: len(t) for w, t in seen.items()}


def _first_seen_rows(chain: str, part: list) -> dict:
    marks = ",".join("?" for _ in part)
    return {r["address"]: (r.get("first_observed_ts") or r.get("first_seen"))
            for r in engine.query(
                f"SELECT address, first_seen, first_observed_ts FROM wallets "
                f"WHERE chain=? AND address IN ({marks})", (chain, *part)) or []}


@safe({})
def non_traders(chain: str, wallets: list) -> dict:
    """{wallet: reason} for the wallets that move tokens and never trade
    (section 26) -- a transfer-only or airdrop-only wallet used to be missing
    from the rankings only by accident (it has no ledger book) and filed by
    cleanup as `insufficient`, never named.

    ONLY WHERE "NO TRADE" MEANS SOMETHING. RayTrack records every trade of a
    wallet the webhook streams (tracked) or whose history it read
    (backfilled); anywhere else "no trade" is "no trade SEEN", which is
    unknown, and unknown is not a finding. So a wallet qualifies with that
    coverage, at least NON_TRADER_MIN_TRANSFERS token transfers or funding
    hops, and zero recorded trades -- all checked in ONE batched read per
    200 wallets, trades included, so a caller's list cannot smuggle a trader
    in. "Self-transfer only" when every counterparty sits in the wallet's
    own operator group (POSSIBLE/LIKELY -- never a claim of one owner).

    Classifies; never deletes, never changes a flag.
    """
    from services import wallet_quality as wq
    from services import wallet_terminal as wt
    addrs = list(dict.fromkeys(norm_address(chain, w) for w in wallets or []
                               if w))
    if not addrs:
        return {}
    cov = wq.coverage_for(chain, addrs, {}) or {}
    seen = [a for a in addrs if (cov.get(a) or {}).get("coverage_mode")
            in (wt.COVERAGE_TRACKED, wt.COVERAGE_BACKFILLED)]
    moves: dict = {}
    others: dict = {}
    traded: set = set()
    # A movement with no recorded counterparty (an airdrop leg, say) still
    # counts as a movement, but it can never prove "self-transfer only".
    unnamed: set = set()
    for i in range(0, len(seen), 200):
        part = seen[i:i + 200]
        marks = ",".join("?" for _ in part)
        args = (chain, *part)
        # One statement: trades, transfers both ways, funding both ways --
        # grouped by counterparty so the self-transfer test needs no second
        # pass over the rows.
        for r in engine.query(
                f"SELECT 'x' AS k, wallet AS w, wallet AS o, COUNT(*) AS n "
                f"FROM trades WHERE chain=? AND wallet IN ({marks}) "
                f"GROUP BY wallet "
                f"UNION ALL SELECT 't', from_address, to_address, COUNT(*) "
                f"FROM token_transfers WHERE chain=? AND from_address IN "
                f"({marks}) GROUP BY from_address, to_address "
                f"UNION ALL SELECT 't', to_address, from_address, COUNT(*) "
                f"FROM token_transfers WHERE chain=? AND to_address IN "
                f"({marks}) GROUP BY to_address, from_address "
                f"UNION ALL SELECT 'f', src, dst, COUNT(*) FROM funding_edges "
                f"WHERE chain=? AND src IN ({marks}) GROUP BY src, dst "
                f"UNION ALL SELECT 'f', dst, src, COUNT(*) FROM funding_edges "
                f"WHERE chain=? AND dst IN ({marks}) GROUP BY dst, src",
                args * 5) or []:
            w, n = r.get("w"), int(r.get("n") or 0)
            if r.get("k") == "x":
                if n:
                    traded.add(w)
                continue
            o = r.get("o")
            if not w or o == w:
                continue
            moves[w] = moves.get(w, 0) + n
            if o:
                others.setdefault(w, set()).add(o)
            else:
                unnamed.add(w)
    found = [a for a in seen if a not in traded
             and moves.get(a, 0) >= NON_TRADER_MIN_TRANSFERS]
    if not found:
        return {}
    try:
        from services import operators
        ops = operators.assignments(
            chain, found + sorted({o for a in found
                                   for o in others.get(a) or ()})) or {}
    except Exception:                                        # noqa: BLE001
        ops = {}
    out: dict = {}
    for a in found:
        mode = (cov.get(a) or {}).get("coverage_mode")
        n, cps = moves[a], others.get(a) or set()
        op = (ops.get(a) or {}).get("operator_id")
        if op and cps and a not in unnamed and all(
                (ops.get(o) or {}).get("operator_id") == op for o in cps):
            out[a] = (f"self-transfer only: {n} transfers, every one with a "
                      f"wallet in its own operator group ({op}), and no trade "
                      f"while {mode}")
        else:
            who = (f" with {len(cps)} counterpart"
                   f"{'y' if len(cps) == 1 else 'ies'}" if cps else "")
            out[a] = (f"{n} transfers{who} and no trade while {mode} -- "
                      f"moves tokens, does not trade")
    return out


# --------------------------------------------------------- classification --

def classify(q: dict | None, *, dormant: bool, linked_through: str | None,
             first_seen: int | None, now: int,
             non_trader: str | None = None) -> tuple[str, str]:
    """(class, reason) for one wallet. Pure.

    `q` is `wallet_quality.assess` output, or None when the wallet has no
    recorded trades (no ledger to judge). `non_trader` is `non_traders`'
    reason for a wallet with no trade that moves tokens. Precedence:
    infrastructure, then non-trader, then linked, then the evidence ladder,
    then poor, then too-new, then insufficient -- each reason names the
    evidence it rests on. A dormant wallet is classified like any other;
    `_proposed` is what keeps its flag untouched.
    """
    from services import wallet_quality as wq
    if q and q.get("excluded_from_rankings"):
        return "infrastructure", ((q.get("infrastructure") or {}).get("why")
                                  or "infrastructure, not a trader")
    # Only for a wallet with no ledger: a stale reason must never relabel a
    # wallet that has since traded.
    if non_trader and q is None:
        return "non_trader", non_trader
    if linked_through:
        return "linked", linked_through
    ev = (q or {}).get("evidence_state")
    rank = wq.EVIDENCE_RANK.get(ev or "NEW", 0)
    why_good = "; ".join(((q or {}).get("why_notable") or [])[:3])
    # NOTABLE OR ABOVE: a rung appended past NOTABLE (EXCEPTIONAL) must not
    # fall through to "measured" for the crime of being better.
    if ev and rank >= wq.EVIDENCE_RANK.get("NOTABLE", len(wq.EVIDENCE_RANK)):
        return "notable", f"evidence {ev}: {why_good or 'top rung'}"
    if ev == "PROVEN":
        return "proven", f"evidence PROVEN: {why_good or 'proven rung'}"
    poor = next((c for c in ((q or {}).get("concern_detail") or [])
                 if c.get("code") == "POOR"), None)
    if poor:
        return "poor", f"POOR: {poor.get('why')}"
    if rank >= wq.EVIDENCE_RANK[wq.RANKING_GATE]:
        return "measured", f"evidence {ev}: {why_good or 'measured rung'}"
    if first_seen and now - int(first_seen) < RECENT_DAYS * 86400:
        days = (now - int(first_seen)) / 86400
        return "recent", (f"first seen {days:.0f} days ago -- too new to "
                          f"judge, not judged poor")
    if q is None:
        return "insufficient", ("no recorded trades -- its record is "
                                "unknown, not poor")
    missing = (((q.get("why_not") or {}).get("evidence") or {})
               .get("missing") or [])[:2]
    return "insufficient", (f"evidence {ev or 'NEW'}"
                            + (f": {'; '.join(missing)}" if missing else "")
                            + " -- unknown, not poor")


def _proposed(cls: str, dormant: bool) -> str | None:
    if dormant:
        return None              # section 21: never changed by cleanup
    return EXCLUDED if cls in EXCLUDE_CLASSES else ACTIVE


def _representatives(summ: dict, ops: dict) -> dict:
    """{wallet: reason} for every linked member that is NOT the one its
    group is counted through. The representative is the member with the
    most evidence (rung, then graded positions), ties by address."""
    from services import wallet_quality as wq
    members: dict = {}
    for key, op in ops.items():
        members.setdefault(op["operator_id"], []).append(key)
    out: dict = {}
    for op_id, keys in members.items():
        if len(keys) < 2:
            continue

        def order(k):
            s = summ.get(k) or {}
            return (-wq.EVIDENCE_RANK.get(s.get("evidence_state") or "NEW", 0),
                    -(s.get("graded_positions") or 0), k[1])
        rep = min(keys, key=order)
        st = ops[rep]["strength"]
        for k in keys:
            if k != rep:
                out[k] = (f"linked to {len(keys) - 1} other wallet(s) "
                          f"({op_id}, {st}); counted once, through "
                          f"{rep[1][:10]}...")
    return out


def _classify_population(run_id: int, now: int) -> dict:
    from data import registry
    from services import discovery_effectiveness as de
    from services import operators, wallet_quality as wq
    # The `linked` class reads operator assignments; bring them up to date
    # first (a no-op when no evidence moved since the last pass).
    operators.derive()
    pop, capped = population()
    summ: dict = {}
    ops: dict = {}
    for chain, addrs in pop.items():
        for i in range(0, len(addrs), wq.BATCH):
            part = addrs[i:i + wq.BATCH]
            quality = {}
            for a, got in wq.iter_wallets(chain, part, now=now):
                # An empty book is no record, not a NEW record: without a
                # trade there is nothing for a verdict to rest on, and the
                # wallet is counted as unknown rather than judged.
                if (got.get("book") or {}).get("trades"):
                    quality[a] = got["quality"]
            dormant = registry.known_dormant(chain, part) or {}
            firsts = _first_sightings(chain, part)
            every = _all_sources(chain, part)
            seen = _first_seen_rows(chain, part)
            plays = _strong_plays(chain, part)
            idle = non_traders(chain, [a for a in part if a not in quality])
            for a, op in (operators.assignments(chain, part) or {}).items():
                ops[(chain, a)] = op
            for a in part:
                q = quality.get(a)
                d_why = None
                if q and "DORMANT" in (q.get("characteristics") or []):
                    d_why = next((c["why"] for c in
                                  q.get("characteristic_detail") or []
                                  if c.get("label") == "DORMANT"), "dormant")
                d_why = d_why or dormant.get(a)
                src, ev, first_at = firsts.get(a) or (None, {}, None)
                summ[(chain, a)] = {
                    "q": q, "dormant": bool(d_why), "dormant_why": d_why,
                    "evidence_state": (q or {}).get("evidence_state"),
                    "trader_quality": (q or {}).get("trader_quality"),
                    "signal_quality": (q or {}).get("signal_quality"),
                    "expectancy_usd": (((q or {}).get("recency") or {})
                                       .get("all") or {}).get("expectancy_usd"),
                    "graded_positions": (((q or {}).get("recency") or {})
                                         .get("all") or {}).get(
                                             "graded_positions"),
                    "strong_plays": plays.get(a, 0),
                    "first_source": de.source_of(src, ev) if src else None,
                    "first_seen_at": first_at or seen.get(a),
                    "non_trader": (idle or {}).get(a),

                    "sources": every.get(a) or {},
                }
            if CHUNK_PAUSE_S:
                time.sleep(CHUNK_PAUSE_S)

    linked = _representatives(summ, ops)
    rows, counts, examples = [], {c: 0 for c in CLASSES}, {c: [] for c in CLASSES}
    changes = {"to_exclude": 0, "to_activate": 0, "unchanged": 0,
               "dormant_protected": 0}
    current = _current_flags(list(summ))
    for (chain, a), s in summ.items():
        cls, why = classify(s["q"], dormant=s["dormant"],
                            linked_through=linked.get((chain, a)),
                            first_seen=s["first_seen_at"], now=now,
                            non_trader=s["non_trader"])
        prop = _proposed(cls, s["dormant"])
        counts[cls] += 1
        if len(examples[cls]) < EXAMPLES_PER_CLASS:
            examples[cls].append({"chain": chain, "wallet": a, "reason": why,
                                  "dormant": s["dormant"]})
        cur = current.get((chain, a)) or ACTIVE
        if prop is None:
            changes["dormant_protected"] += 1
        elif prop == cur:
            changes["unchanged"] += 1
        elif prop == EXCLUDED:
            changes["to_exclude"] += 1
        else:
            changes["to_activate"] += 1
        ev = s["evidence_state"]
        sig = s["signal_quality"]
        rows.append((chain, a, cls, why[:300], run_id, now,
                     1 if s["dormant"] else 0,
                     (s["dormant_why"] or None) and str(s["dormant_why"])[:200],
                     (ops.get((chain, a)) or {}).get("operator_id"),
                     ev, wq.EVIDENCE_RANK.get(ev) if ev else None,
                     s["trader_quality"], sig,
                     wq.SIGNAL_RANK.get(sig) if sig else None,
                     s["expectancy_usd"], s["graded_positions"],
                     s["strong_plays"], s["first_source"], s["first_seen_at"],
                     engine.encode(s["sources"]) if s["sources"] else None,
                     prop, DERIVATION_VERSION))
    for i in range(0, len(rows), 200):
        # The classification fields are REPLACED, not COALESCEd: each is
        # this run's computed answer, and an unknown it computed (None) is
        # the truth now. The provenance is COALESCEd, and `ranking_flag`
        # is not in this statement at all -- a preview cannot change one.
        engine.executemany(
            "INSERT INTO wallet_classes(chain,wallet,class,reason,run_id,"
            "classified_at,dormant,dormant_why,operator_id,evidence_state,"
            "evidence_rank,trader_quality,signal_quality,signal_rank,"
            "expectancy_usd,graded_positions,strong_plays,first_source,"
            "first_seen_at,sources,proposed_flag,derivation_version) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,wallet) DO UPDATE SET class=excluded.class, "
            "reason=excluded.reason, run_id=excluded.run_id, "
            "classified_at=excluded.classified_at, dormant=excluded.dormant, "
            "dormant_why=excluded.dormant_why, "
            "operator_id=excluded.operator_id, "
            "evidence_state=excluded.evidence_state, "
            "evidence_rank=excluded.evidence_rank, "
            "trader_quality=excluded.trader_quality, "
            "signal_quality=excluded.signal_quality, "
            "signal_rank=excluded.signal_rank, "
            "expectancy_usd=excluded.expectancy_usd, "
            "graded_positions=excluded.graded_positions, "
            "strong_plays=excluded.strong_plays, "
            # The first sighting never changes (sightings are append-only)
            # but its NAME can: WINNER_EXCAVATION was OTHER until PLAYS
            # existed. So this run's mapping wins, and a run that could not
            # read the sighting keeps the stored one.
            "first_source=COALESCE(excluded.first_source, "
            "wallet_classes.first_source), "
            "first_seen_at=COALESCE(wallet_classes.first_seen_at, "
            "excluded.first_seen_at), "
            # Sightings are append-only, so this run's set is the whole
            # set; a run that read none keeps the last one it had.
            "sources=COALESCE(excluded.sources, wallet_classes.sources), "
            "proposed_flag=excluded.proposed_flag, "
            "derivation_version=excluded.derivation_version",
            rows[i:i + 200])
        if CHUNK_PAUSE_S:
            time.sleep(CHUNK_PAUSE_S)
    return {"population": len(summ), "capped": capped,
            "classified": len(rows), "counts": counts,
            "examples": examples, "changes": changes}


def _current_flags(keys: list) -> dict:
    by: dict = {}
    for chain, a in keys:
        by.setdefault(chain, []).append(a)
    out: dict = {}
    for chain, addrs in by.items():
        for i in range(0, len(addrs), 200):
            part = addrs[i:i + 200]
            marks = ",".join("?" for _ in part)
            for r in engine.query(
                    f"SELECT wallet, ranking_flag FROM wallet_classes WHERE "
                    f"chain=? AND wallet IN ({marks})", (chain, *part)) or []:
                out[(chain, r["wallet"])] = r.get("ranking_flag")
    return out


# ------------------------------------------------------------------ runs --

def _run_row(run_id: int) -> dict | None:
    r = engine.one("SELECT * FROM wallet_cleanup_runs WHERE id=?", (run_id,))
    if not r:
        return None
    for k in ("counts", "examples", "changes", "applied"):
        r[k] = engine.decode(r.get(k))
    return r


def _execute_preview(run_id: int) -> None:
    now = _now()
    try:
        got = _classify_population(run_id, now)
        engine.execute(
            "UPDATE wallet_cleanup_runs SET state=?, finished_at=?, "
            "population=?, classified=?, counts=?, examples=?, changes=?, "
            "error=? WHERE id=?",
            ("previewed", _now(), got["population"], got["classified"],
             engine.encode(got["counts"]), engine.encode(got["examples"]),
             engine.encode({**got["changes"], "capped": got["capped"]}),
             None, run_id), write=True)
    except Exception as e:                                   # noqa: BLE001
        engine.execute(
            "UPDATE wallet_cleanup_runs SET state=?, finished_at=?, error=? "
            "WHERE id=?", ("failed", _now(),
                           f"{type(e).__name__}: {str(e)[:160]}", run_id),
            write=True)
    finally:
        if _lock.locked():
            _lock.release()


def preview(by: str | None = None, *, wait: bool = True) -> dict:
    """Classify the whole population and store a preview. Changes no flag.

    One run at a time: a second request while one is running gets the
    running one back rather than a second pass over the same wallets.
    `wait=False` runs on a thread (the dashboard route); the run row says
    when it finished.
    """
    if not _lock.acquire(blocking=False):
        return {"ok": False, "why": "a cleanup run is already in progress",
                "run": last_run()}
    try:
        run_id = engine.returning_id(
            "INSERT INTO wallet_cleanup_runs(state,created_at,created_by,"
            "derivation_version) VALUES(?,?,?,?)",
            ("running", _now(), (by or "dashboard")[:80], DERIVATION_VERSION))
    except Exception:
        _lock.release()
        raise
    if not run_id:
        _lock.release()
        return {"ok": False, "why": "the store did not accept a run row"}
    if wait:
        _execute_preview(run_id)
    else:
        threading.Thread(target=_execute_preview, args=(run_id,),
                         daemon=True, name="wallet-cleanup").start()
    return {"ok": True, "run": _run_row(run_id)}


#: How often the population is classified with nobody pressing anything.
#: Discovery effectiveness and the Cleanup page read the classification,
#: and until this ran on a clock both were exactly as old as the last
#: click of "Cleanup preview" -- wallets were never classified on their own.
CLASSIFY_EVERY_S = 24 * 3600
#: A scheduled run that FAILED is tried again after this, not a day later.
CLASSIFY_RETRY_S = 6 * 3600
#: A run still 'running' after this belonged to a process that died.
RUN_STALE_S = 3 * 3600
#: `created_by` of a scheduled run, so a person's runs can be told apart.
SCHEDULE_BY = "schedule"


def scheduled_preview(now: int | None = None) -> dict:
    """Classify the population at most once a day, from the wallet-alpha
    loop (app.py, in a thread). Changes no flag -- it is a preview.

    NEVER SUPERSEDES A PERSON'S PENDING PREVIEW. `apply` only takes the
    NEWEST run, and a preview rewrites every wallet's `run_id`: a scheduled
    run landing on top of a preview somebody is reading would make their
    Apply refuse ("not the newest preview") and leave nothing for it to
    apply. So while the newest run is a person's finished, unapplied
    preview still inside PREVIEW_TTL_S, this waits; and it never starts
    while a run is in progress.
    """
    t = int(now or _now())
    last = engine.one(
        "SELECT id, state, created_at, created_by, finished_at, applied_at "
        "FROM wallet_cleanup_runs ORDER BY id DESC LIMIT 1")
    if last:
        state = last.get("state")
        age = t - int(last.get("created_at") or 0)
        if state == "running" and age < RUN_STALE_S:
            return {"ran": False, "why": "a cleanup run is in progress",
                    "run": last["id"]}
        human = (last.get("created_by") or "") != SCHEDULE_BY
        if (human and state == "previewed" and not last.get("applied_at")
                and t - int(last.get("finished_at") or 0) <= PREVIEW_TTL_S):
            return {"ran": False, "run": last["id"],
                    "why": f"run #{last['id']} is a person's preview "
                           f"awaiting Apply; not superseded"}
        wait = CLASSIFY_RETRY_S if state == "failed" else CLASSIFY_EVERY_S
        if state != "running" and age < wait:
            return {"ran": False, "run": last["id"],
                    "why": f"classified {age // 3600}h ago"}
    got = preview(by=SCHEDULE_BY, wait=True)
    run = got.get("run") or {}
    return {"ran": bool(got.get("ok")), "why": got.get("why"),
            "run": run.get("id"), "state": run.get("state"),
            "classified": run.get("classified")}


def apply(run_id: int | None = None, by: str | None = None) -> dict:
    """Apply the NEWEST preview: change ACTIVE/EXCLUDED flags, nothing else.

    Refused when the preview is not the newest run, not finished, already
    applied, or older than PREVIEW_TTL_S -- applying a stale picture of the
    population would change flags nobody was shown. Dormant wallets are
    skipped in the statement itself (`dormant=0`), and no row is deleted.
    """
    latest = engine.one("SELECT id FROM wallet_cleanup_runs "
                        "ORDER BY id DESC LIMIT 1")
    if not latest:
        return {"ok": False, "why": "no preview has been run"}
    rid = int(run_id or latest["id"])
    run = _run_row(rid)
    if not run:
        return {"ok": False, "why": f"no cleanup run #{rid}"}
    if rid != int(latest["id"]):
        return {"ok": False, "why": f"run #{rid} is not the newest preview "
                                    f"(#{latest['id']}); preview again"}
    if run["state"] != "previewed":
        return {"ok": False, "why": f"run #{rid} is {run['state']}, not a "
                                    f"finished preview"}
    if _now() - int(run.get("finished_at") or 0) > PREVIEW_TTL_S:
        return {"ok": False, "why": f"run #{rid} is older than "
                                    f"{PREVIEW_TTL_S // 3600}h; preview again"}
    if not _lock.acquire(blocking=False):
        return {"ok": False, "why": "a cleanup run is in progress"}
    try:
        now = _now()
        who = (by or "dashboard")[:80]
        rows = engine.query(
            "SELECT chain, wallet, proposed_flag, ranking_flag FROM "
            "wallet_classes WHERE run_id=? AND dormant=0 AND "
            "proposed_flag IS NOT NULL", (rid,)) or []
        todo = [r for r in rows
                if (r.get("ranking_flag") or ACTIVE) != r["proposed_flag"]]
        done = {"excluded": 0, "activated": 0}
        for i in range(0, len(todo), 200):
            part = todo[i:i + 200]
            engine.executemany(
                "UPDATE wallet_classes SET ranking_flag=?, flag_changed_at=?, "
                "flag_changed_by=?, flag_run_id=? WHERE chain=? AND wallet=? "
                "AND run_id=? AND dormant=0",
                [(r["proposed_flag"], now, who, rid, r["chain"], r["wallet"],
                  rid) for r in part])
            for r in part:
                done["excluded" if r["proposed_flag"] == EXCLUDED
                     else "activated"] += 1
            if CHUNK_PAUSE_S:
                time.sleep(CHUNK_PAUSE_S)
        done["unchanged"] = len(rows) - len(todo)
        engine.execute(
            "UPDATE wallet_cleanup_runs SET state=?, applied_at=?, "
            "applied_by=?, applied=? WHERE id=?",
            ("applied", now, who, engine.encode(done), rid), write=True)
    finally:
        _lock.release()
    try:
        from services import top_wallets
        top_wallets.clear_cache()   # the flag is read at build time
    except Exception:                                        # noqa: BLE001
        pass
    return {"ok": True, "run": _run_row(rid), "applied": done}


@safe(None)
def last_run() -> dict | None:
    r = engine.one("SELECT id FROM wallet_cleanup_runs ORDER BY id DESC "
                   "LIMIT 1")
    return _run_row(int(r["id"])) if r else None


@safe({})
def wallets(*, run_id: int | None = None, cls: str | None = None,
            limit: int = 100, offset: int = 0) -> dict:
    """One run's classified wallets, optionally one class. Store reads."""
    where, args = ["1=1"], []
    if run_id:
        where.append("run_id=?")
        args.append(int(run_id))
    if cls and cls in CLASSES:
        where.append("class=?")
        args.append(cls)
    w = " AND ".join(where)
    total = int(engine.scalar(f"SELECT COUNT(*) AS n FROM wallet_classes "
                              f"WHERE {w}", tuple(args), default=0) or 0)
    rows = engine.query(
        f"SELECT chain, wallet, class, reason, dormant, operator_id, "
        f"evidence_state, proposed_flag, ranking_flag, classified_at, "
        f"flag_changed_at, flag_changed_by FROM wallet_classes WHERE {w} "
        f"ORDER BY class, wallet LIMIT ? OFFSET ?",
        tuple(args + [int(limit), int(offset)])) or []
    return {"rows": rows, "total": total, "classes": list(CLASSES)}


def vocabulary() -> dict:
    return {"classes": list(CLASSES), "exclude_classes": list(EXCLUDE_CLASSES),
            "recent_days": RECENT_DAYS, "preview_ttl_s": PREVIEW_TTL_S,
            "note": ("Apply changes only the ACTIVE/EXCLUDED ranking flag. "
                     "No wallet is deleted, and dormant wallets are never "
                     "excluded or changed.")}
