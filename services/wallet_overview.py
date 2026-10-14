"""The Wallets overview: WHO IS GOOD, WHY, and on HOW MUCH EVIDENCE -- counted
on the server, never by a page that fetched every row.

Section 36. The owner's tiles are Proven, Notable, Consistent, Dormant,
Freshies, Whales and Rich, each LINKING TO THE LIST IT COUNTS. A tile that
says 12 and opens a list of 9 is two answers to one question, so every
count here is produced by the same reader as the list behind its link:

* EVIDENCE rungs (consistent, proven, notable; measured rides along for the
  note) are `top_wallets.top_wallets(period="all", min_evidence=RUNG)` with
  the Top Traders page's own defaults (`LIST_ARGS`) -- the total of exactly
  the rows `/admin/top-wallets?period=all&min_evidence=RUNG` lists. That
  build examines the most active wallets (`MAX_CANDIDATES`) with at least
  `MIN_TRADES` trades; when more qualified than were examined the counts
  are floors and the payload says so.
* CHARACTERISTICS (DORMANT, FRESHIE, WHALE, RICH) are counted over the
  STORED VERDICTS (`wallet_verdicts.characteristics`, written by the
  evaluator from `wallet_quality.characteristics`, the one decider) -- the
  same table and the same `CAST(characteristics AS TEXT) LIKE` that
  `members()` lists the Freshies, Whales, Rich and classified-dormant pages
  from. (They used to be decided LIVE over the 5,000 most recent registry
  wallets, which no list could reproduce.)
* LEADERS are the measured-or-better rows of that same Top Traders read,
  ordered evidence first, then trader quality, then P&L, each with its WHY
  and the size of the evidence behind it.

The 2026-10-09 brief took the tiles and "Who is good" off the Wallets page
(the route stays): "good" now has ONE meaning, the good-wallet roster, and
`members("GOOD")` lists exactly its rows for the Good wallets tab, with
`tracked="no"` as the owner's shortlist of good wallets nobody tracks yet.
The 2026-10-10 report ("it shows only one? earlier it was showing 50 ish")
added WORTH WATCHING (`members("WATCH")`, `wallet_roster.watch_sql`):
measured, profitable, not vetoed, not good yet -- never announced and never
counted as good. The 2026-10-11 spec ("Good Wallets must contain ONLY
wallets that pass the canonical quality rules") took it OFF the Good page:
it is its own research list (More -> Worth watching), and the mixed
GOOD_OR_WATCH view is gone.

THE WINDOW RECORDS (the same spec's "Quick 30D / 60D / 90D win-rate
selector"). `members(..., horizon="60d")` attaches each listed wallet's
record for that window from `window_records`: ONE batched ledger read per
chain for the page (`wallet_ledger.ledgers` + `wallet_quality.coverage_for`
+ `wallet_ledger.horizons`), cached `RECORD_TTL` per wallet with a per-chain
build lock, so switching 30D -> 60D -> 90D re-reads nothing. The win rate is
the ledger's POSITION win rate (graded completed positions closed inside
the window at a profit), never the sell-based `win_rate`; a window the
ledger refuses (coverage, truncation) is INSUFFICIENT with its reason, and
fewer than `WIN_RATE_MIN_GRADED` graded positions is INSUFFICIENT too --
never a 0%.

No provider is called. Cached per chain for `TTL` seconds: the evidence half
replays ledgers (through the Top Traders cache) and neither half moves by
the minute.
"""
from __future__ import annotations

import threading
import time

from data import engine
from data.models import norm_address
from data.repo import safe
from services import wallet_quality as _wq

TTL = 600
#: Wallets in the "Who is good" table.
LEADERS = 10
#: WHY bullets per leader: the checkable figures, not the whole list.
WHY_BULLETS = 3
#: The most a characteristic list serves per page.
PAGE_MAX = 200

_cache: dict = {}
_lock = threading.Lock()

#: The overview's own rungs, named by the vocabulary the engine serves. A
#: rung counts every wallet AT OR ABOVE it ("consistent" includes proven).
ROLLUPS = (("measured", "MEASURED"), ("consistent", "CONSISTENT"),
           ("proven", "PROVEN"), ("notable", "NOTABLE"),
           ("exceptional", "EXCEPTIONAL"))

#: The Top Traders page's defaults (`TopWallets.tsx` `empty`), so a tile and
#: the list its link opens are one reader with one set of arguments.
LIST_ARGS = {"min_sample": 3, "measured_only": True, "evidence_gate": True,
             "include_excluded": False}

#: The orders a characteristic list offers. Unknown sorts last in each.
MEMBER_ORDERS = ("evidence", "worth", "realised", "recent")

#: The Good wallets page's win-rate windows (the 2026-10-11 spec). Each is a
#: LEDGER horizon, never a second clock, so a window the ledger refuses is
#: refused here with the ledger's own reason (60D is never answered with
#: 30D). `test_the_win_rate_selector_...` holds the page's fallback to it.
WIN_HORIZONS = ("30d", "60d", "90d")
#: A win rate needs a sample before it is a finding: fewer graded completed
#: positions in the window than this is INSUFFICIENT, never a percentage --
#: two lucky round trips are not a "100% win rate". The floor a concern
#: needs (`wallet_quality.CONCERN_MIN_POSITIONS`), one number for both.
WIN_RATE_MIN_GRADED = _wq.CONCERN_MIN_POSITIONS
#: How long a wallet's window records are reused. A page that switches
#: 30D -> 60D -> 90D, or re-polls, reads no trades inside it.
RECORD_TTL = 600
#: Wallets per ledger batch (`wallet_ledger.ledgers` caps one at 500; 100
#: is one trades read, the size `wallet_quality.iter_wallets` uses).
RECORD_BATCH = 100

_rec_cache: dict = {}
#: One build at a time PER CHAIN (the top_wallets lesson): five cold
#: requests for one page were five replays of every wallet on it.
_rec_builds: dict = {}
_rec_guard = threading.Lock()


def _rec_lock(chain: str) -> threading.Lock:
    with _rec_guard:
        return _rec_builds.setdefault(chain, threading.Lock())


def _win_record(h: dict | None, horizon: str) -> dict:
    """One wallet's win rate over one window, copied from the ledger's
    horizon row -- no arithmetic of its own. A WIN is a graded (fully
    priced) completed position that closed inside the window with realised
    > 0 (`position_win_rate`)."""
    hu = horizon.upper()
    base = {"horizon": horizon, "state": "not_measured", "why": "",
            "win_rate": None, "closed": None, "graded": None,
            "ungraded": None, "winning": None, "losing": None,
            "tokens": None, "realised_usd": None,
            "days_covered": (h or {}).get("days_covered")}
    if not h:
        return {**base, "why": "no recorded trade"}
    if h.get("state") == "insufficient":
        # Coverage or truncation: the ledger REFUSED the window. Its figures
        # cover a shorter span, so none is copied -- shown under a 60D label
        # they would be 60D answered with 41D.
        # The ledger's sentence ends "The figures shown cover those N
        # days." for pages that show them; this one shows none, so that
        # sentence would be a claim about figures nobody sees.
        why = (h.get("why") or f"{hu} unavailable").split(
            " The figures shown cover", 1)[0]
        return {**base, "state": "insufficient", "why": why}
    if h.get("state") == "not_measured":
        return {**base, "why": h.get("why") or f"no recorded trade in {hu}"}
    counts = {"closed": h.get("closed_positions"),
              "graded": h.get("graded_positions"),
              "ungraded": h.get("ungraded_positions"),
              "winning": h.get("winning_positions"),
              "losing": h.get("losing_positions"),
              "tokens": h.get("graded_tokens"),
              "realised_usd": h.get("realised_positions_usd")}
    closed, graded = counts["closed"] or 0, counts["graded"] or 0
    if not closed:
        return {**base, **counts,
                "why": f"no completed position closed in {hu}"}
    if not graded:
        return {**base, **counts, "state": "insufficient",
                "why": (f"{closed} completed position{'' if closed == 1 else 's'} "
                        f"closed in {hu}, none with a fully priced result")}
    if graded < WIN_RATE_MIN_GRADED:
        return {**base, **counts, "state": "insufficient",
                "why": (f"{graded} graded completed position"
                        f"{'' if graded == 1 else 's'} in {hu}; a win rate "
                        f"needs {WIN_RATE_MIN_GRADED}")}
    extra = h.get("why") or ""
    return {**base, **counts, "state": "measured",
            "win_rate": h.get("position_win_rate"),
            "why": (f"{counts['winning']} of {graded} graded completed "
                    f"positions closed in {hu} at a profit"
                    + (f" ({extra})" if extra else ""))}


def _life_record(h: dict | None) -> dict:
    """Consistency over the wallet's whole RECORDED history (the ledger
    now): profit factor and how much of the profit one trade or one token
    carries. Under `CONCERN_MIN_POSITIONS` graded positions the ratios are
    withheld -- a profit factor over three trades is not a finding."""
    from services import wallet_quality as wq
    keys = ("profit_factor", "profit_factor_note", "outlier_share_pct",
            "best_token_share_pct", "pnl_excl_best_usd")
    out = {"state": "not_measured", "why": "no recorded trade",
           "graded": None, "tokens": None, **{k: None for k in keys}}
    if not h:
        return out
    if h.get("state") in ("insufficient", "not_measured"):
        return {**out, "state": h["state"], "why": h.get("why") or out["why"]}
    graded = h.get("graded_positions") or 0
    out.update(graded=graded, tokens=h.get("graded_tokens"))
    if graded < wq.CONCERN_MIN_POSITIONS:
        return {**out, "state": "insufficient",
                "why": (f"{graded} graded completed position"
                        f"{'' if graded == 1 else 's'} recorded; consistency "
                        f"needs {wq.CONCERN_MIN_POSITIONS}")}
    return {**out, **{k: h.get(k) for k in keys}, "state": "measured",
            "why": ""}


def _build_records(chain: str, addrs: list) -> dict:
    """The window records for `addrs`, a ledger batch at a time. Store
    reads only (`ledgers`, `coverage_for`); raises on a failed read so the
    caller says "could not be read" rather than "no trades"."""
    from services import wallet_ledger as wl
    from services import wallet_quality as wq
    out: dict = {}
    for i in range(0, len(addrs), RECORD_BATCH):
        part = addrs[i:i + RECORD_BATCH]
        books = wl.ledgers(chain, part)
        if books is None:
            raise RuntimeError("the ledger batch could not be read")
        cov = wq.coverage_for(chain, part, books) or {}
        for a in part:
            book = books.get(a)
            if not book:
                # `ledger` is @safe({}): an EMPTY book is a replay that
                # failed, never "no trades" (a wallet with none still gets a
                # book, and its windows say "no recorded trade").
                gone = {"state": "unavailable",
                        "why": "its ledger could not be read"}
                out[a] = {**{h: {**_win_record(None, h), **gone}
                             for h in WIN_HORIZONS},
                          "lifetime": {**_life_record(None), **gone},
                          "last_trade_ts": None}
                continue
            c = cov.get(a) or {}
            hz = wl.horizons(book, wanted=(*WIN_HORIZONS, "all"),
                             observed_from=c.get("observed_from"),
                             history_complete=bool(c.get("history_complete")))
            out[a] = {**{h: _win_record(hz.get(h), h) for h in WIN_HORIZONS},
                      "lifetime": _life_record(hz.get("all")),
                      "last_trade_ts": (book.get("totals") or {}).get(
                          "last_trade_ts")}
    return out


def window_records(chain: str, wallets: list) -> dict | None:
    """{address: {"30d": rec, "60d": rec, "90d": rec, "lifetime": rec,
    "last_trade_ts": ts}} for one chain's wallets -- the visible page, not
    the store. Cached per wallet for `RECORD_TTL`; the misses are ONE ledger
    batch under a per-chain build lock. None when the read failed: a failed
    read is never a finding, so the caller must not read it as "no trades"."""
    try:
        ch = (chain or "").strip().lower()
        addrs = list(dict.fromkeys(norm_address(ch, w) for w in wallets or [] if w))
        out: dict = {}

        def take(keys: list) -> list:
            t = time.time()
            miss = []
            with _lock:
                for a in keys:
                    hit = _rec_cache.get((ch, a))
                    if hit and t - hit[0] < RECORD_TTL:
                        out[a] = hit[1]
                    else:
                        miss.append(a)
            return miss

        miss = take(addrs)
        if not miss:
            return out
        with _rec_lock(ch):
            # SECOND LOOK, INSIDE THE LOCK: whoever was ahead of us may have
            # built these wallets while we waited.
            miss = take(miss)
            if miss:
                built = _build_records(ch, miss)
                t = time.time()
                with _lock:
                    # Bounded by what pages showed: expired entries go.
                    for k in [k for k, v in _rec_cache.items()
                              if t - v[0] >= RECORD_TTL]:
                        del _rec_cache[k]
                    for a, e in built.items():
                        _rec_cache[(ch, a)] = (t, e)
                out.update(built)
        return out
    except Exception as e:                                   # noqa: BLE001
        print("[wallet_overview] window records failed", type(e).__name__,
              str(e)[:120])
        return None


def _registry_total(chain: str | None) -> int:
    if chain:
        return int(engine.scalar("SELECT COUNT(*) FROM wallets WHERE chain=?",
                                 (chain,)) or 0)
    return int(engine.scalar("SELECT COUNT(*) FROM wallets") or 0)


def _rung_total(tw, chain: str | None, floor: str) -> int:
    got = tw.top_wallets(chain=chain, period="all", min_evidence=floor,
                         limit=1, offset=0, **LIST_ARGS) or {}
    return int(got.get("total") or 0)


def _leaders(tw, wq, chain: str | None) -> list:
    """The measured-or-better wallets the Top Traders list holds, best
    evidence first. Copies of its rows' fields, never re-derived."""
    got = tw.top_wallets(chain=chain, period="all", min_evidence="MEASURED",
                         order_by="consistency", limit=tw.MAX_CANDIDATES,
                         offset=0, **LIST_ARGS) or {}
    rows = list(got.get("rows") or [])
    ev, qr = wq.EVIDENCE_RANK, wq.QUALITY_RANK

    def key(r):
        pnl = r.get("total_pnl_usd")
        return (ev.get(r.get("evidence_state") or "", -1),
                qr.get(r.get("trader_quality") or "", -1),
                pnl is not None, pnl if pnl is not None else 0.0)
    rows.sort(key=key, reverse=True)
    out = []
    try:
        from data import nicknames as _nn
        names = _nn.many([r.get("wallet") for r in rows[:LEADERS]]) or {}
    except Exception:                                        # noqa: BLE001
        names = {}
    for r in rows[:LEADERS]:
        out.append({
            "chain": r.get("chain"), "wallet": r.get("wallet"),
            "nickname": names.get(r.get("wallet")),
            "evidence_state": r.get("evidence_state"),
            "evidence_next": r.get("evidence_next"),
            "trader_quality": r.get("trader_quality"),
            # The verdicts the engine may add (follow, lifetime quality,
            # recent form): carried when the row has them, never invented.
            "follow_state": r.get("follow_state"),
            "lifetime_quality": r.get("lifetime_quality"),
            "recent_form": r.get("recent_form"),
            "form_90d": r.get("form_90d"),
            "why": [str(w) for w in (r.get("why_notable") or []) if w][:WHY_BULLETS],
            "graded_positions": r.get("graded_positions"),
            "closed_positions": r.get("closed_positions"),
            "graded_tokens": r.get("graded_tokens"),
            "days_covered": r.get("days_covered"),
            "data_confidence": r.get("data_confidence"),
            "total_pnl_usd": r.get("total_pnl_usd"),
            "characteristics": r.get("characteristics") or [],
        })
    return out


def _evidence(chain: str | None) -> dict:
    from services import top_wallets as tw
    from services import wallet_quality as wq
    # The whole examined set, every state, for the per-state breakdown and
    # the universe note. The rungs below read the LIST, not this.
    got = tw.top_wallets(chain=chain, period="all", min_sample=0,
                         limit=tw.MAX_CANDIDATES, offset=0,
                         measured_only=False, evidence_gate=False,
                         include_excluded=True) or {}
    rows = got.get("rows") or []
    by_state = {s: 0 for s in wq.EVIDENCE_STATES}
    for r in rows:
        st = r.get("evidence_state")
        if st in by_state:
            by_state[st] += 1
    roll = {name: _rung_total(tw, chain, floor) for name, floor in ROLLUPS}
    uni = got.get("universe") or {}
    considered, qualified = uni.get("considered") or 0, uni.get("qualified") or 0
    complete = considered >= qualified
    return {
        "by_state": by_state, **roll,
        "links": {name: {"period": "all", "min_evidence": floor}
                  for name, floor in ROLLUPS},
        "leaders": _leaders(tw, wq, chain),
        "examined": len(rows), "qualified": qualified,
        "considered": considered, "complete": complete,
        "excluded_infrastructure": sum(1 for r in rows
                                       if r.get("excluded_from_rankings")),
        "built_at": uni.get("built_at"),
        "note": (f"From the ledger of the {considered} most active wallets with "
                 f"{tw.MIN_TRADES}+ recorded trades"
                 + ("" if complete else
                    f" ({qualified} qualified, so every count is a floor)")
                 + ". Each rung counts exactly the Top Traders list its tile "
                   "opens; exchanges and machinery are left out. A wallet "
                   "with fewer trades cannot reach MEASURED."),
    }


# ------------------------------------------------- characteristic lists --
#
# JSON_ is JSONB on Postgres, where a bare LIKE on the column is a type
# error; CAST(... AS TEXT) renders the array as text on both backends
# (`data-store.md`). The label is matched WITH its quotes, so RICH can never
# match inside another word.

def _like(label: str) -> str:
    return f'%"{label}"%'


#: The good-wallet roster as a list (the 2026-10-09 brief): not a
#: characteristic of the verdict but membership of `wallet_roster`, so the
#: Good wallets tab, its count and `wallet_roster.good_count()` are one set.
GOOD = "GOOD"
#: WORTH WATCHING (the 2026-10-10 report, "it shows only one? earlier it was
#: showing 50 ish"): MEASURED+ evidence, a positive realised P&L, not vetoed,
#: not on the roster -- `wallet_roster.watch_sql`, the rule's one home. Its
#: own research list since the 2026-10-11 spec ("Do NOT mix unqualified
#: candidates or merely promising wallets into the Good Wallets roster
#: view"): the GOOD_OR_WATCH mix that was the Good page's default is gone,
#: and asking for it is a 400.
WATCH = "WATCH"
#: The labels that list a tier: each row says which tier and why, and
#: carries whether somebody already tracks it (the Track button).
TIERED = (GOOD, WATCH)

#: The Tracked filter: every member, or only those nobody tracks yet (the
#: owner's shortlist of wallets to add).
TRACKED = ("all", "no")


def labels() -> list[str]:
    from services import wallet_quality as wq
    return [*wq.CHARACTERISTICS, *TIERED]


def _label(label: str | None) -> str | None:
    lab = (label or "").strip().upper()
    return lab if lab in labels() else None


def _tracked_set() -> set | None:
    """Every address somebody tracks, every chain -- the webhook's own set
    (`personal`), which the Tracked tab and every alert read. None when it
    could not be read: unknown, never "nobody tracks anything"."""
    try:
        import personal
        return set(personal.tracked_addresses(None))
    except Exception:                                        # noqa: BLE001
        return None


def _members_where(label: str, chain: str | None,
                   mine: set | None = None) -> tuple[str, list]:
    """`mine`: the tracked addresses to leave out (the "not tracked yet"
    filter), or None for every member."""
    from services import wallet_roster as _wr
    if label == GOOD:
        # The roster ROW, never a second reading of the verdict: a wallet
        # judged good here by a re-derivation and not by `observe` would
        # make the tab and the roster's count two answers to one question.
        where: list = [_wr.ON_ROSTER_SQL]
        args: list = []
    elif label == WATCH:
        sql, args = _wr.watch_sql()
        where = [f"({sql})"]
    else:
        where, args = ["CAST(v.characteristics AS TEXT) LIKE ?"], [_like(label)]
    if chain:
        where.append("v.chain = ?")
        args.append(chain)
    if mine:
        # Bound inline like the backfill's tier: a few hundred addresses,
        # far under SQLite's variable limit.
        where.append(f"v.wallet NOT IN ({','.join('?' * len(mine))})")
        args.extend(sorted(mine))
    return " AND ".join(where), args


def _characteristics(chain: str | None, total: int) -> dict:
    """Wallets per characteristic, over the stored verdicts, in ONE read."""
    from services import wallet_quality as wq
    labels = list(wq.CHARACTERISTICS)
    sums = ", ".join(
        f"SUM(CASE WHEN CAST(characteristics AS TEXT) LIKE ? THEN 1 ELSE 0 END)"
        f" AS c{i}" for i in range(len(labels)))
    where, args = ("WHERE chain = ?", [chain]) if chain else ("", [])
    row = engine.one(f"SELECT COUNT(*) AS n, {sums} FROM wallet_verdicts {where}",
                     tuple([_like(lab) for lab in labels] + args)) or {}
    has = ("EXISTS (SELECT 1 FROM trades t WHERE t.chain=w.chain "
           "AND t.wallet=w.address)")
    traded = engine.scalar(
        f"SELECT COUNT(*) FROM wallets w WHERE "
        + ("w.chain = ? AND " if chain else "") + has,
        tuple([chain] if chain else []), default=None)
    examined = int(row.get("n") or 0)
    traded = None if traded is None else int(traded)
    complete = traded is not None and examined >= traded
    return {**{lab.lower(): int(row.get(f"c{i}") or 0)
               for i, lab in enumerate(labels)},
            "examined": examined, "with_trades": traded, "of": total,
            "complete": complete,
            "note": ("Counted over the stored verdicts the quality engine "
                     "writes for every wallet with a recorded trade: dormant "
                     "against the wallet's own rhythm, fresh from its first "
                     "transaction, whale $100K+ and rich $20K+ from the "
                     "largest known figure (unknown is never small). Each "
                     "tile opens exactly the wallets it counts."
                     + ("" if complete else
                        f" {examined} of {traded if traded is not None else '?'} "
                        "wallets with trades have a verdict so far, so these "
                        "are floors."))}


@safe({"rows": [], "total": 0, "error": "the list could not be read"})
def members(label: str, chain: str | None = None, *, limit: int = 50,
            offset: int = 0, order: str = "evidence",
            tracked: str = "all", horizon: str | None = None) -> dict:
    """The wallets whose STORED verdict carries `label` (DORMANT, FRESHIE,
    WHALE, RICH): the list behind the overview's tile, read from the same
    rows the tile counts. GOOD is the good-wallet roster (`wallet_roster`),
    so its total is `wallet_roster.good_count()`, and every row carries the
    roster's quality word (`good_label`) and reason; WATCH is worth watching
    (`tiers` counts each, `tier`/`tier_why` on every row). `tracked="no"`
    leaves out every wallet somebody already tracks. Stored reads only, a
    few COUNTs plus one page read and the nickname map, whatever the page
    size -- unless `horizon` (one of `WIN_HORIZONS`) asks for the PAGE's
    window records, which are one batched, cached ledger read per chain
    (`window_records`)."""
    from services import wallet_quality as wq
    from services import wallet_roster as _wr
    lab = _label(label)
    if not lab:
        return {"rows": [], "total": 0, "label": label,
                "error": f"label must be one of {labels()}"}
    order = order if order in MEMBER_ORDERS else "evidence"
    tracked = tracked if tracked in TRACKED else "all"
    good = lab in TIERED
    mine = _tracked_set() if (good or tracked == "no") else None
    if tracked == "no" and mine is None:
        # Read as "nobody tracks anything" this would list tracked wallets
        # under a filter promising none -- a failed read shown as a finding.
        return {"rows": [], "total": None, "label": lab, "chain": chain,
                "tracked": tracked, "tiers": None, "not_tracked": None,
                "error": ("who is tracked could not be read, so the wallets "
                          "not tracked yet cannot be listed")}

    def count(label: str, skip: set | None) -> int:
        w, a = _members_where(label, chain, skip)
        return int(engine.scalar(
            f"SELECT COUNT(*) FROM wallet_verdicts v WHERE {w}",
            tuple(a), default=0) or 0)

    skip = mine if tracked == "no" else None
    where, args = _members_where(lab, chain, skip)
    total = count(lab, skip)
    tiers = not_tracked = None
    if good:
        # Each tier's count, from THIS reader under the SAME chain and
        # Tracked filter as the list: a number that says 41 opens a list of
        # 41. The tiers never overlap and are never summed into one "good".
        tiers = {"good": count(GOOD, skip), "watch": count(WATCH, skip)}
        # "Not tracked yet · N" for THIS tier; None when who is tracked
        # could not be read -- never 0.
        not_tracked = None if mine is None else (
            total if tracked == "no" else count(lab, mine))
    rank = " ".join(f"WHEN '{s}' THEN {i}" for s, i in wq.EVIDENCE_RANK.items())
    ev = f"CASE v.evidence_state {rank} ELSE -1 END"
    by = {"evidence": f"{ev} DESC, v.realised_usd IS NULL, v.realised_usd DESC",
          "worth": "w.worth_usd IS NULL, w.worth_usd DESC",
          "realised": "v.realised_usd IS NULL, v.realised_usd DESC",
          "recent": "w.last_seen IS NULL, w.last_seen DESC"}[order]
    lim = max(1, min(int(limit or 50), 5000))
    # A good wallet carries when it entered the roster, the roster's quality
    # word and its own reason -- the words the Home-group card printed, not
    # a re-derivation.
    rcols = (", r.entered_at AS good_since, r.reason AS good_why, "
             "r.label AS good_label, r.wallet AS roster_wallet") if good else ""
    rjoin = (" LEFT JOIN wallet_roster r ON r.chain = v.chain "
             "AND r.wallet = v.wallet") if good else ""
    rows = engine.query(
        f"SELECT v.*, w.worth_usd AS worth_usd, w.worth_kind AS worth_kind, "
        f"w.first_seen AS first_seen, w.last_seen AS last_seen, "
        f"w.discovery_count AS observations, w.tx_count AS tx_count, "
        f"w.first_tx_ts AS first_tx_ts{rcols} "
        f"FROM wallet_verdicts v LEFT JOIN wallets w "
        f"ON w.chain = v.chain AND w.address = v.wallet{rjoin} "
        f"WHERE {where} ORDER BY {by}, v.chain, v.wallet LIMIT ? OFFSET ?",
        tuple(args + [lim, max(0, int(offset or 0))])) or []
    try:
        from data import nicknames as _nn
        names = _nn.many([r.get("wallet") for r in rows]) or {}
    except Exception:                                        # noqa: BLE001
        names = {}
    out = []
    for r in rows:
        x = dict(r)
        for k in ("evidence_mark", "quality_version"):
            x.pop(k, None)
        for k in ("characteristics", "concerns"):
            got = engine.decode(x.get(k)) if isinstance(x.get(k), str) else x.get(k)
            x[k] = [str(v) for v in (got or []) if v] if isinstance(got, list) else []
        x["why"] = [w for w in (x.get("why") or "").split("; ") if w]
        x["history_complete"] = bool(x.get("history_complete"))
        x["nickname"] = names.get(x.get("wallet"))
        x["wallet"] = norm_address(x.get("chain") or "", x.get("wallet") or "")
        if good:
            # Whether to offer Track or say "tracked"; None (not False)
            # when the tracking store did not answer.
            x["tracked"] = None if mine is None else x["wallet"] in mine
            # Which tier, and why, on every row: the roster's own reason for
            # a good wallet, the verdict's evidence and realised P&L for one
            # worth watching.
            on_roster = bool(x.pop("roster_wallet", None))
            x["tier"] = "good" if on_roster else "watch"
            x["tier_why"] = ((x.get("good_why") or "on the good-wallet roster")
                             if on_roster else _wr.watch_why(x))
        out.append(x)
    win = horizon if horizon in WIN_HORIZONS else None
    record_error = None
    if win and out:
        # The PAGE's window records, one batch per chain (chain is part of
        # identity). A failed batch leaves every row's record None and says
        # so once: the list still lists, and no cell reads "no trades".
        by_chain: dict = {}
        for x in out:
            by_chain.setdefault(x.get("chain") or "", []).append(x["wallet"])
        recs: dict = {}
        for ch, addrs in by_chain.items():
            got = window_records(ch, addrs)
            if got is None:
                record_error = "the window figures could not be read"
                continue
            recs.update({(ch, a): e for a, e in got.items()})
        for x in out:
            e = recs.get((x.get("chain") or "", x["wallet"]))
            x["record"] = e.get(win) if e else None
            x["lifetime"] = e.get("lifetime") if e else None
            x["last_trade_ts"] = e.get("last_trade_ts") if e else None
    if good:
        source = ("good-wallet roster (wallet_roster)" if lab == GOOD else
                  "worth-watching rule (wallet_roster.watch_sql) over the "
                  "stored verdicts")
        rule_good = ("Good: on the good-wallet roster -- trader quality "
                     "CONSISTENT or better, or a PROVEN lifetime, and not "
                     "marked poor, do not follow or not a trader. The count "
                     "is the roster's own, only these are announced, and how "
                     "a wallet was found never decides it.")
        rule_watch = ("Worth watching: MEASURED or better evidence and a "
                      "positive realised P&L, not marked poor, do not follow "
                      "or not a trader, and not good yet. A research list: "
                      "never on Good wallets, never announced.")
        note = {GOOD: rule_good, WATCH: rule_watch}[lab] + (
            " A wallet whose history is not read yet has no verdict, so it "
            "is not here yet: unknown, never not good.")
    else:
        source = "stored quality verdicts (wallet_verdicts)"
        note = ("Wallets whose stored verdict carries "
                f"{lab}: the same rows the overview tile counts. A "
                "wallet with no recorded trade has no verdict yet, and "
                "a characteristic says what a wallet is, never how good "
                "it is.")
    try:
        from services import metric_methods as _mm
        method = _mm.METHODS.get("position_win_rate") or ""
    except Exception:                                        # noqa: BLE001
        method = ""
    return {"rows": out, "total": total, "label": lab, "chain": chain,
            "order": order, "orders": list(MEMBER_ORDERS), "tracked": tracked,
            "tiers": tiers, "not_tracked": not_tracked,
            "limit": lim, "offset": max(0, int(offset or 0)),
            "source": source, "note": note,
            # The win-rate selector's vocabulary, served so the page's
            # buttons are the server's (a test holds its fallback to it).
            "horizon": win, "horizons": list(WIN_HORIZONS),
            "win_rate_min": WIN_RATE_MIN_GRADED,
            "record_method": (
                f"{method} Only positions that CLOSED inside the window; a "
                f"win is realised > 0 on a fully priced completed position. "
                f"Fewer than {WIN_RATE_MIN_GRADED} graded positions is "
                f"insufficient, never a percentage. From the RayTrack ledger "
                f"now; the quality verdict is the stored one.").strip(),
            "record_error": record_error}


@safe({"ok": False, "reason": "the wallet overview could not be read"})
def overview(chain: str | None = None) -> dict:
    key = chain or ""
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    total = _registry_total(chain)
    try:
        from services import metric_methods as _mm
        methods = _mm.methods()
        source = _mm.SOURCE
    except Exception:                                        # noqa: BLE001
        methods, source = {}, None
    out = {"ok": True, "chain": chain, "observed": total,
           "evidence": _evidence(chain),
           "characteristics": _characteristics(chain, total),
           "source": source,
           "methods": {k: v for k, v in methods.items()
                       if k.startswith("evidence_") or k in (
                           "characteristics", "evidence_state",
                           "trader_quality", "graded_positions",
                           "data_confidence")},
           "built_at": int(time.time())}
    with _lock:
        _cache[key] = (time.time(), out)
    return out


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _rec_cache.clear()
