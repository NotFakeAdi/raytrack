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
from services import wallet_intel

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


@safe({"rows": [], "meta": {}})
def gather_wallets(*, chain: str | None = None, status: str | None = None,
                   min_discovery: float | None = None,
                   source: str | None = None,
                   since_ts: int | None = None, until_ts: int | None = None,
                   limit: int = MAX_ROWS) -> dict:
    """The global export: every observed wallet, filtered.

    Same filters the dashboard list uses, so what somebody exports is what
    they were looking at. A separate filter implementation behind the download
    button is the classic way an export stops matching the screen.
    """
    got = wallet_intel.leaderboard(
        limit=min(limit, MAX_ROWS), chain=chain, status=status,
        min_signal=None, source=source,
        min_observations=None, order_by="discovery")
    rows = got.get("rows") or []

    if min_discovery is not None:
        rows = [r for r in rows
                if r.get("discovery_value") is not None
                and r["discovery_value"] >= min_discovery]
    if since_ts:
        rows = [r for r in rows if (r.get("last_observed_ts") or 0) >= since_ts]
    if until_ts:
        rows = [r for r in rows if (r.get("first_observed_ts") or 0) <= until_ts]

    for r in rows:
        r["trail"] = registry.discovery_trail(r["chain"], r["address"], limit=10)

    return {"rows": rows,
            "meta": {"chain": chain, "status": status, "source": source,
                     "min_discovery": min_discovery,
                     "wallets": len(rows), "total_matching": got.get("total"),
                     "capped_at": MAX_ROWS if len(rows) >= MAX_ROWS else None,
                     "generated_at": int(time.time())}}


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
              ""]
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
    ("discovery_count", "sightings"), ("unique_tokens", "unique_tokens"),
    ("unique_alerts", "unique_alerts"), ("best_signal", "best_signal"),
    ("avg_signal", "avg_signal"), ("worth_usd", "worth_usd"),
    ("worth_kind", "worth_kind"), ("observed_capital", "observed_capital"),
    ("first_observed_ts", "first_observed"),
    ("last_observed_ts", "last_observed"), ("data_quality", "data_quality"),
]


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
    return _csv(bundle.get("rows") or [], WALLET_COLUMNS)


# ------------------------------------------------------------------ JSON

def as_json(bundle: dict) -> str:
    return json.dumps(bundle, indent=2, default=str)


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
    else:
        stem = f"raytrack-wallets-{m.get('status') or 'all'}-{day}"
        body = {"txt": wallets_txt, "csv": wallets_csv, "json": as_json}[fmt](bundle)
    media = {"txt": "text/plain; charset=utf-8",
             "csv": "text/csv; charset=utf-8",
             "json": "application/json"}[fmt]
    return body, media, f"{stem}.{fmt}"
