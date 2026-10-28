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

def _pos(r: dict, k: str):
    return (r.get("position") or {}).get(k)


def _tagged(word: str):
    return lambda r: (any(word in str(x) for x in (r.get("labels") or []))
                      or any(word in str(x) for x in (r.get("alert_types") or [])))


def _desc(get):
    """Largest first, a missing value as -1 -- the SPA's `?? -1`, so the
    file's order is the panel's order."""
    return lambda r: -(get(r) if get(r) is not None else -1)


#: The token panel's twelve views (`components/TokenWallets.tsx` VIEWS),
#: as (filter, sort key). THE EXPORT IGNORED THE VIEW: the panel offers
#: "Biggest sellers" or "Whale" and the download always gave every wallet in
#: first-seen order. Mirrored key for key -- a test holds the two lists equal.
TOKEN_VIEWS: dict = {
    "all": (None, None),
    "top_signal": (None, _desc(lambda r: r.get("best_signal"))),
    "top_quality": (None, _desc(lambda r: r.get("discovery_value"))),
    "top_holders": (None, _desc(lambda r: r.get("worth_usd"))),
    "biggest_buyers": (None, _desc(lambda r: r.get("bought_usd"))),
    "biggest_sellers": (lambda r: (_pos(r, "sells") or 0) > 0,
                        lambda r: -(_pos(r, "sells") or 0)),
    "profit_takers": (lambda r: (_pos(r, "realised_usd") or 0) != 0,
                      lambda r: -(_pos(r, "realised_usd") or 0)),
    "accumulation": (lambda r: (_pos(r, "buys") or 0) > 1,
                     lambda r: -((_pos(r, "buys") or 0) - (_pos(r, "sells") or 0))),
    "smart_money": (_tagged("smart"), None),
    "fresh": (_tagged("fresh"), None),
    "whale": (_tagged("whale"), None),
    "dormant": (_tagged("dormant"), None),
}


@safe({"rows": [], "meta": {}})
def gather_token(chain: str, token: str, *, limit: int = MAX_ROWS,
                 view: str | None = None) -> dict:
    """Every wallet one token taught us about, fully dressed -- through the
    view the panel is showing (`TOKEN_VIEWS`), over the WHOLE set rather
    than the 300 rows the panel loads.

    Built on `wallet_intel.token_wallets`, which batches the registry and
    position reads, so a five-hundred-wallet token is a handful of queries
    rather than fifteen hundred.
    """
    addr = norm_address(chain, token)
    view = view if view in TOKEN_VIEWS else "all"
    rows = wallet_intel.token_wallets(chain, addr, limit=min(limit, MAX_ROWS))
    keep, order = TOKEN_VIEWS[view]
    if keep:
        rows = [r for r in rows if keep(r)]
    if order:
        rows = sorted(rows, key=order)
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
                     "view": view,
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
    # THE DIRECTION TRAVELS WITH THE ORDER. The list sorts `order_dir`
    # ascending or descending; the export took only `order_by`, so a
    # screen sorted oldest-first downloaded newest-first -- the same rows
    # in the opposite order, which is a different file.
    order_dir = "asc" if str(filters.get("order_dir") or "").lower() == "asc" \
        else "desc"
    got = wallet_intel.leaderboard(limit=min(limit, MAX_ROWS),
                                   order_by=filters.get("order_by")
                                   or wallet_intel.DEFAULT_ORDER,
                                   order_dir=order_dir, **keep)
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
                     "order_by": filters.get("order_by")
                     or wallet_intel.DEFAULT_ORDER, "order_dir": order_dir,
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
         f"OBSERVED WALLETS: {m.get('observed_wallets')}"
         + (f" (view: {m['view'].replace('_', ' ')})"
            if m.get("view") and m["view"] != "all" else ""),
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
              f"Address:          {r.get('wallet')}"] + _nick_line(r) + [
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
              "  Position closed:   "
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
              f"Address:          {r.get('address')}"] + _nick_line(r) + [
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
    # ---- verdicts ---- the separate dimensions, each its own column.
    ("follow_state", "follow?"), ("follow_why", "follow why"),
    ("lifetime_quality", "lifetime quality"),
    ("recent_form", "recent form"), ("activity_state", "current activity"),
]

# Section 57: the rest of what the owner asked every category file to carry
# -- who the wallet is (nickname, observations, first and last seen), WHY it
# is listed, whether the record is many trades or one lucky one, the money
# per recent window and what its own buys did afterwards. Appended here so
# every gatherer that goes through `_plus_verdicts` gains them at once.
# Unknown stays None (an empty cell): a refused 90D is not a 90D of zero.
VERDICT_COLUMNS += [
    ("nickname", "nickname"), ("observations", "observations"),
    ("first_seen", "first seen"), ("last_seen", "last seen"),
    ("why_notable", "why notable"),
    ("life_profitable_tokens_pct", "profitable tokens %"),
    ("life_outlier_share_pct", "best position % of PnL"),
    ("life_pnl_excl_best_usd", "PnL excl. best position $"),
    ("life_median_return_pct", "median position return %"),
    ("pnl_7d_usd", "7d PnL $"), ("pnl_30d_usd", "30d PnL $"),
    ("pnl_90d_usd", "90d PnL $"),
    ("fwd_hit_rate_24h", "fwd hit rate +24h"),
    ("fwd_median_24h_pct", "fwd median +24h %"),
    ("fwd_median_peak_capture", "median peak capture"),
    ("first_trade_ts", "first recorded trade"),
    ("last_trade_ts", "last recorded trade"),
]

#: Recent windows the verdict columns carry, each from its own horizon row.
VERDICT_WINDOWS = ("7d", "30d", "90d")


def _window_pnl(hz: dict, window: str):
    """A window's total P&L only when the ledger covers it. A refused window
    holds the figure of a SHORTER span, and printing it under this label is
    the 60D-answered-with-30D substitution (`wallet-ledger.md`)."""
    h = (hz or {}).get(window) or {}
    if h.get("state") not in ("measured", "partial"):
        return None
    return h.get("total_pnl_usd")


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
    hz = got.get("horizons") or {}
    life = hz.get("all") or {}
    t = (got.get("book") or {}).get("totals") or {}
    u = universe or {}
    fwd = (q.get("signal") or {}).get("forward") or {}
    stamps = [int(x["ts"]) for x in ((got.get("book") or {}).get("trades") or [])
              if x.get("ts")]
    return {
        "why_notable": _joined(q.get("why_notable")),
        "life_profitable_tokens_pct": life.get("profitable_tokens_pct"),
        "life_outlier_share_pct": life.get("outlier_share_pct"),
        "life_pnl_excl_best_usd": life.get("pnl_excl_best_usd"),
        "life_median_return_pct": life.get("median_return_pct"),
        **{f"pnl_{w}_usd": _window_pnl(hz, w) for w in VERDICT_WINDOWS},
        "fwd_hit_rate_24h": fwd.get("hit_rate_24h"),
        "fwd_median_24h_pct": fwd.get("median_24h_pct"),
        "fwd_median_peak_capture": fwd.get("median_peak_capture"),
        "first_trade_ts": min(stamps) if stamps else None,
        "last_trade_ts": max(stamps) if stamps else None,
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
        "follow_state": (q.get("follow") or {}).get("state"),
        "follow_why": _joined((q.get("follow") or {}).get("why")),
        "lifetime_quality": (q.get("lifetime_quality") or {}).get("state"),
        "recent_form": (q.get("recent_form") or {}).get("state"),
        "activity_state": (q.get("activity") or {}).get("state"),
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
def _registry_bulk(chain: str, addrs: list) -> dict:
    """Who each wallet is to RayTrack -- its nickname (the one store,
    `data/nicknames`), how often it was observed and when it was first and
    last seen -- one registry read per chunk, never one per row."""
    from data import nicknames as _nn
    names = _nn.many(addrs) or {}
    out: dict = {a: {"nickname": names.get(a), "observations": None,
                     "first_seen": None, "last_seen": None} for a in addrs}
    for chunk, marks in _in_chunks(addrs):
        for r in engine.query(
                f"SELECT address, discovery_count, first_seen, last_seen "
                f"FROM wallets WHERE chain=? AND address IN ({marks})",
                (chain, *chunk)) or []:
            out.setdefault(r["address"], {"nickname": names.get(r["address"])})
            out[r["address"]].update({
                "observations": r.get("discovery_count"),
                "first_seen": r.get("first_seen"),
                "last_seen": r.get("last_seen")})
    return out


@safe({})
def verdicts_bulk(chain: str, addrs: list) -> dict:
    """{address: verdict columns} for many wallets, batched."""
    from services import wallet_quality as _wq
    uni = _universe_bulk(chain, addrs)
    reg = _registry_bulk(chain, [norm_address(chain, a) for a in addrs]) or {}
    return {a: {**verdict_fields(got, uni.get(a)), **(reg.get(a) or {})}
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


# ---------------------------------------------------------------- nicknames
#
# Section 38: "Nickname must appear consistently" -- and a file is where a
# wallet is read longest. Every wallet export carries the wallet's nickname
# from the ONE store (`data/nicknames`, an in-process map: no query), so the
# file names a wallet exactly as the cards and the dashboard do. One lookup
# per file, never per row. A wallet nobody named has an EMPTY cell -- not
# its address repeated and not a guess -- and the address stays the
# identity column beside it.

#: The keys an export row carries its wallet's address under, preferred first.
_ADDRESS_KEYS = ("address", "wallet", "owner")


def _row_address(r: dict):
    return next((r.get(k) for k in _ADDRESS_KEYS if r.get(k)), None)


def _names_for(addrs) -> dict:
    """{address: nickname} for the named ones; {} if the store is absent."""
    try:
        from data import nicknames
        return nicknames.many([a for a in addrs if a])
    except Exception:                                        # noqa: BLE001
        return {}


def with_nicknames(bundle: dict) -> dict:
    """The bundle with `nickname` on every row that names a wallet (None
    when unnamed), from ONE `nicknames.many`. A copy: bundles can sit in a
    response cache, and a name changed after it was built must not stick."""
    rows = bundle.get("rows")
    if not isinstance(rows, list) or not rows:
        return bundle
    meta = dict(bundle.get("meta") or {})
    names = _names_for([_row_address(r) for r in rows if isinstance(r, dict)]
                       + [meta.get("wallet")])
    out = [({**r, "nickname": names.get(_row_address(r))}
            if isinstance(r, dict) and _row_address(r) else r) for r in rows]
    if meta.get("wallet"):
        # One wallet's file names it in its header too.
        meta["nickname"] = names.get(meta["wallet"])
    return {**bundle, "rows": out, "meta": meta}


def _named(rows: list, columns: list) -> tuple[list, list]:
    """(rows, columns) with a `nickname` column straight after the wallet's
    address. Every CSV and XLSX writer goes through here, so a new export
    (Top Traders, plays) carries the name without remembering to."""
    keys = [k for k, _ in columns]
    at = next((i for i, k in enumerate(keys) if k in _ADDRESS_KEYS), None)
    if at is None or "nickname" in keys:
        return rows, columns
    key = keys[at]
    need = [r.get(key) for r in rows if "nickname" not in r]
    names = _names_for(need) if need else {}
    rows = [r if "nickname" in r else {**r, "nickname": names.get(r.get(key))}
            for r in rows]
    return rows, (list(columns[:at + 1]) + [("nickname", "nickname")]
                  + list(columns[at + 1:]))


def _nick_line(r: dict, label: str = "Nickname:", width: int = 18) -> list:
    """A TXT line naming the wallet, only when it has a name, aligned with
    the address line above it."""
    n = (r or {}).get("nickname")
    return [label.ljust(width) + str(n)] if n else []


def _csv(rows: list, columns: list) -> str:
    """CSV with EMPTY cells for unknown, not zero.

    A spreadsheet sums a column; a zero that meant "not read" becomes part of a
    total somebody acts on. Blank cannot be summed by accident.
    """
    rows, columns = _named(rows, columns)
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
         f"WALLET:      {m.get('wallet')}"] + _nick_line(
             m, "NICKNAME:", 13) + [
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

    # The direction, like the Wallets export: the page sorts both ways and
    # the file took only the column.
    order_dir = "asc" if str(filters.pop("order_dir", "") or "").lower() == "asc" \
        else "desc"
    got = dormant.listing(limit=min(limit, MAX_ROWS),
                          order_by=filters.pop("order_by", None)
                          or dormant.DEFAULT_ORDER, order_dir=order_dir,
                          **filters)
    rows = got.get("rows") or []
    # Section 21: every sighting carries its wallet's side of the Good /
    # Bad split and the evidence that decided it -- read from the same
    # cached build the Dormant page's split tabs show.
    try:
        sides = dormant.split_index(filters.get("chain") or None)
    except Exception:                                        # noqa: BLE001
        sides = {}
    for r in rows:
        s = sides.get((r.get("chain"), r.get("wallet")))
        if s:
            r["split_side"] = s.get("side")
            r["split_verdict"] = s.get("verdict")
            r["split_why"] = _joined(s.get("decided_by"))
            r["evidence_state"] = s.get("evidence_state")
            r["trader_quality"] = s.get("trader_quality")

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
                     "order_by": got.get("order_by"), "order_dir": order_dir,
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
              f"Wallet:              {r.get('wallet')}"] + _nick_line(
                  r, width=21) + [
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
              "Gap vs its median:   "
              + (f"{r['gap_ratio']:.1f}x" if r.get("gap_ratio") is not None
                 else "unknown"),
              "Trades during gap:   "
              + ("unknown" if r.get("trades_in_gap") is None
                 else str(r["trades_in_gap"])),
              "Active days (90d):   "
              + ("unknown" if r.get("active_days_90d") is None
                 else str(r["active_days_90d"])),
              "",
              "First CA we hold:    "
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
              "Discovery Source:    "
              + (", ".join(r.get("discovery_sources") or []) or "unknown"),
              f"Sightings:           {_num(r.get('discovery_count'))} across "
              f"{_num(r.get('unique_tokens'))} token(s)",
              "Connections:         "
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
    ("split_side", "dormant_split"), ("split_verdict", "split_verdict"),
    ("split_why", "split_decided_by"), ("evidence_state", "evidence"),
    ("trader_quality", "trader_quality"),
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


@safe({"rows": [], "meta": {}})
def gather_ranking(kind: str, *, limit: int = MAX_ROWS, **filters) -> dict:
    """One ranking, the WHOLE ranking up to the ceiling -- and a file that
    says when it stopped.

    The download asked for 200 rows and the route capped it at 500, so a
    ranking with 1,400 qualifying wallets came back as its top 200 with
    nothing in the file saying there were more. One row past the ceiling is
    asked for, so "truncated" is a fact the query established rather than a
    guess from a round number.
    """
    cap = max(1, min(int(limit), MAX_ROWS))
    got = wallet_perf.ranking(kind, limit=cap + 1, **filters) or {}
    rows = list(got.get("rows") or [])
    truncated = len(rows) > cap
    # The quality engine's verdicts beside each ranked wallet (section 36),
    # batched -- the ranking's own columns stay exactly the ranking's.
    rows = _attach_verdicts(rows[:cap])
    meta = {**(got.get("meta") or {}), "kind": kind, "verdicts": True,
            "wallets": len(rows), "truncated": truncated,
            "complete": not truncated,
            "capped_at": cap if truncated else None,
            **{k: v for k, v in filters.items() if v is not None},
            "generated_at": int(time.time())}
    return {"rows": rows, "meta": meta}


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
           f"rows: {len(rows)}"
           + (f" -- TRUNCATED at {m['capped_at']}: more wallets qualify; "
              "narrow the filters for the complete set"
              if m.get("truncated") else ""),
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
        out.append(f"{i:>3}. {r.get('wallet') or '?'}  [{r.get('chain') or '?'}]"
                   + (f"  {r['nickname']}" if r.get("nickname") else ""))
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
    extra = list(_ranking_extras(kind))
    if m.get("verdicts"):
        have = {k for k, _ in extra}
        extra += [(k, label) for k, label in VERDICT_COLUMNS if k not in have]
    # Its own writer, so the nickname is placed here by hand (section 38):
    # beside the wallet like every other export. `render` has already put
    # it on the rows; a direct caller gets one lookup for the file.
    names = ({} if all("nickname" in r for r in rows)
             else _names_for([r.get("wallet") for r in rows]))
    w.writerow(["rank", "chain", "wallet", "nickname",
                m.get("kind") or "value", "sample"]
               + [label for _k, label in extra])
    for i, r in enumerate(rows, 1):
        # Empty, never 0. A wallet with too little history to judge did not
        # score nothing, and a spreadsheet will happily average a zero.
        w.writerow([i, r.get("chain"), r.get("wallet"),
                    (r.get("nickname") if "nickname" in r
                     else names.get(r.get("wallet"))) or "",
                    "" if r.get("metric") is None else r.get("metric"),
                    "" if r.get("sample") is None else r.get("sample")]
                   + [_blank(r.get(k)) for k, _label in extra])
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


def _about(meta: dict | None) -> list:
    """The file's own header, as (label, value) rows for an About sheet.

    A spreadsheet has no title line, so a truncated or filtered XLSX looked
    exactly like a complete, unfiltered one -- the Rankings file stopped at
    200 rows and nothing in it said so. Every scalar in the bundle's meta
    goes here: the filters that produced it, how many rows matched, how many
    are in the file, and whether that is all of them.
    """
    m = dict(meta or {})
    out: list = []
    total, rows = m.get("total_matching"), m.get("wallets", m.get("count"))
    if m.get("truncated") or m.get("capped_at"):
        out.append(("COMPLETE", "NO -- truncated at "
                    f"{m.get('capped_at') or rows} rows; narrow the filters "
                    "for the complete set"))
    elif total is not None and rows is not None:
        out.append(("COMPLETE", "yes" if rows >= total else
                    f"NO -- {rows} of {total} matching rows"))
    elif m.get("truncated") is False:
        out.append(("COMPLETE", "yes -- every matching row"))
    for k, v in m.items():
        if v is None or isinstance(v, (dict, list, tuple, set)):
            continue
        if k.endswith("_at") and isinstance(v, (int, float)) and v > 1e9:
            v = _stamp(v)
        out.append((k.replace("_", " "), v))
    return out


def _xlsx(rows: list, columns: list, sheet: str = "RayTrack",
          about: list | None = None) -> bytes:
    """One sheet, typed cells, a frozen header and filters on -- and, when
    the caller has one, an About sheet saying what the file holds.

    `write_only` streams rather than building a whole workbook in memory:
    these exports are the full filtered dataset, not a page of it, and the
    ceiling is `MAX_ROWS` rather than whatever fits.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    rows, columns = _named(rows, columns)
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
    if about:
        info = wb.create_sheet("About")
        info.append(["RayTrack export", sheet])
        info["A1"].font = Font(bold=True)
        info.append(["rows in this file", len(rows)])
        for label, value in about:
            if isinstance(value, bool):
                value = "yes" if value else "no"
            info.append([str(label),
                         value if isinstance(value, (int, float, str))
                         else str(value)])
        info.column_dimensions["A"].width = 26
        info.column_dimensions["B"].width = 80
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def token_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], TOKEN_COLUMNS, "Token wallets",
                 _about(bundle.get("meta")))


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
                 _wallet_columns(bundle), "Wallets", _about(bundle.get("meta")))


def dormant_xlsx(bundle: dict) -> bytes:
    """THE DORMANT COLUMNS, not the Wallets page's. It used `WALLET_COLUMNS`
    -- whose address key is `address` while a sighting keys it `wallet` --
    so the XLSX named no wallet, no gap and no confidence: the Rankings bug
    (`RANKING_EXTRAS`' comment) a second time. The CSV was always right."""
    return _xlsx([_flatten_dormant(r) for r in bundle.get("rows") or []],
                 DORMANT_COLUMNS, "Dormant", _about(bundle.get("meta")))


def ranking_xlsx(bundle: dict) -> bytes:
    m = bundle.get("meta") or {}
    kind = str(m.get("kind") or "")
    cols = ranking_columns(kind)
    return _xlsx([_flatten(r) for r in bundle.get("rows") or []],
                 _plus_verdicts(cols) if m.get("verdicts") else cols,
                 "Ranking", _about(m))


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
    ("chain", "chain"), ("wallet", "address"), ("nickname", "nickname"),
    ("found_from_text", "found from"),
    ("period", "period"), ("state", "measurement state"), ("source", "source"),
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
    # ---- verdicts ---- the separate dimensions the rows carry.
    ("follow_state", "follow?"), ("follow_why", "follow why"),
    ("lifetime_quality", "lifetime quality"),
    ("recent_form", "recent form"), ("activity_state", "current activity"),
    # What happened AFTER the wallet's buys (services/forward_returns). The
    # page shows these four columns; a file that dropped them would be a
    # research export missing the one measure of whether a wallet is worth
    # following rather than merely profitable. Blank means not measured.
    ("fwd_episodes", "forward-measured buys"),
    ("fwd_hit_rate_24h", "fwd hit rate +24h"),
    ("fwd_median_24h_pct", "fwd median +24h %"),
    ("fwd_hit_rate_1h", "fwd hit rate +1h"),
    ("fwd_median_mfe_pct", "fwd median MFE %"),
    ("fwd_median_mae_pct", "fwd median MAE %"),
    ("fwd_median_peak_capture", "median peak capture"),
    ("fwd_follow_5m", "followability +5m"),
    ("operator_id", "operator group"),
    # The WHY beside each verdict, so the file is as checkable as the page:
    # what earned the wallet its place, and what the next rung still needs.
    ("why_notable", "why notable"),
    ("evidence_next", "next evidence level"),
    ("evidence_missing", "missing for next level"),
    ("ranking_gate_passed", "passed evidence gate"),
    ("excluded_from_rankings", "infrastructure (excluded)"),
    ("exclusion_reason", "exclusion reason"),
    ("observed_from_ts", "observed from"),
    ("history_complete", "history complete"),
]

# Section 57's checklist, on the Top Traders file: the wallet's name and
# record with RayTrack, the sample behind every ratio, and whether the
# record is many trades or one lucky one. Keys the page's rows carry, plus
# the registry read `_registry_bulk` makes once per chunk.
TOP_COLUMNS += [
    ("observations", "observations"),
    ("first_seen", "first seen"), ("last_seen", "last seen"),
    ("graded_positions", "graded positions (sample)"),
    ("graded_tokens", "graded tokens"),
    ("profitable_tokens_pct", "profitable tokens %"),
    ("pnl_excl_best_usd", "PnL excl. best position $"),
    ("median_return_pct", "median position return %"),
]

#: Top Traders' own filters, so the file is the page (section 35).
TOP_FILTERS = ("min_sample", "order_by", "order_dir", "measured_only",
               "evidence_gate", "include_excluded", "behaviour",
               "characteristic", "min_evidence", "follow")


def _flatten_top(r: dict, universe: dict | None = None) -> dict:
    out = dict(r)
    u = universe or {}
    out["source"] = u.get("source")
    out["universe_status"] = u.get("status")
    out["characteristics"] = _joined(r.get("characteristics"))
    out["concerns"] = _joined(r.get("concerns"))
    out["why_notable"] = _joined(r.get("why_notable"))
    out["evidence_missing"] = _joined(r.get("evidence_missing"))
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
                            if k in TOP_FILTERS}) or {}
    rows = got.get("rows") or got.get("wallets") or []
    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r.get("chain"), []).append(r.get("wallet"))
    uni = {ch: _universe_bulk(ch, addrs) for ch, addrs in by_chain.items()}
    reg = {ch: _registry_bulk(ch, addrs) or {} for ch, addrs in by_chain.items()}
    # Copies, flattened for a flat file: the page's cached rows are shared
    # with every other reader and must not be rewritten by an export.
    rows = [_flatten_top(r, (uni.get(r.get("chain")) or {}).get(r.get("wallet")))
            for r in rows]
    for r in rows:
        r.setdefault("period", period)
        who = (reg.get(r.get("chain")) or {}).get(r.get("wallet")) or {}
        for k in ("nickname", "observations", "first_seen", "last_seen"):
            r[k] = who.get(k)
    total = got.get("total")
    return {"rows": rows, "meta": {
        "kind": "top", "chain": chain, "period": period, "count": len(rows),
        "wallets": len(rows), "total_matching": total,
        "complete": total is not None and len(rows) >= total,
        "capped_at": int(limit) if total is not None and total > len(rows)
        else None,
        **{k: filters.get(k) for k in TOP_FILTERS},
        "universe": (got.get("universe") or {}).get("note"),
        "generated_at": int(time.time())}}


def _plus_verdicts(base: list) -> list:
    """`base` then the verdict columns it does not already carry -- a
    watcher row has its own `source`, and two columns read from one key
    would print it twice under two meanings."""
    have = {k for k, _ in base}
    return list(base) + [(k, label) for k, label in VERDICT_COLUMNS
                         if k not in have]


def _attach_verdicts(rows: list, addr_key: str = "wallet") -> list:
    """Copies of `rows` with the ledger verdicts beside each, batched per
    chain through `verdicts_bulk` (never a read per row). A key the row
    already has is kept: the export adds the verdicts, it does not rewrite
    what the page's reader said."""
    out = [dict(r) for r in rows]
    by_chain: dict = {}
    for r in out:
        if r.get("chain") and r.get(addr_key):
            by_chain.setdefault(r["chain"], []).append(r[addr_key])
    for ch, addrs in by_chain.items():
        got = verdicts_bulk(ch, addrs) or {}
        for r in out:
            if r.get("chain") != ch or not r.get(addr_key):
                continue
            for k, v in (got.get(norm_address(ch, r[addr_key])) or {}).items():
                r.setdefault(k, v)
    return out


@safe({"rows": [], "meta": {}})
def gather_candidates(*, tab=None, chain=None, limit: int = MAX_ROWS,
                      **_ignored) -> dict:
    """Promotion candidates, with the evidence each was surfaced on -- and
    the quality engine's verdicts as columns (section 36)."""
    rows = wallet_intel.candidates(limit=int(limit), tab=tab,
                                   chain=chain) or []
    rows = _attach_verdicts(list(rows))
    return {"rows": rows,
            "meta": {"kind": "candidates", "tab": tab, "chain": chain,
                     "count": len(rows),
                     "capped_at": int(limit) if len(rows) >= int(limit) else None,
                     "generated_at": int(time.time())}}


# ------------------------------------------ section 57: the missing files --
#
# Three wallet lists had no file at all: the candidate INBOX (wallets early
# in winners, triaged on the dashboard -- the page's old export read the
# retired lifecycle queue, `gather_candidates` above), each CHARACTERISTIC
# list (Freshies, Whales, Rich, classified Dormant) and the OPERATOR groups.
# Each gatherer reads through the page's own reader with the page's own
# filters, writes every matching row up to MAX_ROWS (and says when it
# stopped), and carries the verdict columns beside its own.

def _with_nickname(rows: list, addr_key: str = "wallet") -> list:
    """The one nickname store's name on every row, including wallets the
    ledger has no book for (they get no verdict columns, but they still
    have the name a person gave them)."""
    try:
        from data import nicknames as _nn
        names = _nn.many([r.get(addr_key) for r in rows if r.get(addr_key)]) or {}
    except Exception:                                        # noqa: BLE001
        names = {}
    for r in rows:
        r.setdefault("nickname", names.get(r.get(addr_key)))
    return rows


def _capped(rows: list, total, cap: int) -> dict:
    return {"wallets": len(rows), "total_matching": total,
            "complete": total is not None and len(rows) >= total,
            "capped_at": cap if total is not None and total > len(rows)
            else None}


INBOX_COLUMNS = [
    ("chain", "chain"), ("address", "address"), ("nickname", "nickname"),
    ("state", "state"), ("status", "inbox view"),
    ("hits", "winners early in"),
    ("winners_text", "winners (symbol #buyer rank)"),
    ("trigger_token", "trigger token"), ("found_reason", "found because"),
    ("history_complete", "history complete"),
    ("created_ts", "proposed"), ("decided_ts", "decided"),
    ("decided_why", "decision"),
]


@safe({"rows": [], "meta": {}})
def gather_inbox(*, view: str = "qualified", chain=None,
                 limit: int = MAX_ROWS, **_ignored) -> dict:
    """The candidate inbox's view, through `wallet_import.inbox` -- the
    reader the Candidates page shows -- with the verdicts beside each."""
    from services import wallet_import as _wi
    cap = max(1, min(int(limit), MAX_ROWS))
    got = _wi.inbox(view, chain=chain or None, limit=cap) or {}
    rows = []
    for r in got.get("rows") or []:
        x = dict(r)
        x["winners_text"] = "; ".join(
            f"{w.get('symbol') or w.get('token')} "
            f"#{w['rank'] if w.get('rank') is not None else '?'}"
            for w in (r.get("winners") or [])) or None
        x.pop("winners", None)
        # The inbox's stored-verdict copy is set aside: the verdict columns
        # below are the ledger's own, and two "evidence" cells from two
        # reads of one wallet would disagree the moment either is stale.
        # It fills the cell only where the ledger has no book to read --
        # the verdict the page shows, rather than a blank beside it.
        x["_stored"] = {"evidence_state": x.pop("evidence", None),
                        "trader_quality": x.pop("trader_quality", None)}
        x.pop("realised_usd", None)
        x["created_ts"], x["decided_ts"] = r.get("created_at"), r.get("decided_at")
        rows.append(x)
    rows = _attach_verdicts(_with_nickname(rows, "address"), addr_key="address")
    for x in rows:
        for k, v in (x.pop("_stored", None) or {}).items():
            if x.get(k) is None:
                x[k] = v
    v = got.get("view") or view
    total = (got.get("counts") or {}).get(v)
    return {"rows": rows, "meta": {
        "kind": "inbox", "view": v, "chain": chain, **_capped(rows, total, cap),
        "error": got.get("error"), "generated_at": int(time.time())}}


def _roster_warning(warns) -> str | None:
    """A member's stored warnings as one cell, in the roster's own words
    (`wallet_roster.warning_text`); blank when there is none."""
    if not warns:
        return None
    from services import wallet_roster as _wr
    return _wr.warning_text(warns)


CHARACTERISTIC_COLUMNS = [
    ("chain", "chain"), ("wallet", "address"), ("nickname", "nickname"),
    # Good wallets / Worth watching (the 2026-10-10 report): which tier and
    # why, and the roster's quality word. Blank on a characteristic list.
    ("tier", "tier"), ("tier_why", "why this tier"),
    ("good_label", "roster quality"),
    # A member kept on Good wallets UNDER the rule, or in a weak quarter
    # (`wallet_roster.warnings`): the file had no warning column, so a
    # lapsed member read as one meeting the rule (the review).
    ("good_warning", "warning (kept on Good wallets)"),
    # Good wallets' sections (the 2026-10-14 report): how RayTrack found the
    # wallet -- top trader / notable holder / other -- display only.
    ("found_label", "found as"), ("also_holder", "also a notable holder"),
    # The page's win-rate window (the 2026-10-11 spec), from the same
    # `window_records` the page draws: blank unless the page asked for a
    # window, and a state + reason where the window has no finding --
    # never a 0%.
    ("win_rate_horizon", "win rate window"),
    ("win_rate_pct", "win rate % (completed positions in window)"),
    ("win_rate_state", "win rate state"), ("win_rate_why", "win rate why"),
    ("graded_in_window", "graded completed positions in window"),
    ("closed_in_window", "completed positions in window"),
    ("tokens_in_window", "graded tokens in window"),
    ("realised_in_window_usd", "realised $ in window (completed positions)"),
    ("lifetime_profit_factor", "profit factor (ledger now)"),
    ("lifetime_best_trade_share_pct", "best trade % of profit (ledger now)"),
    ("lifetime_best_token_share_pct", "best token % of profit (ledger now)"),
    ("last_trade_ts", "last recorded trade"),
    ("characteristics", "category"), ("evidence_state", "evidence"),
    ("trader_quality", "trader quality"), ("behaviour", "behaviour"),
    ("signal_quality", "signal quality"), ("data_confidence", "confidence"),
    ("why_stored", "why (stored verdict)"),
    ("realised_usd", "realised PnL $ (stored verdict)"),
    ("graded_positions", "graded positions"),
    ("worth_usd", "worth $ (largest known figure)"),
    ("worth_kind", "worth basis"), ("tx_count", "transactions"),
    ("first_tx_ts", "first transaction"), ("observations", "observations"),
    ("first_seen", "first seen"), ("last_seen", "last seen"),
    ("coverage_mode", "coverage"), ("history_complete", "history complete"),
    ("assessed_ts", "verdict assessed"),
]


@safe({"rows": [], "meta": {}})
def gather_characteristic(*, label: str, chain=None, order: str = "evidence",
                          limit: int = MAX_ROWS, tracked: str = "all",
                          horizon: str | None = None, pnl: str | None = None,
                          **_ignored) -> dict:
    """One characteristic list (FRESHIE, WHALE, RICH, DORMANT, GOOD -- the
    good-wallet roster -- or WATCH, the worth-watching research list),
    through `wallet_overview.members` -- the rows the page lists -- in the
    page's order and Tracked filter, with the verdicts beside each.
    `horizon` is named (not left to `**_ignored`, which would swallow it):
    the Good wallets page's win-rate window, so the file carries the
    figures the screen shows."""
    from services import wallet_overview as _wo
    cap = max(1, min(int(limit), MAX_ROWS))
    got = _wo.members(label, chain or None, limit=cap, offset=0,
                      order=order, tracked=tracked or "all",
                      horizon=horizon, pnl=pnl) or {}
    rows = []
    for r in got.get("rows") or []:
        x = dict(r)
        rec = x.pop("record", None)
        life = x.pop("lifetime", None)
        # The best top-trader play is a nested record the file has no
        # column for; the section it puts the row in is `found_label`.
        x.pop("play", None)
        if got.get("horizon"):
            rec = rec or {}
            life = life or {}
            x["win_rate_horizon"] = got.get("horizon")
            x["win_rate_pct"] = rec.get("win_rate")
            x["win_rate_state"] = rec.get("state") or (
                "unavailable" if got.get("record_error") else None)
            x["win_rate_why"] = rec.get("why") or got.get("record_error")
            x["graded_in_window"] = rec.get("graded")
            x["closed_in_window"] = rec.get("closed")
            x["tokens_in_window"] = rec.get("tokens")
            x["realised_in_window_usd"] = rec.get("realised_usd")
            x["lifetime_profit_factor"] = life.get("profit_factor")
            x["lifetime_best_trade_share_pct"] = life.get("outlier_share_pct")
            x["lifetime_best_token_share_pct"] = life.get(
                "best_token_share_pct")
        x["characteristics"] = _joined(r.get("characteristics"))
        x["concerns"] = _joined(r.get("concerns"))
        x["good_warning"] = _roster_warning(x.pop("good_warnings", None))
        x["why_stored"] = _joined(r.get("why"))
        x.pop("why", None)
        x["assessed_ts"] = r.get("assessed_at")
        rows.append(x)
    rows = _attach_verdicts(rows)
    return {"rows": rows, "meta": {
        "kind": "characteristic", "label": got.get("label") or label,
        "chain": chain, "order": got.get("order") or order,
        "tracked": got.get("tracked") or tracked,
        "horizon": got.get("horizon"),
        "record_method": got.get("record_method") if got.get("horizon") else None,
        **_capped(rows, got.get("total"), cap), "error": got.get("error"),
        "source": got.get("source"), "generated_at": int(time.time())}}


OPERATOR_COLUMNS = [
    ("operator_id", "operator group"), ("strength", "strength"),
    ("size", "wallets in group"), ("chain", "chain"), ("wallet", "address"),
    ("nickname", "nickname"), ("families", "evidence families"),
    ("summary", "evidence"), ("computed_ts", "derived"),
]


@safe({"rows": [], "meta": {}})
def gather_operators(*, chain=None, strength=None, limit: int = MAX_ROWS,
                     **_ignored) -> dict:
    """One row per member of every operator group the page's filters match,
    through `operators.groups` (biggest first). POSSIBLE / LIKELY only --
    the file says probably one operator, never verified."""
    from services import operators as _ops
    cap = max(1, min(int(limit), MAX_ROWS))
    got = _ops.groups(chain=chain or None, strength=strength or None,
                      limit=MAX_ROWS, offset=0) or {}
    rows = []
    for g in got.get("rows") or []:
        ev = g.get("evidence") or {}
        for w in g.get("wallets") or []:
            rows.append({
                "operator_id": g.get("operator_id"),
                "strength": g.get("strength"), "size": g.get("size"),
                "chain": g.get("chain"), "wallet": w,
                "families": _joined(ev.get("families")),
                "summary": g.get("summary"),
                "computed_ts": g.get("computed_at")})
    groups_total = got.get("total")
    every = len(rows) if groups_total is not None and \
        groups_total <= len(got.get("rows") or []) else None
    rows = _attach_verdicts(_with_nickname(rows[:cap]))
    return {"rows": rows, "meta": {
        "kind": "operators", "chain": chain, "strength": strength,
        "groups": groups_total, **_capped(rows, every, cap),
        "note": got.get("note"), "generated_at": int(time.time())}}


def inbox_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], _plus_verdicts(INBOX_COLUMNS))


def inbox_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], _plus_verdicts(INBOX_COLUMNS),
                 "Candidate inbox", _about(bundle.get("meta")))


def characteristic_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [],
                _plus_verdicts(CHARACTERISTIC_COLUMNS))


def characteristic_xlsx(bundle: dict) -> bytes:
    label = str((bundle.get("meta") or {}).get("label") or "wallets").title()
    return _xlsx(bundle.get("rows") or [],
                 _plus_verdicts(CHARACTERISTIC_COLUMNS), label,
                 _about(bundle.get("meta")))


def operators_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], _plus_verdicts(OPERATOR_COLUMNS))


def operators_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], _plus_verdicts(OPERATOR_COLUMNS),
                 "Operators", _about(bundle.get("meta")))


#: The Wallets page's DEFAULT view -- the top wallets Discovery kept -- had
#: no export at all: the menu exported the other view, so the file somebody
#: downloaded from the screen they opened described different wallets.
DISCOVERED_COLUMNS = [
    ("chain", "chain"), ("wallet", "wallet"),
    # .399: how the wallet was found -- a top holder a scan kept, one of the
    # top 30 traders of a token Discovery walked, or both -- with the token
    # and rank of each side.
    ("found_as", "found as"),
    # The 2026-10-10 report: the wallets a /watch alert named, with the
    # watched tokens each was seen on (newest first) and how many alerts.
    ("watch_tokens", "seen by /watch on"), ("watch_alerts", "/watch alerts"),
    ("watch_last_ts", "last /watch alert"),
    ("category", "discovery category"), ("because", "kept because"), ("found_on_token", "found on token"),
    ("found_on_symbol", "found on symbol"), ("found_ts", "found"),
    ("holder_rank", "holder rank"),
    ("trader_token", "trader on token"), ("trader_symbol", "trader on symbol"),
    ("trader_rank", "trader rank"),
    ("trader_realised_usd", "realised $ on that token"),
    # The rank's P&L beside it, said apart (the 2026-10-10 report): the
    # open bag at the walk's price, and the total the rank used.
    ("trader_unrealised_usd", "unrealised $ on that token (open bag)"),
    ("trader_total_usd", "trader rank P&L $ (total)"),
    ("trader_pnl_basis", "trader rank P&L basis"),
    ("trader_return_pct", "realised return % on that token"),
    ("trader_strong", "strong play"),
    ("runs", "scans seen in"), ("worth_usd", "worth $ at scan"),
    ("position_usd", "holding $ at scan"), ("stable_usd", "stables $ at scan"),
    ("trades", "recorded trades"), ("last_trade_ts", "last trade"),
    ("realised_usd", "realised PnL $"), ("open_positions", "open positions"),
    ("history", "history read"),
    # The 2026-10-09 brief: the roster's one rule on every row, and WHY a
    # wallet is not judged yet -- a blank, never "not good", when the
    # reader did not say.
    ("verdict_state", "good wallet verdict"), ("verdict_why", "not judged because"),
    ("group", "type"),
    # Owner, 2026-10-11 (E): every record says why it passes or fails, in
    # the one engine's words, how much history backs it, and where it was
    # found -- each scan / Discovery run / walk with its run id.
    ("verdict_label", "verdict label"), ("verdict_reason", "verdict reason"),
    ("verdict_warning", "verdict warning (kept on Good wallets)"),
    ("coverage_mode", "history coverage"),
    ("history_complete", "history complete"),
    ("trader_discovery_run_id", "trader found by run"),
    ("trader_found_via", "trader found via"),
    ("found_from_text", "found from"),
]


@safe({"rows": [], "meta": {}})
def gather_discovered(*, chain=None, order: str = "recent",
                      limit: int = MAX_ROWS, found_as: str | None = "all",
                      verdict: str | None = "all", group: str | None = "all",
                      **_ignored) -> dict:
    """Every wallet Discovery found, through the page's own reader
    (`wallet_discovery.discovered_wallets`) in the page's own order and
    found-as, verdict and type filters, with the quality engine's verdicts
    as columns. `verdict` and `group` are named here, not left to
    `**_ignored`: an export that swallowed them would download a different
    set from the page it was pressed on (the 2026-10-09 brief)."""
    from services import wallet_discovery as _wd
    cap = max(1, min(int(limit), MAX_ROWS))
    # Only a SET filter is passed, as the page's route does: the reader's
    # defaults are "all", so the unfiltered file is the call every version
    # of it answers.
    extra = {k: v for k, v in (("verdict", verdict), ("group", group))
             if v and v != "all"}
    got = _wd.discovered_wallets(chain=chain or None, order=order or "recent",
                                 limit=cap, offset=0,
                                 found_as=found_as or "all", **extra) or {}
    rows = []
    for r in got.get("rows") or []:
        x = dict(r)
        x["found_on_token"] = (r.get("found_on") or {}).get("token")
        x["found_on_symbol"] = (r.get("found_on") or {}).get("symbol")
        x.pop("found_on", None)
        x["found_ts"] = r.get("found_at")
        x["categories"] = _joined(r.get("categories"))
        # A holder in two groups (a dormant whale) is one cell, not a
        # Python list printed into the file.
        x["group"] = _joined(r.get("group"))
        tr = x.pop("trader", None) or {}
        x["trader_token"] = tr.get("token")
        x["trader_symbol"] = tr.get("symbol")
        x["trader_rank"] = tr.get("rank")
        x["trader_realised_usd"] = tr.get("realised_usd")
        x["trader_unrealised_usd"] = tr.get("unrealised_usd")
        x["trader_total_usd"] = tr.get("total_usd")
        x["trader_pnl_basis"] = tr.get("pnl_basis")
        x["trader_return_pct"] = tr.get("return_pct")
        x["trader_strong"] = tr.get("strong") if tr else None
        x["trader_discovery_run_id"] = tr.get("discovery_run_id")
        x["trader_found_via"] = tr.get("found_via")
        x["verdict_warning"] = _roster_warning(x.pop("verdict_warnings", None))
        x.pop("found_from", None)
        wk = x.pop("watch", None) or {}
        x["watch_tokens"] = _joined([t.get("symbol") or t.get("token")
                                     for t in wk.get("tokens") or []])
        x["watch_alerts"] = wk.get("alerts")
        x["watch_last_ts"] = wk.get("last_ts")
        rows.append(x)
    rows = _attach_verdicts(rows)
    total = got.get("total")
    return {"rows": rows, "meta": {
        "kind": "discovered", "chain": chain, "order": order,
        "found_as": got.get("found_as") or found_as,
        "verdict": got.get("verdict") or extra.get("verdict", "all"),
        "group": got.get("group") or extra.get("group", "all"),
        "wallets": len(rows), "total_matching": total,
        # A filter the reader could not answer (who is tracked unreadable)
        # is an incomplete file that says why, never an empty "none".
        "complete": (total is not None and len(rows) >= total
                     and not got.get("error")),
        **({"error": got["error"]} if got.get("error") else {}),
        "capped_at": cap if total is not None and total > len(rows) else None,
        "generated_at": int(time.time())}}


def discovered_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], _plus_verdicts(DISCOVERED_COLUMNS))


def discovered_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], _plus_verdicts(DISCOVERED_COLUMNS),
                 "Discovered wallets", _about(bundle.get("meta")))


#: Section 21's split, as a file: every dormant wallet on its side, with the
#: evidence that put it there.
DORMANT_SPLIT_COLUMNS = [
    ("chain", "chain"), ("wallet", "wallet"), ("side", "side"),
    ("verdict", "verdict"), ("decided_by", "decided by"),
    ("roster_warning", "Good wallets warning"),
    ("missing", "missing to decide"),
    ("sightings", "dormant re-entries"), ("graded", "graded re-entries"),
    ("median_pct", "median re-entry outcome %"),
    ("positive_rate", "share positive"), ("cohort", "re-entry cohort"),
    ("longest_gap_days", "longest gap (days)"),
    ("best_confidence", "best dormancy confidence"),
    ("capital_usd", "re-entry capital $"),
    ("last_sighting_ts", "last re-entry"),
    ("evidence_state", "evidence"), ("trader_quality", "trader quality"),
    ("concerns", "concerns"), ("characteristics", "category"),
    ("behaviour", "behaviour"), ("data_confidence", "confidence"),
    ("closed_positions", "closed positions"),
    ("realised_usd", "realised PnL $ (closed positions)"),
    ("profit_factor", "profit factor"), ("why_notable", "why notable"),
    ("last_trade_ts", "last trade"),
    # Why it is dormant, and how much of its past the backfill has read
    # (the 2026-10-14 brief: "record actual date coverage and missing
    # data"). Empty when coverage could not be read -- never "no".
    ("dormant_why", "why dormant"),
    ("last_evidence_ts", "newest dormant evidence"),
    ("history_state", "history read"),
    ("history_from_ts", "history from"), ("history_to_ts", "history to"),
    ("history_full", "whole history read"),
    ("history_why", "coverage"), ("history_missing", "missing data"),
    ("trades", "trades recorded"), ("unpriced_trades", "unpriced trades"),
]


def _history_cells(row: dict) -> dict:
    """The split row's `history` flattened into the export's columns."""
    h = row.get("history")
    if not h:
        return {"history_why": row.get("history_why")
                or "coverage could not be read"}
    return {"history_state": h.get("state"),
            "history_from_ts": h.get("from_ts"),
            "history_to_ts": h.get("to_ts"),
            "history_full": "yes" if h.get("full") else "no",
            "history_why": h.get("why"),
            "history_missing": _joined(h.get("missing")),
            "trades": h.get("trades"),
            "unpriced_trades": h.get("unpriced_trades")}


@safe({"rows": [], "meta": {}})
def gather_dormant_split(*, chain=None, side: str | None = None,
                         limit: int = MAX_ROWS, **_ignored) -> dict:
    """One side of the split -- or both, when `side` is not given."""
    from services import dormant as _dm
    cap = max(1, min(int(limit), MAX_ROWS))
    sides = [side] if side in _dm.SPLIT_SIDES else list(_dm.SPLIT_SIDES)
    rows, counts, got = [], {}, {}
    for s in sides:
        got = _dm.split(chain=chain or None, side=s, limit=cap, offset=0) or {}
        counts = got.get("counts") or counts
        for r in got.get("rows") or []:
            x = dict(r)
            for k in ("decided_by", "missing", "concerns", "characteristics",
                      "why_notable", "dormant_why"):
                x[k] = _joined(r.get(k))
            x["roster_warning"] = _roster_warning(
                x.pop("roster_warnings", None))
            x.update(_history_cells(r))
            rows.append(x)
    rows = rows[:cap]
    total = sum(counts.get(s, 0) for s in sides)
    cov = (got.get("coverage") or {}).get(
        side if side in _dm.SPLIT_SIDES else "all") or {}
    return {"rows": rows, "meta": {
        "kind": "dormant_split", "chain": chain, "side": side or "both",
        "wallets": len(rows), "total_matching": total,
        "complete": len(rows) >= total,
        "capped_at": cap if total > len(rows) else None,
        "unexamined": got.get("unexamined"),
        # One line: how much of these wallets' history is read.
        "coverage": ("; ".join(f"{k} {v}" for k, v in cov.items()
                               if k != "total") or None),
        "rule": " | ".join(f"{k}: {v}" for k, v in (got.get("rule") or {}).items()),
        "generated_at": int(time.time())}}


#: The Best / Good / Bad re-entry cohorts -- the one dormant tab that had no
#: export.
DORMANT_COHORT_COLUMNS = [
    ("chain", "chain"), ("wallet", "wallet"), ("cohort", "cohort"),
    ("rule", "rule"), ("reentries", "re-entries"), ("graded", "graded"),
    ("median_pct", "median outcome %"), ("mean_pct", "mean outcome %"),
    ("positive_rate", "share positive"), ("best_pct", "best %"),
    ("worst_pct", "worst %"), ("capital_usd", "re-entry capital $"),
    ("capital_known", "re-entries priced"), ("last_ts", "last re-entry"),
]


@safe({"rows": [], "meta": {}})
def gather_dormant_cohorts(*, chain=None, cohort: str = "all",
                           horizon: str = "24h", limit: int = MAX_ROWS,
                           **_ignored) -> dict:
    """The cohort tab's whole list, through the tab's own reader, with the
    quality verdicts beside each wallet."""
    from services import dormant as _dm
    cap = max(1, min(int(limit), MAX_ROWS))
    got = _dm.cohorts(chain=chain or None, cohort=cohort, horizon=horizon,
                      limit=cap, offset=0) or {}
    rows = _attach_verdicts(list(got.get("rows") or []))
    total = got.get("total")
    return {"rows": rows, "meta": {
        "kind": "dormant_cohorts", "chain": chain, "cohort": got.get("cohort"),
        "horizon": got.get("horizon"), "wallets": len(rows),
        "total_matching": total,
        "complete": total is not None and len(rows) >= total,
        "capped_at": cap if total is not None and total > len(rows) else None,
        "note": got.get("note"), "generated_at": int(time.time())}}


def dormant_cohorts_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], _plus_verdicts(DORMANT_COHORT_COLUMNS))


def dormant_cohorts_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], _plus_verdicts(DORMANT_COHORT_COLUMNS),
                 "Dormant cohorts", _about(bundle.get("meta")))


def dormant_split_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], DORMANT_SPLIT_COLUMNS)


def dormant_split_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], DORMANT_SPLIT_COLUMNS,
                 "Dormant split", _about(bundle.get("meta")))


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
    rows = _attach_verdicts(list(registry.watchers(status=status, chain=chain)
                                 or []))
    return {"rows": rows,
            "meta": {"kind": "watchers", "status": status, "chain": chain,
                     "count": len(rows), "generated_at": int(time.time())}}


def watchers_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], _plus_verdicts(WATCHER_COLUMNS))


def watchers_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], _plus_verdicts(WATCHER_COLUMNS),
                 "Watchers", _about(bundle.get("meta")))


def top_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], TOP_COLUMNS)


def top_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], TOP_COLUMNS, "Top wallets",
                 _about(bundle.get("meta")))


def candidates_csv(bundle: dict) -> str:
    return _csv(bundle.get("rows") or [], _plus_verdicts(CANDIDATE_COLUMNS))


def candidates_xlsx(bundle: dict) -> bytes:
    return _xlsx(bundle.get("rows") or [], _plus_verdicts(CANDIDATE_COLUMNS),
                 "Candidates", _about(bundle.get("meta")))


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
    # Section 38: every format names the wallets (TXT and JSON read the
    # rows' `nickname`; CSV and XLSX get the column from `_named`).
    bundle = with_nicknames(bundle)
    m = bundle.get("meta") or {}
    day = time.strftime("%Y%m%d", time.gmtime())
    if kind == "token":
        view = m.get("view")
        stem = (f"raytrack-{m.get('symbol') or 'token'}-wallets"
                + (f"-{view}" if view and view != "all" else "") + f"-{day}")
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
    elif kind == "inbox":
        stem = (f"raytrack-candidate-inbox-{m.get('view') or 'qualified'}-"
                f"{m.get('chain') or 'all'}-{day}")
        body = {"txt": inbox_csv, "csv": inbox_csv, "json": as_json,
                "xlsx": inbox_xlsx}[fmt](bundle)
    elif kind == "characteristic":
        stem = (f"raytrack-{str(m.get('label') or 'wallets').lower()}-"
                f"{m.get('chain') or 'all'}-{day}")
        body = {"txt": characteristic_csv, "csv": characteristic_csv,
                "json": as_json, "xlsx": characteristic_xlsx}[fmt](bundle)
    elif kind == "operators":
        stem = (f"raytrack-operators-{(m.get('strength') or 'all').lower()}-"
                f"{m.get('chain') or 'all'}-{day}")
        body = {"txt": operators_csv, "csv": operators_csv, "json": as_json,
                "xlsx": operators_xlsx}[fmt](bundle)
    elif kind == "compare":
        n = len(bundle.get("rows") or [])
        stem = f"raytrack-compare-{n}-wallets-{day}"
        body = {"txt": compare_csv, "csv": compare_csv,
                "json": as_json, "xlsx": compare_xlsx}[fmt](bundle)
    elif kind == "behaviour":
        stem = f"raytrack-behaviour-{day}"
        body = {"txt": behaviour_csv, "csv": behaviour_csv,
                "json": as_json, "xlsx": behaviour_xlsx}[fmt](bundle)
    elif kind == "discovered":
        stem = f"raytrack-discovered-wallets-{m.get('chain') or 'all'}-{day}"
        body = {"txt": discovered_csv, "csv": discovered_csv,
                "json": as_json, "xlsx": discovered_xlsx}[fmt](bundle)
    elif kind == "dormant_cohorts":
        stem = (f"raytrack-dormant-cohort-{m.get('cohort') or 'all'}-"
                f"{m.get('horizon') or '24h'}-{day}")
        body = {"txt": dormant_cohorts_csv, "csv": dormant_cohorts_csv,
                "json": as_json, "xlsx": dormant_cohorts_xlsx}[fmt](bundle)
    elif kind == "dormant_split":
        stem = f"raytrack-dormant-{m.get('side') or 'both'}-{day}"
        body = {"txt": dormant_split_csv, "csv": dormant_split_csv,
                "json": as_json, "xlsx": dormant_split_xlsx}[fmt](bundle)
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
