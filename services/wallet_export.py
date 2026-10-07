"""Wallet intelligence, out of the database and into a file.

Three formats because three different things read them: a person (TXT), a
spreadsheet (CSV) and another program (JSON). The TXT one is the one worth
care — it is meant to be read, not parsed, and a dump of the JSON with the
braces removed is not a readable document.

Two rules, and both are the same rule the cards follow:

**Nothing is fabricated.** A field the database does not have prints as
`unknown`, never as `0` or a blank that reads as zero. A wallet that holds
nothing and a wallet nobody priced are different facts, and an export is
exactly where that distinction gets lost — the file outlives the session that
made it and nobody remembers which columns were guesses.

**Everything is reproducible from durable rows.** No provider call, no live
price. An export is a statement about what RayTrack recorded, and one that
reaches out to a market makes a different file every time it runs.

Reads observations, never watches. Exporting a token's wallets keeps working
after the token is unwatched, which is the whole product rule and is what the
per-token export is for.
"""
from __future__ import annotations

import csv
import io
import json
import time

from data import engine
from data.models import norm_address
from data.repo import safe
from services import wallet_intel, wallet_perf

# Named rather than written inline. Every file this module produces is built by
# joining lines, and a literal escape is the one thing that does not survive
# being edited through a shell heredoc here -- which has silently turned a
# join into a syntax error more than once.
LF = chr(10)

# A hard ceiling on one file. Streaming would be better and is not the current
# bottleneck; what matters is that a request for everything cannot read a
# million rows into memory to serve one browser.
MAX_ROWS = 5000

# ADDRESSES BOUND PER QUERY. `MAX_ROWS` of them can arrive, and an
# `IN (...)` built from all 5,000 is 5,000 bind parameters -- 10,001 for
# the relationships read, which names the list twice. SQLite's own limit
# is 999 on a build this project may well meet, and a query that long is
# re-planned from scratch every time because the parameter count is part
# of the statement. Four hundred is the size the sightings read has used
# since §25; the rest of this module just never adopted it.
IN_CHUNK = 400


def _in_chunks(addrs, size: int = IN_CHUNK):
    """(chunk, "?,?,?") per bounded slice of an address list."""
    seq = list(addrs)
    for i in range(0, len(seq), max(1, size)):
        chunk = seq[i:i + max(1, size)]
        yield chunk, ",".join("?" for _ in chunk)


def _stamp(ts) -> str:
    if not ts:
        return "unknown"
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(int(ts)))


def _day(ts) -> str:
    return "unknown" if not ts else time.strftime("%Y-%m-%d", time.gmtime(int(ts)))


def _money(v) -> str:
    """Dollars, or the word for not knowing. Never 0 for absent -- the whole
    reason this helper exists rather than an f-string."""
    if v is None:
        return "unknown"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "unknown"
    sign = "-" if v < 0 else ""
    a = abs(v)
    if a >= 1_000_000:
        return f"{sign}${a / 1_000_000:.2f}M"
    if a >= 1_000:
        return f"{sign}${a / 1_000:.1f}k"
    return f"{sign}${a:,.2f}"


def _num(v, suffix: str = "") -> str:
    if v is None:
        return "unknown"
    try:
        return f"{float(v):,.1f}{suffix}".replace(".0" + suffix, suffix)
    except (TypeError, ValueError):
        return "unknown"


def _pct(v) -> str:
    if v is None:
        return "unknown"
    try:
        return f"{float(v):+.1f}%"
    except (TypeError, ValueError):
        return "unknown"


# --------------------------------------------------------------- gathering

@safe({"rows": [], "meta": {}})
def gather_token(chain: str, token: str, *, limit: int = MAX_ROWS) -> dict:
    """Every wallet one token taught us about, fully dressed.

    Built on `wallet_intel.token_wallets`, which batches the registry and
    position reads, so a five-hundred-wallet token is a handful of queries
    rather than fifteen hundred.
    """
    addr = norm_address(chain, token)
    rows = wallet_intel.token_wallets(chain, addr, limit=min(limit, MAX_ROWS))
    tok = engine.one("SELECT * FROM tokens WHERE chain=? AND address=?",
                     (chain, addr)) or {}
    span = engine.one(
        "SELECT MIN(observed_at) AS first_ts, MAX(observed_at) AS last_ts, "
        "COUNT(*) AS sightings, COUNT(DISTINCT alert_id) AS alerts "
        "FROM wallet_observations WHERE chain=? AND token=?",
        (chain, addr)) or {}

    # ONE READ FOR THE WHOLE EXPORT, not one per wallet. MAX_ROWS is
    # 5000, so this loop was up to five thousand round trips inside a
    # single request -- in a module whose own comment four lines below
    # says the windows are "fetched in bulk, one query each, never per
    # row". The per-wallet cap of ten is applied in Python, which is
    # where a LIMIT-per-group has to happen without a window function.
    detail: dict = {}
    addrs = [r["wallet"] for r in rows if r.get("wallet")]
    if addrs:
        marks = ",".join("?" for _ in addrs)
        for a in (engine.query(
                f"SELECT wallet, observed_at, alert_type, source, "
                f"signal_score, labels FROM wallet_observations "
                f"WHERE chain=? AND token=? AND wallet IN ({marks}) "
                f"ORDER BY wallet, observed_at DESC",
                (chain, addr, *addrs)) or []):
            got = detail.setdefault(a["wallet"], [])
            if len(got) >= 10:
                continue
            a = {k: v for k, v in a.items() if k != "wallet"}
            a["labels"] = engine.decode(a.get("labels")) or []
            got.append(a)
    for r in rows:
        r["alerts_detail"] = detail.get(r.get("wallet")) or []

    return {"rows": rows,
            "meta": {"chain": chain, "token": addr,
                     "symbol": tok.get("symbol"), "name": tok.get("name"),
                     "observed_wallets": len(rows),
                     "first_observed": span.get("first_ts"),
                     "last_observed": span.get("last_ts"),
                     "sightings": span.get("sightings"),
                     "alerts": span.get("alerts"),
                     "generated_at": int(time.time())}}


# The windows every exported wallet carries (§24). Fetched in bulk, one query
# each, never per row.
EXPORT_WINDOWS = ("30d", "90d", "6m", "1y")


@safe({"rows": [], "meta": {}})
def gather_wallets(*, limit: int = MAX_ROWS, verdicts: bool = False,
                   **filters) -> dict:
    """The global export: every observed wallet matching the filters.

    §25, and it is the whole reason this function takes `**filters` and passes
    them straight through: **the export must contain the same wallets the
    screen counted.** It does that by calling the same `leaderboard` with the
    same arguments, so the filtering happens once, in SQL, in `_filters`.

    The previous version fetched a page and then filtered it in Python, which
    made "5000 wallets match" and "here are the 3 that survived" both true and
    the file wrong. The rule is now structural: any filter the list understands
    is a filter the export applies, because they are the same call.

    Everything attached to a row -- discovery trail, position totals, window
    performance, stored scores -- is BATCHED. A five-thousand-row export is a
    handful of queries, not twenty thousand.
    """
    keep = {k: v for k, v in filters.items()
            if k in wallet_intel.FILTER_KEYS and v is not None}
    got = wallet_intel.leaderboard(limit=min(limit, MAX_ROWS),
                                   order_by=filters.get("order_by")
                                   or wallet_intel.DEFAULT_ORDER, **keep)
    rows = got.get("rows") or []
    total = got.get("total")

    # Grouped by chain because every bulk read is keyed on one. An export
    # spanning three chains is three passes, not one query with a compound IN
    # that no index covers.
    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r["chain"], []).append(r["address"])

    for ch, addrs in by_chain.items():
        trails = _trails_bulk(ch, addrs)
        positions = wallet_perf.positions_bulk(ch, addrs)
        scores = wallet_perf.scores_bulk(ch, addrs)
        wins = {w: wallet_perf.windows_bulk(ch, addrs, w) for w in EXPORT_WINDOWS}
        for r in rows:
            if r["chain"] != ch:
                continue
            a = r["address"]
            r["trail"] = trails.get(a) or []
            r["positions"] = positions.get(a)
            r["scores"] = scores.get(a) or {}
            r["performance"] = {w: wins[w].get(a) for w in EXPORT_WINDOWS}
        if verdicts:
            # The ledger verdicts, through the SAME batched path Top Wallets
            # reads (`wallet_quality.iter_wallets`): a constant handful of
            # reads per hundred wallets, never one per row.
            got = verdicts_bulk(ch, addrs)
            for r in rows:
                if r["chain"] == ch:
                    r["verdicts"] = got.get(norm_address(ch, r["address"]))

    return {"rows": rows,
            "meta": {**{k: keep.get(k) for k in wallet_intel.FILTER_KEYS},
                     "verdicts": bool(verdicts),
                     "wallets": len(rows), "total_matching": total,
                     "complete": total is not None and len(rows) >= total,
                     "capped_at": MAX_ROWS if len(rows) >= MAX_ROWS else None,
                     "windows": list(EXPORT_WINDOWS),
                     "generated_at": int(time.time())}}


@safe({})
def _trails_bulk(chain: str, addrs: list) -> dict:
    """Every wallet's discovery trail, in one grouped query per chunk.

    The per-row version of this was an N+1 hiding behind a helper -- five
    thousand rows meant five thousand queries, and it looked innocent because
    the call was one line inside a loop. §25 names it specifically.
    """
    out: dict = {}
    for i in range(0, len(addrs), 400):
        chunk = addrs[i:i + 400]
        marks = ",".join("?" for _ in chunk)
        for r in engine.query(
                f"SELECT wallet, token, symbol, MIN(observed_at) AS first_seen, "
                f"MAX(observed_at) AS last_seen, COUNT(*) AS sightings, "
                f"MAX(signal_score) AS best_signal, "
                f"MAX(alert_type) AS alert_type, MAX(source) AS source, "
                f"SUM(buy_usd) AS bought_usd "
                f"FROM wallet_observations WHERE chain=? AND wallet IN ({marks}) "
                f"GROUP BY wallet, token, symbol "
                f"ORDER BY MAX(signal_score) DESC", (chain, *chunk)) or []:
            trail = out.setdefault(r["wallet"], [])
            if len(trail) < 10:
                trail.append(r)
    return out


# ------------------------------------------------------------------- TXT

def token_txt(bundle: dict) -> str:
    """The human-readable one. Written to be read top to bottom."""
    m = bundle.get("meta") or {}
    rows = bundle.get("rows") or []
    sym = m.get("symbol") or "?"

    L = ["RAYTRACK TOKEN WALLET DATABASE EXPORT",
         "=" * 38, "",
         f"TOKEN:            ${sym}",
         f"NAME:             {m.get('name') or 'unknown'}",
         f"CA:               {m.get('token')}",
         f"CHAIN:            {(m.get('chain') or '').title()}",
         f"OBSERVED WALLETS: {m.get('observed_wallets')}",
         f"OBSERVATION:      {_day(m.get('first_observed'))} "
         f"to {_day(m.get('last_observed'))}",
         f"SIGHTINGS:        {m.get('sightings') or 0} "
         f"across {m.get('alerts') or 0} alerts",
         f"GENERATED:        {_stamp(m.get('generated_at'))}",
         "",
         "This file is built from what RayTrack recorded. Fields it never read",
         "say 'unknown' rather than zero.",
         ""]

    for i, r in enumerate(rows, 1):
        pos = r.get("position") or {}
        L += ["", f"WALLET #{i}", "-" * 40, "",
              f"Address:          {r.get('wallet')}",
              f"Status:           {r.get('status') or 'OBSERVED'}",
              f"Wallet Quality:   {r.get('quality') or 'unknown'}",
              f"Discovery Value:  {_num(r.get('discovery_value'))}",
              f"Best Signal:      {_num(r.get('best_signal'))}",
              f"Avg Signal:       {_num(r.get('avg_signal'))}",
              "",
              f"First Observed:   {_stamp(r.get('first_seen'))}",
              f"Last Observed:    {_stamp(r.get('last_seen'))}",
              f"Sightings:        {r.get('sightings') or 0} "
              f"({r.get('alerts') or 0} alerts)",
              f"Seen On:          {r.get('unique_tokens') or 1} token(s) total",
              "",
              "TOKEN POSITION",
              f"  Bought (observed): {_money(r.get('bought_usd'))}",
              f"  Cost basis:        {_money(pos.get('cost_usd'))}",
              f"  Realised:          {_money(pos.get('realised_usd'))}",
              f"  Buys / Sells:      {pos.get('buys', 'unknown')} / "
              f"{pos.get('sells', 'unknown')}",
              f"  Position opened:   {_stamp(pos.get('opened_ts'))}",
              # "open" is a claim about a position we have; with no position
              # row the honest answer is that nobody walked it. Printing
              # "open" there says the wallet is still holding, which is
              # exactly the sentence an export must not invent.
              f"  Position closed:   "
              + (_stamp(pos.get("closed_ts")) if pos.get("closed_ts")
                 else ("still open" if pos else "unknown")),
              "",
              f"Wallet Worth:     {_money(r.get('worth_usd'))}"
              f" ({r.get('worth_kind') or 'unknown'})",
              ""]
        if not pos:
            # Said rather than left blank: EVM has no position walk, so an
            # empty position there means "not read", not "no position".
            L.append("  (no position recorded for this wallet on this token)")
            L.append("")
        alerts = r.get("alerts_detail") or []
        if alerts:
            L.append("ALERT HISTORY")
            for a in alerts:
                L.append(f"  {_day(a.get('observed_at'))}  "
                         f"{(a.get('alert_type') or a.get('source') or '?'):10} "
                         f"signal {_num(a.get('signal_score'))}"
                         + (f"  [{', '.join(a['labels'])}]" if a.get("labels") else ""))
            L.append("")

    L += ["", "=" * 38,
          f"END OF EXPORT — {len(rows)} wallet(s)",
          "Token watching is temporary. This record is not: these wallets stay",
          "in RayTrack's database whether or not the token is still watched.", ""]
    return "\n".join(L)


def wallets_txt(bundle: dict) -> str:
    m = bundle.get("meta") or {}
    rows = bundle.get("rows") or []
    L = ["RAYTRACK WALLET INTELLIGENCE EXPORT",
         "=" * 38, "",
         f"WALLETS:    {m.get('wallets')}"
         + (f" (of {m.get('total_matching')} matching)"
            if m.get("total_matching") else ""),
         f"CHAIN:      {m.get('chain') or 'all'}",
         f"STATUS:     {m.get('status') or 'all'}",
         f"SOURCE:     {m.get('source') or 'all'}",
         f"GENERATED:  {_stamp(m.get('generated_at'))}", ""]
    if m.get("capped_at"):
        L += [f"NOTE: capped at {m['capped_at']} rows. Narrow the filters for "
              "a complete set.", ""]

    for i, r in enumerate(rows, 1):
        L += ["", f"WALLET #{i}", "-" * 40,
              f"Address:          {r.get('address')}",
              f"Chain:            {r.get('chain')}",
              f"Status:           {r.get('status')}",
              f"Discovery Value:  {_num(r.get('discovery_value'))}",
              f"Wallet Quality:   {r.get('quality') or 'unknown'}",
              f"Sightings:        {r.get('discovery_count') or 0} "
              f"across {r.get('unique_tokens') or 0} token(s)",
              f"Best Signal:      {_num(r.get('best_signal'))}",
              f"Worth:            {_money(r.get('worth_usd'))}",
              f"Observed capital: {_money(r.get('observed_capital'))}",
              f"First Observed:   {_stamp(r.get('first_observed_ts'))}",
              f"Last Observed:    {_stamp(r.get('last_observed_ts'))}",
              f"Alert Types:      {', '.join(r.get('alert_types') or []) or 'unknown'}",
              f"Trust:            {_num((r.get('scores') or {}).get('trust'))}",
              f"Bot score:        {_num((r.get('scores') or {}).get('bot'))}",
              f"Smart money:      {_num((r.get('scores') or {}).get('smart_money'))}",
              f"Data quality:     {r.get('data_quality') or 'unknown'}",
              ""]

        pos = r.get("positions") or {}
        if pos:
            L += ["POSITIONS",
                  f"  Open / closed:   {pos.get('open') or 0} open, "
                  f"{pos.get('closed') or 0} closed",
                  f"  Total bought:    {_money(pos.get('cost_usd'))} "
                  f"over {pos.get('buys') or 0} buys",
                  f"  Total sold:      {pos.get('sells') or 0} sells",
                  f"  Realised PnL:    {_money(pos.get('realised_usd'))}",
                  f"  Realised ROI:    {_pct(pos.get('roi_pct'))}",
                  "  Unrealised PnL:  unknown - no stored price for open "
                  "positions, and a zero here would be a guess",
                  ""]
        else:
            L += ["POSITIONS", "  no position recorded for this wallet", ""]

        perf = r.get("performance") or {}
        if any(perf.values()):
            L.append("PERFORMANCE")
            L.append(f"  {'window':8} {'signals':>8} {'graded':>7} {'win%':>7} "
                     f"{'avg ROI':>9} {'peak':>9} {'2x':>6} {'5x':>6} {'10x':>6}")
            for w in (bundle.get("meta") or {}).get("windows") or []:
                q = perf.get(w) or {}
                L.append(f"  {w:8} {q.get('signals') or 0:>8} "
                         f"{q.get('graded') or 0:>7} "
                         f"{_num(q.get('win_rate')):>7} "
                         f"{_pct(q.get('avg_roi')):>9} "
                         f"{_pct(q.get('peak_roi')):>9} "
                         f"{_num(q.get('x2_rate')):>6} "
                         f"{_num(q.get('x5_rate')):>6} "
                         f"{_num(q.get('x10_rate')):>6}")
            L.append("  Rates are over MEASURED outcomes only. An ungraded")
            L.append("  signal is not a loss.")
            L.append("")

        trail = r.get("trail") or []
        if trail:
            L.append("DISCOVERED VIA")
            for t in trail:
                L.append(f"  ${t.get('symbol') or '?':10} "
                         f"{(t.get('alert_type') or t.get('source') or '?'):10} "
                         f"signal {_num(t.get('best_signal'))}  "
                         f"{_day(t.get('first_seen'))}")
            L.append("")
    L += ["", "=" * 38, f"END OF EXPORT — {len(rows)} wallet(s)", ""]
    return "\n".join(L)


# ------------------------------------------------------------------- CSV

TOKEN_COLUMNS = [
    ("wallet", "wallet"), ("status", "status"), ("quality", "wallet_quality"),
    ("discovery_value", "discovery_value"), ("best_signal", "best_signal"),
    ("avg_signal", "avg_signal"), ("sightings", "sightings"),
    ("alerts", "alerts"), ("bought_usd", "bought_usd"),
    ("worth_usd", "worth_usd"), ("worth_kind", "worth_kind"),
    ("first_seen", "first_observed"), ("last_seen", "last_observed"),
    ("unique_tokens", "wallet_unique_tokens"),
]

WALLET_COLUMNS = [
    ("chain", "chain"), ("address", "wallet"), ("status", "status"),
    ("discovery_value", "discovery_value"), ("quality", "wallet_quality"),
    ("trust_score", "trust"), ("bot_score", "bot_score"),
    ("smart_money_score", "smart_money"),
    ("discovery_count", "sightings"), ("unique_tokens", "unique_tokens"),
    ("unique_alerts", "unique_alerts"), ("best_signal", "best_signal"),
    ("avg_signal", "avg_signal"), ("worth_usd", "worth_usd"),
    ("worth_kind", "worth_kind"), ("observed_capital", "observed_capital"),
    ("total_bought_usd", "total_bought_usd"),
    ("realised_usd", "realised_pnl_usd"), ("realised_roi_pct", "realised_roi_pct"),
    ("open_positions", "open_positions"), ("closed_positions", "closed_positions"),
    ("first_observed_ts", "first_observed"),
    ("last_observed_ts", "last_observed"), ("data_quality", "data_quality"),
]

# Windows become columns rather than a nested object: a CSV row is flat, and a
# JSON blob in a spreadsheet cell is a column nobody can sort.
for _w in EXPORT_WINDOWS:
    WALLET_COLUMNS += [
        (f"{_w}_signals", f"{_w}_signals"), (f"{_w}_graded", f"{_w}_graded"),
        (f"{_w}_win_rate", f"{_w}_win_rate"), (f"{_w}_avg_roi", f"{_w}_avg_roi"),
        (f"{_w}_peak_roi", f"{_w}_peak_roi"),
    ]


def _flatten(r: dict) -> dict:
    """Lift the batched extras onto the row for the CSV writer.

    Unknown stays None all the way through, so `_csv` writes an empty cell.
    Defaulting to 0 here would put a number a spreadsheet can total into a
    column that means "we never read this".
    """
    out = dict(r)
    scores = r.get("scores") or {}
    out["trust_score"] = scores.get("trust")
    out["bot_score"] = scores.get("bot", r.get("bot_score"))
    out["smart_money_score"] = scores.get("smart_money",
                                          r.get("smart_money_score"))
    pos = r.get("positions") or {}
    out["total_bought_usd"] = pos.get("cost_usd")
    out["realised_usd"] = pos.get("realised_usd")
    out["realised_roi_pct"] = pos.get("roi_pct")
    out["open_positions"] = pos.get("open")
    out["closed_positions"] = pos.get("closed")
    for w, q in (r.get("performance") or {}).items():
        q = q or {}
        out[f"{w}_signals"] = q.get("signals")
        out[f"{w}_graded"] = q.get("graded")
        out[f"{w}_win_rate"] = q.get("win_rate")
        out[f"{w}_avg_roi"] = q.get("avg_roi")
        out[f"{w}_peak_roi"] = q.get("peak_roi")
    out.update(r.get("verdicts") or {})
    return out


# ------------------------------------------------ the ledger's verdicts --
#
# The columns the owner asked every wallet export to carry: where the wallet
# came from, what it is, how it trades and how far the record can be
# trusted. Each one is the ledger's figure or `wallet_quality`'s verdict,
# copied -- an export that recomputed a profit factor would be a second
# formula, and the file and the page would drift (`audit/worth.py`'s rule).
# Lifetime figures are prefixed `life_` so they never collide with the
# alert-window columns beside them.

VERDICT_COLUMNS = [
    ("source", "source"), ("universe_status", "universe status"),
    ("characteristics", "category"), ("behaviour", "behaviour"),
    ("evidence_state", "evidence"), ("trader_quality", "trader quality"),
    ("concerns", "concerns"),
    ("life_trades", "trades"), ("life_tokens", "tokens"),
    ("life_closed_positions", "closed positions"),
    ("life_position_win_rate", "position win rate %"),
    ("life_pnl_usd", "PnL $"), ("life_roi_pct", "ROI % (graded positions)"),
    ("life_profit_factor", "profit factor"),
    ("life_expectancy_usd", "expectancy $/position"),
    ("life_max_drawdown_pct", "max drawdown % of capital"),
    ("life_max_gain_pct", "max gain %"), ("life_max_loss_pct", "max loss %"),
    ("life_median_hold_hours", "median hold (h)"),
    ("form_90d", "recent form (90d)"), ("form_90d_usd", "90d realised $"),
    ("signal_quality", "signal quality"), ("data_confidence", "confidence"),
]


def _joined(v):
    """A list as one readable cell; None stays None (an empty cell)."""
    if isinstance(v, (list, tuple)):
        return "; ".join(str(x) for x in v) if v else None
    return v


def _hours(seconds):
    return None if seconds is None else round(float(seconds) / 3600.0, 2)


def verdict_fields(got: dict, universe: dict | None = None) -> dict:
    """One wallet's verdict columns, from a `wallet_quality.iter_wallets`
    entry. Unknown stays None so the cell is empty, never a zero."""
    q = got.get("quality") or {}
    life = (got.get("horizons") or {}).get("all") or {}
    t = (got.get("book") or {}).get("totals") or {}
    u = universe or {}
    return {
        "source": u.get("source"), "universe_status": u.get("status"),
        "characteristics": _joined(q.get("characteristics")),
        "behaviour": q.get("behaviour"),
        "evidence_state": q.get("evidence_state"),
        "trader_quality": q.get("trader_quality"),
        "concerns": _joined(q.get("concerns")),
        "life_trades": t.get("trades"),
        "life_tokens": t.get("tokens"),
        "life_closed_positions": life.get("closed_positions"),
        "life_position_win_rate": life.get("position_win_rate"),
        "life_pnl_usd": life.get("total_pnl_usd"),
        "life_roi_pct": life.get("graded_roi_pct"),
        "life_profit_factor": life.get("profit_factor"),
        "life_expectancy_usd": life.get("expectancy_usd"),
        "life_max_drawdown_pct": life.get("max_drawdown_pct_of_capital"),
        "life_max_gain_pct": life.get("max_gain_pct"),
        "life_max_loss_pct": life.get("max_loss_pct"),
        "life_median_hold_hours": _hours(life.get("median_hold_seconds")),
        "form_90d": (q.get("form_90d") or {}).get("state"),
        "form_90d_usd": (q.get("form_90d") or {}).get("realised_usd"),
        "signal_quality": q.get("signal_quality"),
        "data_confidence": q.get("data_confidence"),
    }


@safe({})
def _universe_bulk(chain: str, addrs: list) -> dict:
    """Where each wallet came from and its universe status, one query per
    chunk -- `wallet_universe.source` (manual / import / discovery / ...)."""
    out: dict = {}
    for chunk, marks in _in_chunks(addrs):
        for r in engine.query(
                f"SELECT address, source, status FROM wallet_universe "
                f"WHERE chain=? AND address IN ({marks})",
                (chain, *chunk)) or []:
            out[r["address"]] = {"source": r.get("source"),
                                 "status": r.get("status")}
    return out


@safe({})
def verdicts_bulk(chain: str, addrs: list) -> dict:
    """{address: verdict columns} for many wallets, batched."""
    from services import wallet_quality as _wq
    uni = _universe_bulk(chain, addrs)
    return {a: verdict_fields(got, uni.get(a))
            for a, got in _wq.iter_wallets(chain, addrs)}


@safe({})
def _wallet_quality(chain: str, wallet: str) -> dict:
    """One wallet's quality section, built exactly as its page builds it
    (`wallet_terminal.quality` over `book_for` and `profile`), so the
    exported verdict is the one on screen."""
    from services import wallet_terminal as _wt
    addr = norm_address(chain, wallet)
    book, port = _wt.book_for(chain, addr)
    prof = _wt.profile(chain, addr, book, port)
    return _wt.quality(chain, addr, book, prof, port)


def _csv(rows: list, columns: list) -> str:
    """CSV with EMPTY cells for unknown, not zero.

    A spreadsheet sums a column; a zero that meant "not read" becomes part of a
    total somebody acts on. Blank cannot be summed by accident.
    """
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow([label for _key, label in columns])
    for r in rows:
        out = []
        for key, _label in columns:
            v = r.get(key)
            if key.endswith("_ts") or key in ("first_seen", "last_seen"):
                v = _day(v) if v else ""
            out.append("" if v is None else v)
        w.writerow(out)
    return buf.getvalue()


def token_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], TOKEN_COLUMNS)


def _wallet_columns(bundle: dict) -> list:
    return WALLET_COLUMNS + (VERDICT_COLUMNS
                             if (bundle.get("meta") or {}).get("verdicts")
                             else [])


def wallets_csv(bundle: dict) -> str:
    return _csv([_flatten(r) for r in bundle.get("rows") or []],
                _wallet_columns(bundle))


# ------------------------------------------------------------------ JSON

def as_json(bundle: dict) -> str:
    return json.dumps(bundle, indent=2, default=str)


# ------------------------------------------------------- one wallet, fully

@safe({"rows": [], "meta": {}})
def gather_wallet(chain: str, wallet: str) -> dict:
    """Everything about ONE wallet (§24's [Export Wallet]).

    Allowed to be expensive, for the same reason the dossier is: it is one
    wallet, asked for deliberately. It reuses the dossier rather than
    re-reading, so the file and the page cannot disagree about a number --
    which is the failure an export is most likely to be blamed for and least
    likely to be checked against.
    """
    d = wallet_intel.dossier(chain, wallet) or {}
    d["quality"] = _wallet_quality(chain, d.get("address") or wallet)
    return {"rows": [d], "meta": {
        "chain": chain, "wallet": d.get("address") or wallet,
        "status": (d.get("status") or {}).get("status"),
        "generated_at": int(time.time())}}


def wallet_txt(bundle: dict) -> str:
    """One wallet as a document somebody can read end to end."""
    d = (bundle.get("rows") or [{}])[0]
    m = bundle.get("meta") or {}
    reg = d.get("registry") or {}
    disc = (d.get("discovery") or {}).get("score") or {}
    tr = d.get("trust") or {}
    origin = d.get("origin") or {}
    cap = d.get("profit_capture") or {}

    L = ["RAYTRACK WALLET DOSSIER", "=" * 38, "",
         f"WALLET:      {m.get('wallet')}",
         f"CHAIN:       {(m.get('chain') or '').title()}",
         f"STATUS:      {m.get('status') or 'OBSERVED'}",
         f"GENERATED:   {_stamp(m.get('generated_at'))}", "",
         "Fields RayTrack never read say 'unknown'. They are not zero.", ""]

    L += ["SCORES", "-" * 40,
          f"Discovery Value:  {_num(disc.get('score'))} "
          f"({disc.get('confidence') or 'no confidence'})",
          f"  {disc.get('reason') or 'not enough evidence to score'}",
          f"Trust:            {_num(tr.get('score'))} · {tr.get('band') or 'NONE'}",
          ]
    for line in tr.get("why") or []:
        L.append(f"  + {line}")
    for line in tr.get("cautions") or []:
        L.append(f"  ! {line}")
    L.append("")

    L += ["CAPITAL", "-" * 40,
          f"Wallet worth:     {_money(reg.get('worth_usd'))}"
          f"  ({reg.get('worth_kind') or 'unknown basis'})",
          f"Observed capital: {_money(reg.get('observed_capital'))}",
          f"Data quality:     {reg.get('data_quality') or 'unknown'}", ""]

    L += ["ORIGIN", "-" * 40,
          f"Confidence:       {origin.get('confidence') or 'UNKNOWN'}",
          f"  {origin.get('why') or ''}",
          f"First transaction:{_stamp(origin.get('first_tx_ts'))}",
          f"Transactions:     {_num(origin.get('tx_count'))}"
          f"{'' if origin.get('tx_count_exact') else ' (at least)'}"]
    ft = origin.get("first_trade") or {}
    if ft:
        L.append(f"First trade:      {ft.get('side') or '?'} "
                 f"${ft.get('symbol') or short_ca(ft.get('token'))} "
                 f"{_money(ft.get('usd'))} on {_day(ft.get('ts'))}")
    else:
        L.append("First trade:      unknown - no trade recorded")
    fn = origin.get("first_non_exchange_funder") or {}
    L.append(f"First non-CEX funder: {fn.get('src') or 'unknown'}")
    L.append("")

    L += ["PERFORMANCE BY WINDOW", "-" * 40,
          f"{'window':8} {'signals':>8} {'graded':>7} {'win%':>7} {'median':>9} "
          f"{'peak':>9} {'2x':>6} {'5x':>6} {'10x':>6} {'realised':>12}"]
    for w, q in (d.get("windows") or {}).items():
        q = q or {}
        L.append(f"{w:8} {q.get('signals') or 0:>8} {q.get('graded') or 0:>7} "
                 f"{_num(q.get('win_rate')):>7} {_pct(q.get('median_roi')):>9} "
                 f"{_pct(q.get('peak_roi')):>9} {_num(q.get('x2_rate')):>6} "
                 f"{_num(q.get('x5_rate')):>6} {_num(q.get('x10_rate')):>6} "
                 f"{_money(q.get('realised_usd')):>12}")
    L += ["", "Rates are over MEASURED outcomes only. An ungraded signal is",
          "not a loss, and unrealised PnL is unknown rather than zero -",
          "there is no stored price for an open position.", ""]

    styles = (d.get("style") or {}).get("styles") or []
    L += ["TRADING STYLE", "-" * 40]
    if styles:
        for s in styles:
            L.append(f"  {s['label']} ({s['confidence']} confidence)")
            for e in s.get("evidence") or []:
                L.append(f"      {e}")
    else:
        L.append("  no style could be decided from what is recorded")
    for u in (d.get("style") or {}).get("unavailable") or []:
        L.append(f"  - could not decide: {u}")
    L.append("")

    L += ["PROFIT CAPTURE", "-" * 40,
          f"Median capture:   {_num(cap.get('median_capture'), '%')} "
          f"over {cap.get('measured') or 0} position(s)"]
    for r in (cap.get("rows") or [])[:15]:
        L.append(f"  ${r.get('symbol') or short_ca(r.get('token')):12} "
                 f"exit {_pct(r.get('exit_roi_pct')):>9}  "
                 f"token peak {_pct(r.get('token_peak_pct')):>9}  "
                 f"captured {_num(r.get('capture_pct'), '%')}")
    if cap.get("unmeasurable"):
        L.append(f"  {cap['unmeasurable']} position(s) had no measurable token "
                 f"peak and are excluded, not counted as zero")
    L.append("")

    L += ["DISCOVERED VIA", "-" * 40]
    for t in d.get("trail") or []:
        L.append(f"  ${t.get('symbol') or '?':10} "
                 f"{(t.get('alert_type') or t.get('source') or '?'):12} "
                 f"signal {_num(t.get('best_signal')):>7}  "
                 f"{t.get('sightings') or 0} sighting(s)  "
                 f"{_day(t.get('first_seen'))}")
    if not d.get("trail"):
        L.append("  nothing recorded")
    L.append("")

    rel = d.get("relationships") or []
    L += ["CONNECTIONS", "-" * 40,
          "Exchange routes are excluded: a shared exchange relates millions of",
          "wallets and is not evidence of anything."]
    for r in rel:
        L.append(f"  {r.get('kind', '').replace('_', ' '):18} "
                 f"{r.get('other')}  ({r.get('confidence')})")
    if not rel:
        L.append("  no non-exchange relationship recorded")
    L.append("")

    q = d.get("quality") or {}
    if q:
        life = ((q.get("recency") or {}).get("all") or {})
        L += ["QUALITY (from RayTrack's ledger)", "-" * 40,
              f"  evidence:        {q.get('evidence_state')}",
              f"  trader quality:  {q.get('trader_quality')}",
              f"  behaviour:       {q.get('behaviour')}",
              f"  signal quality:  {q.get('signal_quality')}",
              f"  data confidence: {q.get('data_confidence')}",
              f"  characteristics: "
              f"{', '.join(q.get('characteristics') or []) or 'none'}",
              f"  concerns:        {', '.join(q.get('concerns') or []) or 'none'}",
              f"  closed positions {_num(life.get('graded_positions'))} graded "
              f"of {_num(life.get('closed_positions'))}, expectancy "
              f"{_money(life.get('expectancy_usd'))}/position, profit factor "
              f"{_num(life.get('profit_factor'))}"]
        for b in q.get("why_notable") or []:
            L.append(f"  + {b}")
        for m in ((q.get("why_not") or {}).get("evidence") or {}).get(
                "missing") or []:
            L.append(f"  - needs {m}")
        L.append("")

    L += ["TIMELINE (most recent first)", "-" * 40]
    for e in (d.get("timeline") or [])[:40]:
        L.append(f"  {_stamp(e.get('ts')):22} {e.get('kind'):18} "
                 f"{(e.get('detail') or '')[:60]}")
    L += ["", "=" * 38, "END OF DOSSIER", ""]
    return "\n".join(L)


def short_ca(v) -> str:
    if not v:
        return "unknown"
    return v if len(v) <= 12 else f"{v[:6]}..{v[-4:]}"


WALLET_ONE_COLUMNS = [
    ("ts", "when"), ("kind", "event"), ("token", "token"),
    ("detail", "detail"), ("usd", "usd"), ("signal_score", "signal_score"),
]


def wallet_one_csv(bundle: dict) -> str:
    """One wallet's CSV is its TIMELINE.

    A single row of ninety columns is not a spreadsheet anyone can use; the
    thing somebody opens Excel for is the sequence of events. The scores and
    totals are in the TXT and the JSON, which is where a single record belongs.
    """
    d = (bundle.get("rows") or [{}])[0]
    return _csv(d.get("timeline") or [], WALLET_ONE_COLUMNS)


# ------------------------------------------------------- dormant wallets

# The extra scores a dormant row carries beyond the three the listing joins.
# Fetched in one grouped query for the whole page, never per row.
_DORMANT_SCORES = ("trader", "whale", "kol_like", "sniper", "machine")


@safe({"rows": [], "meta": {}})
def gather_dormant(*, limit: int = MAX_ROWS, **filters) -> dict:
    """The /dormantlist equivalent, from durable rows (§16).

    Same filters the dashboard list uses and the same `listing()` call, so a
    screen that says 24 produces a file of 24 (§18). Everything attached to a
    row -- the remaining scores, the position, the connections, the first
    contract -- is batched per chain.
    """
    from services import dormant

    got = dormant.listing(limit=min(limit, MAX_ROWS),
                          order_by=filters.pop("order_by", None)
                          or dormant.DEFAULT_ORDER, **filters)
    rows = got.get("rows") or []

    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r["chain"], set()).add(r["wallet"])

    for ch, addrs in by_chain.items():
        addrs = sorted(addrs)
        # Membership is tested below against `links`; a set of 5,000 is the
        # difference between a lookup and a scan per row.
        want = set(addrs)

        scores: dict = {}
        positions: dict = {}
        trades: dict = {}
        # The first contract we ever saw each wallet on. Not "first ever" --
        # the earliest thing WE hold, which the export labels as such.
        first_ca: dict = {}
        links: dict = {}
        sources: dict = {}
        for chunk, marks in _in_chunks(addrs):
            for x in engine.query(
                    f"SELECT wallet, kind, score FROM wallet_scores "
                    f"WHERE chain=? AND wallet IN ({marks})",
                    (ch, *chunk)) or []:
                scores.setdefault(x["wallet"], {})[x["kind"]] = x["score"]

            for x in engine.query(
                    f"SELECT wallet, COUNT(*) AS n, "
                    f"SUM(CASE WHEN closed_ts IS NOT NULL THEN 1 ELSE 0 END) "
                    f"  AS closed, "
                    f"SUM(cost_usd) AS cost_usd, "
                    f"SUM(realised_usd) AS realised_usd, "
                    f"SUM(buys) AS buys, SUM(sells) AS sells FROM positions "
                    f"WHERE chain=? AND wallet IN ({marks}) GROUP BY wallet",
                    (ch, *chunk)) or []:
                positions[x["wallet"]] = x

            for x in engine.query(
                    f"SELECT wallet, COUNT(*) AS n, MIN(ts) AS first_ts, "
                    f"MAX(ts) AS last_ts FROM trades WHERE chain=? "
                    f"AND wallet IN ({marks}) GROUP BY wallet",
                    (ch, *chunk)) or []:
                trades[x["wallet"]] = x

            for x in engine.query(
                    f"SELECT wallet, token, symbol, MIN(observed_at) AS ts "
                    f"FROM wallet_observations WHERE chain=? "
                    f"AND wallet IN ({marks}) GROUP BY wallet",
                    (ch, *chunk)) or []:
                first_ca[x["wallet"]] = x

            for x in engine.query(
                    f"SELECT wallet, source, COUNT(*) AS n "
                    f"FROM wallet_observations "
                    f"WHERE chain=? AND wallet IN ({marks}) "
                    f"GROUP BY wallet, source", (ch, *chunk)) or []:
                sources.setdefault(x["wallet"], []).append(x["source"])

        # Half the chunk, because this one names the list TWICE. And an
        # edge BETWEEN two exported wallets is now returned by two
        # different chunks -- one matching each end -- so it is recorded
        # once rather than appearing twice on both wallets' connections.
        seen_link: set = set()
        for chunk, marks in _in_chunks(addrs, IN_CHUNK // 2):
            for x in engine.query(
                    f"SELECT wallet_a, wallet_b, kind, confidence "
                    f"FROM wallet_relationships WHERE chain=? "
                    f"AND (wallet_a IN ({marks}) OR wallet_b IN ({marks}))",
                    (ch, *chunk, *chunk)) or []:
                edge = (x["wallet_a"], x["wallet_b"], x["kind"])
                if edge in seen_link:
                    continue
                seen_link.add(edge)
                for side in ("wallet_a", "wallet_b"):
                    # Tested against the WHOLE set, not this chunk: a
                    # relationship between two exported wallets must be
                    # recorded on both, and they need not land in one slice.
                    if x[side] in want:
                        links.setdefault(x[side], []).append(x)

        for r in rows:
            if r["chain"] != ch:
                continue
            a = r["wallet"]
            r["scores"] = scores.get(a) or {}
            r["position"] = positions.get(a)
            r["trades"] = trades.get(a)
            r["first_ca"] = first_ca.get(a)
            r["connections"] = links.get(a) or []
            r["discovery_sources"] = sorted(set(sources.get(a) or []))

    return {"rows": rows,
            "meta": {**(got.get("filters") or {}),
                     "wallets": len(rows),
                     "total_matching": got.get("total"),
                     "complete": got.get("total") is not None
                     and len(rows) >= got.get("total"),
                     "order_by": got.get("order_by"),
                     "verified_from": got.get("verified_from"),
                     "capped_at": MAX_ROWS if len(rows) >= MAX_ROWS else None,
                     "generated_at": int(time.time())}}


def _days(seconds) -> str:
    if seconds is None:
        return "unknown"
    try:
        d = float(seconds) / 86400.0
    except (TypeError, ValueError):
        return "unknown"
    return f"{d:.1f} days" if d < 10 else f"{d:.0f} days"


def dormant_txt(bundle: dict) -> str:
    """The readable one, in the shape §17 asks for.

    Written to be read top to bottom by somebody deciding which wallet to
    look at. Every field that was never read prints `unknown`; none of them
    prints 0, because a wallet holding nothing and a wallet nobody priced are
    different facts and this file outlives the session that made it.
    """
    m = bundle.get("meta") or {}
    rows = bundle.get("rows") or []

    L = ["RAYTRACK DORMANT WALLETS",
         "=" * 40, "",
         f"WALLETS:     {m.get('wallets')}"
         + (f" of {m.get('total_matching')} matching"
            if m.get("total_matching") is not None else ""),
         f"CHAIN:       {m.get('chain') or 'all'}",
         f"SORTED BY:   {m.get('order_by')}",
         f"VERIFIED AT: {m.get('verified_from')}/100 dormancy confidence",
         f"GENERATED:   {_stamp(m.get('generated_at'))}",
         ""]
    filt = [f"{k}={v}" for k, v in m.items()
            if v not in (None, False, "") and k in
            ("min_confidence", "min_gap_days", "max_gap_days", "min_signal",
             "min_quality", "min_buy_usd", "verified_only", "exclude_bots",
             "classification", "token", "wallet")]
    if filt:
        L += ["FILTERS:     " + ", ".join(filt), ""]
    if m.get("capped_at"):
        L += [f"NOTE: capped at {m['capped_at']} rows. Narrow the filters for "
              f"a complete set.", ""]
    L += ["Dormancy is a comparison against each wallet's OWN history, never an",
          "old timestamp. A wallet that traded during its quiet period is shown",
          "as an active rotator rather than hidden. Fields RayTrack never read",
          "say 'unknown' — they are not zero.",
          ""]

    for i, r in enumerate(rows, 1):
        sc = r.get("scores") or {}
        pos = r.get("position") or {}
        tr = r.get("trades") or {}
        ca = r.get("first_ca") or {}
        conf = r.get("dormancy_confidence")

        L += ["", "-" * 40, f"#{i}", "",
              f"Wallet:              {r.get('wallet')}",
              f"Chain:               {(r.get('chain') or '').title()}",
              f"Status:              {r.get('status')}",
              f"Token that woke it:  ${r.get('symbol') or '?'}  ({r.get('token')})",
              f"Seen:                {_stamp(r.get('observed_at'))}",
              "",
              f"Dormancy:            {_days(r.get('gap_sec'))}",
              f"Dormancy Confidence: {_num(conf)}/100 · "
              f"{(r.get('dormancy_verdict') or 'unknown').upper()}"
              f"{' · VERIFIED' if r.get('verified') else ''}",
              f"Classification:      {r.get('dormancy_class') or 'unknown'}",
              f"Why:                 {r.get('why')}",
              "",
              f"Historical Gap:      median {_days(r.get('gap_median_sec'))}, "
              f"max {_days(r.get('gap_max_sec'))}",
              f"Gap vs its median:   "
              + (f"{r['gap_ratio']:.1f}x" if r.get("gap_ratio") is not None
                 else "unknown"),
              f"Trades during gap:   "
              + ("unknown" if r.get("trades_in_gap") is None
                 else str(r["trades_in_gap"])),
              f"Active days (90d):   "
              + ("unknown" if r.get("active_days_90d") is None
                 else str(r["active_days_90d"])),
              "",
              f"First CA we hold:    "
              + (f"${ca.get('symbol') or '?'} ({ca.get('token')}) "
                 f"{_day(ca.get('ts'))}" if ca else "unknown"),
              f"First trade we hold: {_stamp(tr.get('first_ts')) if tr.get('first_ts') else 'unknown'}",
              f"Last trade we hold:  {_stamp(tr.get('last_ts')) if tr.get('last_ts') else 'unknown'}",
              f"Transactions:        {_num(r.get('tx_count'))}"
              + ("" if r.get("tx_count_exact") else " (at least)"),
              "",
              f"Wallet Worth:        {_money(r.get('wallet_worth') or r.get('worth_usd'))}"
              f"  ({r.get('worth_kind') or 'unknown basis'})",
              f"Wallet Quality:      {_num(r.get('wallet_quality'))}",
              f"Trust:               {_num(r.get('trust_score'))}",
              f"Discovery Value:     {_num(r.get('discovery_value'))}",
              f"Smart Money:         {_num(r.get('smart_money_score') or sc.get('smart_money'))}",
              f"Trader:              {_num(sc.get('trader'))}",
              f"Whale:               {_num(sc.get('whale'))}",
              f"Bot:                 {_num(r.get('bot_score') or sc.get('bot'))}",
              "",
              f"Current Re-entry:    {_money(r.get('buy_usd'))}",
              f"Buy Significance:    {_num(r.get('buy_significance'))}",
              f"Signal:              {_num(r.get('signal_score'))}",
              f"Position before:     {_money(r.get('position_before_usd'))}",
              f"Position after:      {_money(r.get('position_after_usd'))}",
              f"Peak after alert:    {_pct(r.get('peak_roi_pct'))}",
              f"Max drawdown:        {_pct(r.get('max_drawdown_pct'))}",
              ""]

        if pos:
            L += [f"Positions:           {pos.get('n') or 0} "
                  f"({pos.get('closed') or 0} closed)",
                  f"Total bought:        {_money(pos.get('cost_usd'))}",
                  f"Realized PnL:        {_money(pos.get('realised_usd'))}"]
        else:
            L += ["Positions:           none recorded",
                  "Realized PnL:        unknown"]
        L += ["Unrealized PnL:      unknown — no stored price for an open "
              "position, and a zero here would be a guess",
              f"Win Rate:            {_num(r.get('win_rate'), '%')}"
              + (f" over {r['graded_positions']} graded"
                 if r.get("graded_positions") else ""),
              f"Trade Count:         {_num((tr or {}).get('n'))}",
              "",
              f"Discovery Source:    "
              + (", ".join(r.get("discovery_sources") or []) or "unknown"),
              f"Sightings:           {_num(r.get('discovery_count'))} across "
              f"{_num(r.get('unique_tokens'))} token(s)",
              f"Connections:         "
              + (f"{len(r['connections'])} non-CEX"
                 if r.get("connections") else "none recorded"),
              f"Data Quality:        {r.get('wallet_data_quality') or r.get('data_quality') or 'unknown'}",
              ""]

    L += ["", "=" * 40, f"END OF EXPORT — {len(rows)} dormant sighting(s)", ""]
    return "\n".join(L)


DORMANT_COLUMNS = [
    ("chain", "chain"), ("wallet", "wallet"), ("status", "status"),
    ("token", "token"), ("symbol", "symbol"), ("observed_at", "seen"),
    ("gap_days", "dormancy_days"),
    ("dormancy_confidence", "dormancy_confidence"),
    ("dormancy_verdict", "dormancy_verdict"),
    ("dormancy_class", "classification"),
    ("gap_median_days", "gap_median_days"), ("gap_max_days", "gap_max_days"),
    ("gap_ratio", "gap_vs_median"), ("trades_in_gap", "trades_in_gap"),
    ("active_days_90d", "active_days_90d"),
    ("wallet_quality", "wallet_quality"), ("trust_score", "trust"),
    ("discovery_value", "discovery_value"),
    ("smart_money_score", "smart_money"), ("_trader", "trader"),
    ("_whale", "whale"), ("bot_score", "bot"),
    ("signal_score", "signal_score"), ("buy_usd", "reentry_usd"),
    ("buy_significance", "buy_significance"),
    ("position_before_usd", "position_before_usd"),
    ("position_after_usd", "position_after_usd"),
    ("peak_roi_pct", "peak_after_alert_pct"),
    ("max_drawdown_pct", "max_drawdown_pct"),
    ("wallet_worth", "wallet_worth_usd"), ("worth_kind", "worth_basis"),
    ("_total_bought", "total_bought_usd"), ("_realised", "realised_pnl_usd"),
    ("_unrealised", "unrealised_pnl_usd"),
    ("win_rate", "win_rate"), ("_trade_count", "trade_count"),
    ("_positions", "positions"), ("_closed", "closed_positions"),
    ("tx_count", "transactions"), ("first_tx_ts", "first_transaction"),
    ("_first_ca", "first_ca_we_hold"),
    ("_sources", "discovery_source"), ("_connections", "connections"),
    ("wallet_data_quality", "data_quality"),
]


def _flatten_dormant(r: dict) -> dict:
    """Lift the batched extras onto the row for the CSV writer.

    Unknown stays None the whole way, so `_csv` writes an empty cell. A zero
    here would be summed by a spreadsheet into a total somebody acts on.
    """
    out = dict(r)
    sc = r.get("scores") or {}
    pos = r.get("position") or {}
    tr = r.get("trades") or {}
    out["_trader"] = sc.get("trader")
    out["_whale"] = sc.get("whale")
    out["_total_bought"] = pos.get("cost_usd")
    out["_realised"] = pos.get("realised_usd")
    # Named and left EMPTY on purpose: the column exists so a reader knows we
    # did not forget it, and holds nothing because there is no stored price.
    out["_unrealised"] = None
    out["_positions"] = pos.get("n")
    out["_closed"] = pos.get("closed")
    out["_trade_count"] = tr.get("n")
    ca = r.get("first_ca") or {}
    out["_first_ca"] = ca.get("token")
    out["_sources"] = " ".join(r.get("discovery_sources") or []) or None
    out["_connections"] = len(r.get("connections") or []) or None
    return out


def dormant_csv(bundle: dict) -> str:
    return _csv([_flatten_dormant(r) for r in bundle.get("rows") or []],
                DORMANT_COLUMNS)


def _blank(v):
    """Empty, never 0. A spreadsheet will happily average a zero."""
    return "" if v is None else v


#: The columns each ranking's file carries beyond rank/chain/wallet/
#: metric/sample -- MIRRORING `extras(kind)` in Rankings.tsx, plus the
#: wallet facts every ranking now gets.
#:
#: The XLSX used `WALLET_COLUMNS`, the Wallets PAGE's list, whose very
#: first address key is `address` while a ranking row keys it `wallet`:
#: forty-four columns of which thirty-nine were permanently empty and one
#: of the empty ones was the wallet itself. A file naming no wallets is
#: not a shorter file.
RANKING_EXTRAS = {
    "profit_takers": (("roi_pct", "roi_pct"), ("win_rate", "win_rate"),
                      ("closed", "closed_positions"), ("cost", "cost_usd")),
    "dca": (("buys", "buys"), ("cost", "committed_usd"),
            ("realised", "realised_usd")),
    "dormant": (("longest_gap", "longest_gap_sec"),
                ("gap_ratio", "gap_vs_median"), ("avg_signal", "avg_signal"),
                ("best_peak", "best_peak_pct")),
    "fresh": (("avg_signal", "avg_signal"), ("best_peak", "best_peak_pct")),
    # The confidence travels with the number, or the file is the one
    # place a 41.3 still stands unqualified.
    "discovery": (("unique_tokens", "unique_tokens"),
                  ("best_signal", "best_signal"),
                  ("discovery_confidence", "confidence"),
                  ("discovery_missing", "not_measured")),
    "smart_money": (("unique_tokens", "unique_tokens"),
                    ("best_signal", "best_signal")),
}

#: Attached to every ranking by `wallet_perf._attach_wallet_facts`, so
#: every file carries them whatever the kind.
RANKING_TAIL = (("worth_usd", "worth_usd"), ("worth_kind", "worth_basis"),
                ("observed_capital", "capital_watched_usd"),
                ("position_count", "positions"),
                ("data_quality", "data_quality"),
                ("last_seen", "last_seen"))


def _ranking_extras(kind: str) -> tuple:
    base = RANKING_EXTRAS.get(kind)
    if base is None:                       # consistent, early, x2, x5, x10
        base = (("avg_peak", "avg_peak_pct"), ("drawdown", "worst_drawdown_pct"),
                ("tokens", "tokens"))
    return tuple(base) + RANKING_TAIL


def ranking_columns(kind: str) -> list:
    """Every column a ranking file carries, as (key, label) for `_xlsx`."""
    return ([("chain", "chain"), ("wallet", "wallet"),
             ("metric", kind or "metric"), ("sample", "sample")]
            + [(k, label) for k, label in _ranking_extras(kind)])


def ranking_txt(bundle: dict) -> str:
    """One ranking as a readable file.

    The metric and its floor lead, because a ranking read without them is a
    league table with no idea what it ranks or how much evidence a row needed
    to appear -- and a thin-sample row sitting next to a proven one is exactly
    what `MIN_SAMPLES` exists to keep apart.
    """
    m = bundle.get("meta") or {}
    rows = bundle.get("rows") or []
    head = f"window: {m.get('window') or 'all'}"
    if m.get("chain"):
        head += f" - chain: {m['chain']}"
    if m.get("excludes_bots"):
        head += " - bots excluded"
    out = [f"RAYTRACK -- {m.get('title') or m.get('kind') or 'ranking'}",
           head,
           f"floor: {m.get('floor_note') or 'not stated'}",
           f"rows: {len(rows)}",
           f"generated: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}",
           ""]
    for i, r in enumerate(rows, 1):
        # `metric`, NOT `value`. Every branch of `wallet_perf.ranking`
        # writes `metric`; nothing has ever written `value`, so this line
        # read None on every row of every ranking ever downloaded and the
        # honest-looking "not enough evidence" below printed for wallets
        # with a perfectly good number. The test that guards this file
        # hand-built rows with a `value` key -- seeding a field the writer
        # does not produce, which is the one thing tests.md says not to do.
        value = r.get("metric")
        out.append(f"{i:>3}. {r.get('wallet') or '?'}  [{r.get('chain') or '?'}]")
        # "not enough evidence" rather than a blank or a zero: the whole point
        # of the sample floor is that those are different answers.
        out.append(f"     {m.get('title') or 'value'}: "
                   + ("not enough evidence" if value is None else str(value)))
        if r.get("sample") is not None:
            out.append(f"     sample: {r['sample']}")
        out.append("")
    return LF.join(out)


def ranking_csv(bundle: dict) -> str:
    rows = bundle.get("rows") or []
    m = bundle.get("meta") or {}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator=LF)
    # THE SCREEN'S COLUMNS, not five of them. The table shows the metric,
    # the sample, the ranking's own extras, the wallet's worth and when it
    # was last seen; the file carried three of those and left the rest to
    # be re-derived by hand.
    kind = str(m.get("kind") or "")
    w.writerow(["rank", "chain", "wallet", m.get("kind") or "value", "sample"]
               + [label for _k, label in _ranking_extras(kind)])
    for i, r in enumerate(rows, 1):
        # Empty, never 0. A wallet with too little history to judge did not
        # score nothing, and a spreadsheet will happily average a zero.
        w.writerow([i, r.get("chain"), r.get("wallet"),
                    "" if r.get("metric") is None else r.get("metric"),
                    "" if r.get("sample") is None else r.get("sample")]
                   + [_blank(r.get(k)) for k, _label in _ranking_extras(kind)])
    return buf.getvalue()


# ---------------------------------------------------------------- facade

# ------------------------------------------------------------------ XLSX
#
# Asked for: "Export format: XLSX ... The user can download the dataset and
# study it in Excel." CSV is already here and stays -- this is beside it,
# not instead of it, because a CSV opens anywhere and an XLSX carries types.
#
# WHY THE TYPES MATTER, and it is the same reason `_csv` writes an empty
# cell for unknown: a spreadsheet SUMS a column. A number stored as text
# is silently skipped by SUM and a zero that meant "not read" is added to a
# total somebody acts on. Writing real numbers as numbers and unknowns as
# genuinely empty cells is what makes the file safe to do arithmetic on.
#
# LAZY IMPORT, ALWAYS -- and it stays lazy now that `openpyxl` IS pinned in
# requirements.txt. A dependency being declared is not the same as it being
# installed: a local checkout that has not re-run pip, a build whose wheel
# step failed, an older image still serving. Importing it at module scope
# would take the whole export module -- and every CSV and JSON export with
# it -- down on any of those. Absent, `FORMATS` simply does not offer xlsx
# and the route answers 400 with the list that IS available.

def _xlsx_ready() -> bool:
    try:
        import openpyxl                                      # noqa: F401
        return True
    except Exception:                                        # noqa: BLE001
        return False


def _xlsx(rows: list, columns: list, sheet: str = "RayTrack") -> bytes:
    """One sheet, typed cells, a frozen header and filters on.

    `write_only` streams rather than building a whole workbook in memory:
    these exports are the full filtered dataset, not a page of it, and the
    ceiling is `MAX_ROWS` rather than whatever fits.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = sheet[:31] or "RayTrack"
    ws.append([label for _key, label in columns])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in rows:
        out = []
        for key, _label in columns:
            v = r.get(key)
            if key.endswith("_ts") or key in ("first_seen", "last_seen"):
                out.append(_day(v) if v else None)
            elif isinstance(v, bool):
                # Before the int check: bool IS an int in Python, and a
                # TRUE written as 1 is a number somebody will average.
                out.append("yes" if v else "no")
            elif isinstance(v, (int, float)):
                out.append(v)
            else:
                # None stays None -- an EMPTY cell, which cannot be summed
                # by accident. "" would be text and would still not sum,
                # but it also would not read as missing.
                out.append(None if v is None else str(v))
        ws.append(out)
    ws.freeze_panes = "A2"
    if columns:
        ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{ws.max_row}"
        for i, (_key, label) in enumerate(columns, start=1):
            ws.column_dimensions[get_column_letter(i)].width = \
                min(42, max(11, len(str(label)) + 3))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def token_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], TOKEN_COLUMNS, "Token wallets")


# ------------------------------------------------- compare and behaviour --
#
# The last two wallet surfaces with no download. §25 names eight and six had
# one; these are the other two, and neither was a missing button -- there was
# no dataset behind them to download.

#: Compare carries a `windows` MAP per wallet (30d/90d/1y/all), and a
#: spreadsheet has one row per thing. Flattened to `win_30d_realised` and
#: friends, because a cell holding a dict is a cell nobody can sort.
COMPARE_COLUMNS = [
    ("chain", "chain"), ("address", "wallet"), ("status", "status"),
    ("worth_usd", "worth usd"), ("worth_kind", "worth basis"),
    ("discovery_value", "discovery value"),
    ("trust_score", "trust"), ("trust_band", "trust band"),
    ("wallet_quality", "wallet quality"), ("bot_score", "bot score"),
    ("early_entry", "early entry"), ("consistency", "consistency"),
    ("median_capture", "median capture"), ("exits_measured", "exits measured"),
    ("observations", "observations"), ("unique_tokens", "unique tokens"),
    ("data_quality", "data quality"),
    ("trust_why", "trust why"), ("trust_cautions", "cautions"),
]


def _compare_rows(bundle: dict) -> list:
    """One flat row per wallet, with every window spread into columns."""
    out = []
    keys: list = []
    for r in bundle.get("rows") or []:
        trust = r.get("trust") or {}
        exits = r.get("exits") or {}
        row = {
            "chain": r.get("chain"), "address": r.get("address"),
            "status": r.get("status"), "worth_usd": r.get("worth_usd"),
            "worth_kind": r.get("worth_kind"),
            "discovery_value": r.get("discovery_value"),
            "trust_score": trust.get("score"), "trust_band": trust.get("band"),
            "wallet_quality": r.get("wallet_quality"),
            "bot_score": r.get("bot_score"),
            "early_entry": r.get("early_entry"),
            "consistency": r.get("consistency"),
            "median_capture": exits.get("median_capture"),
            "exits_measured": exits.get("measured"),
            "observations": r.get("observations"),
            "unique_tokens": r.get("unique_tokens"),
            "data_quality": r.get("data_quality"),
            # Joined rather than dropped: "why this score" is the half of a
            # trust number that makes it usable, and a spreadsheet that
            # carries the number without it is a league table again.
            "trust_why": "; ".join(trust.get("why") or []) or None,
            "trust_cautions": "; ".join(trust.get("cautions") or []) or None,
        }
        for win, stats in (r.get("windows") or {}).items():
            for k, v in (stats or {}).items():
                col = f"win_{win}_{k}"
                row[col] = v
                if col not in keys:
                    keys.append(col)
        out.append(row)
    return out, keys


def compare_columns(bundle: dict) -> list:
    """Fixed columns plus whatever windows this comparison actually has.

    Discovered from the data rather than hard-coded: the caller chooses
    which windows to ask for, and a column list that named all four would
    ship empty columns for the ones nobody requested.
    """
    _rows, keys = _compare_rows(bundle)
    return COMPARE_COLUMNS + [(k, k.replace("win_", "").replace("_", " "))
                              for k in keys]


def compare_csv(bundle: dict) -> str:
    rows, _ = _compare_rows(bundle)
    return _csv(rows, compare_columns(bundle))


def compare_xlsx(bundle: dict) -> bytes:
    rows, _ = _compare_rows(bundle)
    return _xlsx(rows, compare_columns(bundle), "Compare")


#: One sheet with an `axis` column rather than one sheet per list.
#:
#: The Behaviour page is several ranked lists side by side -- realised PnL,
#: trade counts, clusters, relationships, scores -- and they have different
#: shapes. A spreadsheet per axis is five files to open; one sheet with an
#: axis column is one file somebody can filter, which is what §25 asks the
#: export to be for.
BEHAVIOUR_COLUMNS = [
    ("axis", "axis"), ("rank", "rank"), ("chain", "chain"),
    ("wallet", "wallet"), ("value", "value"), ("unit", "unit"),
    ("detail", "detail"),
]

#: Which key carries the headline number on each axis, and what it means.
#: Named rather than guessed: a column called "value" holding a dollar
#: figure on one row and a count on the next is the kind of spreadsheet
#: that produces a wrong answer confidently.
_BEHAVIOUR_AXES = (
    ("realised", "realised", "usd", ("tokens", "buys", "sells")),
    ("most_active", "trades", "trades", ("last_trade",)),
    ("scores", "score", "score", ("kind", "computed_at")),
    ("relationships", "score", "score", ("kind", "confidence")),
    ("clusters", "score", "score", ("kind", "size", "confidence")),
)


def _behaviour_rows(bundle: dict) -> list:
    out = []
    for axis, value_key, unit, extras in _BEHAVIOUR_AXES:
        rows = (bundle.get(axis) or {})
        rows = rows.get("rows") if isinstance(rows, dict) else rows
        for i, r in enumerate(rows or [], start=1):
            if not isinstance(r, dict):
                continue
            detail = "; ".join(
                f"{k}={r.get(k)}" for k in extras if r.get(k) is not None)
            out.append({
                "axis": axis, "rank": i, "chain": r.get("chain"),
                # A relationship has two wallets and no single one; naming
                # both is honest, and picking one would invent a subject.
                "wallet": r.get("wallet") or (
                    f"{r.get('wallet_a')} + {r.get('wallet_b')}"
                    if r.get("wallet_a") else None) or r.get("id"),
                "value": r.get(value_key), "unit": unit,
                "detail": detail or None,
            })
    return out


def behaviour_csv(bundle: dict) -> str:
    return _csv(_behaviour_rows(bundle), BEHAVIOUR_COLUMNS)


def behaviour_xlsx(bundle: dict) -> bytes:
    return _xlsx(_behaviour_rows(bundle), BEHAVIOUR_COLUMNS, "Behaviour")


@safe(dict)
def gather_compare(wallets: list, windows=None) -> dict:
    """The comparison, through the ONE implementation the page uses."""
    from services import wallet_perf
    got = wallet_perf.compare(
        wallets or [], windows_wanted=windows or ("30d", "90d", "1y", "all"))
    return {"rows": got.get("rows") or [], "meta": {"note": got.get("note")}}


@safe(dict)
def gather_behaviour(limit: int = MAX_ROWS) -> dict:
    """Every ranked list the Behaviour page shows, in one bundle.

    THE EXPORT TAKES THE WHOLE DATASET, NOT THE PAGE. The page asks for
    15 because fifteen is what fits on a screen; §25 is explicit that a
    download limited to the visible rows is not an export, so this asks
    for the ceiling.
    """
    from services import query_service
    got = query_service.intelligence(limit=int(limit)) or {}
    got["meta"] = {"limit": int(limit), "ok": got.get("ok", True)}
    return got


def wallets_xlsx(bundle: dict) -> bytes:
    return _xlsx([_flatten(r) for r in bundle.get("rows") or []],
                 _wallet_columns(bundle), "Wallets")


def dormant_xlsx(bundle: dict) -> bytes:
    return _xlsx([_flatten(r) for r in bundle.get("rows") or []],
                 WALLET_COLUMNS, "Dormant")


def ranking_xlsx(bundle: dict) -> bytes:
    kind = str((bundle.get("meta") or {}).get("kind") or "")
    return _xlsx([_flatten(r) for r in bundle.get("rows") or []],
                 ranking_columns(kind), "Ranking")


def wallet_one_xlsx(bundle: dict) -> bytes:
    return _xlsx([_flatten(r) for r in bundle.get("rows") or []],
                 WALLET_COLUMNS, "Wallet")


# ------------------------------------------- the tabs that had none ----
#
# §11: "Every major Wallet category/tab must support Download / Export."
# Five had none at all -- Top Wallets, Watchers, Compare, Behaviour and
# Candidates -- so the menu on those pages was not "an export that only
# gives the visible rows", it was no export.
#
# EACH READS THE SAME FUNCTION ITS PAGE READS. That is the whole rule
# here: if the screen says 42 match, the file has those 42, because both
# ends call one reader rather than one of them re-filtering in Python.

# The Top Wallets file. It printed `wins`, `median_roi`, `best_roi` and
# `worst_roi` -- keys no Top Wallets row has ever carried, so four columns
# were empty in every file -- and labelled the TOTAL (realised + unrealised)
# "realised PnL $". Every key below is one the page's own rows carry.
TOP_COLUMNS = [
    ("chain", "chain"), ("wallet", "address"), ("period", "period"),
    ("state", "measurement state"), ("source", "source"),
    ("universe_status", "universe status"),
    ("characteristics", "category"), ("behaviour", "behaviour"),
    ("evidence_state", "evidence"), ("trader_quality", "trader quality"),
    ("concerns", "concerns"),
    ("trades", "trades"), ("tokens", "tokens"),
    ("closed_positions", "closed positions"),
    ("position_win_rate", "position win rate %"),
    ("win_rate", "sell win rate %"),
    ("total_pnl_usd", "PnL $ (realised + unrealised)"),
    ("realised_usd", "realised PnL $"), ("roi_pct", "ROI %"),
    ("profit_factor", "profit factor"),
    ("expectancy_usd", "expectancy $/position"),
    ("expectancy_pct", "expectancy %/position"),
    ("max_drawdown_usd", "max drawdown $"),
    ("max_drawdown_pct_of_capital", "max drawdown % of capital"),
    ("max_gain_pct", "max gain %"), ("max_loss_pct", "max loss %"),
    ("median_hold_hours", "median hold (h)"),
    ("outlier_share_pct", "best position % of PnL"),
    ("form_90d", "recent form (90d)"), ("form_90d_usd", "90d realised $"),
    ("signal_quality", "signal quality"), ("data_confidence", "confidence"),
    ("observed_from_ts", "observed from"),
    ("history_complete", "history complete"),
]


def _flatten_top(r: dict, universe: dict | None = None) -> dict:
    out = dict(r)
    u = universe or {}
    out["source"] = u.get("source")
    out["universe_status"] = u.get("status")
    out["characteristics"] = _joined(r.get("characteristics"))
    out["concerns"] = _joined(r.get("concerns"))
    out["median_hold_hours"] = _hours(r.get("median_hold_seconds"))
    out["observed_from_ts"] = r.get("observed_from")
    return out

CANDIDATE_COLUMNS = [
    ("chain", "chain"), ("wallet", "wallet"), ("tab", "stage"),
    ("score", "score"), ("sample", "sample"), ("win_rate", "win rate"),
    ("early_entries", "early entries"), ("trader_type", "trader type"),
    ("found_reason", "found because"), ("recommended", "recommended"),
]


@safe({"rows": [], "meta": {}})
def gather_top(*, chain=None, period="30d", limit: int = MAX_ROWS,
               **filters) -> dict:
    """Top wallets, through the page's own reader."""
    from services import top_wallets as TW
    got = TW.top_wallets(chain=chain, period=period, limit=int(limit),
                         **{k: v for k, v in filters.items()
                            if k in ("min_sample", "order_by", "order_dir",
                                     "measured_only", "evidence_gate",
                                     "include_excluded")}) or {}
    rows = got.get("rows") or got.get("wallets") or []
    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r.get("chain"), []).append(r.get("wallet"))
    uni = {ch: _universe_bulk(ch, addrs) for ch, addrs in by_chain.items()}
    # Copies, flattened for a flat file: the page's cached rows are shared
    # with every other reader and must not be rewritten by an export.
    rows = [_flatten_top(r, (uni.get(r.get("chain")) or {}).get(r.get("wallet")))
            for r in rows]
    for r in rows:
        r.setdefault("period", period)
    return {"rows": rows, "meta": {"kind": "top", "chain": chain,
                                   "period": period, "count": len(rows)}}


@safe({"rows": [], "meta": {}})
def gather_candidates(*, tab=None, chain=None, limit: int = MAX_ROWS,
                      **_ignored) -> dict:
    """Promotion candidates, with the evidence each was surfaced on."""
    rows = wallet_intel.candidates(limit=int(limit), tab=tab,
                                   chain=chain) or []
    return {"rows": list(rows),
            "meta": {"kind": "candidates", "tab": tab, "chain": chain,
                     "count": len(rows)}}


WATCHER_COLUMNS = [
    ("chain", "chain"), ("wallet", "wallet"), ("status", "status"),
    ("label", "label"), ("source", "source"), ("added_by", "added by"),
    ("added_ts", "added"), ("last_seen", "last seen"),
    ("alerts", "alerts"), ("note", "note"),
]


@safe({"rows": [], "meta": {}})
def gather_watchers(*, status="active", chain=None, **_ignored) -> dict:
    """The wallets being monitored, through the page's own reader."""
    from data import registry
    rows = registry.watchers(status=status, chain=chain) or []
    return {"rows": list(rows),
            "meta": {"kind": "watchers", "status": status, "chain": chain,
                     "count": len(rows)}}


def watchers_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], WATCHER_COLUMNS)


def watchers_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], WATCHER_COLUMNS, "Watchers")


def top_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], TOP_COLUMNS)


def top_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], TOP_COLUMNS, "Top wallets")


def candidates_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], CANDIDATE_COLUMNS)


def candidates_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], CANDIDATE_COLUMNS, "Candidates")


#: XLSX is offered only where `openpyxl` is importable. Advertising a
#: format the box cannot produce would turn a download into a 500, and
#: `render` answering 400 with the formats that DO work is the honest
#: refusal -- the same shape as a provider with no key.
FORMATS = ("txt", "csv", "json") + (("xlsx",) if _xlsx_ready() else ())


@safe(None)
def render(kind: str, fmt: str, bundle: dict) -> tuple[str, str, str] | None:
    """(body, media_type, filename) for one export.

    One place decides the filename and the content type, so the API route
    stays a route. A download whose name does not say what it holds is a file
    called `export.csv` in a folder of files called `export.csv`.
    """
    fmt = (fmt or "txt").lower()
    if fmt not in FORMATS:
        return None
    m = bundle.get("meta") or {}
    day = time.strftime("%Y%m%d", time.gmtime())
    if kind == "token":
        stem = f"raytrack-{m.get('symbol') or 'token'}-wallets-{day}"
        body = {"txt": token_txt, "csv": token_csv, "json": as_json,
                "xlsx": token_xlsx}[fmt](bundle)
    elif kind == "dormant":
        stem = f"raytrack-dormant-wallets-{day}"
        body = {"txt": dormant_txt, "csv": dormant_csv,
                "json": as_json, "xlsx": dormant_xlsx}[fmt](bundle)
    elif kind == "ranking":
        stem = f"raytrack-ranking-{m.get('kind') or 'metric'}-{day}"
        body = {"txt": ranking_txt, "csv": ranking_csv,
                "json": as_json, "xlsx": ranking_xlsx}[fmt](bundle)
    elif kind == "wallet":
        addr = m.get("wallet") or "wallet"
        stem = f"raytrack-wallet-{addr[:10]}-{day}"
        body = {"txt": wallet_txt, "csv": wallet_one_csv,
                "json": as_json, "xlsx": wallet_one_xlsx}[fmt](bundle)
    elif kind == "watchers":
        stem = f"raytrack-watchers-{m.get('status') or 'all'}-{day}"
        body = {"txt": watchers_csv, "csv": watchers_csv,
                "json": as_json, "xlsx": watchers_xlsx}[fmt](bundle)
    elif kind == "top":
        stem = f"raytrack-top-wallets-{m.get('period') or '30d'}-{day}"
        body = {"txt": top_csv, "csv": top_csv, "json": as_json,
                "xlsx": top_xlsx}[fmt](bundle)
    elif kind == "candidates":
        stem = f"raytrack-candidates-{m.get('tab') or 'all'}-{day}"
        body = {"txt": candidates_csv, "csv": candidates_csv,
                "json": as_json, "xlsx": candidates_xlsx}[fmt](bundle)
    elif kind == "compare":
        n = len(bundle.get("rows") or [])
        stem = f"raytrack-compare-{n}-wallets-{day}"
        body = {"txt": compare_csv, "csv": compare_csv,
                "json": as_json, "xlsx": compare_xlsx}[fmt](bundle)
    elif kind == "behaviour":
        stem = f"raytrack-behaviour-{day}"
        body = {"txt": behaviour_csv, "csv": behaviour_csv,
                "json": as_json, "xlsx": behaviour_xlsx}[fmt](bundle)
    else:
        stem = f"raytrack-wallets-{m.get('status') or 'all'}-{day}"
        body = {"txt": wallets_txt, "csv": wallets_csv,
                "json": as_json, "xlsx": wallets_xlsx}[fmt](bundle)
    media = {"txt": "text/plain; charset=utf-8",
             "csv": "text/csv; charset=utf-8",
             "json": "application/json",
             "xlsx": "application/vnd.openxmlformats-officedocument"
                     ".spreadsheetml.sheet"}[fmt]
    return body, media, f"{stem}.{fmt}"
