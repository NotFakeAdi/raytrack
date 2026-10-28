"""The stored reads behind a size-tiered tracked BUY card -- ONE thread hop
a leg.

Owner, 2026-10-21: "If a wallet aped 1k, it should pop a decent alert with
decent history ... 5k+ ... detailed analysis of that alert and
simultaneosly use the wallet intellligence to judge if that wallet is good
potential wallet etc. even if it has less trading history. I want my
dormant wallets to be handled with care."

The card already reads the wallet's stored verdict (`alerts.stored_verdict`,
one primary-key read). A bigger card needs a little more, and the alert
path READS, never builds (intel.md; an outage on 2026-10-21 came from
breaking it): stored, indexed, LIMITed reads only -- no provider, no ledger
replay (`wallet_ledger.ledger`/`ledgers`, `wallet_terminal.book_for`), no
`wallet_quality.assess`, no `profile.build`, never
`services.wallet_intel.stored_record` (it replays and writes).

Each read is NAMED and tier-gated (`plan`): compact and standard read
nothing new; detailed reads `entries`, `trades` and `facts` (plus `intel`
for a dormant wallet's prior wake-ups); full reads all five. `app.evaluate`
runs `gather` in ONE `asyncio.to_thread` hop per leg, BEFORE the per-room
loop -- never per read, never per room -- and the card is built once.

`gather` = the reads + `derive` (pure). The fixtures hand `derive`
production-shaped rows, so a gallery card is built by the same arithmetic
as a live one. A read that fails is named in `failed` and leaves NOTHING in
its place: a failed read is not a finding, and the card then says less,
never "none".
"""
from __future__ import annotations

import time

#: The wallet's newest tracked entries the Calls line counts, through
#: `tracked_performance.calls_summary` -- the count function the Tracked
#: performance page uses, over the page's every entry but only these here.
#: A read that returned the whole LIMIT is a FLOOR (`calls.capped`), said as
#: "last 20 tracked buys", never "20 tracked buys" (review, 2026-10-21).
ENTRIES_LIMIT = 20
#: The wallet's newest prior trade times -- its own rhythm, for the
#: dormancy comparison (`intel.dormancy.assess`: episodes, median gap).
TRADES_LIMIT = 60
#: The wallet's newest stored watch-alert evidence rows (per ROOM: several
#: rows are one watch event, counted once).
INTEL_LIMIT = 40
#: A stored dormant watch alert this close to the buy is THIS waking (a
#: watch card on the same buy), never a prior one.
SAME_WAKE_S = 3600
#: Prior wake-ups counted only from a stored DORMANT classification.
WAKE_CLASS = "dormant"

DETAILED_READS = ("entries", "trades", "facts")
FULL_READS = ("entries", "trades", "facts", "intel", "funder")
#: The most new round trips any tier may cost (spec 2026-10-21, section 6).
MAX_READS = 5


def plan(tier: str, *, dormant: bool = False) -> tuple:
    """The named reads a tier earns. Compact and standard: none -- the
    verdict row the card already reads is all they print. A dormant
    wallet's detailed card adds `intel` (its prior wake-ups)."""
    if tier in ("full", "major"):
        return FULL_READS
    if tier == "detailed":
        return DETAILED_READS + (("intel",) if dormant else ())
    return ()


# ------------------------------------------------------------------ reads --
# Each returns RAW rows. Every one is indexed and LIMITed; the index each
# rides is named beside it.

def _read_entries(chain: str, wallet: str, token: str, at: int):
    """ix_entryout_wallet (chain, wallet, entry_ts)."""
    from data import entry_outcomes as EO
    rows = EO.newest(chain, wallet, ENTRIES_LIMIT)
    if rows is None:
        raise LookupError("tracked entries not read")
    return rows


def _read_trades(chain: str, wallet: str, token: str, at: int):
    """ix_trades_wallet_any (wallet, chain, ts). Strictly before this leg:
    `_on_leg` records the leg in `trades` before the card is built, so it
    must never be its own "previous trade"."""
    from data import engine
    return [int(r["ts"]) for r in engine.query(
        "SELECT ts FROM trades WHERE wallet=? AND chain=? AND ts < ? "
        "ORDER BY ts DESC LIMIT ?",
        (wallet, chain, int(at), TRADES_LIMIT)) or [] if r.get("ts")]


def _read_facts(chain: str, wallet: str, token: str, at: int):
    """ONE round trip for two point facts: the `wallets` row (UNIQUE
    (chain, address)) and how many excavated winners it was early in
    (ix_winbuy_wallet; early = inside the first `wallet_import.FIRST_N`
    buyers, the excavation's own cut)."""
    from data import engine
    from services.wallet_import import FIRST_N
    return engine.one(
        "SELECT w.first_tx_ts AS first_tx_ts, w.tx_count AS tx_count, "
        "w.tx_count_exact AS tx_count_exact, "
        "(SELECT COUNT(DISTINCT b.token) FROM winner_buyers b WHERE "
        "b.chain=? AND b.wallet=? AND b.buy_rank<=?) AS early_winners "
        "FROM (SELECT 1 AS k) d LEFT JOIN wallets w ON w.chain=? "
        "AND w.address=?",
        (chain, wallet, int(FIRST_N), chain, wallet)) or {}


def _read_intel(chain: str, wallet: str, token: str, at: int):
    """ix_intel_wallet (chain, wallet): what the wallet's own watch alerts
    stored -- its worth with the time it was read, and its dormancy class.
    Rows are PER ROOM; `derive` counts watch EVENTS."""
    from data import engine
    return engine.query(
        "SELECT i.token AS token, i.computed_at AS computed_at, "
        "i.wallet_worth_usd AS worth_usd, i.worth_kind AS worth_kind, "
        "i.dormancy_class AS dormancy_class, a.watch_event_id AS event "
        "FROM alert_intel i LEFT JOIN alerts a ON a.id = i.alert_id "
        "WHERE i.chain=? AND i.wallet=? ORDER BY i.computed_at DESC LIMIT ?",
        (chain, wallet, INTEL_LIMIT)) or []


def _read_funder(chain: str, wallet: str, token: str, at: int):
    """ix_funding_dst_ts (chain, dst, ts): the FIRST funding edge on record
    and its funder's STORED kind (`funder_kinds`, written by the worker's
    passes -- the alert path reads kinds, never classifies)."""
    from data import engine
    return engine.one(
        "SELECT f.src AS src, f.ts AS ts, f.is_exchange AS is_exchange, "
        "k.kind AS kind, k.rule_version AS rule_version FROM funding_edges f "
        "LEFT JOIN funder_kinds k ON k.chain = f.chain AND k.address = f.src "
        "WHERE f.chain=? AND f.dst=? AND f.ts IS NOT NULL "
        "ORDER BY f.ts ASC LIMIT 1", (chain, wallet))


READS = {"entries": _read_entries, "trades": _read_trades,
         "facts": _read_facts, "intel": _read_intel,
         "funder": _read_funder}


# ----------------------------------------------------------------- derive --

def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def activity(trade_ts: list, at: int) -> dict:
    """The wallet's silence before this buy against its OWN rhythm
    (`intel.dormancy.assess` over its recorded trade times -- trading, not
    every transaction, and only what RayTrack stored). `thin` is "too few
    prior gaps or too short a span to know what is normal": low confidence,
    never a refutation (intel.md). `verdict` is `dormancy.verdict_for`'s
    word for the confidence -- the ONE vocabulary. No "trades during the
    gap" is ever claimed from this: it counts recorded trades only."""
    from intel import dormancy as D
    ts = sorted({int(t) for t in trade_ts or [] if t}, reverse=True)
    a = D.assess(ts, int(at))
    s = a.get("stats") or {}
    gaps = int(s.get("gaps") or 0)
    span = int(s.get("span_sec") or 0)
    return {
        "prior_trades": len(ts),
        # The newest TRADES_LIMIT only: an older start is not "the first".
        "capped": len(ts) >= TRADES_LIMIT,
        "gap_sec": a.get("gap_sec"),
        "gaps": gaps,
        "median_gap_sec": s.get("median_gap_sec"),
        "max_gap_sec": s.get("max_gap_sec"),
        "span_sec": span,
        "confidence": a.get("confidence"),
        "verdict": D.verdict_for(a.get("confidence")),
        "classification": a.get("classification"),
        "thin": gaps < D.MIN_GAPS or (0 < span < 7 * D.DAY),
    }


def derive(name: str, raw, at: int) -> dict:
    """One read's raw rows -> the brief's keys. PURE (the fixtures call it
    with production-shaped rows)."""
    if name == "entries":
        from services import tracked_performance as TP
        rows = list(raw or [])
        # The newest ENTRIES_LIMIT only: a full read is not the wallet's
        # every tracked buy, and the card must not print it as a total.
        return {"calls": {**TP.calls_summary(rows),
                          "capped": len(rows) >= ENTRIES_LIMIT}}
    if name == "trades":
        return {"activity": activity(raw or [], at)}
    if name == "facts":
        r = raw or {}
        first = _num(r.get("first_tx_ts"))
        n = _num(r.get("tx_count"))
        return {"wallet_row": {
                    "first_tx_ts": int(first) if first else None,
                    "tx_count": int(n) if n else None,
                    "tx_count_exact": (bool(r.get("tx_count_exact"))
                                       if r.get("tx_count_exact") is not None
                                       else None)},
                "early_winners": int(_num(r.get("early_winners")) or 0)}
    if name == "intel":
        rows = [r for r in raw or [] if isinstance(r, dict)]
        worth = next((r for r in rows if (_num(r.get("worth_usd")) or 0) > 0
                      and r.get("worth_kind") in ("exact", "floor")), None)
        events = set()
        for r in rows:
            when = int(_num(r.get("computed_at")) or 0)
            if (r.get("dormancy_class") == WAKE_CLASS and when
                    and when < int(at) - SAME_WAKE_S):
                # One watch event alerted in three rooms is ONE wake-up.
                events.add(r.get("event") if r.get("event") is not None
                           else (r.get("token"), when // SAME_WAKE_S))
        return {"worth": ({"usd": float(worth["worth_usd"]),
                           "floor": worth.get("worth_kind") == "floor",
                           "ts": int(_num(worth.get("computed_at")) or 0)
                           or None} if worth else None),
                "wakeups": len(events),
                "wakeups_capped": len(rows) >= INTEL_LIMIT}
    if name == "funder":
        from intel import funder_kind as FK
        r = raw or None
        if not r or not r.get("src"):
            return {"funder": None}
        kind = (r.get("kind") if r.get("rule_version") == FK.RULE_VERSION
                else None)
        if kind is None and r.get("is_exchange"):
            kind = FK.EXCHANGE
        return {"funder": {"address": r["src"],
                           "ts": int(_num(r.get("ts")) or 0) or None,
                           "kind": kind}}
    raise KeyError(name)


def brief_from(raw: dict, *, tier: str, at: int, dormant: bool = False,
               failed=()) -> dict:
    """The brief a card reads, from the raw rows of the reads that ran."""
    out = {"tier": tier, "at": int(at), "dormant": bool(dormant),
           "reads": [n for n in raw], "failed": list(failed)}
    for name, rows in raw.items():
        out.update(derive(name, rows, at))
    return out


def gather(wallet: str, token: str, *, tier: str, at=None,
           dormant: bool = False, chain: str = "solana") -> dict | None:
    """The tier's reads, then `derive`. Synchronous -- the caller's ONE
    `asyncio.to_thread` hop. None when the tier reads nothing; a store
    that is not there reads nothing and names every read failed. Never
    raises."""
    names = plan(tier, dormant=dormant)
    if not names:
        return None
    at = int(at or time.time())
    try:
        from data import store
        up = store.ready()
    except Exception:                                        # noqa: BLE001
        up = False
    if not up:
        return brief_from({}, tier=tier, at=at, dormant=dormant,
                          failed=names)
    raw, failed = {}, []
    for name in names:
        try:
            raw[name] = READS[name](chain, wallet, token, at)
        except Exception as e:                               # noqa: BLE001
            failed.append(name)
            print("[alert brief]", name, type(e).__name__, str(e)[:120])
    try:
        return brief_from(raw, tier=tier, at=at, dormant=dormant,
                          failed=failed)
    except Exception as e:                                   # noqa: BLE001
        print("[alert brief] derive", type(e).__name__, str(e)[:120])
        return brief_from({}, tier=tier, at=at, dormant=dormant,
                          failed=names)
