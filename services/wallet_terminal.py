"""One wallet, as an investigation: why we know it, what it did, what is missing.

The wallet page used to answer "what do we think of this wallet" -- three
scores, a trail of sightings and a set of windows. This module answers the
questions somebody actually opens a wallet to settle:

    why did RayTrack show me this wallet, and from where
    what did it buy, what did it sell, and when
    what does it hold now, and what is that worth
    what did it realise, what is unrealised, and over which period
    where did its money come from, and what arrived for free
    and which of the above we simply do not hold

Two boundaries make that safe to build.

**Every number comes from a store, never from a provider.** §40: a dashboard
GET must not cause a market call. Prices, market caps and portfolios here are
the readings the bot already took -- each with its age and its state -- and a
reading too old to stand behind values nothing at all.

**Evidence outranks labels.** "Smart money 77" is kept, at the bottom, beside
its sample size. What leads the page is the transaction: this wallet put
$1,820 into BATON at a $412k cap fourteen minutes ago, and here is the
signature. A label is a summary of evidence; when the two are on one screen the
evidence is the part that can be checked.

The heavy accounting lives in `services/wallet_ledger.py`. This module
assembles sections around it and does no arithmetic on money of its own.
"""
from __future__ import annotations

import time

from data import engine, registry
from data.models import key as cache_key, norm_address
from data.repo import measured_sql, safe
from services import wallet_ledger as ledger

# See data/repo.py: 'done' is a status nothing writes.
ledger_measured = measured_sql()

# What the page may ask for. A caller naming nothing gets everything except the
# replay, which needs a token.
SECTIONS = (
    "profile", "discovery", "financials", "performance", "holdings",
    "positions", "outcomes", "tokens", "trades", "activity", "freshie",
    "dormant", "inflows", "behaviour", "funding", "relationships",
    "alerts", "coverage", "dna", "behaviour_change",
    "leader_follower", "quality",
)

# Bounds. One wallet, opened deliberately, may be expensive; it may not be
# unbounded, and every list below has a ceiling for the wallet with nine
# thousand sightings.
MAX_OBSERVATIONS = 200
#: Recent plays the wallet page can show (ten at a time).
PLAYS_SHOWN = 30
MAX_TRANSFERS = 400
MAX_FUNDING = 200
MAX_ALERTS = 200
MAX_RELATIONS = 40

# A wallet the webhook streams is one whose SELLS we see. Anything else, the
# bot records only the buys it alerted on -- and a position built from buys
# alone must never be presented as a holding, because the wallet may have sold
# it the same hour and nothing here would know.
COVERAGE_TRACKED = "tracked"
COVERAGE_ALERTS = "alerted_buys_only"
# v35: an operator asked, and a bounded history was read from a provider. Its
# sells ARE visible -- inside the window the backfill covered, and only there
# (`backfill.coverage_start_ts`), which is what the horizons are judged by.
COVERAGE_BACKFILLED = "backfilled"


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------------ caches --

def _cache_entry(chain: str, source: str, kind: str, addr: str) -> dict | None:
    """A durable cache entry WITH its age, fresh or not.

    Stale is allowed here and is labelled. The alternative -- refusing a
    six-hour-old portfolio read -- leaves the page unable to say anything about
    what a wallet holds, when the honest answer is "this is what it held six
    hours ago, and that is the last time anybody looked".
    """
    try:
        from data import cache as _cache
        return _cache.get_entry(chain, source, kind, cache_key(chain, addr))
    except Exception:                                        # noqa: BLE001
        return None


def _read(chain: str, source: str, kind: str, addr: str) -> dict | None:
    e = _cache_entry(chain, source, kind, addr)
    return e if e and isinstance(e.get("payload"), dict) else None


def _complete(e: dict, from_backfill: bool) -> bool:
    p = e["payload"]
    if from_backfill:
        return bool(p.get("complete"))
    return bool(p.get("holdingsComplete") and p.get("holdings"))


def _portfolio(chain: str, addr: str) -> dict:
    """What the wallet holds, from the best balance read RayTrack has stored.

    Two writers, one question. `/walletcheck` and the alert judge read the
    wallet's priced balances into the durable wallet profile (`enrich`); the
    history backfill reads them into its own snapshot (`backfill`). The
    newest answers -- unless it is a PARTIAL list (the judge keeps a card's
    top twelve) and a COMPLETE read under an hour old exists, because only a
    complete list may say a token is no longer held. The other read travels
    as `alternative`, so two indexes disagreeing about a wallet's worth is
    reported, not settled by whichever wrote last.

    Nothing here re-reads anything: a stored read with its age, or nothing.
    """
    return _portfolio_from(chain, _read(chain, "enrich", "wallet_profile", addr),
                           _read(chain, "backfill", "portfolio", addr))


def portfolios(chain: str, addrs: list) -> dict | None:
    """`_portfolio` for a batch: {addr: portfolio}, two indexed reads per
    200 wallets (`data.cache.get_entries`) instead of two per wallet, then
    the SAME decision (`_portfolio_from`). None when the store would not
    answer -- a failed read is not "no balance read stored".

    The smart-money map reads it so a bag it calls "holding" is the bag the
    wallet page calls held (`_holding_verified`, `ledger(held=)`): the map
    links to that page and the two must never disagree about one bag."""
    from data import cache as _cache
    keys = {a: cache_key(chain, a) for a in addrs if a}
    try:
        enrich = _cache.get_entries(chain, "enrich", "wallet_profile",
                                    list(keys.values()))
        bfill = _cache.get_entries(chain, "backfill", "portfolio",
                                   list(keys.values()))
    except Exception as e:                                   # noqa: BLE001
        print("[portfolios]", type(e).__name__, str(e)[:120])
        return None

    def ok(e):
        return e if e and isinstance(e.get("payload"), dict) else None
    return {a: _portfolio_from(chain, ok(enrich.get(k)), ok(bfill.get(k)))
            for a, k in keys.items()}


def _portfolio_from(chain: str, enrich: dict | None,
                    bfill: dict | None) -> dict:
    """`_portfolio`'s decision over the two stored reads, however read."""
    cands = [(e, is_bf) for e, is_bf in ((bfill, True), (enrich, False)) if e]
    if not cands:
        return {"state": "not_measured",
                "why": "no balance read is stored for this wallet"}
    cands.sort(key=lambda c: -(c[0].get("fetched_at") or 0))
    pick = cands[0]
    if not _complete(*pick):
        for c in cands[1:]:
            # `is not None`, not `or`: a read 0 seconds old is the freshest
            # there is, and `0 or 1 << 30` made it the stalest.
            c_age = c[0].get("age")
            if _complete(*c) and c_age is not None and c_age <= 3600:
                pick = c
                break
    e, from_backfill = pick
    p = e["payload"]
    complete = _complete(e, from_backfill)
    items = (p.get("holdings") if (not from_backfill and p.get("holdings"))
             else p.get("positions")) or []
    rows = []
    for x in items:
        if not isinstance(x, dict):
            continue
        tok = x.get("mint") or x.get("address") or x.get("token")
        rows.append({"symbol": x.get("symbol"), "usd": x.get("usd"),
                     "token": norm_address(chain, tok) if tok else None,
                     "qty": x.get("qty"), "price": x.get("price"),
                     "native": bool(x.get("native")) or (
                         not tok and str(x.get("symbol") or "").upper()
                         in ("SOL", "ETH", "BNB"))})
    held = None
    if complete and (e.get("age") or 0) <= ledger.PRICE_USABLE and \
            all(r["qty"] is not None for r in rows):
        held = {}
        for r in rows:
            if r["token"] and not r["native"]:
                held[r["token"]] = held.get(r["token"], 0.0) + float(r["qty"] or 0.0)
    source = (p.get("source") if from_backfill else
              "Helius DAS (wallet read)" if chain == "solana" else
              "explorer balance read")
    other = [c for c in cands if c is not pick]
    alt = None
    if other:
        oe, obf = other[0]
        op = oe["payload"]
        alt = {"source": (op.get("source") if obf else
                          "Helius DAS (wallet read)" if chain == "solana"
                          else "explorer balance read"),
               "usd_total": op.get("usdTotal") if op.get("usdKnown") else None,
               "floor_usd": (None if op.get("usdKnown") else
                             op.get("pricedTokensUsd") or op.get("solOnlyUsd")),
               "position_count": op.get("positionCount"),
               "age": oe.get("age"), "complete": _complete(oe, obf)}
    return {
        "state": "measured" if p.get("usdKnown") else
                 "partial" if (p.get("solOnlyUsd") or p.get("pricedTokensUsd"))
                 else "unavailable",
        "read_at": p.get("pricedAt") or e.get("fetched_at"),
        "age": e.get("age"),
        "fresh": e.get("fresh"),
        "usd_total": p.get("usdTotal") if p.get("usdKnown") else None,
        "floor_usd": (None if p.get("usdKnown") else
                      p.get("pricedTokensUsd") or p.get("solOnlyUsd")),
        "native_usd": p.get("solOnlyUsd"),
        "stable_usd": p.get("stableUsd"),
        "position_count": p.get("positionCount"),
        "unpriced_count": p.get("unpricedCount"),
        "holdings": rows,
        "first_tx_ts": p.get("firstTxTs"),
        "last_tx_ts": p.get("lastTxTs"),
        "tx_count": p.get("txCount"),
        "tx_count_exact": bool(p.get("txCountExact")),
        "funder": p.get("funder"),
        "price_error": p.get("priceError"),
        "source": source,
        "complete": complete,
        "held": held,
        "alternative": alt,
        "why": ("the last balance read the bot took, kept in the durable "
                "cache — nothing here re-reads it"),
    }


def balances_of(port: dict) -> dict:
    """The kwargs that make `ledger.holdings` the canonical, balance-led view.

    Empty when no balance read is stored -- the holdings then fall back to the
    ledger's own open positions and say so (`source: ledger`).
    """
    rows = port.get("holdings") or []
    if not rows or port.get("state") == "not_measured":
        return {}
    # A FLOOR IS NOT A TOTAL (.201), which is this module's own oldest rule
    # and was being broken right here: `usd_total or floor_usd` handed a
    # known-incomplete figure to `canonical_holdings` under the name
    # `total_usd`, and every share of portfolio was then computed against it
    # and printed as if it were the whole. `floor_usd` is set precisely when
    # `usdKnown` is False -- "at least this much" -- so it travels under its
    # own name and the consumer decides what it may be used for.
    return {"balances": rows,
            "balance_meta": {"source": port.get("source"),
                             "at": port.get("read_at"), "age": port.get("age"),
                             "complete": bool(port.get("complete")),
                             "total_usd": port.get("usd_total"),
                             "floor_usd": port.get("floor_usd")}}


def book_for(chain: str, addr: str) -> tuple[dict, dict]:
    """The ledger and the portfolio it is reconciled against, read together.

    Every reader of a wallet's positions goes through here, so the page, its
    paged tables and /walletcheck value a bag the wallet no longer holds the
    same way -- not at all.
    """
    port = _portfolio(chain, addr)
    return ledger.ledger(chain, addr, held=port.get("held")), port


def _backfill(chain: str, addr: str) -> dict | None:
    try:
        from services import wallet_backfill as _bf
        st = _bf.status(chain, addr)
    except Exception:                                        # noqa: BLE001
        return None
    d = st.get("detail") or {}
    return {"state": st.get("state"), "provider": st.get("provider"),
            "priority": st.get("priority_label"),
            "requested_ts": st.get("requested_ts"),
            "finished_ts": st.get("finished_ts"),
            "coverage_start_ts": st.get("coverage_start_ts"),
            "reached_start": st.get("reached_start"),
            "stopped": d.get("stopped"), "pages": st.get("pages"),
            "age_bounded": bool(d.get("age_bounded")),
            # `full_history` reads it: an unread gap is not whole history.
            "unread_gaps": d.get("unread_gaps") or [],
            "tx_seen": st.get("tx_seen"), "trades_new": st.get("trades_new"),
            "transfers_new": st.get("transfers_new"),
            "funding_new": st.get("funding_new"), "error": st.get("error"),
            "tried": d.get("tried"), "why": st.get("why"),
            # Why no read can run NOW (None: one can, or unknown): the page
            # promises a queued read only when it can happen (the QA's M2).
            "blocked": (None if st.get("state") in (_bf.COMPLETE, _bf.RUNNING)
                        else _bf.read_blocker(chain))}


def history_complete(prof: dict) -> bool:
    """Did a backfill read this wallet's WHOLE history -- to its first
    transaction, not to an age bound? Then no period is short of evidence.
    The backfill half is `wallet_backfill.full_history`, the one predicate
    every "whole history" claim reads (the Dormant page's coverage too)."""
    from services import wallet_backfill
    return (wallet_backfill.full_history(prof.get("backfill"))
            and prof.get("coverage_mode") == COVERAGE_BACKFILLED)


def _holding_verified(mode: str, port: dict) -> bool:
    return mode == COVERAGE_TRACKED or (
        mode == COVERAGE_BACKFILLED and port.get("held") is not None)


def _reported_record(chain: str, addr: str) -> dict | None:
    """A third party's own view of this wallet's 30 days, as read and stored.

    GMGN on Solana, and on EVM the equivalent rebuilt from token transfers.
    Presented as SOMEBODY ELSE'S figure with its age, never merged into the
    ledger: it counts trades RayTrack never saw, which is exactly why it is
    worth showing and exactly why adding it to our own realised total would
    produce a number belonging to neither.
    """
    e = _cache_entry(chain, "gmgn", "wallet_record", addr)
    if not e or not isinstance(e.get("payload"), dict):
        return None
    r = e["payload"]
    return {
        "source": r.get("source") or "gmgn",
        "period": r.get("period") or "30d",
        "read_at": r.get("fetchedAt") or e.get("fetched_at"),
        "age": e.get("age"),
        "stats_known": bool(r.get("statsKnown")),
        "realised_usd": r.get("realisedUsd"),
        "unrealised_usd": r.get("unrealisedUsd"),
        "net_usd": r.get("netUsd"),
        "cost_usd": r.get("costUsd"),
        "win_rate": r.get("winRate"),
        "tokens": r.get("tokens"),
        "buys": r.get("buys"), "sells": r.get("sells"),
        "avg_hold_seconds": r.get("avgHoldSec"),
        "distribution": {k: r.get(k) for k in
                         ("rugged", "losers", "small", "good", "moon")
                         if r.get(k) is not None} or None,
        "tags": r.get("tags") or None,
        "note": ("Reported by this provider for its own 30-day window. It is "
                 "not the RayTrack ledger and the two are not added together."),
    }


# ------------------------------------------------------ discovery context --

def _observation_row(r: dict) -> dict:
    """One sighting, unpacked into what it actually evidences."""
    ev = engine.decode(r.get("evidence")) or {}
    ctx = engine.decode(r.get("token_context")) or {}
    scan = any("discovery" in str(r.get(k) or "").lower() or "scan" in str(r.get(k) or "").lower()
               for k in ("source", "alert_type"))
    return {
        "observation_id": r.get("id"),
        "found_from_type": r.get("source"),
        "signal": r.get("alert_type"),
        "action": r.get("event_type") or ("BUY" if r.get("buy_usd") else None),
        "token": r.get("token"), "symbol": r.get("symbol"),
        "alert_id": r.get("alert_id"),
        "detected_at": r.get("observed_at"),
        "capital_usd": r.get("buy_usd"),
        "amount": ev.get("qty"),
        "entry_price_usd": ev.get("exec_price_usd"),
        # A scan sighting's token context is the market AT THE SCAN, not
        # this wallet's entry: a whale that bought at $250K showed "Entry MC
        # $910K" -- the cap when somebody scanned. Only an alert (which fires
        # at the buy) may use its context as the entry; a scan sighting's
        # entry comes from the holder's own read or, failing that, the
        # wallet's ledger (`_fill_found`), and says which.
        "entry_mcap": (ev.get("mcap_at_detection") or ev.get("entry_mcap")
                       or (None if scan else ctx.get("mcap"))),
        "entry_mcap_basis": ("the reading the judge took when it saw this buy"
                             if ev.get("mcap_at_detection") or (ctx.get("mcap") and not scan)
                             else "the scan's read of this holder's entry"
                             if ev.get("entry_mcap") else None),
        "mcap_at_sighting": ctx.get("mcap"),
        "entry_liquidity": (ev.get("liquidity_at_detection")
                            or (None if scan else ctx.get("liquidity"))),
        "tx_hash": ev.get("tx_hash"),
        "venue": ev.get("venue"),
        "labels": engine.decode(r.get("labels")) or [],
        "signal_score": r.get("signal_score"),
        "wallet_quality": r.get("wallet_quality"),
        "significance": r.get("significance"),
        "confidence": r.get("confidence"),
        "worth_usd": r.get("worth_usd"), "worth_kind": r.get("worth_kind"),
        "position_state": r.get("position_state"),
        "data_quality": r.get("data_quality"),
        "reasons": ev.get("reasons"),
        "dormant_gap_sec": ev.get("dormant_gap_sec"),
        "first_tx_ts": ev.get("first_tx_ts"),
        "tx_count": ev.get("tx_count"),
        "portfolio_at_alert": ev.get("portfolio"),
        "evidence": ev or None,
    }


OPENED_FROM = {
    "alert": "an alert",
    "token": "a token page",
    "dormant": "the dormant list",
    "freshie": "a fresh-wallet signal",
    "whale": "a whale signal",
    "discovery": "a discovery run",
    "candidates": "the candidate queue",
    "watchers": "the watcher list",
    "holders": "a token's holder list",
    "search": "search",
    "alpha": "the alpha feed",
    "rankings": "a ranking",
    "wallets": "the wallet list",
    "compare": "the comparison",
    "live": "the watchboard",
}


@safe({})
def _opened_from(chain: str, addr: str, source: str | None) -> dict:
    """What the operator was looking at when they opened this wallet.

    §26. The context is carried in the URL (`?from=alert:91`), so it survives a
    refresh, a copied link and the browser's back button -- and it is RESOLVED
    here against the record rather than rendered from the URL, because a
    caption built from a query string is a caption that can say anything.
    """
    if not source:
        return {}
    kind, _, rest = source.partition(":")
    kind = kind.strip().lower()
    label = OPENED_FROM.get(kind)
    out = {"source": source, "kind": kind,
           "label": label or "another page", "resolved": None}

    if kind == "alert" and rest.isdigit():
        row = engine.one(
            "SELECT a.id, a.chain, a.token, a.symbol, a.alert_type, "
            "a.triggered_at, a.trigger_mcap, a.trigger_liquidity, "
            "a.trigger_price, a.peak_roi_pct, aw.labels, aw.buy_usd, "
            "aw.worth_usd, aw.worth_kind FROM alerts a "
            "LEFT JOIN alert_wallets aw ON aw.alert_id=a.id AND aw.chain=a.chain "
            "AND aw.wallet=? WHERE a.id=?", (addr, int(rest)))
        if row:
            row["labels"] = engine.decode(row.get("labels")) or []
            obs = engine.one(
                "SELECT * FROM wallet_observations WHERE chain=? AND wallet=? "
                "AND alert_id=? LIMIT 1", (chain, addr, int(rest)))
            out["resolved"] = {**row,
                               "context": _observation_row(obs) if obs else None}
    elif kind in ("token", "holders") and rest:
        tok = norm_address(chain, rest)
        obs = engine.one(
            "SELECT * FROM wallet_observations WHERE chain=? AND wallet=? "
            "AND token=? ORDER BY observed_at DESC LIMIT 1", (chain, addr, tok))
        out["resolved"] = {"token": tok,
                           "context": _observation_row(obs) if obs else None,
                           "why": (None if obs else
                                   "this wallet has no recorded sighting on "
                                   "that token — it was opened from its holder "
                                   "list, which is a different record")}
    elif kind == "discovery" and rest.isdigit():
        out["resolved"] = engine.one(
            "SELECT run_id, rank, label, score, excluded, evidence, observed_at "
            "FROM discovery_wallets WHERE run_id=? AND chain=? AND wallet=?",
            (int(rest), chain, addr))
        if out["resolved"]:
            out["resolved"]["evidence"] = engine.decode(
                out["resolved"].get("evidence"))
    elif kind in ("dormant", "freshie", "whale"):
        like = {"dormant": "dormant", "freshie": "fresh", "whale": "whale"}[kind]
        obs = engine.one(
            "SELECT * FROM wallet_observations WHERE chain=? AND wallet=? "
            "AND alert_type LIKE ? ORDER BY observed_at DESC LIMIT 1",
            (chain, addr, f"%{like}%"))
        out["resolved"] = {"context": _observation_row(obs)} if obs else None
    return out


# A transfer or a funding counterparty worth less than this is dust: spam
# airdrops and rent-sized SOL moves. Listed, they buried the transfers that
# say something ("if it's $5, $10, don't add it"). Counted and dropped from
# the LISTS; the totals still include them, so no dollar goes missing.
DUST_USD = 10.0


def _is_dust(*values) -> bool:
    known = [float(v) for v in values if v is not None]
    return bool(known) and max(known) < DUST_USD


@safe({})
def scan_entries(chain: str, addr: str, tokens) -> dict:
    """What the latest holder scan of each token read about this wallet.

    ONE place for it, read by the sightings AND the holdings (a wallet page
    showed "not read" in both while the scan had the wallet's position, its
    value and the market cap at its first buy). {token: facts}; a token the
    wallet was never scanned on is absent. Local reads only.
    """
    toks = [t for t in dict.fromkeys(tokens or []) if t]
    if not toks:
        return {}
    marks = ",".join("?" for _ in toks)
    rows = engine.query(
        f"SELECT r.token, r.symbol, d.token_metrics, d.observed_at, d.run_id "
        f"FROM discovery_wallets d JOIN discovery_runs r ON r.id = d.run_id "
        f"WHERE d.chain=? AND d.wallet=? AND r.token IN ({marks}) "
        f"ORDER BY d.run_id DESC", (chain, addr, *toks)) or []
    out: dict = {}
    for r in rows:
        if r["token"] in out:
            continue
        tm = engine.decode(r.get("token_metrics")) or {}
        sc = tm.get("scan") or {}
        out[r["token"]] = {
            "symbol": r.get("symbol"), "read_at": r.get("observed_at"),
            "run_id": r.get("run_id"),
            "qty": tm.get("qty"), "position_usd": tm.get("usd"),
            "share_pct": tm.get("share_pct"),
            "entry_mcap": sc.get("entry_mcap"), "entry_ts": sc.get("entry_ts"),
            "worth_usd": sc.get("worth_usd"), "pnl_pct": sc.get("pnl_pct"),
            "categories": tm.get("categories") or [],
            "reasons": [x for x in (sc.get("reasons") or []) if isinstance(x, str)],
        }
    return out


def _name_rows(chain: str, rows: list) -> None:
    """Symbols for rows that have a token and no symbol, from everything the
    store knows (`query_service.token_labels`); the rest are queued for the
    worker to name. A page never shows a bare address it could have named,
    and never calls a provider to name it."""
    missing = [r for r in rows if r and r.get("token") and not r.get("symbol")]
    if not missing:
        return
    try:
        from services import query_service as _qs
        labels = _qs.token_labels([(chain, r["token"]) for r in missing])
        for r in missing:
            got = labels.get((chain, norm_address(chain, r["token"]))) or {}
            if got.get("symbol"):
                r["symbol"] = got["symbol"]
        still = [r["token"] for r in missing if not r.get("symbol")]
        if still:
            from services import wallet_backfill as _wb
            _wb.want_described(chain, still)
    except Exception:                                        # noqa: BLE001
        pass


def _fill_from_scan(disc: dict, scans: dict, canon: dict | None) -> None:
    """A sighting's blanks, from the holder scan and the balances."""
    held = {r.get("token"): r for r in ((canon or {}).get("all") or [])
            if r.get("token")}
    for key in ("found", "latest"):
        f = disc.get(key)
        tok = (f or {}).get("token")
        if not tok:
            continue
        se = scans.get(tok) or {}
        filled = []
        if se:
            f["scan_read"] = {"held_qty": se.get("qty"),
                              "held_usd": se.get("position_usd"),
                              "share_pct": se.get("share_pct"),
                              "read_at": se.get("read_at"),
                              "run_id": se.get("run_id")}
            if f.get("entry_mcap") is None and se.get("entry_mcap") is not None:
                f["entry_mcap"] = se["entry_mcap"]
                f["entry_mcap_basis"] = ("the holder scan's read of the market "
                                         "cap at this wallet's first buy")
                filled.append("entry MC")
            if f.get("entry_ts") is None and se.get("entry_ts"):
                f["entry_ts"] = se["entry_ts"]
            if f.get("worth_usd") is None and se.get("worth_usd") is not None:
                f["worth_usd"] = se["worth_usd"]
            if not f.get("symbol") and se.get("symbol"):
                f["symbol"] = se["symbol"]
            # WHY, in the scan's words: the sighting said only "wallet
            # discovery" while the scan had recorded "whale" and "holds $240k".
            if not f.get("reasons") and se.get("reasons"):
                f["reasons"] = se["reasons"]
            if se.get("categories"):
                f["categories"] = se["categories"]
        h = held.get(tok)
        if not f.get("position_now") and h:
            f["position_now"] = {
                "qty": h.get("qty"), "value_usd": h.get("value_usd"),
                "cost_basis_usd": h.get("cost_basis_usd"),
                "unrealised_usd": h.get("unrealised_usd"), "realised_usd": None,
                "buys": h.get("buys"), "sells": h.get("sells"), "open": True,
                "source": "balance read"}
            filled.append("position now (balance read)")
        if filled:
            f["filled_from"] = "; ".join(
                x for x in (f.get("filled_from"), ", ".join(filled) + " from the "
                            "holder scan and the wallet's balances") if x)


def _fill_holdings_from_scan(canon: dict, scans: dict) -> None:
    """Entry MC and time held, for holdings the ledger has no buy for, from
    the holder scan -- labelled, never passed off as the ledger's."""
    import time as _time
    now = int(_time.time())
    for r in ((canon or {}).get("all") or []):
        se = scans.get(r.get("token")) or {}
        if not se:
            continue
        if r.get("entry_mcap") is None and se.get("entry_mcap") is not None:
            r["entry_mcap"] = se["entry_mcap"]
            r["entry_mcap_basis"] = ("holder scan: the market cap at this "
                                     "wallet's first buy")
        if r.get("age_seconds") is None and se.get("entry_ts"):
            r["age_seconds"] = max(0, now - int(se["entry_ts"]))
            r["age_basis"] = "since its first buy, per the holder scan"


def _fill_found(disc: dict, book: dict) -> None:
    """Amount, capital and entry price for a sighting that did not record a
    buy -- a holder scan sees a balance, not a trade -- from the wallet's OWN
    buy of that token nearest the sighting, in the ledger. Said as such
    (`filled_from`), and left empty when the ledger has no buy either.
    Also the position NOW, so the card says what it holds today."""
    events = book.get("events") or []
    books = book.get("books") or {}
    for key in ("found", "latest"):
        f = disc.get(key)
        tok = (f or {}).get("token")
        if not tok:
            continue
        buys = [e for e in events if e.get("token") == tok
                and e.get("side") == "buy"]
        at = f.get("detected_at") or 0
        near = (min(buys, key=lambda e: abs((e.get("ts") or 0) - at))
                if buys else None)
        filled = []
        if near:
            if f.get("amount") is None and near.get("qty") is not None:
                f["amount"] = near["qty"]
                filled.append("amount")
            if f.get("capital_usd") is None and near.get("usd") is not None:
                f["capital_usd"] = near["usd"]
                filled.append("capital")
            if f.get("entry_price_usd") is None and near.get("price_usd"):
                f["entry_price_usd"] = near["price_usd"]
                filled.append("entry price")
        b = books.get(tok)
        # The wallet's own buy, not the position's average: the sighting is
        # about one moment.
        em = ((b or {}).get("first_buy_market")
              or (b or {}).get("entry_market") or {})
        if f.get("entry_mcap") is None and em.get("mcap_usd") is not None:
            f["entry_mcap"] = em["mcap_usd"]
            f["entry_mcap_basis"] = (f"the position's entry, "
                                     f"{em.get('basis') or 'from the ledger'}")
            filled.append("entry MC")
        if f.get("entry_liquidity") is None and em.get("liq_usd") is not None:
            f["entry_liquidity"] = em["liq_usd"]
            filled.append("liquidity")
        if filled:
            f["filled_from"] = (f"{', '.join(filled)} from the wallet's own buy "
                                f"of this token nearest the sighting")
        if b:
            f["position_now"] = {
                "qty": b.get("held_qty") if b.get("held_qty") is not None
                else b.get("qty"),
                "value_usd": b.get("value_usd"),
                "cost_basis_usd": b.get("cost_basis_usd"),
                "avg_entry_usd": b.get("avg_entry_usd"),
                "unrealised_usd": b.get("unrealised_usd"),
                "realised_usd": b.get("realised_usd"),
                "buys": b.get("buys"), "sells": b.get("sells"),
                "open": b.get("open")}


def discovery(chain: str, addr: str, source: str | None = None) -> dict:
    """Why RayTrack knows this wallet at all, and where it was opened from.

    The FIRST sighting is the answer to "why do we know this wallet" and it
    never changes. The most recent one is the answer to "what is it doing now".
    They are shown separately because a wallet found as a freshie a year ago
    and seen today as a whale is both, and one row cannot say that.
    """
    first = engine.one(
        "SELECT * FROM wallet_observations WHERE chain=? AND wallet=? "
        "ORDER BY observed_at ASC LIMIT 1", (chain, addr))
    last = engine.one(
        "SELECT * FROM wallet_observations WHERE chain=? AND wallet=? "
        "ORDER BY observed_at DESC LIMIT 1", (chain, addr))
    counts = engine.query(
        "SELECT source, alert_type, COUNT(*) AS n FROM wallet_observations "
        "WHERE chain=? AND wallet=? GROUP BY source, alert_type "
        "ORDER BY n DESC LIMIT 20", (chain, addr)) or []
    return {
        "found": _observation_row(first) if first else None,
        "latest": _observation_row(last) if last else None,
        "opened_from": _opened_from(chain, addr, source),
        "by_source": counts,
        "trail": registry.discovery_trail(chain, addr, limit=50),
        "note": ("The first sighting is why this wallet is in RayTrack at all. "
                 "It is kept exactly as it was recorded, including the market "
                 "cap the judge read at the time."),
    }


# ------------------------------------------------------------- the sections --

def tracked_of(chain: str, addr: str) -> dict | None:
    """Whether the webhook streams this wallet, and since when. Shared by the
    page and the batched Top Wallets coverage so both judge a period from the
    same start."""
    # From `personal`, the set the webhook actually streams. This read
    # `store.py`, the old registry nobody chose: a wallet tracked from the
    # dashboard or /add showed as untracked here (and its periods were
    # judged as `alerted_buys_only`), while a registry wallet the webhook
    # never streams was badged "every swap is streamed". `added` is when
    # streaming began (`tracked_since`), the start of the complete window.
    try:
        import personal as _tracked
        since = _tracked.tracked_since(addr) if chain == "solana" else None
        return {"tier": None, "added": since} if since is not None else None
    except Exception:                                        # noqa: BLE001
        return None


def _nickname(addr: str) -> str | None:
    """The wallet's nickname, or None (never a guess, never "")."""
    try:
        from data import nicknames
        return nicknames.get(addr)
    except Exception:                                        # noqa: BLE001
        return None


def _tracked_as(addr: str) -> list[dict]:
    """The names people saved this wallet under in their own lists, as
    labels with source 'tracked as'. A member's name is never canonical;
    this is where the owner sees it."""
    try:
        import personal
        return [{"label": n, "source": "tracked as", "confidence": None,
                 "first_seen": None, "last_seen": None}
                for n in personal.names_of(addr)]
    except Exception:                                        # noqa: BLE001
        return []


@safe({})
def profile(chain: str, addr: str, book: dict, port: dict) -> dict:
    row = engine.one("SELECT * FROM wallets WHERE chain=? AND address=?",
                     (chain, addr)) or {}
    status = registry.status_of(chain, addr) or {}
    watcher = registry.get_watcher(chain, addr)
    tracked = tracked_of(chain, addr)

    first_tx = row.get("first_tx_ts") or port.get("first_tx_ts")
    now = _now()
    bf = _backfill(chain, addr)
    bf_start = (bf or {}).get("coverage_start_ts")
    caps = {}
    try:
        from audit import chains as _chains
        c = _chains.get(chain)
        caps = {"capabilities": sorted(c.capabilities),
                "missing_signals": c.missing_signals()} if c else {}
    except Exception:                                        # noqa: BLE001
        caps = {}

    return {
        "chain": chain, "address": addr,
        "known": bool(row),
        "status": status,
        "watcher": watcher,
        "tracked": tracked,
        "coverage_mode": (COVERAGE_TRACKED if tracked else
                          COVERAGE_BACKFILLED if bf_start else COVERAGE_ALERTS),
        "backfill": bf,
        "first_observed": row.get("first_observed_ts") or row.get("first_seen"),
        "last_observed": row.get("last_observed_ts") or row.get("last_seen"),
        "first_tx_ts": first_tx,
        "last_tx_ts": row.get("last_tx_ts") or port.get("last_tx_ts"),
        "age_seconds": (now - first_tx) if first_tx else None,
        "age_basis": ("exact — the explorer gave a first transaction"
                      if (row.get("tx_count_exact") or port.get("tx_count_exact"))
                      else "a floor — the earliest transaction we managed to read"
                      if first_tx else None),
        "tx_count": row.get("tx_count") or port.get("tx_count"),
        "tx_count_exact": bool(row.get("tx_count_exact")
                               or port.get("tx_count_exact")),
        "worth_usd": row.get("worth_usd"), "worth_kind": row.get("worth_kind"),
        "native_usd": port.get("native_usd"),
        "stable_usd": port.get("stable_usd"),
        "portfolio_usd": port.get("usd_total"),
        "portfolio_state": port.get("state"),
        "portfolio_read_at": port.get("read_at"),
        "funder": row.get("funder") or port.get("funder"),
        "discovery_count": row.get("discovery_count"),
        "unique_tokens": row.get("unique_tokens"),
        "observed_capital": row.get("observed_capital"),
        "data_quality": row.get("data_quality"),
        # Section 38: the ONE nickname (`data/nicknames`, in process), so
        # the header names the wallet the way every card and list does.
        "nickname": _nickname(addr),
        # The names people gave it in their own lists LEAD the labels: the
        # header shows four, and a person's name for a wallet is the label
        # an operator recognises first. Section 37's identity.
        "labels": _tracked_as(addr) + (engine.query(
            "SELECT label, source, confidence, first_seen, last_seen FROM "
            "wallet_classifications WHERE chain=? AND wallet=? "
            "ORDER BY last_seen DESC LIMIT 20", (chain, addr)) or []),
        "chain_support": caps,
        "ledger_trades": (book.get("totals") or {}).get("trades"),
    }


def _observed_from(prof: dict, book: dict) -> int | None:
    """When RayTrack first had any way of seeing this wallet.

    The earliest of: when it was first seen at all, when the bot started
    streaming it, and its first recorded trade. This is what a period figure
    is honest about covering -- not the first trade, which would call a
    thirty-day window insufficient for a wallet that was watched for thirty
    days and traded on day four.
    """
    bf_start = (prof.get("backfill") or {}).get("coverage_start_ts")
    if prof.get("coverage_mode") == COVERAGE_BACKFILLED:
        # Only the window the backfill actually read. Before it, RayTrack saw
        # this wallet's alerted buys and none of its sells, and a 60-day figure
        # that silently spans both is the substitution the ledger refuses.
        return int(bf_start) if bf_start else None
    cands = [prof.get("first_observed"),
             (prof.get("tracked") or {}).get("added"),
             (book.get("totals") or {}).get("first_trade_ts"), bf_start]
    known = [int(c) for c in cands if c]
    return min(known) if known else None


@safe({})
def quality(chain: str, addr: str, book: dict, prof: dict, port: dict,
            hz: dict | None = None) -> dict:
    """The wallet's verdicts -- evidence, trader quality, concerns,
    characteristics, behaviour, signal quality, data confidence -- from the
    ledger book this page ALREADY built. No second ledger read and no
    arithmetic here: `wallet_ledger.horizons` produces the figures and
    `wallet_quality.assess` compares them, so this section and the
    performance panel cannot disagree about one number.
    """
    from services import wallet_quality as _wq
    hz = hz or ledger.horizons(book, observed_from=_observed_from(prof, book),
                               history_complete=history_complete(prof))
    ctx = _wq.context_for(chain, addr, prof=prof, port=port)
    ctx["coverage_mode"] = prof.get("coverage_mode")
    ctx["history_complete"] = history_complete(prof)
    if not book.get("trades") and prof.get("coverage_mode") in (
            COVERAGE_TRACKED, COVERAGE_BACKFILLED):
        # Section 26: a wallet that moves tokens and never trades is a DO
        # NOT FOLLOW (not a trader). Asked only of a page with no trade
        # under full coverage -- a trader's page pays nothing for it.
        from services import wallet_cleanup as _wc
        ctx["non_trader"] = (_wc.non_traders(chain, [addr]) or {}).get(addr)
    got = _wq.assess(book, hz, ctx)
    got["observed_from"] = _observed_from(prof, book)
    got["coverage_mode"] = prof.get("coverage_mode")
    got["history_complete"] = history_complete(prof)
    got["forward_returns"] = forward_section(chain, addr, ctx)
    # TRADE QUALITY (sections 14/15/31): entry quality, capture, exit
    # efficiency and size from the stored per-buy rows, plus how the book
    # was reconstructed. Same request, one indexed read -- no new clock.
    got["trade_quality"] = trade_quality_section(chain, addr, book)

    # PROVENANCE (section 59): every figure the quality and metrics panels
    # print names its source, when it was read and how it is computed --
    # the same sentences Top Traders' column hints read, one dictionary.
    from services import metric_methods as _mm
    got["source"] = _mm.SOURCE
    got["read_at"] = int(time.time())
    got["methods"] = _mm.methods()
    # The operator group this wallet sits in (POSSIBLE / LIKELY, never
    # verified), for the page's Linked wallets panel. Here rather than a
    # second route because the wallet page is pinned to its reads -- a panel
    # polling for itself is a new clock (dashboard.md). Two indexed reads;
    # a failed one is None, which the page renders as no panel, not as
    # "not linked".
    try:
        from services import operators as _ops
        got["operator_group"] = _ops.of_wallet(chain, addr)
    except Exception:                                        # noqa: BLE001
        got["operator_group"] = None
    # The GOOD-ROSTER row (owner, 2026-10-14: "so you mean still these
    # wallets are good?"): the page header's verdict word is the roster
    # label when the wallet is on it, else the trader quality -- the word
    # the Good wallets tab prints, read from the same table. One indexed
    # read; None (failed) draws the trader quality, never "not good".
    try:
        from services import wallet_roster as _roster
        got["roster"] = _roster.membership(chain, addr)
    except Exception:                                        # noqa: BLE001
        got["roster"] = None
    # Every SHARED funder of this wallet with its kind (wallet / airdrop
    # distributor / exchange / program), fan-out and whether it is counted
    # (owner, 2026-10-14: "see if it's actually a real wallet or a universal
    # airdrop wallet, or a potential exchange wallet"). Beside the group,
    # because a funder the rule refused leaves NO group -- and a link that
    # was refused is said ("not counted"), never silently gone. {} (no
    # `rows`) is a failed read; None, the module would not load.
    try:
        from services import operators as _ops
        got["shared_funders"] = _ops.funders_of_wallet(chain, addr)
    except Exception:                                        # noqa: BLE001
        got["shared_funders"] = None
    return got


def forward_section(chain: str, addr: str, ctx: dict | None = None) -> dict:
    """What the token did after each of this wallet's own buys, for the
    page's followability section: the STORED aggregate, never recomputed.

    The quality context already carries it (`contexts_for` reads
    `forward_returns.stats_for`, the same row); only when that context has
    no entry is the one primary-key read (`wallet_stats`) made. `stats` None
    is never-measured -- UNKNOWN, which the page must not draw as "no edge".
    The method travels with the numbers so the page states the sampling
    limit from the constants the measurement used, not from a copy.
    """
    from services import forward_returns as fr
    stats = (ctx or {}).get("forward")
    if stats is None:
        stats = fr.wallet_stats(chain, addr)
    try:
        from services.watch_passes import SNAPSHOT_EVERY as every
    except Exception:                                        # noqa: BLE001
        every = None
    return {
        "stats": stats,
        "method": {
            "horizons": [{"label": h, "offset_sec": off, "tolerance_sec": tol}
                         for h, off, tol in fr.HORIZONS],
            "follow_delays": [{"label": h, "delay_sec": d, "tolerance_sec": tol}
                              for h, d, tol in fr.FOLLOW_DELAYS],
            "meaningful_move_pct": fr.MEANINGFUL_MOVE_PCT,
            "episode_sec": fr.EPISODE_SEC,
            "peak_window_sec": fr.PEAK_WINDOW,
            "mature_after_sec": fr.MATURE_AFTER,
            "snapshot_every_sec": every,
            "note": ("Read from stored price snapshots taken about every "
                     f"{(every or 1800) // 60} minutes, so the peak, the "
                     "drawdown and the first move are the SAMPLED ones, and "
                     "short horizons (+5m, +15m, the +1m follow) are often "
                     "unknown: a horizon with no snapshot inside its "
                     "tolerance is unknown, never 0 and never interpolated. "
                     "A buy is measured only once its +24h could have been "
                     "sampled; buys of one token within an hour count once."),
        },
    }


@safe({})
def trade_quality_section(chain: str, addr: str, book: dict) -> dict:
    """The wallet page's Trade quality section: the owner's profile line
    "entry quality, peak capture, exit efficiency, position size", each a
    median with its n, from the STORED per-buy rows (`forward_returns`) --
    plus how this wallet's book was reconstructed (section 31), so a reader
    can see what the figures above it do and do not count.

    Stored reads only: one indexed read of the buy rows; the reconstruction
    figures come off the book the page already built.
    """
    from services import forward_returns as fr
    rows = fr.wallet_rows(chain, addr)
    out = fr.trade_quality(rows)
    totals = book.get("totals") or {}
    cp = ledger.closed_positions(book)
    out["measured"] = bool(rows)
    out["reconstruction"] = {
        "trades": totals.get("trades"),
        "transfers_out": totals.get("transfers_out"),
        "internal_transfers": totals.get("internal_transfers"),
        "transferred_positions": len(cp.get("transferred") or []),
        "transfers_read": totals.get("transfers_read"),
        "orphan_exits": cp.get("orphan_exits"),
        "unbacked_proceeds_usd": totals.get("unbacked_proceeds_usd"),
        "positions_without_cost": totals.get("positions_without_cost"),
        "note": ("One trade per (transaction, wallet, token, side): the same "
                 "swap seen by the webhook and by a history read is stored "
                 "once. A token sent out is not a sale — it takes its share "
                 "of the cost out of the position, realises nothing and is "
                 "never graded; one sent to a linked wallet (same operator "
                 "group) is internal. A sell with no recorded buy before it "
                 "has no entry to measure and is not a position; its "
                 "proceeds are never profit."),
    }
    return out


def outcomes_for(chain: str, addr: str, book: dict, **kw) -> dict:
    """`wallet_ledger.outcomes`, each row joined to the stored ENTRY QUALITY
    of exactly the buy that opened it (by its transaction): timing, MFE,
    capture. One read for the whole table. A row whose first buy was never
    measured forward carries `entry` None with the reason -- never a zero."""
    from services import forward_returns as fr
    from services import token_candles as tc
    got = ledger.outcomes(book, **kw)
    rows = [*(got.get("wins") or []), *(got.get("losses") or [])]
    # NAMED, AND ASKED FOR (owner, 2026-10-26, Wins & losses full of
    # "FPPGF5RN...ooqg" and "— → —": "naming error"). These rows never went
    # through `_name_rows`, so a token the store had not named waited for
    # the background sweep's arbitrary 400 every 15 minutes -- behind the
    # tens of thousands a day of bulk reads brought in. Now the page names
    # what the store knows and queues the rest AND every row with no
    # entry / exit cap (its supply is missing: the same describe call
    # brings it); the worker's next tick reads them, ahead of the sweep.
    _name_rows(chain, rows)
    try:
        from services import wallet_backfill as _wb
        _wb.want_described(chain, [
            r["token"] for r in rows if r.get("token") and not (
                (r.get("entry_market") or {}).get("mcap_usd")
                and (r.get("exit_market") or {}).get("mcap_usd"))])
    except Exception:                                        # noqa: BLE001
        pass
    # Each row is ONE round trip (`ledger.outcomes`); its own events and
    # holding window ride as `_trip`, never served.
    trips = [r.pop("_trip", None) for r in rows]
    found = fr.rows_for_txs(chain, addr,
                            [r.get("first_buy_tx") for r in rows]) or {}
    keep = ("buy_ts", "entry_usd", "meaningful", "entry_mcap_usd",
            "entry_liq_usd", "entry_market_basis", "token_age_sec",
            "age_basis", "entry_timing", "timing_basis", "mfe_pct", "mae_pct",
            "time_to_peak_sec", "capture_state", "peak_capture",
            "exit_efficiency", "persistence", "exit_return_pct")
    for r in rows:
        e = found.get(r.get("first_buy_tx"))
        r["entry"] = {k: e.get(k) for k in keep} if e else None
        r["entry_why"] = (None if e else
                          "this position's first buy has no forward "
                          "measurement stored — unpriced, under a day old, "
                          "or bought before measuring began")
    # THE EMPTY CELLS (owner, 2026-10-10, "also see empty spaces"): a row
    # whose snapshot measurement left a cell empty gets it from STORED
    # candles; one whose candles are not stored yet is queued for the
    # background pass (no provider call here) and reads "fetching".
    # Candles and the peak are read over each TRIP's own window. The readers
    # are keyed by token, so a token traded twice is read in LAYERS (its
    # first listed trip in the first, its second in the next): one grouped
    # read per layer, a handful for any page.
    now = int(book.get("now") or _now())
    layers: list = []
    seen: dict = {}
    for r, trip in zip(rows, trips):
        if trip is None:
            continue
        k = seen.get(r["token"], 0)
        seen[r["token"]] = k + 1
        if k == len(layers):
            layers.append({})
        layers[k][r["token"]] = (r, trip)
    for layer in layers:
        mine = {t: trip for t, (_, trip) in layer.items()}
        need = {}
        for t, (r, _) in layer.items():
            e = r.get("entry") or {}
            need[t] = (e.get("mfe_pct") is None
                       or e.get("peak_capture") is None
                       or e.get("entry_timing") in (None, "UNKNOWN"))
        cs = tc.read(chain, mine, need=need, now=now) if mine else {}
        peaks = ledger.peak_caps(chain, {"books": mine, "now": now},
                                 list(mine), candles=cs, now=now)
        for t, (r, trip) in layer.items():
            p = peaks.get(t) or {}
            r["peak_mcap"] = p.get("mcap_usd")
            r["peak_mcap_kind"] = p.get("kind")
            r["peak_mcap_note"] = p.get("note")
            tc.cells(r, trip, cs.get(t), now=now)
    return got


def financials(book: dict, port: dict, reported: dict | None,
               mode: str) -> dict:
    """The money, with the state of every figure beside it.

    `holding_verified` is the one that matters and is easy to lose: RayTrack
    sees an untracked wallet's SELLS never, so an "open position" built from
    alerted buys is a statement about what it BOUGHT, not about what it still
    holds. Presenting that as a holding, and marking it to today's price, would
    invent an unrealised profit on a bag that may have been sold months ago.
    """
    t = dict(book.get("totals") or {})
    verified = _holding_verified(mode, port)
    out = {
        **t,
        "holding_verified": verified,
        "holding_note": (
            "Every swap this wallet makes is delivered to RayTrack, so the "
            "open positions below are what the ledger has seen it keep."
            if mode == COVERAGE_TRACKED else
            f"RayTrack read this wallet's history from a provider and its "
            f"current holdings from {port.get('source') or 'a provider'}; "
            f"open positions are valued on the quantity it holds now."
            if verified else
            "RayTrack records this wallet's buys when they trigger an alert "
            "and does not see its sells, so a position below is what it BOUGHT "
            "— not proof that it still holds it."),
        "portfolio": port,
        "reported": reported,
    }
    if not verified:
        # The figure is still computed and still shown -- as what it is.
        out["unrealised_label"] = "value if still held"
    return out


# ----------------------------------------------------------------- inflows --

@safe({})
def inflows(chain: str, addr: str, book: dict, limit: int = MAX_TRANSFERS) -> dict:
    """Airdrops, claims, mints and transfers in -- kept out of trading PnL.

    §13, and the reason it is a section rather than a column: a wallet that was
    handed a bag and sold it has not made a trading profit, and a page that
    adds the proceeds to realised P&L ranks a farmer above a trader. The value
    of a free asset is reported here, on its own, with the sale proceeds that
    had no cost basis behind them (`unbacked`) beside it.

    Classification is honest about its limits. One transaction handing the same
    token to several wallets is a distribution and is called `airdrop` with
    `likely` confidence; a single transfer from an address we know nothing
    about is `transfer_in` and is NOT called an airdrop, because it might be
    the wallet's own second address.
    """
    rows = engine.query(
        "SELECT tx_hash, token, from_address, to_address, amount_ui, ts, kind, "
        "tx_type, source, signer, usd, note, confidence, recipients "
        "FROM token_transfers WHERE (chain=? AND to_address=?) "
        "OR (chain=? AND from_address=?) "
        "ORDER BY ts DESC LIMIT ?", (chain, addr, chain, addr, limit)) or []
    if not rows:
        return {"rows": [], "summary": {},
                "state": "not_measured",
                "why": ("no token movement is recorded for this wallet. "
                        "Transfers are read from the Helius webhook, which "
                        "streams the wallets RayTrack tracks — an untracked "
                        "wallet has none.")}

    market = ledger.market_map(chain, [r["token"] for r in rows])
    syms = ledger.symbols(chain, [r["token"] for r in rows])
    free_value = 0.0
    free_now = 0.0
    free_unpriced = 0
    transferred_in = 0.0
    out = []
    dust = 0
    for r in rows:
        inbound = r.get("to_address") == addr
        m = market.get(r["token"]) or {}
        price = m.get("price_usd") if m.get("usable") else None
        qty = r.get("amount_ui")
        now_usd = (qty * price) if (qty and price) else None
        row = {
            "ts": r["ts"], "kind": r.get("kind") or "other",
            "direction": "in" if inbound else "out",
            "token": r["token"], "symbol": syms.get(r["token"]),
            "amount": qty,
            "value_at_event_usd": r.get("usd"),
            "current_value_usd": now_usd,
            "price_state": m.get("state") or "not_measured",
            "counterparty": r.get("from_address") if inbound else r.get("to_address"),
            "source": r.get("source"), "tx_type": r.get("tx_type"),
            "tx_hash": r.get("tx_hash"), "signer": r.get("signer"),
            "why": r.get("note"), "confidence": r.get("confidence"),
            "recipients": r.get("recipients"),
        }
        if _is_dust(row["value_at_event_usd"], row["current_value_usd"]):
            dust += 1
        else:
            out.append(row)
        if inbound and row["kind"] in ("airdrop", "claim", "mint"):
            free_value += r.get("usd") or 0.0
            if now_usd is None:
                free_unpriced += 1
            else:
                free_now += now_usd
        if inbound and row["kind"] in ("transfer_in", "bridge"):
            transferred_in += r.get("usd") or 0.0

    unbacked = (book.get("totals") or {}).get("unbacked_proceeds_usd")
    return {
        "rows": out,
        "dust_hidden": dust, "dust_under_usd": DUST_USD,
        "state": "measured",
        "summary": {
            "free_value_received_usd": free_value or None,
            "free_value_now_usd": free_now or None,
            "free_unpriced_count": free_unpriced or None,
            "transferred_in_usd": transferred_in or None,
            "realised_from_unbacked_usd": unbacked,
            "free_events": sum(1 for r in out
                               if r["kind"] in ("airdrop", "claim", "mint")),
            "transfers_in": sum(1 for r in out if r["direction"] == "in"),
            "transfers_out": sum(1 for r in out if r["direction"] == "out"),
        },
        "note": ("Nothing here is counted as trading capital or as trading "
                 "profit. Proceeds from selling an asset whose cost was never "
                 "known are reported as unbacked, not as gain."),
    }


# ----------------------------------------------------------------- funding --

@safe({})
def funding(chain: str, addr: str) -> dict:
    """Who paid this wallet and who it paid, aggregated by counterparty.

    An exchange counterparty is marked and never treated as a relationship:
    Binance funds millions of wallets, and a shared exchange is the one edge
    this codebase refuses to draw any conclusion from.
    """
    rows = engine.query(
        "SELECT src, dst, asset, amount, usd, tx_hash, ts, confidence, "
        "is_exchange, kind FROM funding_edges "
        "WHERE (chain=? AND dst=?) OR (chain=? AND src=?) "
        "ORDER BY ts DESC LIMIT ?",
        (chain, addr, chain, addr, MAX_FUNDING)) or []
    if not rows:
        return {"rows": [], "counterparties": [], "state": "not_measured",
                "why": ("no funding edge is recorded. Funding is read from the "
                        "webhook for tracked wallets; for every other wallet "
                        "nothing has ever looked.")}

    agg: dict = {}
    for r in rows:
        inbound = r["dst"] == addr
        other = r["src"] if inbound else r["dst"]
        k = (other, "in" if inbound else "out")
        a = agg.setdefault(k, {
            "wallet": other, "direction": "in" if inbound else "out",
            "transfers": 0, "amount": 0.0, "usd": 0.0, "usd_known": 0,
            "first_seen": r["ts"], "last_seen": r["ts"],
            "is_exchange": bool(r.get("is_exchange")),
            "assets": set(),
        })
        a["transfers"] += 1
        a["amount"] += r.get("amount") or 0.0
        if r.get("usd") is not None:
            a["usd"] += r["usd"]
            a["usd_known"] += 1
        a["first_seen"] = min(a["first_seen"], r["ts"] or a["first_seen"])
        a["last_seen"] = max(a["last_seen"], r["ts"] or a["last_seen"])
        a["assets"].add(r.get("asset") or "?")

    labels = _counterparty_labels(chain, [k[0] for k in agg])
    # Each FUNDER's kind, from the same decision LINKED WALLETS reads
    # (`funder_kind.verdicts`: stored first, live where none is): this list
    # printed only `is_exchange`, so an airdrop distributor read "funded
    # this wallet" here while LINKED WALLETS said "not counted" (the
    # funder-rule review). A failed read leaves the kind None, said as such.
    fkinds: dict = {}
    try:
        from intel import funder_kind as _fk
        fkinds = _fk.verdicts(chain, sorted({o for (o, d) in agg
                                             if d == "in"})) or {}
    except Exception:                                        # noqa: BLE001
        _fk = None
    parties = []
    dust_parties = 0
    for (other, direction), a in agg.items():
        a["assets"] = sorted(a["assets"])
        a["usd"] = a["usd"] or None
        a["usd_partial"] = a["usd_known"] < a["transfers"]
        a["labels"] = labels.get(other) or []
        fk = fkinds.get(other) if direction == "in" else None
        a["funder_kind"] = ({"kind": fk.get("kind"),
                             "word": _fk.WORDS.get(fk.get("kind")),
                             "counted": bool(fk.get("counted")),
                             "fan_out": fk.get("fan_out"),
                             "why": fk.get("why")} if fk else None)
        refused = bool(fk) and not a["is_exchange"] and \
            fk.get("kind") not in (_fk.WALLET, None) and \
            int(fk.get("fan_out") or 0) >= 2
        a["relationship"] = ("exchange or bridge — funds at scale, and "
                             "therefore evidence of nothing about this wallet"
                             if a["is_exchange"] else
                             f"funded this wallet — {_fk.WORDS.get(fk['kind'])}"
                             f" ({fk.get('why')}), so not counted as a "
                             f"relationship" if refused else
                             "funded this wallet" if direction == "in"
                             else "was funded by this wallet")
        # Dust counterparties (every transfer priced, under $10 in all) are
        # counted, not listed. One unpriced transfer keeps it listed.
        if not a["usd_partial"] and _is_dust(a["usd"]):
            dust_parties += 1
            continue
        parties.append(a)
    parties.sort(key=lambda p: -(p["usd"] or 0))

    first = min(rows, key=lambda r: r["ts"] or 0) if rows else None
    return {
        "rows": [r for r in rows if not _is_dust(r.get("usd"))][:50],
        "counterparties": parties, "state": "measured",
        "dust_hidden": dust_parties, "dust_under_usd": DUST_USD,
        "first_funding": (dict(first) if first and first["dst"] == addr else None),
        "note": ("A shared exchange funder relates millions of wallets. It is "
                 "marked and excluded from every relationship built below."),
    }


@safe({})
def _counterparty_labels(chain: str, addrs: list) -> dict:
    uniq = [a for a in dict.fromkeys(addrs) if a][:100]
    if not uniq:
        return {}
    marks = ",".join("?" for _ in uniq)
    out: dict = {}
    for r in engine.query(
            f"SELECT wallet, label, source FROM wallet_classifications "
            f"WHERE chain=? AND wallet IN ({marks})", (chain, *uniq)) or []:
        out.setdefault(r["wallet"], []).append(
            {"label": r["label"], "source": r["source"]})
    return out


@safe({})
def relationships(chain: str, addr: str, book: dict) -> dict:
    """Observed relationships only, with the mechanism named.

    Never "the same owner". The levels stop at `strong` and every row says what
    it was derived from, because correlation between two wallets on a launch
    that four hundred wallets bought is a pattern in the TOKEN.
    """
    stored = engine.query(
        "SELECT wallet_a, wallet_b, kind, score, confidence, evidence, "
        "updated_at FROM wallet_relationships "
        "WHERE (chain=? AND wallet_a=?) OR (chain=? AND wallet_b=?) "
        "ORDER BY score DESC LIMIT ?",
        (chain, addr, chain, addr, MAX_RELATIONS)) or []
    rows = []
    for r in stored:
        ev = engine.decode(r.get("evidence")) or {}
        if ev.get("via_exchange") or ev.get("is_exchange"):
            continue
        rows.append({
            "wallet": r["wallet_b"] if r["wallet_a"] == addr else r["wallet_a"],
            "kind": r["kind"], "score": r["score"],
            "confidence": r["confidence"], "evidence": ev,
            "last_seen": r.get("updated_at"),
            "basis": "observed relationship",
        })

    # Wallets seen on the same tokens as this one. A statement about shared
    # activity and nothing more -- bounded to this wallet's own tokens, capped,
    # and refused below two tokens in common because one shared contract is a
    # launch, not a relationship.
    shared = []
    tokens = list((book.get("books") or {}))[:40]
    if tokens:
        marks = ",".join("?" for _ in tokens)
        shared = engine.query(
            f"SELECT wallet, COUNT(DISTINCT token) AS tokens, "
            f"MAX(observed_at) AS last_seen FROM wallet_observations "
            f"WHERE chain=? AND token IN ({marks}) AND wallet<>? "
            f"GROUP BY wallet HAVING COUNT(DISTINCT token) >= 2 "
            f"ORDER BY tokens DESC LIMIT 20", (chain, *tokens, addr)) or []
    return {
        "rows": rows,
        "shared_activity": [{**s, "basis": "shared activity — seen on the same "
                                           "tokens, which is not ownership"}
                            for s in shared],
        "note": ("Observed relationships and shared activity. Common ownership "
                 "is never claimed; there is no `confirmed` level."),
    }


# ------------------------------------------------- freshie and dormant ----

@safe({})
def freshie(chain: str, addr: str, book: dict, prof: dict, disc: dict) -> dict:
    """The evidence behind a FRESH label, rather than the label.

    Everything here is a stored fact with its own state: when the wallet was
    first seen, what funded it, how old it was at its first buy, and what it
    did next. A wallet whose history could not be read is `unknown`, never
    "new" -- an unreadable wallet looks exactly like a brand new one, and that
    is the single worst way to be wrong about a freshie.
    """
    found = disc.get("found") or {}
    labels = {str(x).lower() for x in (found.get("labels") or [])}
    latest_labels = {str(x).lower() for x in
                     ((disc.get("latest") or {}).get("labels") or [])}
    is_fresh = any("fresh" in x for x in labels | latest_labels)

    first_funding = engine.one(
        "SELECT src, asset, amount, usd, ts, is_exchange, tx_hash FROM "
        "funding_edges WHERE chain=? AND dst=? ORDER BY ts ASC LIMIT 1",
        (chain, addr))
    # The first BUY. The first event used to stand in for it, which was the
    # same thing while RayTrack only ever recorded buys; a backfilled history
    # starts mid-position, and its first event is as likely to be a sell.
    first_trade = next((e for e in book.get("events") or []
                        if e["side"] == "buy"), None)
    first_in = engine.one(
        "SELECT ts, token, kind, amount_ui, from_address FROM token_transfers "
        "WHERE chain=? AND to_address=? ORDER BY ts ASC LIMIT 1", (chain, addr))

    first_tx = prof.get("first_tx_ts")
    first_tx_basis = prof.get("age_basis")
    bf = prof.get("backfill") or {}
    if bf.get("reached_start") and bf.get("stopped") != "age_bound" \
            and bf.get("coverage_start_ts"):
        # The backfill read this wallet's WHOLE history, so its oldest
        # transaction is the wallet's first -- exact, not a floor.
        first_tx = min(int(bf["coverage_start_ts"]), int(first_tx or 1 << 62))
        first_tx_basis = ("exact — the history backfill read this wallet's "
                          "whole history")
    first_buy_ts = first_trade["ts"] if first_trade else None
    gap = (first_buy_ts - first_funding["ts"]
           if first_buy_ts and first_funding and first_funding.get("ts") else None)

    early = [e for e in (book.get("events") or [])[:12]]
    first_book = ((book.get("books") or {}).get(first_trade["token"])
                  if first_trade else None) or {}
    after = [e for e in (book.get("events") or [])
             if first_buy_ts and (e.get("ts") or 0) > first_buy_ts]
    moved = engine.one(
        "SELECT COUNT(*) AS n FROM token_transfers WHERE chain=? AND "
        "(to_address=? OR from_address=?) AND ts>?",
        (chain, addr, addr, first_buy_ts or 0)) or {}
    return {
        "applies": is_fresh,
        "state": ("measured" if (first_tx or first_funding or first_trade)
                  else "not_measured"),
        "first_observed": prof.get("first_observed"),
        "first_transaction": first_tx,
        "first_transaction_basis": first_tx_basis,
        "wallet_age_at_first_buy": (first_buy_ts - first_tx
                                    if first_buy_ts and first_tx else None),
        "first_funding": first_funding,
        "funding_source": (first_funding or {}).get("src") or prof.get("funder"),
        "funding_is_exchange": bool((first_funding or {}).get("is_exchange")),
        "first_token_interaction": (
            {"ts": first_in["ts"], "token": first_in["token"],
             "kind": first_in.get("kind")} if first_in else None),
        "first_buy": ({"ts": first_buy_ts, "token": first_trade["token"],
                       "symbol": first_trade.get("symbol"),
                       "usd": first_trade["usd"], "qty": first_trade["qty"],
                       "price_usd": first_trade["price_usd"],
                       "mcap_usd": (first_book.get("first_buy_market")
                                    or first_book.get("entry_market") or {})
                       .get("mcap_usd"),
                       "mcap_basis": (first_book.get("first_buy_market")
                                      or first_book.get("entry_market") or {})
                       .get("basis")}
                      if first_trade else None),
        "after_first_buy": {
            "buys": sum(1 for e in after if e["side"] == "buy"),
            "sells": sum(1 for e in after if e["side"] == "sell"),
            "transfers": moved.get("n") or 0,
        } if first_trade else None,
        "current_holdings": [
            {"token": r["token"], "symbol": r["symbol"],
             "value_usd": r["value_usd"]}
            for r in ledger.holdings(book, limit=5)["rows"]],
        "funding_to_first_trade_seconds": gap,
        "initial_capital_usd": (first_funding or {}).get("usd"),
        "current_value_usd": (book.get("totals") or {}).get("value_usd"),
        "subsequent": [{"ts": e["ts"], "side": e["side"], "token": e["token"],
                        "symbol": e.get("symbol"), "usd": e["usd"],
                        "qty": e["qty"]} for e in early],
        "why": ("Fresh is a statement about the wallet's age and its first "
                "activity. Where a field is unknown the history could not be "
                "read — which is not the same as the wallet being new."),
    }


@safe({})
def dormant(chain: str, addr: str, book: dict) -> dict:
    """What the dormancy verdict was built from, frozen at alert time.

    Read from `alert_intel`, which stores the assessment as it was: a later
    re-read of the wallet must not be able to change what an alert claimed.
    """
    row = engine.one(
        "SELECT ai.alert_id, ai.token, ai.dormancy_confidence, "
        "ai.dormancy_class, ai.dormancy_verdict, ai.gap_sec, "
        "ai.gap_median_sec, ai.gap_max_sec, ai.gap_ratio, ai.active_days_90d, "
        "ai.trades_in_gap, ai.computed_at, a.triggered_at, a.symbol, "
        "a.alert_type, a.trigger_mcap, aw.buy_usd "
        "FROM alert_intel ai JOIN alerts a ON a.id = ai.alert_id "
        "LEFT JOIN alert_wallets aw ON aw.alert_id=a.id AND aw.chain=ai.chain "
        "AND aw.wallet=ai.wallet "
        "WHERE ai.chain=? AND ai.wallet=? AND ai.gap_sec IS NOT NULL "
        "ORDER BY a.triggered_at DESC LIMIT 1", (chain, addr))
    if not row:
        rebuilt = _reconstructed_dormancy(chain, addr, book)
        if rebuilt:
            return rebuilt
        return {"applies": False, "state": "not_measured",
                "why": "no dormancy assessment is recorded for this wallet"}

    woke = row.get("triggered_at")
    gap = row.get("gap_sec") or 0
    quiet_from = woke - gap if woke and gap else None

    before = [e for e in (book.get("events") or [])
              if quiet_from and (e.get("ts") or 0) < quiet_from][-5:]
    during = engine.query(
        "SELECT ts, kind, token, amount_ui, usd, from_address, to_address "
        "FROM token_transfers WHERE chain=? AND (to_address=? OR from_address=?) "
        "AND ts >= ? AND ts <= ? ORDER BY ts LIMIT 20",
        (chain, addr, addr, quiet_from or 0, woke or 0)) or []
    during_funding = engine.query(
        "SELECT ts, src, dst, asset, amount, usd FROM funding_edges "
        "WHERE chain=? AND (dst=? OR src=?) AND ts >= ? AND ts <= ? "
        "ORDER BY ts LIMIT 20", (chain, addr, addr, quiet_from or 0, woke or 0)) or []
    # THE DIRECTION IS DECIDED HERE, because this is where the wallet is
    # known. The card compared `row.dst` against a field on the dormancy
    # object -- which carries no address -- so the comparison was false
    # for every row and EVERY funding edge during the quiet period
    # rendered "out to", including the inbound ones, whose counterparty
    # it then printed as the wallet's own address. A wallet being funded
    # mid-dormancy and a wallet sending money out mid-dormancy mean
    # opposite things about whether the silence is real.
    for f in during_funding:
        inbound = f.get("dst") == addr
        f["direction"] = "in" if inbound else "out"
        f["counterparty"] = f.get("src") if inbound else f.get("dst")
    after = [e for e in (book.get("events") or [])
             if woke and (e.get("ts") or 0) >= woke - 3600][:10]

    return {
        "applies": True, "state": "measured",
        "verdict": row.get("dormancy_verdict"),
        "classification": row.get("dormancy_class"),
        "confidence": row.get("dormancy_confidence"),
        "gap_seconds": gap,
        "median_gap_seconds": row.get("gap_median_sec"),
        "max_gap_seconds": row.get("gap_max_sec"),
        "gap_ratio": row.get("gap_ratio"),
        "active_days_90d": row.get("active_days_90d"),
        "trades_in_gap": row.get("trades_in_gap"),
        "last_active": quiet_from,
        "reactivated_at": woke,
        "reactivation": {"alert_id": row.get("alert_id"),
                         "token": row.get("token"), "symbol": row.get("symbol"),
                         "alert_type": row.get("alert_type"),
                         "buy_usd": row.get("buy_usd"),
                         "mcap": row.get("trigger_mcap")},
        "before": [{"ts": e["ts"], "side": e["side"], "token": e["token"],
                    "symbol": e.get("symbol"), "usd": e["usd"]} for e in before],
        "during_transfers": during,
        "during_funding": during_funding,
        "after": [{"ts": e["ts"], "side": e["side"], "token": e["token"],
                   "symbol": e.get("symbol"), "usd": e["usd"],
                   "qty": e["qty"]} for e in after],
        "note": ("Dormancy is a comparison against this wallet's OWN rhythm, "
                 "not a fixed threshold, and this is the verdict as it stood "
                 "when the alert fired."),
    }


def _with_reentry(d: dict, book: dict) -> dict:
    """The re-entry's outcome and how it is measured, on either dormancy path.

    Hardening brief, Part 22: a wallet ranked on dormant returns has to show
    the return behind the ranking -- what the re-entry cost, what it made,
    and on what basis -- and the delay between waking and buying. Read from
    the ledger book already built for this page; nothing is fetched.
    """
    if not isinstance(d, dict) or not d.get("applies"):
        return d
    r = d.get("reactivation") or {}
    fb = r.get("first_buy") or {}
    token = r.get("token") or fb.get("token")
    woke = d.get("reactivated_at") or r.get("ts")
    if fb.get("ts") and woke:
        r["delay_to_buy_seconds"] = max(0, int(fb["ts"]) - int(woke))
    b = ((book or {}).get("books") or {}).get(token) if token else None
    if b:
        inv = b.get("invested_usd")
        real, unreal = b.get("realised_usd"), b.get("unrealised_usd")
        known = [v for v in (real, unreal) if v is not None]
        d["reentry_outcome"] = {
            "token": token, "invested_usd": inv,
            "realised_usd": real, "unrealised_usd": unreal,
            "total_usd": sum(known) if known else None,
            "roi_pct": (100.0 * sum(known) / inv) if (known and inv) else None,
            "open": b.get("open"), "buys": b.get("buys"), "sells": b.get("sells"),
            "entry_mcap": (b.get("entry_market") or {}).get("mcap_usd"),
            "entry_mcap_basis": (b.get("entry_market") or {}).get("basis"),
        }
    else:
        d["reentry_outcome"] = None
    d["reentry_method"] = (
        "Return on the re-entry token = (realised + unrealised) ÷ the capital "
        "put into it, from RayTrack's own ledger of this wallet's trades. A "
        "sell whose cost was never seen realises UNKNOWN, not zero; an open "
        "position is valued at the latest stored price.")
    d["reactivation"] = r
    return d


def _timeline(chain: str, addr: str, book: dict, limit: int = 3000) -> list:
    """Every moment this wallet is known to have acted, from stored rows."""
    ts = [int(t["ts"]) for t in book.get("trades") or [] if t.get("ts")]
    for r in engine.query(
            "SELECT ts FROM token_transfers WHERE ((chain=? AND to_address=?) "
            "OR (chain=? AND from_address=?)) "
            "AND ts IS NOT NULL ORDER BY ts DESC LIMIT ?",
            (chain, addr, chain, addr, limit)) or []:
        ts.append(int(r["ts"]))
    for r in engine.query(
            "SELECT ts FROM funding_edges "
            "WHERE ((chain=? AND dst=?) OR (chain=? AND src=?)) "
            "AND ts IS NOT NULL ORDER BY ts DESC LIMIT ?",
            (chain, addr, chain, addr, limit)) or []:
        ts.append(int(r["ts"]))
    return sorted(set(ts))


def _reconstructed_dormancy(chain: str, addr: str, book: dict) -> dict | None:
    """Dormancy from the wallet's own recorded history, when no alert judged it.

    v35. A backfilled wallet has a timeline, so the question "was it asleep,
    and what did it do when it woke" can be asked of it -- by the SAME
    comparison the alert path uses (`intel.dormancy.assess`: the silence
    against this wallet's own rhythm), never by a fixed number of days. The
    longest silence in the timeline is the candidate; the verdict is the
    module's, and a verdict other than dormant is reported as what it is.
    """
    try:
        from intel import dormancy as _dorm
    except Exception:                                        # noqa: BLE001
        return None
    ts = _timeline(chain, addr, book)
    eps = _dorm.episodes(ts)
    gaps = _dorm.gaps_between(eps)
    if len(gaps) < 2:
        return None
    i = max(range(len(gaps)), key=lambda k: gaps[k])
    wake = eps[i]
    prior = [t for t in ts if t < wake]
    if not prior:
        return None
    last_before = max(prior)
    gap = wake - last_before
    # The alert path only ASKS the rhythm question once a silence clears the
    # dormant floor (`dormantShortDays`, 7 by default); below it the wallet is
    # not a dormancy candidate at all. Without the same gate a four-day pause
    # in an hourly trader's history read "dormant, verified" -- true against
    # its rhythm, and not what the word means anywhere else in this bot.
    try:
        from audit import classify as _classify
        floor_days = int(_classify.DEFAULTS.get("dormantShortDays") or 7)
    except Exception:                                        # noqa: BLE001
        floor_days = 7
    if gap < floor_days * 86400:
        return {"applies": False, "state": "measured",
                "source": "reconstructed from the wallet's recorded history",
                "gap_seconds": gap, "last_active": last_before,
                "reactivated_at": wake,
                "why": (f"the longest silence in the recorded history is "
                        f"under the {floor_days}-day dormant floor")}
    a = _dorm.assess(prior, wake, gap_sec=gap, trades_in_gap=0)
    applies = a.get("classification") == _dorm.DORMANT
    events = book.get("events") or []
    before = [e for e in events if (e.get("ts") or 0) <= last_before][-5:]
    after = [e for e in events if (e.get("ts") or 0) >= wake][:10]
    first_buy = next((e for e in after if e["side"] == "buy"), None)
    week = [e for e in after if e["side"] == "buy"
            and (e.get("ts") or 0) <= wake + 7 * 86400]
    fund = engine.query(
        "SELECT ts, src, dst, asset, amount, usd FROM funding_edges WHERE "
        "chain=? AND dst=? AND ts BETWEEN ? AND ? ORDER BY ts LIMIT 5",
        (chain, addr, wake - 86400, wake + 86400)) or []
    last_trade = before[-1] if before else None
    st = a.get("stats") or {}
    return {
        "applies": applies, "state": "measured",
        "source": "reconstructed from the wallet's recorded history",
        "verdict": a.get("verdict"),
        "classification": a.get("classification"),
        "confidence": a.get("confidence"),
        "reasons": a.get("reasons"),
        "gap_seconds": gap,
        "median_gap_seconds": st.get("median_gap_sec"),
        "max_gap_seconds": st.get("max_gap_sec"),
        "gap_ratio": a.get("ratio"),
        "active_days_90d": st.get("active_days_90d"),
        "trades_in_gap": 0,
        "last_active": last_before,
        "reactivated_at": wake,
        "before_dormancy": {
            "last_activity": last_before,
            "last_trade": ({"ts": last_trade["ts"], "side": last_trade["side"],
                            "token": last_trade["token"],
                            "symbol": last_trade.get("symbol"),
                            "usd": last_trade["usd"]} if last_trade else None),
        },
        "reactivation": {
            "ts": wake,
            "funding": fund,
            "first_action": ({"ts": after[0]["ts"], "side": after[0]["side"],
                              "token": after[0]["token"],
                              "symbol": after[0].get("symbol")}
                             if after else None),
            "first_buy": ({"ts": first_buy["ts"], "token": first_buy["token"],
                           "symbol": first_buy.get("symbol"),
                           "usd": first_buy["usd"], "qty": first_buy["qty"]}
                          if first_buy else None),
            "capital_first_week_usd": (sum(e["usd"] for e in week
                                           if e.get("usd") is not None)
                                       if week else None),
        },
        "before": [{"ts": e["ts"], "side": e["side"], "token": e["token"],
                    "symbol": e.get("symbol"), "usd": e["usd"]} for e in before],
        "during_transfers": [],
        "during_funding": [],
        "after": [{"ts": e["ts"], "side": e["side"], "token": e["token"],
                   "symbol": e.get("symbol"), "usd": e["usd"],
                   "qty": e["qty"]} for e in after],
        "note": ("Rebuilt from RayTrack's recorded history of this wallet — "
                 "the longest silence in it, judged against the wallet's own "
                 "rhythm by the same rule the alerts use. Nothing was "
                 "recorded during the gap, by construction."),
    }


# ---------------------------------------------------------------- activity --

ACTIVITY_KINDS = ("BUY", "SELL", "TRANSFER", "AIRDROP", "CLAIM", "FUNDING",
                  "BRIDGE", "STAKE", "LP", "MINT", "ALERT", "SIGHTING",
                  "STATUS", "OTHER")

_FLOW_TO_KIND = {
    "airdrop": "AIRDROP", "claim": "CLAIM", "mint": "MINT",
    "bridge": "BRIDGE", "stake": "STAKE", "lp": "LP", "burn": "OTHER",
    "transfer_in": "TRANSFER", "transfer_out": "TRANSFER", "other": "OTHER",
}


@safe({})
def activity(chain: str, addr: str, book: dict, *, kinds=None,
             limit: int = 100, offset: int = 0,
             since: int | None = None) -> dict:
    """Everything that happened, on one clock.

    Merged in Python from four bounded reads rather than a UNION, for the
    reason `wallet_perf.timeline` gives: the sources have genuinely different
    columns, and padding them to the widest produces rows of nulls nobody can
    read.
    """
    want = {k.upper() for k in (kinds or [])} or None
    out = []
    # Symbols for everything that is not a trade, in one query. Without it a
    # transfer row shows a contract address where every other row shows a
    # ticker -- the same "whole column is dashes" failure the token wallet
    # panel had, wearing a different shape.
    other_tokens: list = []

    for e in book.get("events") or []:
        out.append({
            "ts": e["ts"], "kind": e["side"].upper(),
            "token": e["token"], "symbol": e.get("symbol"),
            "amount": e["qty"], "usd": e["usd"],
            "detail": f"{e['side']} at {e['price_usd']:.8f}" if e["price_usd"]
                      else f"{e['side']} — no price recorded",
            "tx_hash": (e["trade"] or {}).get("tx_hash"),
            "source": (e["trade"] or {}).get("source"),
            "position_after": e["qty_after"],
        })

    for r in engine.query(
            "SELECT ts, token, kind, amount_ui, usd, from_address, to_address, "
            "tx_hash, source, note FROM token_transfers WHERE chain=? "
            "AND (to_address=? OR from_address=?) ORDER BY ts DESC LIMIT ?",
            (chain, addr, addr, MAX_TRANSFERS)) or []:
        inbound = r.get("to_address") == addr
        other_tokens.append(r["token"])
        out.append({
            "ts": r["ts"], "kind": _FLOW_TO_KIND.get(r.get("kind") or "", "TRANSFER"),
            "token": r["token"], "symbol": None,
            "amount": r.get("amount_ui"), "usd": r.get("usd"),
            "detail": (r.get("note") or
                       ("received" if inbound else "sent")),
            "counterparty": r.get("from_address") if inbound else r.get("to_address"),
            "tx_hash": r.get("tx_hash"), "source": r.get("source"),
            "direction": "in" if inbound else "out",
        })

    for r in engine.query(
            "SELECT ts, src, dst, asset, amount, usd, tx_hash, is_exchange "
            "FROM funding_edges WHERE (chain=? AND dst=?) "
            "OR (chain=? AND src=?) "
            "ORDER BY ts DESC LIMIT ?",
            (chain, addr, chain, addr, MAX_FUNDING)) or []:
        inbound = r["dst"] == addr
        out.append({
            "ts": r["ts"], "kind": "FUNDING",
            "token": None, "symbol": r.get("asset"),
            "amount": r.get("amount"), "usd": r.get("usd"),
            "detail": ("funded by " if inbound else "sent to ") +
                      (r["src"] if inbound else r["dst"])[:8],
            "counterparty": r["src"] if inbound else r["dst"],
            "tx_hash": r.get("tx_hash"),
            "direction": "in" if inbound else "out",
            "is_exchange": bool(r.get("is_exchange")),
        })

    for r in engine.query(
            "SELECT o.observed_at, o.token, o.symbol, o.source, o.alert_type, "
            "o.alert_id, o.buy_usd, o.signal_score FROM wallet_observations o "
            "WHERE o.chain=? AND o.wallet=? ORDER BY o.observed_at DESC LIMIT ?",
            (chain, addr, MAX_OBSERVATIONS)) or []:
        out.append({
            "ts": r["observed_at"],
            "kind": "ALERT" if r.get("alert_id") else "SIGHTING",
            "token": r.get("token"), "symbol": r.get("symbol"),
            "usd": r.get("buy_usd"),
            "detail": r.get("alert_type") or r.get("source"),
            "alert_id": r.get("alert_id"),
            "signal_score": r.get("signal_score"),
        })

    syms = ledger.symbols(chain, other_tokens) if other_tokens else {}
    for e in out:
        if e.get("symbol") is None and e.get("token"):
            e["symbol"] = syms.get(e["token"])

    out.sort(key=lambda e: e.get("ts") or 0, reverse=True)
    if since:
        out = [e for e in out if (e.get("ts") or 0) >= since]
    if want:
        out = [e for e in out if e["kind"] in want]
    return {"rows": out[offset:offset + limit], "total": len(out),
            "limit": limit, "offset": offset, "kinds": list(ACTIVITY_KINDS)}


# ------------------------------------------------------------------ alerts --

@safe({})
def alerts(chain: str, addr: str) -> dict:
    """Every alert this wallet has been in, with what came of it."""
    rows = engine.query(
        "SELECT a.id, a.token, a.symbol, a.alert_type, a.triggered_at, "
        "a.trigger_mcap, a.trigger_liquidity, a.peak_roi_pct, "
        "a.max_drawdown_pct, aw.labels, aw.buy_usd, aw.worth_usd, "
        "ai.signal_score, ai.signal_band, ai.dormancy_class, "
        "ai.conviction_class FROM alert_wallets aw "
        "JOIN alerts a ON a.id = aw.alert_id "
        "LEFT JOIN alert_intel ai ON ai.alert_id = a.id AND ai.chain = aw.chain "
        "AND ai.wallet = aw.wallet "
        "WHERE aw.chain=? AND aw.wallet=? ORDER BY a.triggered_at DESC LIMIT ?",
        (chain, addr, MAX_ALERTS)) or []
    ids = [r["id"] for r in rows]
    outcome: dict = {}
    if ids:
        marks = ",".join("?" for _ in ids)
        for p in engine.query(
                f"SELECT alert_id, horizon, pct_change, due_ts FROM "
                f"alert_performance WHERE alert_id IN ({marks}) "
                f"AND {ledger_measured} AND pct_change IS NOT NULL "
                f"ORDER BY due_ts ASC", tuple(ids)) or []:
            outcome[p["alert_id"]] = p
    for r in rows:
        r["labels"] = engine.decode(r.get("labels")) or []
        got = outcome.get(r["id"])
        r["outcome_pct"] = got["pct_change"] if got else None
        r["outcome_horizon"] = got["horizon"] if got else None

    kinds = engine.query(
        "SELECT a.alert_type, COUNT(*) AS n FROM alert_wallets aw "
        "JOIN alerts a ON a.id = aw.alert_id WHERE aw.chain=? AND aw.wallet=? "
        "GROUP BY a.alert_type ORDER BY n DESC", (chain, addr)) or []
    # The cards it raised as a TRACKED wallet, in the same slot. They live
    # in `tracked_alerts`, not `alerts`, so a tracked wallet's page said
    # "never been on an alert" beside a buy card the owner was holding.
    # A failed read is None (unknown), never an empty list.
    try:
        from services import tracked_feed
        tracked = tracked_feed.for_wallet(chain, addr)
    except Exception:                                        # noqa: BLE001
        tracked = None
    return {"rows": rows, "by_type": kinds, "tracked": tracked,
            "note": ("The outcome is the LONGEST horizon that finished, not "
                     "the first. A pending horizon is not a loss.")}


# ---------------------------------------------------------------- coverage --

@safe({})
def coverage(chain: str, addr: str, book: dict, port: dict, mode: str) -> dict:
    """What is actually behind every number on this page.

    The states are the dashboard's own vocabulary, and the rule they exist for
    is the oldest one here: UNKNOWN is not zero, INSUFFICIENT DATA is not a bad
    wallet, and a missing history is not a negative result.
    """
    t = book.get("totals") or {}
    txs = engine.one(
        "SELECT COUNT(*) AS n, MAX(ts) AS last FROM transactions "
        "WHERE chain=? AND signer=?", (chain, addr)) or {}
    transfers = engine.one(
        "SELECT COUNT(*) AS n FROM token_transfers WHERE chain=? "
        "AND (to_address=? OR from_address=?)", (chain, addr, addr)) or {}
    edges = engine.one(
        "SELECT COUNT(*) AS n FROM funding_edges WHERE chain=? "
        "AND (dst=? OR src=?)", (chain, addr, addr)) or {}
    obs = engine.one(
        "SELECT COUNT(*) AS n, MIN(observed_at) AS first, "
        "MAX(observed_at) AS last FROM wallet_observations "
        "WHERE chain=? AND wallet=?", (chain, addr)) or {}

    market = book.get("market") or {}
    ages = [m["age"] for m in market.values() if m.get("age") is not None]
    priced = t.get("priced_trades") or 0
    trades = t.get("trades") or 0

    def state(n, partial_when=False):
        if not n:
            return "not_measured"
        return "partial" if partial_when else "measured"

    comp = {
        "transactions": {
            "state": state(txs.get("n")),
            "value": txs.get("n") or 0,
            "detail": (f"{txs.get('n') or 0} transactions recorded"
                       if txs.get("n") else
                       "no transaction is recorded — the webhook writes these "
                       "for tracked wallets only"),
        },
        "trades": {
            "state": ("not_measured" if not trades else
                      "measured" if priced == trades else "partial"),
            "value": trades,
            "detail": (f"{trades} trades, {priced} with a usable cost"
                       if trades else
                       "no trade recorded — RayTrack stores the buys it "
                       "alerted on, and every swap of a tracked wallet"),
        },
        "sells_visible": {
            "state": ("measured" if mode in (COVERAGE_TRACKED,
                                             COVERAGE_BACKFILLED)
                      else "insufficient"),
            "value": t.get("sells") or 0,
            "detail": ("every swap this wallet makes is delivered, so exits "
                       "are visible" if mode == COVERAGE_TRACKED else
                       "exits are visible inside the window the history "
                       "backfill read, and not before it"
                       if mode == COVERAGE_BACKFILLED else
                       "this wallet is not tracked, so RayTrack never sees a "
                       "sell — realised PnL and holdings below are bounded by "
                       "that, not by the wallet's behaviour"),
        },
        "pnl": {
            "state": ("not_measured" if not t.get("realised_usd")
                      and not t.get("unrealised_usd") else
                      "measured" if priced == trades else "partial"),
            "value": priced,
            "detail": (f"realised is computed over {priced} priced trades of "
                       f"{trades}"),
        },
        "market_data": {
            "state": ("not_measured" if not ages else
                      "measured" if min(ages) <= ledger.PRICE_LIVE else "stale"),
            "value": None if not ages else min(ages),
            "detail": ("no stored price for any token this wallet holds"
                       if not ages else
                       f"the freshest reading is {min(ages)}s old; "
                       f"{sum(1 for m in market.values() if m.get('usable'))} "
                       f"of {len(market)} tokens can be valued"),
        },
        "transfers": {
            "state": state(transfers.get("n")),
            "value": transfers.get("n") or 0,
            "detail": (f"{transfers.get('n')} token movements recorded"
                       if transfers.get("n") else
                       "no transfer recorded — airdrops and transfers are read "
                       "from the webhook, for tracked wallets"),
        },
        "funding": {
            "state": state(edges.get("n")),
            "value": edges.get("n") or 0,
            "detail": (f"{edges.get('n')} funding edges"
                       if edges.get("n") else
                       "no funding edge recorded for this wallet"),
        },
        "portfolio": {
            "state": ("not_measured" if port.get("state") == "not_measured"
                      else "stale" if not port.get("fresh") else "measured"),
            "value": port.get("age"),
            "detail": (port.get("why") if port.get("state") == "not_measured"
                       else f"read {port.get('age')}s ago, "
                            f"{port.get('position_count') or 0} holdings priced"),
        },
        "sightings": {
            "state": state(obs.get("n")),
            "value": obs.get("first") or None,
            # The VALUE carries the timestamp; the sentence does not, because
            # a raw epoch in a sentence is a number nobody can read.
            "detail": (f"{obs.get('n')} recorded sighting"
                       f"{'' if obs.get('n') == 1 else 's'}"
                       if obs.get("n") else
                       "never seen on an alert or a scan"),
        },
    }

    bf = _backfill(chain, addr) or {}
    bstate = bf.get("state") or "NOT_STARTED"
    comp["history_backfill"] = {
        "state": ("measured" if bstate == "COMPLETE" else
                  "partial" if bstate == "PARTIAL" else
                  "unavailable" if bstate in ("FAILED", "RATE_LIMITED") else
                  "not_measured"),
        "value": bf.get("coverage_start_ts"),
        "detail": (
            "no history backfill has been requested — press Backfill history "
            "or run /walletcheck to read this wallet's past"
            if bstate == "NOT_STARTED" else
            f"{bstate.lower()} ({bf.get('priority') or 'queued'})"
            if bstate in ("QUEUED", "RUNNING") else
            f"{bstate.lower()}: {bf.get('error') or 'no provider answered'}"
            if bstate in ("FAILED", "RATE_LIMITED") else
            f"read {bf.get('tx_seen') or 0} transactions from "
            f"{bf.get('provider')}"
            + (" back to the start of its history" if bf.get("reached_start")
               and bf.get("stopped") != "age_bound" else
               " back to the age bound" if bf.get("stopped") == "age_bound"
               else " — the page budget ran out before its start")),
    }

    last_event = max([x for x in (txs.get("last"), obs.get("last"),
                                  t.get("last_trade_ts")) if x] or [0]) or None
    gaps = [f"{k}: {v['detail']}" for k, v in comp.items()
            if v["state"] in ("not_measured", "insufficient")]
    return {
        "components": comp,
        "gaps": gaps,
        "last_indexed_event": last_event,
        "ledger_truncated": book.get("truncated", False),
        "coverage_mode": mode,
        "note": ("Coverage is about OUR data, not about the wallet. A "
                 "component at NOT MEASURED means nothing has ever collected "
                 "it — which is different from having looked and found "
                 "nothing."),
    }


# ------------------------------------------------------------- the document --

@safe({"ok": False, "reason": "wallet intelligence is unavailable"})
def intelligence(chain: str, wallet: str, *, source: str | None = None,
                 sections=None, trades_limit: int = 50,
                 activity_limit: int = 60, replay_token: str | None = None,
                 outcome_order: str = "pnl", book: dict | None = None,
                 port: dict | None = None) -> dict:
    """One wallet, assembled. The only route a wallet page needs.

    Sections are built from one ledger read, so opening a wallet is a handful
    of bounded queries rather than a request per panel -- §23, and the reason
    `test_the_command_centre_is_one_request` exists one page over.

    `book`/`port` are `book_for`'s pair when the caller already has it: the
    dashboard keeps one replay per wallet for the page AND its paged tables,
    and replaying it again here was the second of two per page open.
    """
    addr = norm_address(chain, wallet)
    want = set(sections or SECTIONS)
    # Where a slow document's time went (owner, 2026-10-28: a wallet page
    # 45-129 s on production while every section builds in milliseconds
    # locally): each step's seconds, the slowest builds kept for /health
    # (`SLOW_DOCS`, no address). Timing only; nothing below changes.
    import time as _t
    spent: dict = {}
    mark = [_t.perf_counter()]

    def lap(name: str) -> None:
        now = _t.perf_counter()
        spent[name] = spent.get(name, 0.0) + (now - mark[0])
        mark[0] = now
    if book is None or port is None:
        book, port = book_for(chain, addr)
    else:
        # A SHARED replay: the paged tables read this same cached book,
        # possibly at this moment, and the peak-cap stamping below writes
        # into each token's book. It writes into copies instead.
        book = {**book, "books": {t: dict(b) for t, b
                                  in (book.get("books") or {}).items()}}
    lap("book")
    prof = profile(chain, addr, book, port)
    mode = prof.get("coverage_mode")
    lap("profile")
    # The canonical holdings (balance-led, ledger-costed), computed once and
    # read by financials, holdings, positions and the reconciliation alike.
    canon = ledger.holdings(book, limit=5, **balances_of(port))

    # The peak cap is decided per outcome row in `outcomes_for` (each
    # position's own holding window, candles, the traded floor) -- here it
    # was stamped for the page only, so the custom-query route, which reads
    # the cached book, printed no peak at all.

    out: dict = {"ok": True, "chain": chain, "address": addr,
                 "generated_at": _now()}
    disc = discovery(chain, addr, source) if "discovery" in want else {}
    if disc:
        _fill_found(disc, book)
    # One read of what the holder scans knew, for the sightings and the
    # holdings alike -- then names for every token the page will show.
    scans = scan_entries(chain, addr, [
        *[(disc.get(k) or {}).get("token") for k in ("found", "latest")],
        *[r.get("token") for r in (canon.get("all") or [])]])
    if disc:
        _fill_from_scan(disc, scans, canon)
    _fill_holdings_from_scan(canon, scans)
    _name_rows(chain, [disc.get("found"), disc.get("latest"),
                       *(canon.get("all") or [])])
    lap("holdings_discovery_names")

    if "profile" in want:
        out["profile"] = prof
    if "discovery" in want:
        out["discovery_context"] = disc
    reported = _reported_record(chain, addr)
    if "financials" in want:
        out["financials"] = financials(book, port, reported, mode)
        out["financials"]["holdings"] = {
            "source": canon.get("source"), "counts": canon.get("counts"),
            "unrealised_usd": canon.get("unrealised_usd"),
            "value_usd": canon.get("valued_total_usd")}
    # ONE horizon table for the performance panel and the quality verdicts,
    # so the two cannot describe one wallet from two computations.
    hz = (ledger.horizons(book, observed_from=_observed_from(prof, book),
                          history_complete=history_complete(prof))
          if ("performance" in want or "quality" in want) else {})
    if "performance" in want:
        out["performance"] = {
            "horizons": hz,
            "observed_from": _observed_from(prof, book),
            "available": list(ledger.HORIZONS),
            "series": ledger.series(book),
            "note": ("Realised is the profit taken on sells in the period. "
                     "Unrealised is today's value of positions the period "
                     "touched, against what is left of their cost."),
        }
        # Every win rate the page prints (the strip's 30D / 60D / 90D, the
        # Windows table, Full analysis's every-window table) and lifetime
        # consistency, by the Good list's ONE rule over this same horizon
        # table: a refused window or too few graded positions is a state
        # with its why, never a 0% -- and never a different number from
        # the list the wallet was opened from, or the table beside it.
        try:
            from services import wallet_overview as _wo
            out["performance"]["records"] = _wo.records_from(
                hz, windows=_wo.PAGE_WINDOWS)
        except Exception:                                    # noqa: BLE001
            out["performance"]["records"] = None
    if "holdings" in want:
        out["holdings"] = canon
    if "positions" in want:
        rows = canon["all"]
        closed = [b for b in (book.get("books") or {}).values() if not b["open"]]
        out["positions"] = {
            "open": rows,
            "closed": [{
                "token": b["token"], "symbol": b["symbol"],
                "invested_usd": b["invested_usd"],
                "realised_usd": b["realised_usd"],
                "realised_state": b["realised_state"],
                "roi_pct": (100.0 * b["realised_usd"] / b["invested_usd"]
                            if b["realised_usd"] is not None and b["invested_usd"]
                            else None),
                "buys": b["buys"], "sells": b["sells"],
                "first_buy_ts": b["first_buy_ts"], "last_sell_ts": b["last_sell_ts"],
                "hold_seconds": b["hold_seconds"],
                "entry_mcap": b["entry_market"].get("mcap_usd"),
                "entry_mcap_basis": b["entry_market"].get("basis"),
                "exit_mcap": b["exit_market"].get("mcap_usd"),
                "exit_mcap_basis": b["exit_market"].get("basis"),
                # Section 31: emptied by a transfer, not a sale -- the row
                # state the positions table prints, with why it has no grade.
                "closed_by": b.get("closed_by"),
                "transfer_note": b.get("transfer_note"),
                "internal_transfers": b.get("internal_transfers") or 0,
            } for b in closed],
            "holding_verified": _holding_verified(mode, port),
        }
    lap("financials_performance_positions")
    if "outcomes" in want:
        out["outcomes"] = outcomes_for(chain, addr, book,
                                       order_by=outcome_order)
        lap("outcomes")
    if "tokens" in want:
        out["token_performance"] = ledger.token_rows(book, limit=50)
        # The page's Recent plays (owner, 2026-10-28: "full play or partial
        # holds, no transaction by transaction history"): one row per token,
        # its latest trade first, from the same replay -- no second read.
        out["plays"] = ledger.token_rows(book, order_by="recent", limit=PLAYS_SHOWN)
    if "trades" in want:
        out["trades"] = ledger.trade_rows(book, limit=trades_limit)
    lap("tokens_trades")
    if "activity" in want:
        out["activity"] = activity(chain, addr, book, limit=activity_limit)
        lap("activity")
    if "freshie" in want:
        out["freshie"] = freshie(chain, addr, book, prof,
                                 disc or discovery(chain, addr, None))
    if "dormant" in want:
        out["dormant"] = _with_reentry(dormant(chain, addr, book), book)
    lap("freshie_dormant")
    if "inflows" in want:
        out["inflows"] = inflows(chain, addr, book)
        lap("inflows")
    if "behaviour" in want:
        out["behaviour"] = ledger.behaviour(book)
    # Parts 24/25: how it trades, and whether it just stopped trading like
    # itself. Read from stored rows only -- no provider call.
    if "dna" in want or "behaviour_change" in want:
        from services import wallet_dna as _dna
        if "dna" in want:
            out["dna"] = _dna.dna(chain, addr)
        if "behaviour_change" in want:
            out["behaviour_change"] = _dna.behaviour(chain, addr)
    lap("behaviour_dna")
    if "leader_follower" in want:
        from services import signal_review as _sr
        out["leader_follower"] = _sr.leader_follower(chain, addr)
        lap("leader_follower")
    if "quality" in want:
        out["quality"] = quality(chain, addr, book, prof, port, hz=hz)
        lap("quality")
    if "funding" in want:
        out["funding"] = funding(chain, addr)
        lap("funding")
    if "relationships" in want:
        out["relationships"] = relationships(chain, addr, book)
        lap("relationships")
    if "alerts" in want:
        out["alerts"] = alerts(chain, addr)
        lap("alerts")
    if "coverage" in want:
        out["coverage"] = coverage(chain, addr, book, port, mode)
        lap("coverage")
    if replay_token:
        out["replay"] = ledger.replay_for(book, norm_address(chain, replay_token))
    out["reconciliation"] = reconcile(
        chain, addr, book, port, reported, prof, canon,
        ledger.horizons(book, wanted=("30d",),
                        observed_from=_observed_from(prof, book),
                        history_complete=history_complete(prof)).get("30d"))

    out["vocabulary"] = {
        "horizons": list(ledger.HORIZONS),
        "activity_kinds": list(ACTIVITY_KINDS),
        "trade_sorts": list(ledger.TRADE_SORTS),
        "token_sorts": list(ledger.TOKEN_SORTS),
        "states": list(ledger.STATES),
    }
    out["methodology"] = METHODOLOGY
    lap("reconcile")
    total = sum(spent.values())
    if total >= SLOW_DOC_S:
        try:
            SLOW_DOCS.insert(0, {
                "at": int(_t.time()), "s": round(total, 2),
                "trades": len(book.get("trades") or []),
                "tokens": len(book.get("books") or {}),
                "slowest": sorted(((k, round(v, 2)) for k, v in spent.items()),
                                  key=lambda kv: -kv[1])[:5]})
            del SLOW_DOCS[10:]
        except Exception:                                    # noqa: BLE001
            pass
    return out


#: Wallet documents that took SLOW_DOC_S or more, newest first: where the
#: time went, step by step (/health `wallet_docs_slow`). No address.
SLOW_DOC_S = 2.0
SLOW_DOCS: list = []


def _money(v) -> str:
    if v is None:
        return "unknown"
    a = abs(float(v))
    sign = "-" if float(v) < 0 else ""
    if a >= 1e6:
        return f"{sign}${a / 1e6:.1f}M"
    if a >= 1e3:
        return f"{sign}${a / 1e3:.1f}k"
    return f"{sign}${a:,.0f}"


def reconcile(chain: str, addr: str, book: dict, port: dict,
              reported: dict | None, prof: dict, canon: dict,
              h30: dict | None) -> dict:
    """Why the wallet's numbers from different sources are different numbers.

    v36, for the report that started it: /walletcheck printed "$148K, 31
    priced positions" and the dashboard printed "0 trades, 0 positions" about
    the same wallet, and nothing said why. Both were true -- one was a balance
    read, one was a ledger of trades RayTrack had never seen -- and the page's
    job is to SAY that, with the source, age and coverage of each figure,
    instead of letting the reader pick the one that looks right.

    `metrics` is the provenance of every headline figure; `statements` are
    the sentences the page and the card print. Nothing here computes money:
    it only lines up what the ledger, the balances and the providers said.
    """
    t = book.get("totals") or {}
    bf = prof.get("backfill") or {}
    counts = canon.get("counts") or {}
    trades = t.get("trades") or 0
    held = counts.get("held") if canon.get("source") == "balances" else None
    bstate = bf.get("state") or "NOT_STARTED"

    metrics = {
        "portfolio_value": {
            "value": port.get("usd_total"), "floor": port.get("floor_usd"),
            "source": port.get("source"), "at": port.get("read_at"),
            "age": port.get("age"),
            "coverage": ("complete balance list" if port.get("complete")
                         else "largest holdings only" if port.get("holdings")
                         else None),
            "state": ("not_measured" if port.get("state") == "not_measured"
                      else "stale" if (port.get("age") or 0) > ledger.PRICE_USABLE
                      else port.get("state"))},
        "ledger": {
            "value": trades, "source": "RayTrack ledger (recorded trades)",
            "at": t.get("last_trade_ts"),
            "coverage": prof.get("coverage_mode"),
            "state": "measured" if trades else "not_measured"},
        "realised": {
            "value": t.get("realised_usd"), "source": "RayTrack ledger",
            "coverage": f"{t.get('priced_trades') or 0} of {trades} trades priced",
            "state": ("measured" if t.get("realised_usd") is not None else
                      "insufficient" if trades else "not_measured")},
        "provider_reported": ({
            "value": reported.get("realised_usd"),
            "source": f"{reported.get('source')} (provider-reported)",
            "at": reported.get("read_at"), "age": reported.get("age"),
            "coverage": reported.get("period"),
            "state": "measured" if reported.get("stats_known") else "partial",
        } if reported else None),
    }

    say: list[dict] = []

    def add(kind, text, state="measured"):
        say.append({"kind": kind, "text": text, "state": state})

    worth = port.get("usd_total") or port.get("floor_usd")
    if held and not trades:
        why = {
            "NOT_STARTED": "its history has not been read yet — run "
                           "/walletcheck or open the wallet page to read it",
            "QUEUED": "a history read is queued",
            "RUNNING": "a history read is running now",
            "FAILED": f"the history read failed ({bf.get('error') or 'no provider answered'})",
            "RATE_LIMITED": "the history read was rate-limited and will retry",
        }.get(bstate, f"{bf.get('tx_seen') or 0} transactions were read and "
                      f"none was a trade RayTrack could attribute")
        add("ledger_empty",
            f"The wallet holds {held} priced position{'' if held == 1 else 's'}"
            + (f" worth {'at least ' if not port.get('usd_total') else ''}"
               f"{_money(worth)}" if worth else "")
            + f" ({port.get('source')}). RayTrack's ledger has no trades for it "
              f"— {why} — so cost basis and PnL for those holdings are NOT "
              f"MEASURED, not zero.", "not_measured")
    elif held and counts.get("cost_unknown"):
        add("cost_unknown",
            f"{counts['cost_unknown']} of {held} holdings have no recorded buy "
            f"in the history RayTrack read: their value is real and their "
            f"cost is unknown.", "partial")
    if counts.get("discrepancies"):
        add("quantity_mismatch",
            f"{counts['discrepancies']} holding"
            f"{'' if counts['discrepancies'] == 1 else 's'} differ from what "
            f"the recorded trades account for — transfers, airdrops or history "
            f"RayTrack has not read. Both quantities are shown.", "partial")
    if not held and trades and canon.get("source") == "ledger":
        add("no_balances",
            "No balance read is stored, so open positions are what the ledger "
            "built from trades — not a verified list of what the wallet "
            "holds.", "partial")
    if reported:
        own = h30 or {}
        add("provider_metric",
            f"{reported.get('source')} reports its own {reported.get('period')}"
            f" result: realised {_money(reported.get('realised_usd'))}"
            + (f" over {reported.get('buys')} buys / {reported.get('sells')} "
               f"sells" if reported.get("buys") is not None else "")
            + ". RayTrack's 30D is "
            + (f"realised {_money(own.get('realised_usd'))} from "
               f"{own.get('graded_sells') or 0} of {own.get('sells') or 0} "
               f"sells whose cost it saw ({own.get('buys') or 0} buys "
               f"recorded)" if own.get("state") == "measured" else
               f"{str(own.get('state') or 'not measured').replace('_', ' ')}"
               + (f" ({own.get('days_covered'):.0f} days seen)"
                  if own.get("days_covered") is not None else ""))
            + ". Different measurements of different data; never merged.",
            "measured")
    alt = port.get("alternative") or {}
    a_val = alt.get("usd_total") or alt.get("floor_usd")
    if worth and a_val and abs(worth - a_val) > 0.15 * max(worth, a_val):
        add("balance_disagreement",
            f"Two balance reads disagree: {port.get('source')} "
            f"{_money(worth)} (read {port.get('age')}s ago) and "
            f"{alt.get('source')} {_money(a_val)} (read {alt.get('age')}s "
            f"ago). The one shown is the newest complete read; the gap is "
            f"usually tokens one index prices and the other does not.",
            "partial")
    return {"metrics": metrics, "statements": say}


METHODOLOGY = {
    "accounting": ("Weighted average cost. A sell realises against the average "
                   "cost of the bag at that moment, over the part of the bag "
                   "that carried a known cost."),
    "unpriced": ("A trade nobody could price adds quantity and no cost. It is "
                 "never valued at zero, and the share of a position that "
                 "carried a cost travels with every average."),
    "unrealised": ("Quantity times the most recent STORED price, and only when "
                   "that reading is under 24 hours old. Nothing on this page "
                   "calls a market provider."),
    "windows": ("A period filters on when the trade happened. Realised is the "
                "profit taken inside it; unrealised is today's value of the "
                "positions it touched. A period longer than the recorded "
                "history is refused rather than answered with a shorter one."),
    "market_caps": ("An entry cap is the reading recorded at the trade, or that "
                    "trade's price against the supply the latest reading "
                    "implies. Every figure says which, and a detection cap is "
                    "never presented as an execution cap."),
    "free_value": ("Airdrops, claims and mints are valued separately and never "
                   "counted as trading capital or trading profit."),
}


# ------------------------------------------------------------- quick view --

@safe({"ok": False, "reason": "wallet intelligence is unavailable"})
def quick(chain: str, wallet: str, source: str | None = None) -> dict:
    """The drawer version: the ten things that decide whether to open the page.

    Not a smaller copy of the document -- a different question. This one
    answers "is this worth my attention", so it leads with why the wallet was
    found and what it is holding, and leaves every table behind.
    """
    addr = norm_address(chain, wallet)
    book, port = book_for(chain, addr)
    prof = profile(chain, addr, book, port)
    disc = discovery(chain, addr, source)
    hz = ledger.horizons(book, wanted=("30d", "60d"),
                         observed_from=_observed_from(prof, book),
                         history_complete=history_complete(prof))
    top = ledger.holdings(book, limit=5, **balances_of(port))
    latest_alert = engine.one(
        "SELECT a.id, a.token, a.symbol, a.alert_type, a.triggered_at, "
        "aw.buy_usd FROM alert_wallets aw JOIN alerts a ON a.id=aw.alert_id "
        "WHERE aw.chain=? AND aw.wallet=? ORDER BY a.triggered_at DESC LIMIT 1",
        (chain, addr))
    act = activity(chain, addr, book, limit=1)
    t = book.get("totals") or {}
    return {
        "ok": True, "chain": chain, "address": addr,
        "profile": {k: prof.get(k) for k in
                    ("status", "tracked", "watcher", "coverage_mode",
                     "portfolio_usd", "portfolio_state", "portfolio_read_at",
                     "worth_usd", "worth_kind", "discovery_count",
                     "unique_tokens", "last_observed")},
        "found": disc.get("found"),
        "opened_from": disc.get("opened_from"),
        "financials": {
            "value_usd": t.get("value_usd"),
            "cost_basis_usd": t.get("cost_basis_usd"),
            "realised_usd": t.get("realised_usd"),
            "unrealised_usd": t.get("unrealised_usd"),
            "total_pnl_usd": t.get("total_pnl_usd"),
            "open_positions": t.get("open_positions"),
            "trades": t.get("trades"),
            "holding_verified": _holding_verified(prof.get("coverage_mode"),
                                                  port),
        },
        "backfill": prof.get("backfill"),
        "reconciliation": reconcile(chain, addr, book, port,
                                    _reported_record(chain, addr), prof, top,
                                    hz.get("30d")),
        "pnl_30d": hz.get("30d"), "pnl_60d": hz.get("60d"),
        "holdings": top["rows"],
        "latest_alert": latest_alert,
        "last_activity": (act.get("rows") or [None])[0],
        "coverage": {
            "trades": t.get("trades"), "priced": t.get("priced_trades"),
            "sells_visible": prof.get("coverage_mode") == COVERAGE_TRACKED,
            "price_state": ("measured" if t.get("valued_positions") else
                            "not_measured"),
        },
    }
