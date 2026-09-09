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

from data import engine, registry
from data.models import norm_address
from data.repo import safe
from services import wallet_intel, wallet_perf

# A hard ceiling on one file. Streaming would be better and is not the current
# bottleneck; what matters is that a request for everything cannot read a
# million rows into memory to serve one browser.
MAX_ROWS = 5000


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

    for r in rows:
        r["alerts_detail"] = engine.query(
            "SELECT observed_at, alert_type, source, signal_score, labels "
            "FROM wallet_observations WHERE chain=? AND wallet=? AND token=? "
            "ORDER BY observed_at DESC LIMIT 10", (chain, r["wallet"], addr)) or []
        for a in r["alerts_detail"]:
            a["labels"] = engine.decode(a.get("labels")) or []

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
def gather_wallets(*, limit: int = MAX_ROWS, **filters) -> dict:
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

    return {"rows": rows,
            "meta": {**{k: keep.get(k) for k in wallet_intel.FILTER_KEYS},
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
    return out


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


def wallets_csv(bundle: dict) -> str:
    return _csv([_flatten(r) for r in bundle.get("rows") or []],
                WALLET_COLUMNS)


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


# ---------------------------------------------------------------- facade

FORMATS = ("txt", "csv", "json")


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
        body = {"txt": token_txt, "csv": token_csv, "json": as_json}[fmt](bundle)
    elif kind == "wallet":
        addr = m.get("wallet") or "wallet"
        stem = f"raytrack-wallet-{addr[:10]}-{day}"
        body = {"txt": wallet_txt, "csv": wallet_one_csv,
                "json": as_json}[fmt](bundle)
    else:
        stem = f"raytrack-wallets-{m.get('status') or 'all'}-{day}"
        body = {"txt": wallets_txt, "csv": wallets_csv, "json": as_json}[fmt](bundle)
    media = {"txt": "text/plain; charset=utf-8",
             "csv": "text/csv; charset=utf-8",
             "json": "application/json"}[fmt]
    return body, media, f"{stem}.{fmt}"
