"""DEX Radar: the second way a token can enter the system.

Specification sections 16 and 17. Secondary to the wallet-first loop, and
deliberately so -- the objective names chain-wide token monitoring as a
thing this product is NOT.

THE FUNNEL IS THE DESIGN:

    DEX UNIVERSE -> CHEAP FILTER -> CANDIDATE -> LIGHT OBSERVATION

A candidate costs one row. It becomes a real Token Watch only on EVIDENCE:
a tracked wallet buys it, several do, or the market moves in a way the
stored numbers can already see. "Do not provider-spray all radar
candidates" is the instruction, and it is also the difference between a
discovery feed and a bill -- a radar that spent one provider call per
candidate would cost more than everything else in the product combined.

SO WHAT DOES IT COST? One listing read per enabled preset per pass, and
nothing per candidate. The filter runs over the rows that listing already
returned; a token that fails it is stored as SEEN and never asked about
again unless it comes back through the listing on its own.

NOTHING HERE OPENS A WATCH BY ITSELF except through `escalate`, which
takes the reason that justified it and records it on the watch.
"""
from __future__ import annotations

import time

from data import engine, universe as U
from data.models import norm_address
from data.repo import safe, _now
from data import deploy_store as DEPLOY

#: A candidate that has not earned escalation in this long is dropped. It
#: stays in the table -- dropped is a state, not a delete -- so the same
#: token reappearing next week is recognisably a repeat rather than new.
STALE_AFTER = 3 * 86400

#: How many rows one pass will consider per preset. The listing is the
#: bounded thing; this bounds what we do with it.
PER_PASS = 200

SEEN, OBSERVING, ESCALATED, DROPPED = "SEEN", "OBSERVING", "ESCALATED", "DROPPED"

#: The presets the specification gives as examples -- MINUS the bounds the
#: free universe cannot answer.
#:
#: The examples in section 16 all set a holder floor, and the deployments
#: feed carries no holder count. Shipping them as written would have given
#: three presets that match NOTHING, for ever, while looking like a radar
#: that was running and finding nothing interesting. That is the
#: "a checkbox that cannot fire must not exist" rule from services.md,
#: and it is worse here than a missing feature: it is a feature that lies.
#:
#: So the defaults use age, value and liquidity, which `deployments`
#: actually has. A holder floor is still supported by `passes()` and is
#: correct the moment a universe carrying holders is plugged in -- and
#: until then `run_once` reports the reason, so the gap is visible rather
#: than silent.
DEFAULT_PRESETS = (
    {"name": "New coins", "min_age_sec": 0, "max_age_sec": 2 * 86400,
     "min_mc": 50_000, "max_mc": 5_000_000, "min_liquidity": 25_000},
    {"name": "Microcap", "min_age_sec": 0, "max_age_sec": 48 * 3600,
     "max_mc": 500_000, "min_liquidity": 30_000},
    {"name": "Momentum", "min_age_sec": 86400, "max_age_sec": 7 * 86400,
     "min_mc": 500_000, "max_mc": 10_000_000, "min_liquidity": 50_000},
)


@safe(list)
def presets(enabled_only: bool = True) -> list[dict]:
    sql = "SELECT * FROM radar_presets"
    if enabled_only:
        sql += " WHERE enabled=1"
    return engine.query(sql + " ORDER BY name") or []


@safe(None)
def put_preset(name: str, **f) -> None:
    """Create or update a preset. Idempotent by name.

    `COALESCE(excluded.x, radar_presets.x)` on every bound: an update that
    omits a field must not silently remove the bound somebody set, which
    would widen the filter rather than leave it alone.
    """
    cols = ("chain", "min_age_sec", "max_age_sec", "min_mc", "max_mc",
            "min_liquidity", "max_liquidity", "min_holders", "min_volume",
            "dex", "token_type")
    now = _now()
    sets = ", ".join(f"{c}=COALESCE(excluded.{c}, radar_presets.{c})"
                     for c in cols)
    engine.execute(
        f"INSERT INTO radar_presets(name,{','.join(cols)},enabled,"
        f"created_at,updated_at) VALUES(?,{','.join('?' for _ in cols)},?,?,?) "
        f"ON CONFLICT (name) DO UPDATE SET {sets}, "
        f"enabled=excluded.enabled, updated_at=excluded.updated_at",
        (name, *[f.get(c) for c in cols], 1 if f.get("enabled", True) else 0,
         now, now), write=True)


def ensure_defaults() -> int:
    """Create the example presets, once. Never overwrites an edit."""
    made = 0
    have = {p["name"] for p in presets(enabled_only=False)}
    for p in DEFAULT_PRESETS:
        if p["name"] in have:
            continue
        put_preset(**p)
        made += 1
    return made


def passes(preset: dict, row: dict) -> tuple[bool, str]:
    """The CHEAP FILTER. Pure arithmetic over a listing row.

    Returns why it failed, not just that it did, because a preset that
    never matches anything is indistinguishable from a radar that is not
    running -- and those need completely different fixes.

    A MISSING FIELD IS NOT A PASS. If a preset sets a floor on holders and
    the listing carried no holder count, the token has not met it: unknown
    is not zero, and it is not "good enough" either.
    """
    checks = (
        ("min_age_sec", "age_sec", lambda a, b: a >= b, "too new"),
        ("max_age_sec", "age_sec", lambda a, b: a <= b, "too old"),
        ("min_mc", "mc", lambda a, b: a >= b, "market cap below floor"),
        ("max_mc", "mc", lambda a, b: a <= b, "market cap above ceiling"),
        ("min_liquidity", "liquidity", lambda a, b: a >= b, "thin liquidity"),
        ("max_liquidity", "liquidity", lambda a, b: a <= b, "too deep"),
        ("min_holders", "holders", lambda a, b: a >= b, "too few holders"),
        ("min_volume", "volume_24h", lambda a, b: a >= b, "quiet"),
    )
    for bound, field, ok, why in checks:
        limit = preset.get(bound)
        if limit is None:
            continue
        have = row.get(field)
        if have is None:
            return False, f"{why} (no {field} in the listing)"
        if not ok(float(have), float(limit)):
            return False, why
    if preset.get("chain") and row.get("chain") != preset["chain"]:
        return False, "wrong chain"
    if preset.get("dex") and (row.get("dex") or "").lower() != \
            preset["dex"].lower():
        return False, "wrong dex"
    return True, "matched"


@safe(dict)
def sweep(preset: dict, rows: list[dict], now: int | None = None) -> dict:
    """Run one preset over one listing. Stores candidates, spends nothing.

    `rows` is handed in rather than fetched, so the ONE listing read stays
    at the call site where its cost is visible -- and so this whole
    function is testable without a provider.
    """
    t = int(now or _now())
    out = {"seen": 0, "matched": 0, "skipped": 0, "known": 0, "why": {}}
    for row in (rows or [])[:PER_PASS]:
        out["seen"] += 1
        chain = (row.get("chain") or "solana").strip().lower()
        token = norm_address(chain, row.get("token") or row.get("address") or "")
        if not token:
            continue
        ok, why = passes(preset, row)
        if not ok:
            out["skipped"] += 1
            # WHY, counted. A preset rejecting everything for one reason is
            # a preset that cannot fire, and the count is the only way to
            # tell that apart from "nothing qualified today".
            out["why"][why] = out["why"].get(why, 0) + 1
            continue
        # Already a watch? Radar does not re-discover what the wallet-first
        # path already found; that would be a second reason on a token that
        # already has a better one.
        if U.get_watch(chain, token):
            out["known"] += 1
            continue
        out["matched"] += 1
        engine.execute(
            "INSERT INTO radar_candidates(preset_id,chain,token,symbol,"
            "seen_at,mc,liquidity,holders,volume_24h,age_sec,dex,state,"
            "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,token,preset_id) DO UPDATE SET "
            "mc=COALESCE(excluded.mc, radar_candidates.mc), "
            "liquidity=COALESCE(excluded.liquidity, "
            "radar_candidates.liquidity), "
            "holders=COALESCE(excluded.holders, radar_candidates.holders), "
            "volume_24h=COALESCE(excluded.volume_24h, "
            "radar_candidates.volume_24h), "
            "updated_at=excluded.updated_at",
            (preset.get("id"), chain, token, row.get("symbol"), t,
             row.get("mc"), row.get("liquidity"), row.get("holders"),
             row.get("volume_24h"), row.get("age_sec"), row.get("dex"),
             SEEN, t), write=True)
    engine.execute(
        "UPDATE radar_presets SET last_run_ts=?, last_run_seen=? WHERE id=?",
        (t, out["seen"], preset.get("id")), write=True)
    return out


@safe(list)
def candidates(state: str = SEEN, limit: int = 100) -> list[dict]:
    return engine.query(
        "SELECT * FROM radar_candidates WHERE state=? "
        "ORDER BY seen_at DESC LIMIT ?", (state, limit)) or []


@safe(None)
def escalate(chain: str, token: str, why: str) -> int | None:
    """Turn a candidate into a real Token Watch, with the reason recorded.

    The ONLY route out of the candidate table, and it always carries a
    cause. Section 17 lists what justifies it -- a tracked wallet bought,
    several did, the market progressed, existing evidence already says the
    subject matters -- and a watch opened without one of those is the
    provider-spray this funnel exists to prevent, arriving one step later.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(chain, token)
    row = engine.one(
        "SELECT * FROM radar_candidates WHERE chain=? AND token=? LIMIT 1",
        (ch, tok))
    wid = U.open_watch(
        ch, tok, reason=U.RADAR_DISCOVERY, symbol=(row or {}).get("symbol"),
        mc=(row or {}).get("mc"), liquidity=(row or {}).get("liquidity"),
        holders=(row or {}).get("holders"), dex=(row or {}).get("dex"),
        token_age_sec=(row or {}).get("age_sec"))
    engine.execute(
        "UPDATE radar_candidates SET state=?, escalated_at=?, escalate_why=?,"
        " updated_at=? WHERE chain=? AND token=?",
        (ESCALATED, _now(), (why or "")[:200], _now(), ch, tok), write=True)
    if wid:
        U.note_watch(int(wid), "opened", f"radar: {why}")
    return wid


@safe(int)
def drop_stale(now: int | None = None) -> int:
    """Age out candidates nothing ever justified. DROPPED, never deleted."""
    t = int(now or _now())
    cutoff = t - STALE_AFTER
    n = engine.scalar(
        "SELECT COUNT(*) AS n FROM radar_candidates WHERE state IN (?,?) "
        "AND seen_at < ?", (SEEN, OBSERVING, cutoff), default=0) or 0
    if n:
        engine.execute(
            "UPDATE radar_candidates SET state=?, dropped_why=?, updated_at=? "
            "WHERE state IN (?,?) AND seen_at < ?",
            (DROPPED, "nothing justified a look within the window", t,
             SEEN, OBSERVING, cutoff), write=True)
    return int(n)


# ----------------------------------------------------------- the universe --

def from_deployments(since_hours: int = 48, limit: int = PER_PASS,
                     chain: str | None = None) -> list[dict]:
    """The DEX universe, FREE.

    The deployment watcher already sees new tokens chain-wide and writes
    them -- 820,000 rows of them -- so radar's universe costs one indexed
    read of our own table rather than a provider listing per pass. That is
    the single most important cost decision in this module: section 17
    bounds the funnel, and a funnel whose first stage is free is bounded by
    construction.

    Mapped into the shape `passes()` expects. `holders` and `volume_24h`
    are NOT in this table, so they come through as None -- which makes a
    preset with a holder floor reject everything, correctly and visibly,
    rather than silently passing tokens it never checked. A preset that
    wants holders needs a source that carries them; `passes` says so in
    its reason, which is how that gets noticed.
    """
    rows = DEPLOY.recent(since=int(_now() - since_hours * 3600),
                         chain=chain, excluded=False, limit=limit) or []
    now = _now()
    out = []
    for r in rows:
        born = r.get("deployed_at") or r.get("detected_at")
        out.append({
            "chain": r.get("chain"),
            "token": r.get("token"),
            "symbol": r.get("symbol"),
            # FDV is what this table carries. It is not the same number as
            # a market cap and is labelled `mc` here only because that is
            # the bound's name; a preset set on one is being applied to the
            # other, and that is worth knowing before trusting a threshold.
            "mc": r.get("fdv_usd"),
            "liquidity": r.get("liq_usd"),
            "holders": None,
            "volume_24h": None,
            "age_sec": max(0, now - int(born)) if born else None,
            "dex": r.get("factory") or r.get("source"),
        })
    return out


def run_once(now: int | None = None) -> dict:
    """One radar pass over every enabled preset. Spends nothing."""
    t = int(now or _now())
    out = {"presets": 0, "seen": 0, "matched": 0, "dropped": 0,
           "unfireable": []}
    rows = from_deployments()
    for p in presets():
        r = sweep(p, rows, now=t) or {}
        out["presets"] += 1
        out["seen"] += r.get("seen", 0)
        out["matched"] += r.get("matched", 0)
        # A preset that rejected EVERY row for the same missing field is
        # not unlucky, it is misconfigured against this universe. Named,
        # so it can be fixed instead of quietly finding nothing.
        why = r.get("why") or {}
        if r.get("seen") and not r.get("matched") and not r.get("known"):
            top = max(why.items(), key=lambda kv: kv[1], default=("", 0))
            if top[1] >= r["seen"] and "no " in top[0]:
                out["unfireable"].append({"preset": p.get("name"),
                                          "why": top[0]})
    out["dropped"] = drop_stale(now=t)
    return out
