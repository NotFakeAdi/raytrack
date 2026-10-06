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

#: THE ONE PLACE THAT KNOWS `pump`, `pump-fun` AND `pumpswap` ARE ONE
#: PLATFORM. Imported here rather than re-implemented, because a second
#: table of venue spellings is a second table to fall behind the
#: providers -- and this module had the version that already had.
from intel.launchpads import resolve_venue_protocol as _venue_key
from intel.launchpads import UNKNOWN as _LP_UNKNOWN
from intel import source_gate as _gate


def _launchpad_options() -> list[dict]:
    """The launchpad chips, from the registry. Never a hand-written list.

    Wrapped rather than imported directly so the control table below can
    be built at import time without `intel/` having to be importable for
    the module to load at all -- the radar must still answer with the
    chip list empty.
    """
    try:
        from intel.launchpads import venue_options
        return venue_options()
    except Exception:                                        # noqa: BLE001
        return []

#: How young a launch has to be for the market-cap floor to be waived at
#: the universe. Measured against the live Solana feed: 1 new pool in 60
#: is over $100k at birth and the median is $3,921, because a bonding
#: curve starts at nothing -- so a floor applied to the frozen birth FDV
#: threw away the tokens the radar exists to catch BEFORE they moved.
#: Inside this window a launch enters on its age and is judged on a fresh
#: reading instead; outside it, birth FDV is all there is and the floor
#: stands.
FDV_GRACE_SECONDS = 48 * 3600

#: How much of the universe has to be able to answer a condition before
#: that condition is applied rather than set aside.
#:
#: Ten per cent, not "any at all". The old rule was that a bound counted
#: as answerable if a SINGLE row carried the field, so the handful of
#: tokens somebody had scanned by hand kept a holder floor alive over a
#: feed that carries no holder counts -- and it rejected every launch
#: that had not been scanned. The threshold is deliberately generous: a
#: condition half the universe can answer is a real filter and is left
#: alone.
MIN_ANSWER_SHARE = 0.10

#: How old a stored market cap may be and still be called what a token is
#: worth NOW. Beyond this the row keeps its birth FDV and says the number
#: is not fresh -- an unknown reported as a measurement is the one thing
#: this codebase refuses to do.
MC_FRESH_SECONDS = 24 * 3600

#: And the waiver's own floor: a launch gets in on its age only if there
#: is something to buy.
#:
#: WITHOUT THIS THE WAIVER UNDOES THE FIX IT SITS NEXT TO. Dust pools are
#: the NEWEST rows in the table -- thousands a day on Solana -- so letting
#: anything young in would fill the page with them again and report a
#: quiet market, which is the exact failure `_recent_where`'s floor was
#: moved into SQL to stop. $3,900 of FDV with $50,000 of liquidity is a
#: launch on a curve; $4,000 with $900 in it is dust.
#:
#: It is `deploy_feed.MIN_LIQ_USD` rather than a number of its own,
#: because "is there anything to buy" is already decided in one place and
#: a second copy of that threshold would drift from it.
try:                                                         # noqa: SIM105
    from services.deploy_feed import MIN_LIQ_USD as MIN_WAIVER_LIQ_USD
except Exception:                                            # noqa: BLE001
    MIN_WAIVER_LIQ_USD = 1_000.0

#: What the universe requires before it will read a launch at all: a pool
#: with something in it. The same bar `deploy_feed` already calls
#: tradeable, so there is one definition of "is there anything to buy"
#: rather than two that drift.
UNIVERSE_MIN_LIQ_USD = MIN_WAIVER_LIQ_USD

#: WHERE THE PAGE KEY GOES, and why it is not a module global any more.
#:
#: It was one, for a release: `from_deployments` returns a LIST and every
#: caller unpacks it as one, so the keyset was parked in module state and
#: `run_once` read it straight after its own call. THREE FUNCTIONS CALL
#: `from_deployments` -- the sweep, the dashboard scanner and the
#: /dexradar card -- and FastAPI runs route handlers in a threadpool, so
#: with the Radar page open the sweep stored the DASHBOARD's cursor on
#: its own filter row. The scanner reads from the head with no cursor, so
#: the sweep's position was dragged back to the newest rows; and when the
#: scanner's page was not full the key was None and the cursor was wiped
#: -- restarting the walk at the newest 200 for ever, which is the exact
#: failure the keyset was added to fix.
#:
#: An out-dict rather than a changed return shape: only `run_once` wants
#: it, and the other two callers keep reading a plain list.

#: A candidate that has not earned escalation in this long is dropped. It
#: stays in the table -- dropped is a state, not a delete -- so the same
#: token reappearing next week is recognisably a repeat rather than new.
STALE_AFTER = 3 * 86400

#: How many rows one pass will consider per preset. The listing is the
#: bounded thing; this bounds what we do with it.
PER_PASS = 200

#: How many assembled universe rows one sweep judges. Not PER_PASS, which
#: is one source's page; see `sweep`.
SWEEP_MAX = 1000

#: THE FLOOR NOTHING GETS BELOW. Asked for in these words: "keep the
#: market cap static at 100k below that it shouldn't even considerate".
#:
#: A floor rather than a filter bound, and the difference matters: a
#: bound can be cleared, lowered or left blank, and then the universe is
#: forty thousand dust pools again. Nothing under this is READ, so it is
#: never counted as considered and never appears in a reject reason --
#: it is not in the universe at all.
#:
#: A row with NO market cap is kept. Unknown is not zero, and the launch
#: feed has not priced every pool it reports.
MIN_MC_USD = 100_000.0

#: How far back the universe reaches.
#:
#: 48 hours, then 30 days, now a year. "I told you to not only look for
#: new launches, I need ca's from a year old too, months, weeks old too.
#: Thats what is called dex radar." A radar that only sees this month is
#: a new-launch screen wearing the wrong name.
#:
#: IT COSTS NOTHING, and that was worth measuring before believing. Over
#: 200,000 rows spread across two years: a 30-day window scanned in
#: 224ms and a 730-day window in 156ms -- FASTER, because the page's
#: limit fills sooner from a denser set. The window was never what made
#: the scan cheap; the LIMIT and the indexed read are.
#: 1,825 days -- FIVE YEARS, not one.
#:
#: Asked for directly, twice. "I need ca's from a year old too, months,
#: weeks old too. Thats what is called dex radar", and then, when a
#: $5M+ band showed 26 tokens considered and none shown: "it doesn't
#: have to be 1 year static, it can be 2-3 years old too, on pumpfun if
#: we talking about sol", and then "it can be 4-5 years as well ...
#: make it maybe 5 years".
#:
#: A one-year window is not a small bound here, it is the WRONG KIND of
#: bound. The radar's question is "is this token worth watching now",
#: and a Pump.fun token that graduated two years ago and is doing $5M
#: today answers it exactly as well as one from last week -- better,
#: usually, since it survived. Age is what the FILTER is for, if
#: somebody wants it.
#:
#: It costs nothing to widen. The universe read is an indexed range over
#: `detected_at` with a LIMIT, and a wider window changes which rows the
#: index walks, never how many come back -- measured earlier in this
#: file's history as a 730-day window scanning FASTER than a 30-day one.
UNIVERSE_DAYS = 1825

#: The size bands the scanner reports, as (exclusive ceiling, label).
#: The first starts at `MIN_MC_USD` -- for anything the SWEEP found,
#: because nothing below the floor is read. A hand-picked token bypasses
#: that floor, so `BELOW_FLOOR` exists for the ones that land under it
#: and appears only when something is there. Without it those rows were
#: counted into the lowest band by the server (whose loop tests only a
#: ceiling) and excluded from it by the page (whose test is the lo/hi
#: the band reports), so a band read "1 / 70" and opened showing "0 of
#: 69".
MC_BANDS = (
    (250_000.0, "100k–250k"),
    (500_000.0, "250k–500k"),
    (1_000_000.0, "500k–1M"),
    (5_000_000.0, "1M–5M"),
    (None, "5M+"),
)

#: Where a hand-picked token lands when it is worth less than the
#: floor the sweep uses. Named rather than spelled inline, because the
#: page matches on it.
BELOW_FLOOR = "under 100k"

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
#: The examples this product used to ship. KEPT ONLY AS A MATCHER for
#: `remove_example_presets`: an untouched row is recognised by still
#: equalling one of these exactly. Nothing creates them any more.
EXAMPLE_PRESETS = (
    {"name": "New coins", "min_age_sec": 0, "max_age_sec": 2 * 86400,
     "min_mc": 50_000, "max_mc": 5_000_000, "min_liquidity": 25_000},
    {"name": "Microcap", "min_age_sec": 0, "max_age_sec": 48 * 3600,
     "max_mc": 500_000, "min_liquidity": 30_000},
    {"name": "Momentum", "min_age_sec": 86400, "max_age_sec": 7 * 86400,
     "min_mc": 500_000, "max_mc": 10_000_000, "min_liquidity": 50_000},
    # The screens a terminal calls a filter, written with what this
    # universe can actually answer. Every bound below is a column the
    # free feed or our own store already holds -- none of them needs a
    # provider call, which is the line this whole module is drawn around.
    #
    # A preset that reads well and can never match is worse than a missing
    # one: it looks like a radar that is running and finding nothing.
    {"name": "Dev still in", "min_age_sec": 0, "max_age_sec": 12 * 3600,
     "min_liquidity": 15_000, "dev_sold": 0},
    {"name": "Dev is out", "min_age_sec": 0, "max_age_sec": 7 * 86400,
     "min_liquidity": 10_000, "dev_sold": 1},
    # Still here a week later, which most are not.
    {"name": "Survivors", "min_age_sec": 7 * 86400,
     "max_age_sec": 45 * 86400, "min_mc": 250_000, "min_liquidity": 50_000},
    # Liquidity large against the cap: harder to move, cheaper to leave.
    {"name": "Deep for its size", "max_mc": 1_000_000,
     "min_liquidity": 100_000},
    # Holders come from `tokens.holder_count`, so this fires over the
    # tokens this bot has audited and is honest about the rest.
    {"name": "Has a crowd", "min_age_sec": 3600, "min_holders": 200,
     "min_liquidity": 25_000},
    {"name": "Very early", "min_age_sec": 0, "max_age_sec": 3600,
     "min_liquidity": 8_000, "max_mc": 150_000},
    # VOLUME AND PRICE CHANGE, free since `.260`: both ride in the
    # deployment feed's own row. Turnover against a small cap is the
    # screen a terminal calls "trending"; the second is the one that
    # actually earns money here, because a token still holding its
    # liquidity after a 40% drawdown is where an early buyer with
    # conviction is visible and a chart-chaser is not.
    {"name": "Trading hard", "min_age_sec": 3600,
     "max_age_sec": 3 * 86400, "min_volume": 250_000,
     "min_liquidity": 40_000, "max_mc": 5_000_000},
    {"name": "Sold off, still liquid", "min_age_sec": 86400,
     "max_change_24h": -25, "min_liquidity": 50_000,
     "min_volume": 50_000},
)


#: The conditions that apply to EVERY preset, stored as one reserved
#: preset row so that every bound is already storable and every writer
#: already works on it.
#:
#: Reported as: "we dont need to set indivual values for different
#: presets ... some of them are just yes or no, and some are universal
#: questions." Exactly the two shapes. A liquidity floor or "hide the
#: ones we flagged risky" is a gate on the whole radar, and typing it
#: into eleven presets is eleven chances to get it wrong and one place
#: it silently was not. "Dev is out" is the other shape: a yes/no, and
#: its on/off switch is the answer -- not a card to open and configure.
UNIVERSAL_NAME = "__everything__"


#: Columns on a preset row that are bookkeeping, not conditions.
#: The sweep's keyset cursor is one: /health showed `cursor_ts` and
#: `cursor_id` listed among the live filter's conditions, and /dexradar
#: counted them into "N conditions".
_NOT_A_BOUND = ("id", "name", "enabled", "created_at", "updated_at",
                "last_run_ts", "last_run_seen", "cursor_ts", "cursor_id")


def filter_bounds(row: dict | None) -> dict:
    """The conditions on a preset row, without its bookkeeping."""
    return {k: v for k, v in (row or {}).items()
            if v is not None and k not in _NOT_A_BOUND}


def active_filter() -> dict | None:
    """THE radar's conditions. One set, the one the controls edit.

    Reported twice. First: "the user edits CONDITIONS, not giant preset
    cards." Then, when the answer was a gate ABOVE a per-preset editor:
    "we dont need to set indivual values for different presets."

    Both say the same thing and the second says it plainly -- there is
    one filter. A preset is a SAVED COPY of it, so picking one loads it
    into the controls and nothing is configured per preset at all.

    Stored under the same reserved name the gate used, so a condition
    already saved survives the change rather than being orphaned by a
    rename.
    """
    return universal()


@safe(list)
def presets(enabled_only: bool = True, *, with_universal: bool = False) -> list[dict]:
    """The named presets. The universal row is NOT one of them.

    Hidden by default everywhere, because it is not a preset somebody
    picks -- it is the floor under all of them. A chip for it in the
    preset row would read as "match this OR that", which is the
    opposite of what it does.
    """
    sql = "SELECT * FROM radar_presets"
    where = [] if enabled_only is False else ["enabled=1"]
    if not with_universal:
        where.append("name <> ?")
    sql += (" WHERE " + " AND ".join(where)) if where else ""
    args = () if with_universal else (UNIVERSAL_NAME,)
    return engine.query(sql + " ORDER BY name", args) or []


@safe(None)
def universal() -> dict | None:
    """The conditions every preset is judged on top of."""
    return engine.one("SELECT * FROM radar_presets WHERE name=?",
                      (UNIVERSAL_NAME,))


@safe(None)
def put_preset(name: str, **f) -> None:
    """Create or update a preset. Idempotent by name.

    `COALESCE(excluded.x, radar_presets.x)` on a bound this call did not
    MENTION: an update that omits a field must not silently remove the
    bound somebody set, which would widen the filter rather than leave it
    alone.

    But a bound the operator CLEARED is mentioned, with the value None --
    and COALESCE on every column could not tell those two apart, so
    emptying a box and pressing Save put the old number straight back. The
    only way out was to type a value you did not want. `c in f` is the
    difference: present-and-None means clear it, absent means leave it.
    """
    cols = ("chain", "min_age_sec", "max_age_sec", "min_mc", "max_mc",
            "min_liquidity", "max_liquidity", "min_holders", "max_holders",
            "min_volume", "max_volume", "min_change_24h", "max_change_24h",
            "dev_sold", "hide_risky", "has_twitter", "has_telegram",
            "has_website",
            "min_dev_pct", "min_tx", "max_tx", "min_buys", "max_buys",
            "min_sells", "max_sells", "min_buy_ratio", "min_unique_buyers",
            "max_unique_buyers", "min_tracked_buyers", "max_dev_pct",
            "dex", "dex_paid", "token_type")
    now = _now()
    sets = ", ".join(
        (f"{c}=excluded.{c}" if c in f
         else f"{c}=COALESCE(excluded.{c}, radar_presets.{c})")
        for c in cols)
    engine.execute(
        f"INSERT INTO radar_presets(name,{','.join(cols)},enabled,"
        f"created_at,updated_at) VALUES(?,{','.join('?' for _ in cols)},?,?,?) "
        f"ON CONFLICT (name) DO UPDATE SET {sets}, "
        f"enabled=excluded.enabled, updated_at=excluded.updated_at",
        (name, *[f.get(c) for c in cols], 1 if f.get("enabled", True) else 0,
         now, now), write=True)


#: How a candidate got here, and the preset ids that stand in for "no
#: preset". NOT NULL: `UNIQUE (chain, token, preset_id)` holds that column
#: and two NULLs are DISTINCT on both backends, so a NULL there would turn
#: the dedup off and let the same CA be added twice -- the trap
#: `data-store.md` records against `notification_routes`.
SWEEP, MANUAL, WATCHLIST = "SWEEP", "MANUAL", "WATCHLIST"
NO_PRESET = {MANUAL: 0, WATCHLIST: -1}


@safe(bool)
def update_preset(preset_id: int, **f) -> bool:
    """Edit one preset BY ID, including its name.

    `put_preset` is keyed by name, which is right for "create the defaults
    once" and wrong for an editor: renaming through it would leave the old
    preset behind and quietly double the sweep. A rename is an UPDATE.

    Only the keys actually passed are written. An editor that sent every
    field every time would turn "I left this blank" into "remove this
    bound", which widens a filter rather than leaving it alone.
    """
    cols = ("name", "chain", "min_age_sec", "max_age_sec", "min_mc",
            "max_mc", "min_liquidity", "max_liquidity", "min_holders",
            "max_holders", "min_volume", "max_volume", "min_change_24h",
            "max_change_24h", "dev_sold", "hide_risky",
            "has_twitter", "has_telegram", "has_website",
            "min_dev_pct", "min_tx", "max_tx", "min_buys",
            "max_buys", "min_sells", "max_sells", "min_buy_ratio",
            "min_unique_buyers",
            "max_unique_buyers", "min_tracked_buyers", "max_dev_pct",
            "dex", "dex_paid", "token_type")
    given = [(c, f[c]) for c in cols if c in f]
    if "enabled" in f:
        given.append(("enabled", 1 if f["enabled"] else 0))
    if not given:
        return False
    sets = ", ".join(f"{c}=?" for c, _ in given)
    engine.execute(
        f"UPDATE radar_presets SET {sets}, updated_at=? WHERE id=?",
        (*[v for _, v in given], _now(), int(preset_id)), write=True)
    return True


@safe(bool)
def set_preset_enabled(preset_id: int, on: bool) -> bool:
    engine.execute(
        "UPDATE radar_presets SET enabled=?, updated_at=? WHERE id=?",
        (1 if on else 0, _now(), int(preset_id)), write=True)
    return True


@safe(bool)
def delete_preset(preset_id: int) -> bool:
    """Remove a preset and the candidates only it ever found.

    Its SWEPT rows go with it -- they exist because that filter matched and
    mean nothing without it. Anything ESCALATED stays: it became a real
    watch, and the watch is the record now. A manual or watchlist row is
    never touched, because no preset put it there.
    """
    pid = int(preset_id)
    engine.execute(
        "DELETE FROM radar_candidates WHERE preset_id=? AND source=? "
        "AND state<>?", (pid, SWEEP, ESCALATED), write=True)
    engine.execute("DELETE FROM radar_presets WHERE id=?", (pid,), write=True)
    return True


# ------------------------------------------------------- chains on/off ----

@safe(list)
def chains() -> list[dict]:
    """Every chain the bot knows, and whether the radar may sweep it.

    Built from `audit/chains.py` rather than from the table, so a chain
    this product supports cannot be missing from the switchboard just
    because nobody has ever toggled it. The table holds the exceptions;
    absent means on.
    """
    from audit import chains as C
    off = {r["chain"] for r in
           (engine.query("SELECT chain FROM radar_chains WHERE enabled=0")
            or [])}
    return [{"chain": c.key, "name": c.name, "enabled": c.key not in off}
            for c in C.ALL]


@safe(dict)
def watching(chain: str | None = None, limit: int = 200) -> dict:
    """Every token being watched, in the radar's words.

    The MERGE itself is `watch_service.everything` -- this product has
    two watch records and exactly one place is allowed to reconcile
    them. That place used to be here, which was backwards: the Watches
    page, the Tokens badge and search all needed the same answer and
    none of them should have to import the radar to get it.
    """
    out = {}
    try:
        from services import watch_service
        out = watch_service.everything(chain=chain, limit=limit) or {}
    except Exception as e:                                   # noqa: BLE001
        print("[radar] watches unavailable", type(e).__name__, str(e)[:90])
    rows = out.get("watches") or []
    # The radar's own vocabulary over the shared answer. `watch_service`
    # calls them registry/engine because that is what they are to it;
    # here the engine IS the radar, so the page says so.
    for r in rows:
        r["token"] = r.get("token") or r.get("mint")
        r["started_at"] = r.get("started_at") or r.get("started")
        r["source"] = {"registry": "watchlist", "engine": "radar"}.get(
            r.get("source"), r.get("source"))
    return {"rows": rows, "total": out.get("total") or 0,
            "watchlist": out.get("registry") or 0,
            "radar": out.get("engine") or 0}


@safe(0)
def watching_count(chain: str | None = None) -> int:
    """How many tokens are watched, across both records."""
    return int((watching(chain) or {}).get("total") or 0)


def enabled_chains() -> set:
    return {c["chain"] for c in chains() if c["enabled"]}


@safe(bool)
def set_chain(chain: str, on: bool) -> bool:
    ch = (chain or "").strip().lower()
    if not ch:
        return False
    engine.execute(
        "INSERT INTO radar_chains(chain,enabled,updated_at) VALUES(?,?,?) "
        "ON CONFLICT (chain) DO UPDATE SET enabled=excluded.enabled, "
        "updated_at=excluded.updated_at",
        (ch, 1 if on else 0, _now()), write=True)
    return True


# ------------------------------------------- tokens somebody chose -------

@safe(dict)
def add_manual(chain: str, token: str, why: str | None = None) -> dict:
    """Put one contract address on the radar by hand.

    It skips the filter entirely -- somebody typed it, which is a stronger
    reason than any preset -- but it does NOT skip the funnel: it lands as
    a candidate in OBSERVING, not as a watch. `escalate` is still the only
    door onto the watchlist, and it still takes a reason.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(ch, token or "")
    if not ch or not tok:
        return {"ok": False, "why": "a chain and a contract address"}
    if U.get_watch(ch, tok):
        return {"ok": False, "why": "already a live watch", "chain": ch,
                "token": tok}
    t = _now()
    engine.execute(
        "INSERT INTO radar_candidates(preset_id,chain,token,seen_at,state,"
        "source,escalate_why,updated_at) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,token,preset_id) DO UPDATE SET "
        "state=excluded.state, updated_at=excluded.updated_at",
        (NO_PRESET[MANUAL], ch, tok, t, OBSERVING, MANUAL,
         (why or "added by hand")[:200], t), write=True)
    return {"ok": True, "chain": ch, "token": tok, "state": OBSERVING}


@safe(dict)
def link_watchlist(limit: int = 100) -> dict:
    """Mirror the live watchlist onto the radar, as its own category.

    Asked for as "link / watchlist ca's to radar directly but in a diff
    category". They are NOT swept candidates and must not be counted as
    discoveries -- the radar did not find them, the watchlist did. Their
    own `source` is what keeps the funnel's numbers honest.

    Nothing is opened, closed or re-judged here: this is a mirror, and the
    watch remains the authority on its own token.
    """
    rows = U.watches(status="open", limit=int(limit)) or []
    t, made = _now(), 0
    for w in rows:
        ch = (w.get("chain") or "").strip().lower()
        tok = norm_address(ch, w.get("token") or "")
        if not ch or not tok:
            continue
        engine.execute(
            "INSERT INTO radar_candidates(preset_id,chain,token,symbol,"
            "seen_at,mc,liquidity,holders,state,source,escalate_why,"
            "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (chain,token,preset_id) DO UPDATE SET "
            "symbol=COALESCE(excluded.symbol, radar_candidates.symbol), "
            "mc=COALESCE(excluded.mc, radar_candidates.mc), "
            "liquidity=COALESCE(excluded.liquidity, "
            "radar_candidates.liquidity), "
            "updated_at=excluded.updated_at",
            (NO_PRESET[WATCHLIST], ch, tok, w.get("symbol"), t,
             w.get("latest_mc") or w.get("first_mc"),
             w.get("current_liquidity"), w.get("holders"), OBSERVING,
             WATCHLIST, f"watched: {w.get('reason') or 'unknown'}"[:200], t),
            write=True)
        made += 1
    return {"linked": made, "looked": len(rows)}


#: Where the filter starts on a fresh install. ONE set of conditions,
#: not eleven bundles to choose between.
#:
#: MARKET CAP STARTS AT $250K AND STOPS AT $5M, asked for directly. And
#: the AGE CEILING IS GONE: it was 48 hours, which made the radar a
#: launch feed wearing a radar's name -- "I need ca's from a year old
#: too, months, weeks old too. Thats what is called dex radar". What
#: bounds the universe now is the Pump.fun + Raydium source gate, which
#: is a statement about what a token IS rather than about how recently
#: it appeared, and stacking a two-day ceiling on top of it would empty
#: the result for a reason nobody asked for.
#: NO CEILING ON MARKET CAP. Asked for in those words: "dont cap the
#: highest mc".
#:
#: A $5M ceiling is what made the 5M+ band read "0 shown of 26
#: considered" -- the band says "the band is the size question" and sets
#: the bounds aside, but every other surface still applied the ceiling,
#: so a token could be counted into a band it was then rejected from.
#: A maximum is a thing to set deliberately when hunting small caps, not
#: a thing to ship.
STARTING_FILTER = {"min_age_sec": 0, "max_age_sec": None,
                   "min_mc": 250_000, "max_mc": None,
                   "min_liquidity": 25_000}

#: What the shipped filter used to be, and the ONLY values this release
#: is allowed to move. See `adopt_new_defaults`.
_PREVIOUS_SHIPPED = {"max_age_sec": 48 * 3600, "min_mc": 50_000}


def ensure_defaults() -> int:
    """Create the radar's filter, once, and clear the shipped examples.

    THE ELEVEN EXAMPLES ARE GONE AND THAT IS THE FIX. Reported with
    three screenshots of the same panel: clicking "New coins" set market
    cap 50k-5M, "Microcap" set a 500k ceiling, "Dev still in" set
    liquidity 15,000 and age 12 -- "why I need a different shit for diff
    presets."

    Because they were never really presets. Nine of the eleven were the
    same four controls at arbitrary different numbers, and two of them
    -- "Dev is out" and "Dev still in" -- were the Dev sold dropdown
    wearing a chip, which is the redundancy the earlier report named
    exactly ("some of them are just yes or no"). A row of them across
    the top makes choosing one look required, and clicking between them
    throws away whatever you had set.

    So the radar ships with ONE filter and no examples. A preset is
    something you save after setting the controls, and until you save
    one there are none.
    """
    made = 0
    have = {p["name"] for p in presets(enabled_only=False,
                                       with_universal=True)}
    if UNIVERSAL_NAME not in have:
        put_preset(name=UNIVERSAL_NAME, **STARTING_FILTER)
        made += 1
    made += remove_example_presets()
    adopt_new_defaults()
    return made


#: Marker so the one-time adoption below cannot run twice.
_ADOPTED_KEY = "radar_defaults_250k"


@safe(0)
def adopt_new_defaults() -> int:
    """Move the LIVE filter onto the new shipped defaults, once, carefully.

    CHANGING `STARTING_FILTER` CHANGES NOTHING THAT IS ALREADY RUNNING,
    and that is the trap this exists for: `ensure_defaults` writes the
    filter only when there is none, so production -- which has had one
    for months -- would have kept a $50k floor and a 48-hour age ceiling
    while the source said $250k and no ceiling. Code existing is not
    behaviour changing, and a default nobody adopts is a comment.

    IT ONLY MOVES A VALUE NOBODY CHOSE. The rule is
    `remove_example_presets`' rule: a bound still holding exactly what
    the product shipped is one nobody has touched, and a bound holding
    anything else is now somebody's decision and is left alone. So an
    operator who deliberately set $50k keeps $50k; an operator who never
    opened the panel gets the new floor.

    Runs once, by a `schema_meta` marker, because the second run would
    see the operator's own $250k as "still the shipped value" after they
    had changed it to something else and back.
    """
    from data import engine as _e
    if _e.scalar("SELECT value FROM schema_meta WHERE key=?",
                 (_ADOPTED_KEY,), default=None):
        return 0
    moved = 0
    row = next((p for p in presets(enabled_only=False, with_universal=True)
                if p.get("name") == UNIVERSAL_NAME), None)
    if row:
        change = {}
        for field, was in _PREVIOUS_SHIPPED.items():
            now = row.get(field)
            # `==` on the stored number, not a range test: this asks "is
            # this still the shipped value", which is a question with one
            # right answer.
            if (now is None and was is None) or (
                    now is not None and float(now) == float(was)):
                change[field] = STARTING_FILTER.get(field)
        if change:
            put_preset(name=UNIVERSAL_NAME, **{**filter_bounds(row), **change})
            moved = len(change)
    _e.execute("INSERT INTO schema_meta(key, value) VALUES(?,?) "
               "ON CONFLICT (key) DO UPDATE SET value=excluded.value",
               (_ADOPTED_KEY, str(moved)), write=True)
    moved += drop_age_ceiling()
    return moved


#: Its own marker, because it is its own decision.
_AGE_CLEARED_KEY = "radar_age_ceiling_cleared"


@safe(0)
def drop_age_ceiling() -> int:
    """Remove the live filter's age AND market-cap ceilings, once.

    Both were asked for in the same breath and for the same reason: a
    radar that refuses a token for being old, or for being large, is
    answering a question nobody asked it.

    DELIBERATELY NOT "only if it still matches what shipped", which is
    the rule `adopt_new_defaults` above follows and the right one for a
    default nobody has spoken about. This one was spoken about, twice:
    "I need ca's from a year old too, months, weeks old too", and then,
    about a $5M band showing 26 tokens considered and none shown, "it
    doesn't have to be 1 year static, it can be 2-3 years old too".

    A 48-hour ceiling on a radar whose universe reaches back three years
    rejects every mature token before any other condition is read -- 26
    considered, 0 shown, with the reason buried behind a link. That is
    not a preference to preserve; it is the bug being reported.

    Still ONCE, by its own marker: somebody who sets an age ceiling
    tomorrow has made a choice, and this must never reach back and undo
    it. And `min_age_sec` is untouched -- "nothing newer than an hour"
    is a real thing to want and is not what was complained about.
    """
    from data import engine as _e
    if _e.scalar("SELECT value FROM schema_meta WHERE key=?",
                 (_AGE_CLEARED_KEY,), default=None):
        return 0
    cleared = 0
    row = next((p for p in presets(enabled_only=False, with_universal=True)
                if p.get("name") == UNIVERSAL_NAME), None)
    if row and (row.get("max_age_sec") is not None
                or row.get("max_mc") is not None):
        put_preset(name=UNIVERSAL_NAME,
                   **{**filter_bounds(row),
                      "max_age_sec": None, "max_mc": None})
        cleared = 1
    _e.execute("INSERT INTO schema_meta(key, value) VALUES(?,?) "
               "ON CONFLICT (key) DO UPDATE SET value=excluded.value",
               (_AGE_CLEARED_KEY, str(cleared)), write=True)
    return cleared


@safe(0)
def remove_example_presets() -> int:
    """Drop the shipped examples -- but ONLY the untouched ones.

    A row still carrying its shipped definition exactly is one nobody
    has edited, so removing it loses nothing somebody chose. One that
    differs by a single bound is now that person's preset and stays,
    whatever it is called: this clears clutter the product put there
    and never somebody's own work.
    """
    gone = 0
    by_name = {p["name"]: p for p in presets(enabled_only=False)}
    for shipped in EXAMPLE_PRESETS:
        row = by_name.get(shipped["name"])
        if not row:
            continue
        mine = {k: v for k, v in shipped.items() if k != "name"}
        if filter_bounds(row) != mine:
            continue                      # edited; it belongs to them now
        delete_preset(int(row["id"]))
        gone += 1
    return gone


#: Bounds whose value can be negative, so a zero on them is a real
#: threshold rather than "no bound".
SIGNED_BOUNDS = ("min_change_24h", "max_change_24h")


#: Every bound `passes` answers, as (bound key, row field, test,
#: reason). AT MODULE SCOPE because two things read it now: the check
#: itself, and `unanswerable_bounds`, which has to know which FIELD a
#: bound rests on to tell whether this universe can answer it at all.
#: A second copy of this mapping is the drift this file warns about
#: three times over.
_CHECKS = (
    ("min_age_sec", "age_sec", lambda a, b: a >= b, "too new"),
    ("max_age_sec", "age_sec", lambda a, b: a <= b, "too old"),
    ("min_mc", "mc", lambda a, b: a >= b, "market cap below floor"),
    ("max_mc", "mc", lambda a, b: a <= b, "market cap above ceiling"),
    ("min_liquidity", "liquidity", lambda a, b: a >= b, "thin liquidity"),
    ("max_liquidity", "liquidity", lambda a, b: a <= b, "too deep"),
    ("min_holders", "holders", lambda a, b: a >= b, "too few holders"),
    ("max_holders", "holders", lambda a, b: a <= b, "too many holders"),
    ("min_volume", "volume_24h", lambda a, b: a >= b, "quiet"),
    ("max_volume", "volume_24h", lambda a, b: a <= b, "too much volume"),
    # SIGNED PERCENT, so `a >= b` is the right comparison in both
    # directions: -40 as a floor means "down no more than 40%".
    ("min_change_24h", "change_24h", lambda a, b: a >= b, "falling"),
    ("max_change_24h", "change_24h", lambda a, b: a <= b, "already run"),
    # ACTIVITY, all from our own `trades`.
    ("min_tx", "tx", lambda a, b: a >= b, "too few trades"),
    ("max_tx", "tx", lambda a, b: a <= b, "too busy"),
    ("min_buys", "buys", lambda a, b: a >= b, "too few buys"),
    ("max_buys", "buys", lambda a, b: a <= b, "too many buys"),
    ("min_sells", "sells", lambda a, b: a >= b, "too few sells"),
    ("max_sells", "sells", lambda a, b: a <= b, "too many sells"),
    ("min_buy_ratio", "buy_ratio", lambda a, b: a >= b,
     "too many sellers for the buyers"),
    ("min_unique_buyers", "unique_buyers", lambda a, b: a >= b,
     "too few separate buyers"),
    ("max_unique_buyers", "unique_buyers", lambda a, b: a <= b,
     "too many separate buyers"),
    ("min_tracked_buyers", "tracked_buyers", lambda a, b: a >= b,
     "no wallet we track has bought it"),
    ("max_dev_pct", "dev_pct", lambda a, b: a <= b,
     "the dev still holds too much"),
    ("min_dev_pct", "dev_pct", lambda a, b: a >= b,
     "the dev holds too little"),
)


def bound_labels() -> dict:
    """Every bound key as a HUMAN name, for the screen.

    The page was printing `max_dev_pct, min_dev_pct, min_holders` at
    somebody -- database column names, in a sentence offering to turn
    them off. Built from the lists that already name these things, so
    there is no third place to keep the words.
    """
    out: dict = {}
    for g in FILTER_GROUPS:
        for b in g["bounds"]:
            for side in ("min", "max"):
                key = b.get(side)
                if not key:
                    continue
                label = str(b.get("label") or key)
                both = b.get("min") and b.get("max")
                out[key] = (f"{'min' if side == 'min' else 'max'} "
                            f"{label.lower()}") if both else label.lower()
    for t in CONTROL_TABS:
        for c in t["controls"]:
            for key in (c.get("bound"), c.get("min"), c.get("max")):
                if key and key not in out:
                    out[key] = str(c.get("label") or key).lower()
    return out


#: The conditions that are NOT numeric bounds, and the field each one
#: needs before it can be judged. `dex` was added here after a Launchpad
#: chip rejected every row with nothing able to say "set aside"; these
#: are its siblings, each of which can mute the radar the same way --
#: `passes` rejects an unknown `dev_sold` and an unread `socials_at` on
#: purpose, because unknown is not a pass.
#:
#: `hide_risky` is NOT one of them. An unvalidated token is not hidden,
#: so that condition cannot reject a row for a reading it lacks.
_ANSWERS = (("dex", "dex"), ("dev_sold", "dev_sold"),
            ("dex_paid", "dex_paid"),
            ("has_twitter", "socials_at"), ("has_telegram", "socials_at"),
            ("has_website", "socials_at"))

#: Every field as the thing it IS, in the words the screen uses. The
#: warning built to stop database column names reaching the owner was
#: printing `dev_pct`, `buys` and `sells` at them -- and blaming the
#: launch feed for three fields the feed never carries, because they are
#: computed here from our own trades and token records.
_FIELD_WORDS = {
    "mc": "a market cap", "liquidity": "a liquidity reading",
    "age_sec": "an age", "holders": "a holder count",
    "volume_24h": "a day's volume", "change_24h": "a day's move",
    "tx": "a trade count", "buys": "a buy count", "sells": "a sell count",
    "buy_ratio": "a buy-to-sell split",
    "unique_buyers": "a count of separate buyers",
    "tracked_buyers": "a count of tracked wallets buying",
    "dev_pct": "the deployer's share", "dev_sold": "the deployer's trades",
    "dex": "a venue", "socials_at": "a reading of its links",
    "dex_paid": "a reading of the DexScreener paid feed",
    "risk_level": "a risk verdict",
}


def field_words(field: str) -> str:
    """What a field IS, for a sentence. Never the column name."""
    return _FIELD_WORDS.get(field) or str(field).replace("_", " ")


def effective_bounds(row: dict | None) -> dict:
    """The conditions `passes()` ACTUALLY applies.

    `filter_bounds` keeps every value that is not None, which is right
    for an editor -- the box holds a zero and the operator should see it
    -- and wrong for anything that COUNTS or EXPLAINS conditions.
    `passes` skips a `min_` floor of zero, because "at least 0 buys" is
    true of every token that has ever existed, and treats a falsy
    `hide_risky` or an empty venue as "do not care".

    Both mattered on one card. It printed "3 conditions" over a filter
    constraining nothing, and then listed "min buys -- no launch in the
    feed carries buys" as a condition that could not match, when
    `passes` never consulted it. A zero floor cannot fail; saying it
    failed sends somebody looking for a feed that does not exist.

    TRI-STATES ARE NOT DROPPED. `dev_sold` 0 means "only tokens the dev
    still holds" and `has_twitter` 0 means "only tokens with no X" --
    falsy, and both real questions.
    """
    out: dict = {}
    for k, v in (row or {}).items():
        if v is None or k in _NOT_A_BOUND:
            continue
        if k.startswith("min_") and k not in SIGNED_BOUNDS:
            try:
                if float(v) == 0:
                    continue
            except (TypeError, ValueError):
                pass
        if k in ("hide_risky", "dex", "chain", "token_type") and not v:
            continue
        out[k] = v
    return out


def unanswerable_bounds(bounds: dict, rows: list[dict]) -> dict:
    """The bounds set here that NO row in this universe can answer.

    A condition on a field every row is missing rejects every row --
    correctly, because unknown is not zero -- and so one of them zeroes
    the whole board. The page has warned about that for a while and
    offered nothing to do about it, which is how a radar judging 200
    launches reports 0 qualified and reads as broken.

    Returns {bound_key: field}, so the caller can say exactly which
    conditions to set aside and run again without them. Deliberately
    NOT automatic: dropping a condition somebody set, without saying
    so, is the kind of help that makes a filter untrustworthy.
    """
    rows = rows or []
    out: dict = {}
    if not rows:
        return out
    # THE BOUNDS THAT ACTUALLY RUN. A zero floor is skipped by `passes`,
    # so it cannot reject anything -- and reporting it as a condition
    # that cannot match sent the owner looking for a feed field to blame
    # for a bound nobody was consulting. Reported as "min buys -- no
    # launch in the feed carries buys" on a filter with Buys 0.
    live = effective_bounds(bounds)
    floor = max(1, int(len(rows) * MIN_ANSWER_SHARE))
    # `dex` WAS NOT IN `_CHECKS` -- it is a string equality rather than a
    # numeric bound -- so this loop could never reach it, and a Launchpad
    # chip was the one condition that could reject every row without the
    # screen ever being able to say "set aside". Its siblings were in the
    # same blind spot: `dev_sold` and the three socials toggles each
    # reject every row for a reading the universe does not carry, and
    # each was silently muting the radar. One table now, not a special
    # case per condition.
    for key, field in ([(k, f) for k, f, _o, _w in _CHECKS] +
                       list(_ANSWERS)):
        if live.get(key) is None:
            continue
        # BARELY ANSWERABLE IS NOT ANSWERABLE. This asked whether EVERY
        # row was missing the field, so three scanned tokens among five
        # hundred launches made a holder floor look like a working
        # condition -- and it then rejected the 497 the bot has never
        # audited. Measured on the owner's own filter: 0 qualified of
        # 2,000, with nothing set aside and nothing on screen to say
        # why. A condition a fraction of a percent of the universe can
        # answer is not filtering it, it is excluding it for what we
        # have not looked at.
        if sum(1 for r in rows if r.get(field) is not None) < floor:
            out[key] = field
    return out


def passes(preset: dict, row: dict) -> tuple[bool, str]:
    """The CHEAP FILTER. Pure arithmetic over a listing row.

    Returns why it failed, not just that it did, because a preset that
    never matches anything is indistinguishable from a radar that is not
    running -- and those need completely different fixes.

    A MISSING FIELD IS NOT A PASS. If a preset sets a floor on holders and
    the listing carried no holder count, the token has not met it: unknown
    is not zero, and it is not "good enough" either.
    """
    # SOMEBODY TYPED THIS IN. `add_manual`'s own docstring has said
    # since it was written that a hand-picked token "skips the filter
    # entirely -- somebody typed it, which is a stronger reason than
    # any preset". It never reached `passes` to be skipped, because it
    # was written to a table the scanner does not read; now that it
    # does, the promise has to be kept here.
    if row.get("hand_picked"):
        return True, "added by hand"

    checks = _CHECKS
    for bound, field, ok, why in checks:
        limit = preset.get(bound)
        if limit is None:
            continue
        # A FLOOR OF ZERO IS NOT A FILTER. "At least 0 buys" is true of
        # every token that has ever existed, so it asks nothing -- and
        # the missing-field rule below then turned it into the opposite:
        # a token with no buy count on record was REJECTED by a bound it
        # could not fail. Reported as a filter with Buys 0, Sells 0 and
        # Wallets 0 qualifying nothing at all.
        #
        # SIGNED FIELDS ARE EXCEPTED, and that is the whole care here:
        # `min_change_24h` of 0 means "up or flat", which is a real
        # question, and skipping it would quietly widen the filter.
        if (bound.startswith("min_") and bound not in SIGNED_BOUNDS
                and float(limit) == 0):
            continue
        have = row.get(field)
        if have is None:
            return False, f"{why} (no {field} in the listing)"
        if not ok(float(have), float(limit)):
            return False, why
    # TRI-STATE, and the None check is the load-bearing half. `if
    # preset.get("dev_sold")` would treat "only tokens the dev still
    # holds" (0) as "do not care", which is the opposite of what it says.
    want_sold = preset.get("dev_sold")
    if want_sold is not None:
        got = row.get("dev_sold")
        if got is None:
            # UNKNOWN IS NOT A PASS and it is not a fail either -- it is a
            # reject with its reason said, exactly like a missing holder
            # count. We have not seen this deployer sell; that is not the
            # same as knowing it has not.
            return False, "the deployer's trades are not on record"
        if bool(got) is not bool(want_sold):
            return False, ("the dev has sold" if got
                           else "the dev has not sold")
    # PAID DEXSCREENER. Tri-state, and the None check is load-bearing
    # for the same reason as `dev_sold`: `if preset.get("dex_paid")`
    # would read "only tokens nobody paid for" (0) as "do not care",
    # which is the opposite of what it says.
    #
    # UNKNOWN IS NOT NO. A token we have never seen on the paid feed is
    # absent from `dex_paid`, and absent is not proof nobody paid -- the
    # feed returns the newest ninety, not the whole history. So a row
    # with no reading is refused with that said, rather than counted as
    # unpaid.
    want_paid = preset.get("dex_paid")
    if want_paid is not None:
        got = row.get("dex_paid")
        if got is None:
            return False, "the paid feed has not been read for this one"
        if bool(got) is not bool(int(want_paid)):
            return False, ("somebody paid DexScreener for this" if got
                           else "nobody has paid DexScreener for this")
    if preset.get("chain") and row.get("chain") != preset["chain"]:
        return False, "wrong chain"
    if preset.get("dex"):
        # RAW STRING EQUALITY COULD NEVER MATCH. The chip stored `pump`
        # and the launch feed stores GeckoTerminal's `pump-fun` -- or
        # `pumpswap`, the AMM those tokens graduate onto -- so the one
        # condition an operator reaches for first rejected every row it
        # existed to select. Both sides now go through the registry that
        # already knows these are one platform.
        #
        # UNKNOWN IS NOT "WRONG". A row whose venue nobody recorded has
        # not failed this condition, and saying it did is the same claim
        # the missing-field rule below refuses to make for every other
        # bound. The qualifier is what `unanswerable_bounds` and the
        # page's "set aside" sentence key off.
        have = row.get("dex")
        if have is None:
            return False, "wrong dex (no venue in the listing)"
        want_key = _venue_key(preset["dex"])
        if want_key == _LP_UNKNOWN:
            # The CONDITION cannot be met by anything, which is a fact
            # about the filter rather than about this token. Said as
            # itself, so it reads as "fix the filter" rather than as
            # eight hundred launches all failing the same check.
            return False, f"no launchpad called {preset['dex']} (no venue in the listing)"
        if _venue_key(have) != want_key:
            return False, "wrong dex"
    # RISK, from our own validator, already on the deployments row.
    # Tri-state like `dev_sold`: `if preset.get("hide_risky")` alone
    # would read "show me the risky ones" (0) as "do not care". And an
    # UNVALIDATED token is not hidden -- nobody looked is not a failure.
    if preset.get("hide_risky"):
        if str(row.get("risk_level") or "").lower() in ("high", "critical"):
            return False, "flagged risky"
    # SOCIALS, and `socials_at` is why they can be asked at all. NULL in
    # `twitter` means two incompatible things on its own -- "this token
    # has no X account" and "nobody has ever read this token" -- and a
    # filter that cannot tell them apart would answer "has none" for the
    # whole universe. The stamp settles it: unread is UNKNOWN and is
    # rejected with that said, the same way an unknown `dev_sold` is.
    for field, col, label in (("has_twitter", "twitter", "an X account"),
                              ("has_telegram", "telegram", "a Telegram"),
                              ("has_website", "website", "a website")):
        want = preset.get(field)
        if want is None:
            continue
        if not row.get("socials_at"):
            return False, "its links have not been read yet"
        got = bool((row.get(col) or "").strip())
        if got is not bool(int(want)):
            return False, (f"it has {label}" if got
                           else f"it has no {label}")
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
    # EVERY ADMITTED ROW, up to a sane ceiling. This stopped at PER_PASS
    # (200) -- the size of ONE source's page -- over a universe of four
    # sources, and the rows cut were the last-merged ones: the top/trending
    # pools and the paid feed, which carry the freshest numbers. Measured on
    # production: 242 admitted, 200 judged. `passes` is arithmetic and the
    # gate already bounds the set.
    for row in (rows or [])[:SWEEP_MAX]:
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
            # THE FIRST SIGHTING'S LIQUIDITY IS KEPT. It is the baseline
            # "liquidity grew 1.75x since it was first seen" measures
            # against, and overwriting it on every re-match made that
            # "since the last pass, ten minutes ago".
            "liquidity=COALESCE(radar_candidates.liquidity, "
            "excluded.liquidity), "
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
def candidates(state: str = SEEN, limit: int = 100,
               source: str | None = None) -> list[dict]:
    """Candidates in one state, optionally of one KIND.

    Source is a filter rather than a separate table because it is the
    same object either way -- a token the funnel is holding. What differs
    is the claim being made about it, and the page has to be able to say
    which: a token a preset found is a discovery, a token somebody typed
    in is not, and counting the second as the first would flatter the
    radar with work it did not do.
    """
    sql = "SELECT * FROM radar_candidates WHERE state=?"
    args: list = [state]
    if source:
        sql += " AND source=?"
        args.append(source)
    return engine.query(sql + " ORDER BY seen_at DESC LIMIT ?",
                        (*args, limit)) or []


@safe(dict)
def funnel_counts() -> dict:
    """The funnel in four numbers. ONE place, counting TOKENS not rows.

    `len(candidates(state, limit=500))` is what the /dexradar card
    counted with, which is a CAP wearing a total's clothes: at five
    hundred candidates it would have printed 500 forever, and the
    escalated line was capped at fifty.

    AND A TOKEN CAN HOLD MORE THAN ONE CANDIDATE ROW. `add_manual`
    writes `preset_id` 0 while a sweep writes the filter's own id, and
    `escalate` marks every row for the pair -- so a contract the radar
    found AND somebody typed in is two rows, and counting rows reports
    it twice. Grouped by the pair, so the parts add up to the total.

    SWEEP WINS THE TIE, because it is the stronger claim about the
    radar: if the radar also found it, the radar found it.

    AND THREE SOURCES, NOT TWO. `link_watchlist` mirrors tokens that
    were ALREADY being watched into the funnel, and folding those into
    "added by hand" captioned twelve pre-existing watches as twelve
    things somebody typed in -- under a heading whose own rows then read
    "already on the watchlist".

    "CONSIDERING" IS WHAT THE RADAR IS CONSIDERING. A hand-added
    contract skips `passes` entirely, by design, so counting it here
    said the radar was weighing something it never looked at.
    """
    out = {"considering": 0, "waiting": 0, "promoted": 0,
           "found": 0, "by_hand": 0, "relinked": 0}
    key = {(ESCALATED, SWEEP): "found", (ESCALATED, MANUAL): "by_hand",
           (ESCALATED, WATCHLIST): "relinked"}
    for r in engine.query(
            "SELECT state, src, COUNT(*) AS n FROM ("
            " SELECT state, chain, token,"
            " CASE WHEN MAX(CASE WHEN source=? THEN 1 ELSE 0 END)=1 THEN ?"
            " WHEN MAX(CASE WHEN source=? THEN 1 ELSE 0 END)=1 THEN ?"
            " ELSE ? END AS src"
            " FROM radar_candidates WHERE state IN (?,?,?)"
            " GROUP BY state, chain, token) x GROUP BY state, src",
            (SWEEP, SWEEP, MANUAL, MANUAL, WATCHLIST,
             SEEN, OBSERVING, ESCALATED)) or []:
        n = int(r["n"] or 0)
        if r["state"] == ESCALATED:
            out["promoted"] += n
            out[key[(ESCALATED, r["src"])]] += n
        elif r["src"] == SWEEP:
            out["considering"] += n
        else:
            out["waiting"] += n
    return out


@safe(list)
def recent_escalated(limit: int = 5,
                     sources: tuple | None = None) -> list[dict]:
    """The last candidates to earn a watch, newest PROMOTED first.

    Three things the /dexradar card could not do while it read
    `candidates(ESCALATED)` directly.

    It ordered by `seen_at`, so "Latest" meant most recently DISCOVERED
    rather than most recently promoted: a candidate that sat in the
    funnel for two days before earning a watch sorted below one seen an
    hour ago that has not earned anything.

    It could not tell a discovery from a contract somebody typed in, so
    four hand-typed addresses filled the five slots and the one token
    the radar actually found was last. `source` exists on this table
    precisely so those two claims stay apart -- the column comment says
    so -- and `sources` is how a caller asks for one of them.

    And it printed `GAwhcp...9S9H` at somebody when the symbol was in
    `tokens` all along: `add_manual` writes no symbol, because nobody
    types one, so the JOIN `_hand_picked` already does is the only way
    the name reaches the card.
    """
    where = ["c.state = ?"]
    args: list = [ESCALATED]
    if sources:
        where.append("c.source IN (%s)" % ",".join("?" for _ in sources))
        args += list(sources)
    return engine.query(
        "SELECT c.chain, c.token, c.source, c.escalate_why, c.escalated_at, "
        "c.seen_at, COALESCE(c.symbol, t.symbol) AS symbol "
        "FROM radar_candidates c "
        "LEFT JOIN tokens t ON t.chain=c.chain AND t.address=c.token "
        "WHERE " + " AND ".join(where) +
        " ORDER BY COALESCE(c.escalated_at, c.seen_at) DESC LIMIT ?",
        (*args, int(limit))) or []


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
    # THE SWEEP'S ROW FIRST, where the token has both. `escalate` reads
    # one row to carry its market reading onto the watch, and `LIMIT 1`
    # with no order took whichever the engine handed back -- which for a
    # contract typed in and then found by a sweep was usually the typed
    # one, carrying no mc, no liquidity and no symbol.
    row = engine.one(
        "SELECT * FROM radar_candidates WHERE chain=? AND token=? "
        "ORDER BY CASE WHEN source=? THEN 0 ELSE 1 END LIMIT 1",
        (ch, tok, SWEEP))
    # WHO FOUND IT, RECORDED AS WHO FOUND IT. Every escalation stamped
    # RADAR_DISCOVERY, so a contract the owner typed into the radar box
    # became a watch the engine claimed to have discovered -- the same
    # borrowed credit the /dexradar card was printing, one table down.
    # The first reason wins in `open_watch`, so this only ever names the
    # watch this call actually opens.
    wid = U.open_watch(
        ch, tok,
        reason=(U.MANUAL_WATCH if (row or {}).get("source") in
                (MANUAL, WATCHLIST) else U.RADAR_DISCOVERY),
        # THE NAME WE ALREADY HAVE. `add_manual` stores no symbol --
        # nobody types one -- so a hand-added contract opened a watch
        # with a NULL symbol and every list of it thereafter printed a
        # cut-up address. `tokens` usually holds the name already.
        symbol=((row or {}).get("symbol")
                or engine.scalar("SELECT symbol AS n FROM tokens "
                                 "WHERE chain=? AND address=?", (ch, tok))),
        mc=(row or {}).get("mc"), liquidity=(row or {}).get("liquidity"),
        holders=(row or {}).get("holders"), dex=(row or {}).get("dex"),
        token_age_sec=(row or {}).get("age_sec"))
    # NO WATCH, NO PROMOTION. This marked the candidate ESCALATED even
    # when `open_watch` refused it -- an address `norm_address` could
    # not read, or a write that failed -- so "Promoted to a watch — N"
    # counted tokens /watchlist could not show. If a card claims a
    # watch, the store has to be able to produce it.
    if not wid:
        return None
    engine.execute(
        "UPDATE radar_candidates SET state=?, escalated_at=?, escalate_why=?,"
        " updated_at=? WHERE chain=? AND token=?",
        (ESCALATED, _now(), (why or "")[:200], _now(), ch, tok), write=True)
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

def from_deployments(since_hours: int = UNIVERSE_DAYS * 24,
                     limit: int = PER_PASS,
                     chain: str | None = None,
                     include_watched: bool = False,
                     cursor: dict | None = None,
                     page_out: dict | None = None) -> list[dict]:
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
    # BOTH OF THESE ARE IN THE SQL, AND THAT IS THE WHOLE FIX. They
    # used to run in Python on the rows LIMIT had already chosen, which
    # made the universe "the newest 200 detected, minus whichever of
    # those 200 fall under $100k or sit on a chain that is switched
    # off" -- often a handful, out of a table holding 820,000 rows. The
    # page then reported "judged 17 launches, 0 qualified" and read as
    # a quiet market while thousands of qualifying pools in the same
    # window had never been read. Reported as "it should have a lot
    # more ca's being on radar, but it shows very less".
    #
    # A FILTER APPLIED AFTER `LIMIT` DOES NOT FILTER THE UNIVERSE, IT
    # FILTERS THE PAGE. The same trap as a paginated list counting its
    # own visible rows, one layer down.
    #
    # A chain switched off is still filtered at the universe rather
    # than inside `passes`: a preset bound is a reason a TOKEN did not
    # match and belongs in the why-counts, while a chain being off is a
    # reason nothing on it was ever looked at, and reporting that
    # per-token would bury the switch in the noise.
    page = DEPLOY.recent_page(
        since=int(_now() - since_hours * 3600),
        chain=chain, excluded=False, limit=limit,
        chains=sorted(enabled_chains()),
        # THE UNIVERSE ASKS ONE QUESTION: IS THERE ANYTHING TO BUY.
        #
        # It used to ask what the token was worth AT BIRTH, against a
        # constant. Two things were wrong with that and the second is
        # the worse one. `fdv_usd` is frozen at detection, and on Solana
        # detection is the bonding curve -- 1 new pool in 60 is over
        # $100k there, median $3,921. And `MIN_MC_USD` is a MODULE
        # CONSTANT, not the operator's `min_mc`, so a filter set to
        # $10,000 was still being served a universe gated at $100,000
        # and nobody could see why. Reported with a contract that
        # "qualifies everything, but not on radar": 18 days old, $14k
        # liquidity, $101k daily volume, never read, because of what it
        # had been worth on the day it was born.
        #
        # The market-cap decision now belongs to `passes` alone, which
        # judges the CURRENT reading against the operator's own bound.
        # One function decides one fact.
        min_fdv=MIN_MC_USD,
        min_liq=UNIVERSE_MIN_LIQ_USD,
        # And STALE is a verdict about the feed's timing, not about the
        # token; without this the thirty-day window held two hours.
        allow_excluded=DEPLOY.SOFT_EXCLUSIONS,
        before_ts=(cursor or {}).get("before_ts"),
        before_id=(cursor or {}).get("before_id")) or {}
    rows = page.get("rows") or []
    # THE SOURCE GATE, AND IT RUNS BEFORE EVERY OTHER TEST. A filter
    # answers "is this token interesting"; this answers "is this token
    # ours to look at", and the second question is asked first and
    # separately. The production universe is Pump.fun origin AND Raydium
    # presence, both established, with unknown refused -- a radar that
    # admitted what it could not attribute would be the generic Solana
    # screener this one is explicitly not.
    #
    # IN THE BACKEND, not the page. A frontend that hides rows the API
    # still returns is a cosmetic gate: the watch pipeline would keep
    # opening watches on tokens the operator was never shown, which is
    # the half that actually costs money.
    # The CURRENT trading venue, attached before the gate runs, because
    # the gate's Raydium half is a question about where a token trades
    # today and the deployment row only knows where it was born.
    # Attached once, over the ASSEMBLED universe, by `_apply_pools` below.
    # NOT GATED HERE. The gate runs ONCE, over the fully assembled
    # universe at the foot of this function, because `deployments` is
    # only one of four sources feeding it -- the top/trending pools, the
    # paid feed and hand-picked rows all merge in later, and a gate
    # applied to the first source only is a gate three sources walk
    # around. That is the "two places deciding one fact" trap with the
    # fact being "is this token ours to look at", and it was live for
    # exactly one release.
    gate = {}
    if page_out is not None:
        page_out["next"] = page.get("next")
        page_out["total"] = page.get("total")
        # Carried out so the dashboard can say "4,812 seen, 23 admitted,
        # 4,601 not Pump.fun". This gate drops almost everything by
        # design, and an unexplained 99% drop is indistinguishable from a
        # broken feed -- which this radar has been mistaken for once.
        page_out["source_gate"] = gate
    holders = _holder_counts(rows)
    priced = _latest_mc(rows)
    dumped = _dev_sold(rows)
    acts = _activity(rows)
    devpct = _dev_holding(rows)
    now = _now()
    out = []
    for r in rows:
        born = r.get("deployed_at") or r.get("detected_at")
        key = ((r.get("chain") or ""), (r.get("token") or ""))
        out.append({
            "chain": r.get("chain"),
            "token": r.get("token"),
            "symbol": r.get("symbol"),
            # THE GATE'S VERDICT TRAVELS WITH THE ROW. It is set on the
            # raw row before shaping, and a shape that dropped it would
            # leave the page unable to say "Pump.fun origin verified,
            # Raydium presence verified" beside a token -- which is the
            # half of §18 that turns a list into an explanation.
            "source_gate": r.get("source_gate"),
            # THE GATE READS THESE, so the shape has to carry them. It
            # runs over the ASSEMBLED universe -- after four sources have
            # merged -- which means it judges these dicts rather than the
            # raw table rows, and a shape that dropped the attribution
            # columns refused a correctly attributed token for having no
            # origin. Caught by a row whose raw form passed the gate and
            # whose shaped form did not.
            "venue": r.get("venue"),
            "pool_venue": r.get("pool_venue"),
            "protocol": r.get("protocol"),
            "protocol_confidence": r.get("protocol_confidence"),
            "launchpad_label": r.get("launchpad_label"),
            # FDV is what this table carries. It is not the same number as
            # a market cap and is labelled `mc` here only because that is
            # the bound's name; a preset set on one is being applied to the
            # other, and that is worth knowing before trusting a threshold.
            #
            # THE NEWEST READING WINS, AND THE BIRTH PRICE IS KEPT BESIDE
            # IT. `fdv_usd` is frozen at detection, so a $100k floor
            # judged every Solana launch on what it was worth on a bonding
            # curve -- which is the point of the whole funnel missed by
            # one column. The snapshot is one batched read of rows this
            # bot already wrote, so it still costs no provider call, and
            # `birth_fdv` travels unchanged because `learning/` needs the
            # value that was true AT THE TIME and a re-price would make
            # every stored example a lie.
            # The LAUNCH's numbers. `_apply_pools` replaces them with the
            # pool's today wherever a fresh reading exists.
            "mc": priced.get(key, r.get("fdv_usd")),
            "birth_fdv": r.get("fdv_usd"),
            "mc_is_fresh": key in priced,
            "liquidity": r.get("liq_usd"),
            "market_at": None,
            "holders": holders.get(key),
            # FREE after all, and for a year it was not. Both of these ride
            # in the SAME GeckoTerminal new_pools row that gives the table
            # its fdv and liquidity -- `deploy_feed._shape` was dropping
            # them on the floor, so the bound could only ever answer
            # "quiet (no volume_24h in the listing)" and the status doc
            # had price change filed under "needs a provider call per
            # token". It needs no call at all. NULL on rows written before
            # `.260`, which `passes` reports as unknown rather than zero.
            "volume_24h": r.get("vol24h_usd"),
            "change_24h": r.get("change24h_pct"),
            "dev_sold": dumped.get(key),
            "dev_pct": devpct.get(key),
            **(acts.get(key) or {}),
            "age_sec": max(0, now - int(born)) if born else None,
            # THE VENUE, NOT THE INGESTION CHANNEL. This read `source`
            # as its fallback, and `source` is how the row ARRIVED --
            # "geckoterminal/new_pools" or "rpc_first_mint". So every
            # unenriched pool row carried the literal string
            # "geckoterminal/new_pools" as its dex, which cannot equal
            # "pump", "raydium" or any other Launchpad chip, and
            # selecting one rejected the whole feed as "wrong dex".
            #
            # The real venue has been on the row all along:
            # `deploy_feed` reads `relationships.dex.data.id` off every
            # pool (services/deploy_feed.py:213) and `record_deployment`
            # stores it in the `venue` column (data/deploy_store.py:405).
            # Nothing ever read it back. `factory` stays as the fallback
            # because enrichment resolves it for EVM rows the pool feed
            # never saw.
            "dex": r.get("venue") or r.get("factory"),
            "risk_level": r.get("risk_level"),
            # `socials_at` travels with them and is not decoration: it is
            # the only thing separating "has no Telegram" from "nobody
            # has read this token", and `passes` refuses the second
            # rather than answering it as the first.
            "website": r.get("website"),
            "twitter": r.get("twitter"),
            "telegram": r.get("telegram"),
            "socials_at": r.get("socials_at"),
        })
    # AND EVERY TOKEN BEING WATCHED, judged like any other. Asked for
    # directly: "the meaning of this refresh button is to see all ca's
    # being watched in radar, if they are still valid and under the
    # presets."
    #
    # They were not judged at all before: a watch outlives the window
    # and most of them sit outside it, so they never entered the
    # universe and the page could only say "not judged". They carry
    # their own market cap, liquidity, holders and age -- the sweep has
    # been writing those all along -- which is enough for `passes` to
    # give a real verdict.
    #
    # NOT hand-picked: these get judged, not waved through. "Is it
    # still under the presets" is the question, and a token that
    # answers "no" is the useful answer.
    # OFF FOR THE SWEEP, ON FOR THE PAGE. `run_once` opens candidates
    # from whatever this returns, and a watched token appearing in its
    # universe would have it discovering tokens it is already watching
    # -- a second reason on a token that has a better one, which is the
    # thing `sweep` already guards against one layer up. The dashboard
    # asked the opposite question ("are the watched ones still under
    # the presets"), so it asks for them explicitly.
    try:
        from services import watch_service as _ws
        for w in ((_ws.everything(chain=chain) or {}).get("watches") or []
                  if include_watched else []):
            ch = (w.get("chain") or "").lower()
            tok = w.get("mint") or w.get("token")
            if not tok or (chain and ch != chain):
                continue
            if any(r["chain"] == ch and r["token"] == tok for r in out):
                continue
            out.append({
                "chain": ch, "token": tok, "symbol": w.get("symbol"),
                "mc": w.get("latest_mc"), "liquidity": w.get("liquidity"),
                "volume_24h": None, "holders": w.get("holders"),
                "age_sec": w.get("token_age_sec"),
                "dex": None, "risk_level": None,
                "dev_sold": None, "dev_pct": None, "change_24h": None,
                "website": None, "twitter": None, "telegram": None,
                "socials_at": None,
                "watched": True, "watch_source": w.get("source"),
            })
    except Exception as e:                                   # noqa: BLE001
        print("[radar] watched rows unavailable",
              type(e).__name__, str(e)[:90])

    # TOKENS SOMEBODY TYPED IN, on the end of the universe. They bypass
    # the $100k floor and the window deliberately: those exist to keep
    # the SWEEP cheap and honest, and neither is a reason to hide a
    # contract the operator asked for by name. Deduped by (chain,
    # token), so a hand-picked token the feed also caught keeps the
    # feed's richer row and simply gains the flag.
    # WHO PAID. One batched read of our own table, so the flag costs
    # nothing per row -- the same shape as holders and dev holdings.
    out = _mark_paid(out)
    # AND WHAT IS ACTUALLY BEING TRADED ON THE DEX.
    #
    # The launch feed can only hold what it caught ARRIVING, and it
    # catches a fraction: `new_pools` covers about thirty seconds of
    # Solana per page against fifty-five thousand a day, and a pool
    # missed in a gap never reappears there. So a contract with $233k of
    # FDV, $22k of liquidity and $149k of daily volume was simply absent
    # -- "this should be up there but its not and countless ca's like
    # this". These come from top-by-volume and trending instead, where
    # one page spans hours to three years, and they arrive priced.
    # SOLANA ONLY WHILE THE GATE IS ON: it refuses every other chain, and
    # those rows were taking ~200 of the 600 slots each pass.
    only = chain or ("solana" if _gate.strict() else None)
    # One set, not one per row: this rebuilt the whole universe's keys for
    # each of 600 pool rows on a page the browser polls every 90 seconds.
    seen = {(r["chain"], r["token"]) for r in out}
    for dr in _dex_rows(chain=only) or []:
        key = (dr["chain"], dr["token"])
        if key in seen:
            continue
        seen.add(key)
        out.append(dr)
    # AND THE PAID TOKENS THE LAUNCH FEED NEVER CAUGHT. This is the half
    # of "the main objective is to watch dex" that widening a window
    # cannot give: a token whose pool predates our feed, or that opened
    # on a venue it never watched, is invisible to `deployments` however
    # far back it reaches. It is here because somebody spent money on
    # it, which is a reason of its own.
    #
    # They carry what the paid feed knows and NULL where it knows
    # nothing, like every other row: `passes` then refuses a bound they
    # cannot answer rather than guessing a market cap for them.
    for pr in _paid_rows(chain=only) or []:
        if (pr["chain"], pr["token"]) in seen:
            continue
        seen.add((pr["chain"], pr["token"]))
        out.append(pr)
    # ENRICH EVERY SOURCE, NOT JUST THE LAUNCH FEED. These reads were
    # written when `deployments` was the whole universe; two sources
    # later it is not, and every row from them was arriving blank.
    _fill_from_our_own_tables(out)
    # AND TODAY'S POOL, for every source -- the paid feed's rows carried no
    # venue at all, so the gate refused every one "no pool on record".
    _apply_pools(out)
    # THE SOURCE GATE, ONCE, OVER EVERY DISCOVERED SOURCE.
    #
    # Here rather than at the deployments read because three more
    # sources merge in above it, and a gate on one of four is not a gate.
    # It runs before `_hand_picked` for the reason §6 gives in its own
    # flow: that flow starts at DISCOVERY, and a contract somebody TYPED
    # IN is not a discovery -- refusing to show a token you explicitly
    # asked for would be the rule eating the product.
    if _gate.strict():
        have = {(r.get("chain"), r.get("token")) for r in out}
        for extra in from_raydium_pools(limit=limit, chain=chain):
            if (extra.get("chain"), extra.get("token")) not in have:
                have.add((extra.get("chain"), extra.get("token")))
                out.append(extra)
        # A Pump.fun mint with NO pool on record, whatever found it, is
        # asked about too. Queued before the admitted coins below, so
        # those -- the ones the filter is about to judge -- go first.
        _want_refresh([r for r in out
                       if not (r.get("pool_venue") or r.get("dex")
                               or r.get("venue"))
                       and str(r.get("token") or "").endswith(
                           _gate.PUMP_MINT_SUFFIX)])
        out, gate = _gate.filter_rows(out)
        if page_out is not None:
            page_out["source_gate"] = gate
        # The coins the filter is about to judge, so the venue pass reads
        # THEIR pools before anything else's.
        _want_refresh(out)
    seen = {(r["chain"], r["token"]) for r in out}
    for h in _hand_picked(chain=chain) or []:
        key = (h["chain"], h["token"])
        if key in seen:
            for r in out:
                if (r["chain"], r["token"]) == key:
                    r["hand_picked"] = True
                    r["why_here"] = h["why_here"]
            continue
        out.append(h)
    return out


@safe(dict)
def remove(chain: str, token: str) -> dict:
    """Take one token off the radar. Asked for as a per-row button.

    Removes what the RADAR holds and nothing else: its candidate row,
    whichever source put it there. A token the launch feed caught is
    NOT deleted from `deployments` -- that table is the record of what
    was detected, and editing history to tidy a list is how a record
    stops being one. Such a token simply reappears in the sweep, which
    is correct: it is still a launch that happened.

    The watch is left alone too. Watching and being on the radar are
    different things (`services.md`), and silently stopping a watch
    because somebody tidied a scanner row would be the destructive
    half of a button that did not say so. The answer says whether a
    watch is still open, so the page can offer that separately.
    """
    ch = (chain or "").strip().lower()
    tok = norm_address(ch, token or "")
    if not ch or not tok:
        return {"ok": False, "why": "a chain and a contract address"}
    engine.execute("DELETE FROM radar_candidates WHERE chain=? AND token=?",
                   (ch, tok), write=True)
    swept = bool(engine.one(
        "SELECT 1 AS n FROM deployments WHERE chain=? AND token=? "
        "AND excluded IS NULL", (ch, tok)))
    return {"ok": True, "chain": ch, "token": tok,
            # HONEST ABOUT WHAT REMOVING DID NOT DO.
            "still_swept": swept,
            "still_watched": bool(U.get_watch(ch, tok)),
            "why": ("removed from the radar's own list; the launch feed "
                    "still carries it, so the sweep will judge it again"
                    if swept else "removed from the radar")}


@safe([])
def _hand_picked(chain: str | None = None, limit: int = 100) -> list[dict]:
    """Tokens somebody typed in, shaped like a universe row.

    "PUT A TOKEN ON THE RADAR" wrote to `radar_candidates` and the
    scanner reads `deployments` -- two different tables -- so a
    contract you typed into the box on the radar page could never
    appear on the radar page. Reported as "this didnt show on radar".

    NOT written into `deployments` to fix it: that table means "a
    launch the feed detected", and inventing a row there is how a
    routine mint got into the deployment record once already. They are
    unioned in at read time instead, carrying whatever market reading
    the bot already has and NULL where it has none.
    """
    where, args = ["c.source = ?"], [MANUAL]
    if chain:
        where.append("c.chain = ?")
        args.append(chain)
    rows = engine.query(
        f"SELECT c.chain, c.token, c.symbol, c.seen_at, c.escalate_why, "
        f"t.symbol AS tsym, t.name AS tname, t.holder_count "
        f"FROM radar_candidates c "
        f"LEFT JOIN tokens t ON t.chain=c.chain AND t.address=c.token "
        f"WHERE {' AND '.join(where)} "
        f"ORDER BY c.seen_at DESC LIMIT ?", (*args, int(limit))) or []
    if not rows:
        return []
    # The newest stored reading for each, if one exists. One query, and
    # it reads only rows the bot already wrote -- no provider call, the
    # rule every dashboard path here follows.
    marks = ",".join("(?,?)" for _ in rows)
    flat: list = []
    for r in rows:
        flat += [r["chain"], r["token"]]
    latest: dict = {}
    for m in (engine.query(
            f"SELECT chain, token, mcap_usd, liquidity_usd, volume24h, ts "
            f"FROM token_performance_snapshots "
            f"WHERE (chain, token) IN ({marks}) ORDER BY ts ASC",
            tuple(flat)) or []):
        latest[(m["chain"], m["token"])] = m
    now = _now()
    out = []
    for r in rows:
        m = latest.get((r["chain"], r["token"])) or {}
        out.append({
            "chain": r["chain"], "token": r["token"],
            "symbol": r.get("tsym") or r.get("symbol"),
            "name": r.get("tname"),
            "mc": m.get("mcap_usd"), "liquidity": m.get("liquidity_usd"),
            "volume_24h": m.get("volume24h"),
            "holders": r.get("holder_count"),
            # Age from when it was PUT here. The deployment time is not
            # known for a token the feed never caught, and guessing one
            # would date it from an event that did not happen.
            "age_sec": max(0, now - int(r["seen_at"] or now)),
            "dex": None, "risk_level": None,
            "dev_sold": None, "dev_pct": None, "change_24h": None,
            "website": None, "twitter": None, "telegram": None,
            "socials_at": None,
            # The flag every reader downstream keys off.
            "hand_picked": True,
            "why_here": r.get("escalate_why") or "added by hand",
        })
    return out


def _names(rows: list[dict]) -> dict:
    """Symbols for a batch, from `tokens`. One indexed read."""
    pairs = [(r.get("chain"), r.get("token")) for r in rows
             if r.get("chain") and r.get("token")]
    if not pairs:
        return {}
    out = {}
    for batch in _chunks(pairs):
        clause, args = _pairs(("chain", "address"), batch)
        for g in engine.query(
                f"SELECT chain, address, symbol FROM tokens "
                f"WHERE symbol IS NOT NULL AND ({clause})", args) or []:
            out[(g["chain"], g["address"])] = g["symbol"]
    return out


def _fill_from_our_own_tables(rows: list) -> None:
    """Fill what this bot already knows, for every row whatever found it.

    A token from the traded-pools feed and a token from the launch feed
    are the same token to `tokens`, `trades` and `positions`. Only the
    launch feed's rows were ever enriched, because that was the whole
    universe when these reads were written -- so two sources later a
    measured sweep of 178 real tokens had holders, tx, buys, sells,
    buy_ratio, unique_buyers, tracked_buyers, dev_pct and dev_sold empty
    on EVERY one of them. Not because the data was missing: because
    nothing had looked. Reported as "see every empty space".

    ANYTHING ALREADY SET IS KEPT. The pool payload carries real buy and
    sell counts for the last day; our own `trades` carries what WE saw,
    which is a smaller number about a different thing. First to fill a
    field wins, rather than last.

    Still one batched read each, now over the whole list: the cost is
    the number of QUERIES, which has not changed.
    """
    if not rows:
        return
    holders = _holder_counts(rows)
    acts = _activity(rows)
    devpct = _dev_holding(rows)
    dumped = _dev_sold(rows)
    names = _names(rows)
    for r in rows:
        key = ((r.get("chain") or ""), (r.get("token") or ""))
        # A NAME, NOT AN ADDRESS. The paid feed carries no symbol -- it
        # reports who spent, not what the token is called -- so every one
        # of its rows showed a cut-up contract address in the column
        # headed TOKEN while `tokens` held the name all along.
        if not r.get("symbol"):
            r["symbol"] = names.get(key)
        if r.get("holders") is None:
            r["holders"] = holders.get(key)
        if r.get("dev_pct") is None:
            r["dev_pct"] = devpct.get(key)
        if r.get("dev_sold") is None:
            r["dev_sold"] = dumped.get(key)
        for k, v in (acts.get(key) or {}).items():
            if r.get(k) is None:
                r[k] = v


@safe(list)
def _dex_rows(chain: str | None = None, limit: int = 600) -> list[dict]:
    """Tokens from the dex's own lists, shaped like a universe row.

    These carry a real market reading -- the pool payload has fdv,
    reserve, 24h volume and the venue -- so unlike the paid feed they
    can be judged the moment they arrive. `mcap` is preferred over
    `fdv` where the feed has one, because they are different numbers
    and the bound is named for the first.
    """
    try:
        from services import dex_seen as DS
    except Exception:                                        # noqa: BLE001
        return []
    now = _now()
    out = []
    for r in DS.universe(limit=limit, chain=chain) or []:
        born = r.get("pool_created_at")
        out.append({
            "chain": r["chain"], "token": r["token"],
            "symbol": r.get("symbol"),
            "mc": r.get("mcap_usd") or r.get("fdv_usd"),
            "birth_fdv": r.get("fdv_usd"),
            # FRESH ONLY IF IT IS. This said True for every row, so a pool
            # last read three weeks ago was presented as today's market.
            "mc_is_fresh": bool(_fresh_pool(r)),
            "market_at": r.get("market_at"),
            "liquidity": r.get("liq_usd"),
            "volume_24h": r.get("vol24h_usd"),
            "change_24h": r.get("change24h_pct"),
            "holders": None,
            # FREE FROM THE SAME PAYLOAD. Five conditions the radar
            # could not answer for these rows at all until they were
            # read: buys, sells, transactions, unique buyers and the
            # buy-to-sell split.
            "buys": r.get("buys_24h"),
            "sells": r.get("sells_24h"),
            "tx": ((r.get("buys_24h") or 0) + (r.get("sells_24h") or 0)
                   if r.get("buys_24h") is not None
                   or r.get("sells_24h") is not None else None),
            "unique_buyers": r.get("buyers_24h"),
            # A RATIO, NOT A DIFFERENCE, and no sells is the buy count
            # rather than infinity -- the same rule `_flow_batch` uses,
            # because two places deciding one fact would drift.
            "buy_ratio": ((r["buys_24h"] / r["sells_24h"])
                          if r.get("sells_24h") else
                          (float(r["buys_24h"]) or None)
                          if r.get("buys_24h") else None),
            # The POOL's age, which is all this source knows. A token can
            # be older than its pool and this never claims otherwise.
            "age_sec": max(0, now - int(born)) if born else None,
            "dex": r.get("venue"),
            "risk_level": None, "dev_sold": None, "dev_pct": None,
            "website": None, "twitter": None, "telegram": None,
            "socials_at": None,
            "from_dex_feed": True, "dex_list": r.get("kind"),
        })
    return out


def _mark_paid(rows: list) -> list:
    """Flag the rows somebody paid DexScreener for. One query."""
    try:
        from services import dex_paid as DP
        got = DP.flags(rows) or {}
    except Exception as e:                                   # noqa: BLE001
        print("[radar] paid feed unavailable", type(e).__name__, str(e)[:90])
        return rows
    # ASKED ONCE, NOT ONCE PER ROW. This sat inside the loop, so a page
    # of two thousand launches asked the same question two thousand
    # times -- on the one connection the whole process queues behind.
    # `test_the_alert_path_reads_and_never_builds` counts the queries a
    # page costs, which is why it took seconds to find rather than a
    # week of the dashboard being slow again.
    read = _paid_feed_read()
    for r in rows:
        hit = got.get((r.get("chain"), r.get("token")))
        # FALSE, NOT NONE, once the feed has been read at all. A token
        # absent from a feed we have successfully read is a token nobody
        # paid for in the window that feed covers -- which is an answer.
        # None would mean "we have not looked", and `passes` would then
        # refuse every row for a condition that works.
        r["dex_paid"] = bool(hit) if read else None
        if hit:
            r["dex_paid_kind"] = hit.get("kind")
            r["dex_paid_total"] = hit.get("total_amount")
    return rows


@safe(bool)
def _paid_feed_read() -> bool:
    """Has the paid feed ever been read. Unknown is not no."""
    return bool(engine.scalar("SELECT COUNT(*) AS n FROM dex_paid",
                              default=0))


@safe(list)
def _paid_rows(chain: str | None = None, limit: int = 300) -> list[dict]:
    """Paid tokens shaped like a universe row.

    They carry no market reading of their own -- the paid feed reports
    who spent, not what the pool is worth -- so everything the filter
    judges on arrives as NULL and `passes` refuses a bound rather than
    inventing one. Where the bot HAS priced the token already, the
    snapshot fills it in, exactly as it does for a hand-picked contract.
    """
    try:
        from services import dex_paid as DP
    except Exception:                                        # noqa: BLE001
        return []
    rows = DP.recent(limit=limit, chain=chain) or []
    if not rows:
        return []
    priced = _latest_mc(rows)
    now = _now()
    out = []
    for r in rows:
        key = (r["chain"], r["token"])
        out.append({
            "chain": r["chain"], "token": r["token"], "symbol": None,
            "mc": priced.get(key), "liquidity": None, "holders": None,
            "volume_24h": None,
            # Age from when it first PAID, which is the only date this
            # feed carries. Not a deployment date and never presented as
            # one.
            "age_sec": max(0, now - int(r.get("first_paid_at") or now)),
            "dex": None, "risk_level": None, "dev_sold": None,
            "dev_pct": None, "change_24h": None, "website": None,
            "twitter": None, "telegram": None, "socials_at": None,
            "dex_paid": True, "dex_paid_kind": r.get("kind"),
            "dex_paid_total": r.get("total_amount"),
            "from_paid_feed": True,
        })
    return out


def socials_coverage(rows: list[dict]) -> dict:
    """How much of this universe the Socials tab can speak for.

    A control whose reach is a tenth of the list and does not say so is
    a control that lies by omission -- it answers "has none" for every
    token nobody has read. The tab prints this instead.
    """
    rows = rows or []
    read = [r for r in rows if r.get("socials_at")]
    def _has(col):
        return sum(1 for r in read if (r.get(col) or "").strip())
    return {
        "total": len(rows), "read": len(read),
        "unread": len(rows) - len(read),
        "twitter": _has("twitter"), "telegram": _has("telegram"),
        "website": _has("website"),
    }


# ---------------------------------------------------------------------------
# WHY THESE READS NAME `chain` EVEN WHEN THEY DO NOT NEED TO FILTER ON IT
#
# Every index on `trades`, and the primary key of `positions`, and the
# unique key of `tokens`, all LEAD WITH `chain`. Neither SQLite nor
# Postgres can use an index whose leading column the WHERE never
# mentions, so `WHERE token IN (...)` scans the entire table -- on this
# volume the most expensive reads the radar made, each one to answer a
# question about at most a couple of hundred tokens.
#
# `_pairs` and `_triples` build the OR-of-tuples that lets each branch
# seek. Chunked, because a sweep can carry 200 rows and 600 bound
# parameters is over SQLite's default ceiling of 999 before anything
# else shares the statement.
_SQL_CHUNK = 100


def _chunks(items: list, size: int = _SQL_CHUNK):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def _pairs(cols: tuple[str, str], rows: list) -> tuple[str, tuple]:
    """`(a=? AND b=?) OR (...)` for a list of two-tuples."""
    clause = " OR ".join(f"({cols[0]}=? AND {cols[1]}=?)" for _ in rows)
    return clause, tuple(x for r in rows for x in r)


def _activity(rows: list[dict]) -> dict:
    """Trading activity per token, for the whole batch, from OUR trades.

    §3C's ACTIVITY group -- transactions, buys, sells, the buy/sell ratio,
    unique buyers -- and every one of them is a row this bot already wrote.
    That is why they are bounds in the CHEAP filter and volume is not:
    volume needs a provider call per token, and a first stage that spends
    one is the spray this whole funnel is built to prevent.

    ONE QUERY for the batch. A per-token count would be the N+1 that makes
    a free stage expensive.

    `tracked_buyers` is the wallet-first engine answering the radar: how
    many wallets WE follow bought this. It is the strongest thing the
    product can say about a token, so it is a bound and not a footnote.
    """
    # (chain, token) PAIRS, not a bare token list. `ix_trades_token` is
    # (chain, token, ts) and an index whose leading column the WHERE does
    # not name cannot be used -- so this aggregated the whole `trades`
    # table on every radar tick. See `_pairs` below for the shape.
    toks = [(r.get("chain"), r.get("token")) for r in rows
            if r.get("chain") and r.get("token")]
    if not toks:
        return {}
    live = ",".join("?" for _ in U.LIVE_STATES)
    out = {}
    for batch in _chunks(toks):
        out.update(_flow_batch(batch, live))
    return out


def _flow_batch(batch: list, live: str) -> dict:
    tok_sql, tok_args = _pairs(("t.chain", "t.token"), batch)
    got = engine.query(
        f"SELECT t.chain AS chain, t.token AS token, "
        f"COUNT(*) AS tx, "
        f"SUM(CASE WHEN t.side='buy' THEN 1 ELSE 0 END) AS buys, "
        f"SUM(CASE WHEN t.side='sell' THEN 1 ELSE 0 END) AS sells, "
        f"COUNT(DISTINCT CASE WHEN t.side='buy' THEN t.wallet END) "
        f"AS unique_buyers, "
        f"COUNT(DISTINCT CASE WHEN t.side='buy' AND w.address IS NOT NULL "
        f"THEN t.wallet END) AS tracked_buyers "
        f"FROM trades t LEFT JOIN wallet_universe w "
        f"ON w.chain=t.chain AND w.address=t.wallet "
        f"AND w.status IN ({live}) "
        f"WHERE ({tok_sql}) GROUP BY t.chain, t.token",
        (*U.LIVE_STATES, *tok_args)) or []
    out = {}
    for g in got:
        buys = int(g["buys"] or 0)
        sells = int(g["sells"] or 0)
        out[(g["chain"], g["token"])] = {
            "tx": int(g["tx"] or 0),
            "buys": buys,
            "sells": sells,
            # A RATIO, not a difference: 40 buys against 20 sells and 22
            # against 2 are different tokens, and the difference calls them
            # the same. No sells at all is not "infinite" -- it is buys,
            # which is the honest ceiling.
            "buy_ratio": (buys / sells) if sells else (float(buys) or None),
            "unique_buyers": int(g["unique_buyers"] or 0),
            "tracked_buyers": int(g["tracked_buyers"] or 0),
        }
    return out


def _dev_holding(rows: list[dict]) -> dict:
    """What the DEPLOYER still holds, as a percent of supply.

    From `positions` and `tokens.supply`, both ours. Absent where either
    is unknown -- and `passes` rejects a missing field rather than reading
    it as zero, because "the dev holds nothing" and "we have never seen
    the dev's position" are opposite conclusions from the same silence.
    """
    devs = [(r.get("chain"), r.get("token"), r.get("deployer")) for r in rows
            if r.get("chain") and r.get("token") and r.get("deployer")]
    if not devs:
        return {}
    held: dict = {}
    supply: dict = {}
    for batch in _chunks(devs):
        # The position is the DEPLOYER's, so all three key columns are
        # known and `positions`' primary key can be seeked directly.
        clause = " OR ".join("(chain=? AND wallet=? AND token=?)"
                             for _ in batch)
        for x in engine.query(
                f"SELECT chain, wallet, token, qty FROM positions "
                f"WHERE {clause}",
                tuple(v for c, t, d in batch for v in (c, d, t))) or []:
            held[(x["chain"], x["wallet"], x["token"])] = float(x["qty"] or 0)
        clause, args = _pairs(("chain", "address"),
                              [(c, t) for c, t, _ in batch])
        for x in engine.query(
                f"SELECT chain, address, supply FROM tokens "
                f"WHERE supply IS NOT NULL AND ({clause})", args) or []:
            supply[(x["chain"], x["address"])] = x["supply"]
    out = {}
    for c, t, d in devs:
        qty = held.get((c, d, t))
        sup = supply.get((c, t))
        try:
            sup = float(sup) if sup else 0.0
        except (TypeError, ValueError):
            sup = 0.0
        if qty is None or sup <= 0:
            continue
        out[(c, t)] = 100.0 * qty / sup
    return out


def _latest_mc(rows: list[dict]) -> dict:
    """The newest market cap this bot has recorded, per token.

    WHY A FLOOR ON BIRTH FDV THREW AWAY THE CHAIN. `deployments.fdv_usd`
    is frozen at detection, and on Solana detection is the bonding curve:
    of 60 new pools read from the live feed, ONE was over $100k and the
    median was $3,921. A `min_mc` of $100k applied to that column is not
    a market-cap filter, it is a filter on how a token was born -- and
    every launch that pumped past the floor afterwards had already been
    discarded before anything could look at it twice.

    `token_performance_snapshots` is written by the holder scans and the
    alert horizons, so the newer number is usually already here. One
    batched read of our own rows: no provider call, which is the rule the
    whole first stage is built on.

    THE BIRTH VALUE IS NOT TOUCHED. `from_deployments` keeps it as
    `birth_fdv`, because `learning/` records examples point-in-time and a
    re-priced example is a lie about what was known at the time.

    AND A STALE READING IS NOT A CURRENT ONE. This took the newest
    snapshot whatever its age, so a measurement from three weeks ago was
    handed to `passes` as what the token is worth NOW and judged against
    a market-cap floor as if it were. That is the oldest rule here broken
    by the fix for a different one: a reading older than
    `MC_FRESH_SECONDS` is left out, and the row falls back to its birth
    FDV with `mc_is_fresh` False, which is a thing the screen can say.
    """
    pairs = [(r.get("chain"), r.get("token")) for r in rows
             if r.get("chain") and r.get("token")]
    if not pairs:
        return {}
    cutoff = _now() - MC_FRESH_SECONDS
    out: dict = {}
    for batch in _chunks(pairs):
        clause, args = _pairs(("chain", "token"), batch)
        # Ordered ASCENDING so the newest row for a token is written last
        # and wins the dict -- the same shape `_hand_picked` uses, and the
        # reason it is not MAX(ts): the value wanted is the mcap AT that
        # ts, which an aggregate would not carry with it.
        for m in engine.query(
                f"SELECT chain, token, mcap_usd, ts FROM "
                f"token_performance_snapshots "
                f"WHERE mcap_usd IS NOT NULL AND ts >= ? AND ({clause}) "
                f"ORDER BY ts ASC",
                (cutoff, *args)) or []:
            out[(m["chain"], m["token"])] = m["mcap_usd"]
    return out


@safe(list)
def from_raydium_pools(limit: int = PER_PASS,
                       chain: str | None = None) -> list[dict]:
    """The universe built from the side that can actually satisfy the gate.

    THE JOIN WAS THE WRONG WAY ROUND, and the gate's own counts said so
    the moment they were published: 200 seen, 0 admitted, 164 refused for
    NO_RAYDIUM_POOL. Origin was fine -- those 164 had established Pump.fun
    origin -- and the Raydium half could not be answered for any of them.

    Because `from_deployments` pages `deployments` newest-first: 1.2M rows
    dominated by tokens minutes old that are still on their bonding curve
    and genuinely have no Raydium pool yet. Meanwhile `dex_pools` holds
    the few thousand tokens that demonstrably DO trade, Raydium included.
    Asking "of the newest launches, which trade on Raydium" samples the
    one population least likely to, and the gate requires BOTH halves, so
    the universe has to be driven by whichever side is smaller and
    better-evidenced. That is this one.

    So: start from pools known to be on Raydium, join `deployments` for
    the origin evidence, and let the same gate judge the result. Same
    shape, same gate, one function deciding one fact -- `from_deployments`
    is unchanged and still serves every non-strict reader.
    """
    where = ["venue IS NOT NULL"]
    args: list = []
    if chain:
        where.append("chain = ?")
        args.append(chain)
    # EVERY GRADUATION VENUE, not Raydium's alone. .363 taught the gate
    # that Pump.fun graduates onto PumpSwap and left this list behind, so
    # a PumpSwap token the other three sources missed could never enter.
    grad = sorted(_gate.graduation_venues())
    marks = ",".join("?" for _ in grad)
    where.append(f"LOWER(venue) IN ({marks})")
    args += grad
    pools = engine.query(
        f"SELECT * FROM dex_pools WHERE {' AND '.join(where)} "
        f"ORDER BY COALESCE(vol24h_usd, 0) DESC LIMIT ?",
        (*args, int(limit))) or []
    if not pools:
        return []
    # The deployment row carries the BIRTH venue, which is the only thing
    # that can establish origin. One batched read, never one per pool.
    pairs = [(p["chain"], p["token"]) for p in pools
             if p.get("chain") and p.get("token")]
    born: dict = {}
    if pairs:
        m = ",".join("(?,?)" for _ in pairs)
        flat: list = []
        for c, tok in pairs:
            flat += [c, tok]
        for d in engine.query(
                f"SELECT chain, token, venue, launchpad_label, protocol, "
                f"protocol_confidence, symbol, deployed_at, detected_at "
                f"FROM deployments WHERE (chain, token) IN ({m})",
                tuple(flat)) or []:
            born[(d["chain"], d["token"])] = d
    out = []
    for p in pools:
        key = (p.get("chain"), p.get("token"))
        d = born.get(key) or {}
        out.append({
            "chain": p.get("chain"),
            "token": p.get("token"),
            "symbol": d.get("symbol") or p.get("symbol"),
            # BIRTH from the deployment, CURRENT from the pool. Keeping
            # them in their own fields is what lets the gate ask its two
            # questions separately -- see `intel/source_gate.py`.
            "venue": d.get("venue"),
            "launchpad_label": d.get("launchpad_label"),
            "protocol": d.get("protocol"),
            "protocol_confidence": d.get("protocol_confidence"),
            "pool_venue": p.get("venue"),
            # The venue a Launchpad chip compares against. Absent, every
            # row from here failed "wrong dex (no venue in the listing)".
            "dex": d.get("venue") or p.get("venue"),
            "mc": p.get("mcap_usd") or p.get("fdv_usd"),
            "birth_fdv": None,
            "mc_is_fresh": bool(_fresh_pool(p)),
            "market_at": p.get("market_at"),
            "liquidity": p.get("liq_usd"),
            "volume_24h": p.get("vol24h_usd"),
            # UNDER THE NAMES `passes` READS. These were `buys_24h`,
            # `sells_24h` and `unique_buyers_24h`, which no bound looks
            # at, so the pool's own day of trades was never seen here.
            "buys": p.get("buys_24h"),
            "sells": p.get("sells_24h"),
            "unique_buyers": p.get("buyers_24h"),
            "age_sec": (int(_now()) - int(p["pool_created_at"]))
            if p.get("pool_created_at") else None,
            "source": "RAYDIUM_POOLS",
        })
    return out


#: How old a pool reading may be before the venue pass asks again. The
#: radar's own coins first: a token the gate admitted is one the filter is
#: about to judge, and judging it on yesterday's liquidity is how it was
#: judged on launch day's.
REFRESH_AFTER_S = 2 * 3600

#: Admitted tokens whose numbers are older than that, newest sighting
#: last. In memory: a redeploy refills it on the next sweep.
_REFRESH: dict = {}
_REFRESH_MAX = 600


def _want_refresh(rows: list[dict]) -> None:
    """Queue the admitted rows whose market numbers are not today's."""
    cutoff = _now() - REFRESH_AFTER_S
    for r in rows or []:
        if r.get("hand_picked") or (r.get("chain") or "") != "solana":
            continue
        if int(r.get("market_at") or 0) >= cutoff:
            continue
        key = (r["chain"], r.get("token"))
        _REFRESH.pop(key, None)
        _REFRESH[key] = _now()
    while len(_REFRESH) > _REFRESH_MAX:
        _REFRESH.pop(next(iter(_REFRESH)))


def _fresh_pool(pool: dict | None) -> dict:
    """The pool row if its numbers are fresh enough to judge on, else {}."""
    p = pool or {}
    return p if int(p.get("market_at") or 0) >= _now() - MC_FRESH_SECONDS \
        else {}


def _apply_pools(rows: list[dict]) -> None:
    """Where each row trades today, and what that pool holds. ONE read.

    THE ONE PLACE A ROW IS JUDGED ON TODAY'S POOL, whatever source found
    it -- the launch feed's rows carry the curve's numbers, the paid
    feed's carry none. A reading only replaces the row's own when it is
    fresh and newer than what the row already holds.
    """
    pools = _pools_now(rows) or {}
    for r in rows or []:
        p = pools.get(((r.get("chain") or ""), (r.get("token") or "")))
        if not p:
            continue
        if p.get("venue") and not r.get("pool_venue"):
            r["pool_venue"] = p["venue"]
        fresh = _fresh_pool(p)
        if not fresh or int(r.get("market_at") or 0) >= int(fresh["market_at"]):
            continue
        mc = fresh.get("mcap_usd") or fresh.get("fdv_usd")
        if mc:
            r["mc"], r["mc_is_fresh"] = mc, True
        for k, col in (("liquidity", "liq_usd"), ("volume_24h", "vol24h_usd"),
                       ("change_24h", "change24h_pct")):
            if fresh.get(col) is not None:
                r[k] = fresh[col]
        r["market_at"] = fresh["market_at"]


def gate_conflicts(bounds: dict | None) -> list[str]:
    """Conditions the source gate makes impossible, in words.

    Found on production through /health: the live filter's Launchpad was
    Meteora while the gate admits only coins born on Pump.fun, so every
    admitted coin failed "wrong dex" and nothing could ever show. Named,
    never dropped: which one gives way is the operator's call.
    """
    b = bounds or {}
    if not _gate.strict():
        return []
    out = []
    if b.get("dex") and _venue_key(b["dex"]) != _gate.PUMP_FUN:
        out.append(f"Launchpad is set to {b['dex']}, but the source gate "
                   f"only admits coins born on Pump.fun, so nothing can "
                   f"match. Clear the Launchpad, or turn the gate off "
                   f"(RADAR_SOURCE_GATE=0).")
    if b.get("chain") and str(b["chain"]).lower() != "solana":
        out.append(f"Chain is set to {b['chain']}, but the source gate "
                   f"only admits Solana coins.")
    return out


@safe(dict)
def _pools_now(rows: list[dict]) -> dict:
    """Where each token trades TODAY, and what that pool holds, in one read.

    THE NUMBERS TOO, NOT ONLY THE VENUE. A deployment row's liquidity and
    FDV are frozen at detection -- for a Pump.fun token, its bonding
    curve: $2,933 median, $5,290 at most over a live page of new pools
    (measured 2026-10-07) -- and the filter's floor is $25,000. So a token
    the gate admitted for having GRADUATED was then refused "thin
    liquidity" on the numbers it had before it graduated, every time.
    Reported as a radar that stays empty.

    THE SOURCE GATE CANNOT SEE A GRADUATION WITHOUT THIS. A deployment
    row records the venue it was DETECTED on, which for a Pump.fun token
    is its bonding curve and stays that way for ever. The fact that the
    token later graduated onto Raydium lives in `dex_pools`, written by
    the top/trending pool pass -- so without this join the Raydium half
    of the gate could only ever be satisfied by a token that was detected
    on Raydium in the first place, which is the opposite of the ones
    worth watching.

    One batched read for the page, the same shape as `_holder_counts`
    beside it and for the same reason: a per-row lookup here would be an
    N+1 on the radar's hottest path.
    """
    pairs = [(r.get("chain"), r.get("token")) for r in rows
             if r.get("chain") and r.get("token")]
    if not pairs:
        return {}
    marks = ",".join("(?,?)" for _ in pairs)
    flat: list = []
    for c, tok in pairs:
        flat += [c, tok]
    out: dict = {}
    for g in engine.query(
            f"SELECT chain, token, venue, fdv_usd, mcap_usd, liq_usd, "
            f"vol24h_usd, change24h_pct, buys_24h, sells_24h, buyers_24h, "
            f"market_at FROM dex_pools "
            f"WHERE (chain, token) IN ({marks})", tuple(flat)) or []:
        out[(g["chain"], g["token"])] = g
    return out


def _holder_counts(rows: list[dict]) -> dict:
    """Holder counts for a batch, from `tokens`.

    THE FEED NEVER CARRIED THIS AND THE STORE ALWAYS DID. `deployments`
    has no holder column, so every preset with a holder floor matched
    nothing and was badged "cannot fire" -- correct about the feed and
    wrong about the bot, which writes `tokens.holder_count` every time it
    audits a token. The join is one indexed read for the whole pass.

    It is STILL NULL for a token nobody has audited, and `passes` rejects
    a missing field rather than passing it. So a holder floor now fires
    over the tokens this bot knows and is honest about the rest, which is
    a different thing from firing over everything.
    """
    pairs = [(r.get("chain"), r.get("token")) for r in rows
             if r.get("chain") and r.get("token")]
    if not pairs:
        return {}
    # (chain, address), because that is the unique key. `address IN (...)`
    # alone could not use it and scanned `tokens`, then the caller threw
    # away the wrong-chain rows in Python -- so the read cost the whole
    # table AND the matching had to be done twice.
    out = {}
    for batch in _chunks(pairs):
        clause, args = _pairs(("chain", "address"), batch)
        for g in engine.query(
                f"SELECT chain, address, holder_count FROM tokens "
                f"WHERE holder_count IS NOT NULL AND ({clause})",
                args) or []:
            out[(g["chain"], g["address"])] = g["holder_count"]
    return out


def _dev_sold(rows: list[dict]) -> dict:
    """Has the deployer sold the token it deployed, per row in the batch.

    Answerable from our own tables and therefore FREE: the deployer's
    address is on the deployment and `trades` already holds its sells.
    That is the whole reason this can be a radar bound at all -- anything
    needing a provider call per candidate is the spray this funnel exists
    to prevent.

    ABSENT IS NOT FALSE. A deployment with no deployer recorded, or a
    token whose trades this bot has never seen, is UNKNOWN and stays out
    of the map entirely -- `passes` then rejects it for a preset that
    asks, rather than reporting the dev as still holding. "We have not
    seen a sale" and "there was no sale" are different sentences, and on
    this particular question the difference is somebody's money.
    """
    devs = [(r.get("chain"), r.get("token"), r.get("deployer")) for r in rows
            if r.get("chain") and r.get("token") and r.get("deployer")]
    if not devs:
        return {}
    # BOTH QUESTIONS IN ONE READ: has this deployer traded the token at
    # all, and was any of it a sell. Asking only the second turns "we have
    # never seen this wallet trade" into "it has not sold" -- which is the
    # answer a preset called "dev still in" would act on, about a deployer
    # nobody has any record of. Caught by its own test, which is the only
    # reason this is not still returning False.
    #
    # ASKED BY (chain, wallet, token), not `token IN (...)`.
    #
    # Every index on `trades` leads with `chain` -- `ix_trades_token` is
    # (chain, token, ts) and `ix_trades_wallet_token` is (chain, wallet,
    # token, ts) -- and neither backend can use an index whose leading
    # column the WHERE does not mention. So the old shape scanned the
    # whole `trades` table on every radar tick, which on this volume is
    # the single most expensive read the radar made, to answer a question
    # about at most two hundred wallets. Naming all three columns lets
    # each OR branch seek `ix_trades_wallet_token` directly.
    #
    # Chunked because a preset sweep can carry 200 rows and that is 600
    # bound parameters -- over SQLite's default ceiling of 999 once two
    # sweeps share a statement cache, and a limit worth never meeting.
    known: dict = {}
    for i in range(0, len(devs), 100):
        batch = devs[i:i + 100]
        clause = " OR ".join("(chain=? AND wallet=? AND token=?)"
                             for _ in batch)
        args = tuple(x for c, t, d in batch for x in (c, d, t))
        for x in engine.query(
                f"SELECT chain, wallet, token, "
                f"MAX(CASE WHEN side='sell' THEN 1 ELSE 0 END) AS sold "
                f"FROM trades WHERE {clause} "
                f"GROUP BY chain, wallet, token", args) or []:
            known[(x["chain"], x["wallet"], x["token"])] = bool(x["sold"])
    out = {}
    for c, t, d in devs:
        if (c, d, t) in known:
            out[(c, t)] = known[(c, d, t)]
        # Absent entirely, so `passes` rejects a preset that asks rather
        # than reading the silence as a clean record.
    return out


#: The last venue pass, for /health.
#:
#: Same reasoning as the gate counts below, and learned the same way:
#: the pass only printed when it ANSWERED something, so a pass that
#: found nothing, failed, or had its query swallowed by `@safe` was
#: indistinguishable from one that was never scheduled. The gate sat at
#: 4 admitted with 631 unanswered and there was no way to tell which.
_LAST_VENUE: dict = {}


def last_venue() -> dict:
    """What the last venue pass asked and learned."""
    return dict(_LAST_VENUE)


#: The last pass's source-gate counts, for /health.
#:
#: In memory rather than in the store, deliberately: this answers "is
#: the gate admitting anything RIGHT NOW", and a figure that survives a
#: restart would answer it with a number from before the restart --
#: which is the stale-reading trap this codebase keeps writing rules
#: about. Empty until a pass has run, and an empty block is honest.
_LAST_GATE: dict = {}


def last_gate() -> dict:
    """What the source gate admitted and dropped on the last pass."""
    return dict(_LAST_GATE)


#: How many readings back the volume check looks, per token.
#:
#: Twelve: `volume_regime` needs four and compares the newest three
#: against the rest, so twelve gives a baseline of nine -- enough that one
#: unusual hour cannot move it much, and small enough that a token's
#: volume from last week is not being called its normal.
VOLUME_HISTORY = 12

#: Tokens examined per pass. A ceiling, not a target: this is one indexed
#: read per token and the pass already has work to do.
VOLUME_PER_PASS = 40


#: Tokens asked about per venue pass. 30 per call, so this is six calls
#: every ten minutes: half for the admitted coins whose numbers are stale,
#: half for the stuck backlog.
VENUE_PER_PASS = 180


#: How long before an unanswered token is asked about again.
#:
#: A token the index has no pool for is usually one that never
#: graduated, and asking every pass means the same few hundred dead
#: mints are re-asked for ever while the ones behind them are never
#: reached -- measured on production as 638 going to 624 in six minutes
#: and then stopping. Six hours is long enough to make progress and
#: short enough that a token which graduates this afternoon is picked
#: up today.
VENUE_RETRY_S = 6 * 3600


@safe(list)
def _venue_unknown(limit: int) -> list[dict]:
    """Pump.fun-origin tokens whose venue we have not established.

    EXACTLY THE ONES THE GATE IS STUCK ON. The source gate needs both
    halves and production had 638 tokens with origin established and no
    venue on record -- not refused, never asked. This finds them by the
    same two signals the gate accepts as origin, so the pass is aimed at
    the backlog it exists to clear rather than at the whole table.

    NEVER-ASKED FIRST, then ones parked long enough to be worth another
    look. Without the second clause a token the index cannot answer for
    would be re-asked every pass for ever and the queue would never
    advance; without the first, a fresh arrival would wait behind them.
    """
    cutoff = int(_now()) - VENUE_RETRY_S
    # BOUNDED BY `detected_at`, which is the only indexed column here.
    # `token LIKE '%pump'` is a SUFFIX match and no index can serve one,
    # so without a window this is a full scan plus a sort of 1.2M rows on
    # every pass -- and `@safe` would turn a timeout into an empty list,
    # which looks exactly like "nothing to do". The radar's own universe
    # is `UNIVERSE_DAYS` anyway, so a token outside it is one the gate
    # would never be asked about.
    since = int(_now()) - UNIVERSE_DAYS * 86400
    return engine.query(
        "SELECT d.chain, d.token FROM deployments d "
        "LEFT JOIN dex_pools p ON p.chain = d.chain AND p.token = d.token "
        "WHERE d.chain = 'solana' AND d.detected_at >= ? "
        "  AND (p.token IS NULL "
        "       OR (p.venue IS NULL AND COALESCE(p.last_seen_at, 0) < ?)) "
        "  AND (d.token LIKE ? OR d.protocol = ?) "
        "ORDER BY p.token IS NOT NULL, COALESCE(d.liq_usd, 0) DESC "
        "LIMIT ?",
        (since, cutoff, "%" + _gate.PUMP_MINT_SUFFIX, _gate.PUMP_FUN,
         int(limit))) or []


async def venue_pass(client, limit: int = VENUE_PER_PASS) -> dict:
    """Ask the index where the stuck tokens trade, thirty at a time.

    THE GATE'S BACKLOG, CLEARED IN BATCHES. Everything else that records
    a venue is incidental -- the launch feed knows the pool it happened
    to see, the top/trending pass covers a few hundred by volume, and a
    market read only speaks for tokens something already wanted priced.
    None of them is aimed at "the tokens the radar cannot judge", which
    is why 638 of them sat there.

    Ordered by liquidity so the ones most likely to matter are asked
    about first, and bounded per pass: this is four calls, not a sweep.
    """
    out = {"asked": 0, "answered": 0, "raydium": 0, "calls": 0}
    # THE RADAR'S OWN COINS FIRST: tokens the gate admitted whose pool
    # numbers are not today's (`_want_refresh`). They are the ones the
    # filter is about to judge; the stuck backlog behind them is five
    # years of curve launches, nearly all of which never graduated.
    due = [{"chain": c, "token": t} for (c, t) in reversed(list(_REFRESH))
           ][:max(0, int(limit) // 2)]
    have = {r["token"] for r in due}
    rows = due + [r for r in (_venue_unknown(limit) or [])
                  if r["token"] not in have][:max(0, int(limit) - len(due))]
    out["refreshed"] = len(due)
    out["backlog"] = len(rows)
    if not rows:
        _LAST_VENUE.clear()
        _LAST_VENUE.update({**out, "at": int(_now()),
                            "why": "nothing left to ask about"})
        return out
    out["asked"] = len(rows)
    try:
        from audit import market as _mkt
        from data import repo as _repo
    except Exception as e:                                   # noqa: BLE001
        print("[radar] venue pass unavailable", type(e).__name__, str(e)[:90])
        _LAST_VENUE.clear()
        _LAST_VENUE.update({**out, "at": int(_now()),
                            "why": f"unavailable: {type(e).__name__}"})
        return out
    mints = [r["token"] for r in rows]
    try:
        got = await _mkt.gecko_venues(client, mints) or {}
        out["calls"] = max(1, (len(mints) + 29) // 30)
    except Exception as e:                                   # noqa: BLE001
        print("[radar] venue read failed", type(e).__name__, str(e)[:90])
        _LAST_VENUE.clear()
        _LAST_VENUE.update({**out, "at": int(_now()),
                            "why": f"read failed: {type(e).__name__}"})
        return out
    # Only the chunks the index actually answered may be parked below.
    covered = got.pop("_covered", None)
    covered = set(mints) if covered is None else covered
    out["unanswered_calls"] = max(0, len(
        {m for m in mints} - covered))
    attrs = got.pop("_pools", None) or {}
    from services import dex_seen as _seen
    for token, venue in got.items():
        # WITH ITS NUMBERS when the pool came back with any: the same
        # writer the top/trending pass uses, so `market_at` is stamped
        # and the one-way graduation rule (`repo.graduated_venue_sql`)
        # applies to both. A pool with no attributes still records where
        # the token trades.
        nums = _seen.numbers(attrs.get(token))
        if any(v is not None for v in nums.values()):
            _seen.record([{"chain": "solana", "token": token, "venue": venue,
                           "kind": "venue_pass", **nums}])
            out["priced"] = out.get("priced", 0) + 1
        else:
            _repo.note_pool_venue("solana", token, venue)
        out["answered"] += 1
        if venue in _gate.graduation_venues():
            out["raydium"] += 1
        # WHICH venues, not just how many qualified. "0 of 50 on
        # Raydium" says the gate is refusing them and not WHY, and the
        # why turned out to be that Pump.fun tokens stopped graduating
        # to Raydium -- a fact about the market that no count of
        # refusals could have shown.
        seen = out.setdefault("venues", {})
        seen[venue] = seen.get(venue, 0) + 1
    # PARK THE ONES THE INDEX HAD NOTHING FOR, or the queue never moves.
    # A token with no pool on GeckoTerminal is usually one that never
    # graduated; asking about it again next pass means the same dead
    # mints are re-read for ever while the ones behind them are never
    # reached. A row with a NULL venue says "asked, nothing there",
    # which is a different fact from "never asked" and from "trades
    # somewhere" -- and `VENUE_RETRY_S` brings it back for another look
    # rather than writing it off.
    now = int(_now())
    # NOT the ones a refused call never reached: those were not answered,
    # they were not asked, and parking them would let one GeckoTerminal
    # outage shelve the whole backlog for six hours.
    # And not a refresh: those already have a venue, so an empty answer
    # about them is no reason to file them as unlisted.
    for token in (m for m in mints
                  if m not in got and m in covered and m not in have):
        engine.execute(
            "INSERT INTO dex_pools(chain,token,kind,first_seen_at,"
            "last_seen_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT (chain,token) DO UPDATE SET "
            "last_seen_at=excluded.last_seen_at",
            ("solana", token, "unlisted", now, now), write=True)
        out["unlisted"] = out.get("unlisted", 0) + 1
    # Asked and answered leave the queue; the next sweep puts back any
    # that are still stale, so nothing a refused call missed is lost.
    for token in covered:
        _REFRESH.pop(("solana", token), None)
    _LAST_VENUE.clear()
    _LAST_VENUE.update({**out, "at": int(_now())})
    return out


#: How far back a coordination check looks, per watched token.
#:
#: Six hours: a group that bought together this morning is still the
#: thing worth saying, and a window much wider starts finding "groups"
#: that are just a busy day.
COORD_LOOKBACK = 6 * 3600

#: Watched tokens examined per pass. One indexed read each.
COORD_PER_PASS = 40


async def coordination_pass(limit: int = COORD_PER_PASS) -> dict:
    """§16C. Wallets that bought a watched token together.

    THE DETECTION EXISTED AND COULD ONLY BE REACHED ONE WAY.
    `audit/coordination.py` finds exactly this and reads scan HOLDERS,
    so it runs only inside a `/scan` somebody asked for -- a watched
    token was never examined for it unless a person typed the contract
    in. `intel/coordination_live` answers the same question from
    `trades`, which the webhook already writes, so this costs one
    indexed read per watched token and no provider call.

    Weaker evidence, and it says so: tracked wallets only, bucketed by
    timestamp rather than slot. The verdict carries that basis rather
    than letting a card imply the stronger reading.
    """
    out = {"looked": 0, "groups": 0, "sent": 0}
    try:
        from intel import coordination_live as CO
        from services import wallet_alpha_alerts as A
        from audit.known_services import is_service as _svc
    except Exception as e:                                   # noqa: BLE001
        print("[radar] coordination unavailable", type(e).__name__, str(e)[:90])
        return out
    since = int(_now()) - COORD_LOOKBACK
    for w in (U.watches(status="open", limit=int(limit)) or []):
        chain, token = w.get("chain"), w.get("token")
        if not chain or not token:
            continue
        out["looked"] += 1
        trades = engine.query(
            "SELECT wallet, ts, usd FROM trades "
            "WHERE chain=? AND token=? AND side='buy' AND ts >= ? "
            "ORDER BY ts", (chain, token, since)) or []
        if len(trades) < CO.MIN_GROUP:
            continue
        # Who funded each of them, in ONE read rather than one per
        # wallet -- the N+1 this file keeps being warned about.
        wallets = sorted({r["wallet"] for r in trades})
        funders = {}
        if wallets:
            marks = ",".join("?" for _ in wallets)
            for f in engine.query(
                    f"SELECT dst, src FROM funding_edges "
                    f"WHERE chain=? AND dst IN ({marks}) "
                    f"AND is_exchange=0", (chain, *wallets)) or []:
                funders.setdefault(f["dst"], f["src"])
        found = CO.groups(trades, funders=funders,
                          is_service=lambda a: _svc(chain, a))
        if not found:
            continue
        out["groups"] += len(found)
        try:
            got = await A.coordinated_buy(w, found[0])
            if (got or {}).get("sent"):
                out["sent"] += int(got["sent"])
        except Exception as e:                               # noqa: BLE001
            print("[radar] coordination alert failed", str(token)[:12],
                  type(e).__name__, str(e)[:90])
    return out


async def volume_pass(limit: int = VOLUME_PER_PASS) -> dict:
    """§16E. Check watched tokens for volume that is genuinely holding.

    A DETECTOR NOTHING CALLS IS THE FAILURE THIS REPO KEEPS HAVING --
    `usage.prune` existed, was tested and was never called; the alert
    pipeline dispatched and never delivered. So the detector ships with
    the pass that runs it, in the same release, and the pass is wired
    into the clock that already turns.

    Reads only. `token_performance_snapshots` is written by the pricing
    passes this bot already runs, so the whole check costs one indexed
    query per watched token and no provider call at all.
    """
    out = {"looked": 0, "surging": 0, "sent": 0, "unknown": 0}
    try:
        from intel import volume_regime as VR
        from services import wallet_alpha_alerts as A
    except Exception as e:                                   # noqa: BLE001
        print("[radar] volume pass unavailable", type(e).__name__, str(e)[:90])
        return out
    # "open", not a single status: `_watch_filter` expands it to
    # `OPEN_WATCH_STATES`, so this follows whatever the store currently
    # calls a live watch instead of pinning one spelling here. Naming
    # DISCOVERED or WATCHING would quietly skip the other.
    rows = U.watches(status="open", limit=int(limit))
    for w in (rows or [])[:int(limit)]:
        chain, token = w.get("chain"), w.get("token")
        if not chain or not token:
            continue
        out["looked"] += 1
        hist = engine.query(
            "SELECT volume24h, ts FROM token_performance_snapshots "
            "WHERE chain=? AND token=? AND volume24h IS NOT NULL "
            "ORDER BY ts DESC LIMIT ?",
            (chain, token, VOLUME_HISTORY)) or []
        # OLDEST FIRST, because `assess` compares the END of the list
        # against the start and a reversed series would read a collapse
        # as a surge. The query is newest-first because that is what the
        # index serves.
        verdict = VR.assess(list(reversed(hist)))
        if verdict.get("state") == VR.UNKNOWN:
            out["unknown"] += 1
            continue
        if verdict.get("state") != VR.SURGING:
            continue
        out["surging"] += 1
        try:
            got = await A.volume_surge(w, verdict)
            if (got or {}).get("sent"):
                out["sent"] += int(got["sent"])
        except Exception as e:                               # noqa: BLE001
            print("[radar] volume alert failed", str(token)[:12],
                  type(e).__name__, str(e)[:90])
    return out


def run_once(now: int | None = None) -> dict:
    """One radar pass over THE FILTER. Spends nothing.

    THE SWEEP AND THE SCREEN READ THE SAME THING, and for two releases
    they did not. This walked `presets()` -- the named, saved copies --
    while `radar_scan` had moved to the active filter the controls edit,
    and then the examples were removed. So `presets()` returned nothing,
    the sweep iterated nothing, no candidate was ever recorded and
    nothing could escalate: the page listed qualifying tokens while the
    radar found none of them. Reported as "based on the presets I gave,
    it should have given me a lot of Plays thats watching, why it didnt
    work?"

    One filter, swept. A saved preset is a copy you can load into it,
    not a second sweep -- two sweeps is what made eleven presets eleven
    things to configure.
    """
    t = int(now or _now())
    off = [c["chain"] for c in chains() if not c["enabled"]]
    out = {"presets": 0, "seen": 0, "matched": 0, "dropped": 0,
           "unfireable": [], "chains_off": off}
    live = active_filter()
    # WALK THE WINDOW, DO NOT RE-READ ITS HEAD. Every pass asked for the
    # newest 200 detections, so "thirty days" meant "the newest 200,
    # again" -- the other 29 days and 23 hours were never judged, and a
    # launch that arrived while a pass was busy was never judged at all.
    # The cursor rides on the filter's own row, so it survives a restart,
    # and it RESETS at the end of the window rather than stopping: the
    # sweep is a loop over a moving thirty days, not a one-time import.
    page: dict = {}
    rows = from_deployments(cursor={
        "before_ts": (live or {}).get("cursor_ts"),
        "before_id": (live or {}).get("cursor_id"),
    } if live else None, page_out=page)
    nxt = page.get("next")
    out["universe_total"] = page.get("total")
    out["cursor_wrapped"] = not nxt
    # WHAT THE SOURCE GATE DID, on every pass, in the pass's own result.
    # The gate is strict by design and will drop almost everything, so
    # "the radar found nothing" and "the radar was allowed to look at
    # nothing" are different sentences that look identical from outside
    # -- and this radar has already been reported as broken once for
    # exactly that confusion. Without this number there is no way to tell
    # a correctly strict universe from a gate that admits zero.
    out["source_gate"] = page.get("source_gate")
    if page.get("source_gate"):
        _LAST_GATE.clear()
        _LAST_GATE.update(page["source_gate"])
        _LAST_GATE["at"] = int(_now())
    if live and live.get("id"):
        engine.execute(
            "UPDATE radar_presets SET cursor_ts=?, cursor_id=? WHERE id=?",
            ((nxt or {}).get("before_ts"), (nxt or {}).get("before_id"),
             live["id"]), write=True)
    # THE SAME QUESTION THE CARD ASKS, answered by the same function.
    # `filter_bounds` counts a `min_` floor of zero as a condition while
    # `passes` skips it, so a filter holding nothing but zeroes swept
    # every launch into the funnel while constraining nothing -- and the
    # screen, reading the same way, called it three conditions.
    # SET ASIDE WHAT THE SCREEN SETS ASIDE. The Scanner tab drops a bound
    # no row in the universe can answer and says so; the sweep applied it
    # in full. So the page listed a launch as QUALIFYING while the sweep
    # rejected the same launch on the same filter, recorded no candidate
    # and promoted nothing -- one holder floor the feed cannot answer was
    # enough to mute the radar completely while the page reported it
    # working. Measured: page 1 qualified, sweep 0 matched, 0 candidates.
    #
    # The page's argument is the right one and it is now the sweep's too:
    # apply what CAN be applied and say loudly what was set aside. A bound
    # every row is blind to rejects everything, which is not a filter
    # doing its job -- it is a filter that cannot run.
    #
    # NAMED, NOT SILENT. `waived` rides out on the result so the card and
    # the logs can say the sweep ran without them; dropping a condition
    # somebody set without saying so is how a filter stops being trusted.
    waived = unanswerable_bounds(effective_bounds(live or {}), rows)
    out["waived"] = sorted(waived)
    for p in ([live] if live and effective_bounds(live) else []):
        r = sweep({k: v for k, v in p.items() if k not in waived},
                  rows, now=t) or {}
        out["presets"] += 1
        out["seen"] += r.get("seen", 0)
        out["matched"] += r.get("matched", 0)
        # A preset that rejected EVERY row for the same missing field is
        # not unlucky, it is misconfigured against this universe. Named,
        # so it can be fixed instead of quietly finding nothing.
        why = r.get("why") or {}
        out["known"] = out.get("known", 0) + int(r.get("known") or 0)
        for k, n in why.items():
            out.setdefault("why", {})[k] = out.get("why", {}).get(k, 0) + n
        if r.get("seen") and not r.get("matched") and not r.get("known"):
            top = max(why.items(), key=lambda kv: kv[1], default=("", 0))
            if top[1] >= r["seen"] and "no " in top[0]:
                out["unfireable"].append({"preset": p.get("name"),
                                          "why": top[0]})
    # THE SECOND STAGE, before the drop: a candidate that earned a
    # watch on this very pass must not be aged out by the same pass.
    out["escalated"] = evaluate_candidates(now=t).get("escalated", 0)
    out["dropped"] = drop_stale(now=t)
    # WHAT THE SWEEP JUDGED AND WHY, for /health -- the gate counts say
    # what was let in, and nothing said what the filter then did with it.
    # "159 admitted" over an empty radar is the confusion this repo keeps
    # paying for; the reasons are what turn it into a diagnosis.
    _LAST_SWEEP.clear()
    _LAST_SWEEP.update({
        "at": t, "filter": effective_bounds(live or {}),
        "judged": out["seen"], "matched": out["matched"],
        "already_watched": out.get("known", 0),
        "fresh_numbers": sum(1 for x in rows
                             if int(x.get("market_at") or 0) >= t - MC_FRESH_SECONDS),
        "why": dict(sorted((out.get("why") or {}).items(),
                           key=lambda kv: -kv[1])[:6]),
        "waived": out["waived"], "escalated": out["escalated"],
        "conflicts": gate_conflicts(live),
        "refresh_queue": len(_REFRESH)})
    return out


_LAST_SWEEP: dict = {}


def last_sweep() -> dict:
    """What the last sweep judged, matched and refused, and why."""
    return dict(_LAST_SWEEP)


# ------------------------------------------------------- the second stage --
#
# THE FUNNEL HAD NO MIDDLE. `escalate` was written, correct, and called by
# nothing outside a test: every candidate a preset found sat in SEEN until
# `drop_stale` aged it out three days later. The radar found tokens and
# then forgot all of them, which is indistinguishable from a radar that
# found nothing.
#
# WHAT JUSTIFIES A WATCH is section 17's list, and all of it is answerable
# from rows we already hold -- which is the point. A second stage that
# spent a provider call per candidate would undo the thing the cheap first
# stage exists for. One batched read per signal, per pass.
#
# ORDERED BY STRENGTH. A tracked wallet buying is evidence about the
# TOKEN; liquidity growing is evidence about the market. The first reason
# that fits is the one recorded, so the watch carries the strongest claim
# rather than whichever check happened to run last.

#: Liquidity has to grow by this much to count. Anything smaller is noise
#: in a thin pool and would escalate every candidate within a day.
LIQ_GROWTH = 1.75

#: And a candidate has to have been looked at for this long before market
#: movement alone counts -- a token that launches, spikes and dies inside
#: an hour is the thing the age bounds already refused.
SETTLE_S = 1800


@safe(dict)
def evaluate_candidates(limit: int = 200, now: int | None = None) -> dict:
    """Move candidates the evidence justifies onto the real watchlist.

    Spends nothing: every signal below is a read of a table this bot
    already writes.
    """
    t = int(now or _now())
    out = {"looked": 0, "escalated": 0, "by": {}}
    # LEAST RECENTLY JUDGED FIRST, so the funnel DRAINS. This took the
    # newest 200 by `seen_at` on every pass, which means that with a
    # backlog of more than 200 the older candidates were never evaluated
    # once -- they sat in SEEN until `drop_stale` aged them out three
    # days later, and the radar's own second stage never saw them. A
    # token that needed a few hours for a tracked wallet to find it was
    # exactly the token this ordering starved.
    #
    # `seen_at DESC` stays as the tie-break, so among candidates nothing
    # has looked at yet the newest still goes first.
    rows = engine.query(
        "SELECT * FROM radar_candidates WHERE state IN (?,?) "
        "ORDER BY COALESCE(evaluated_at, 0) ASC, seen_at DESC LIMIT ?",
        (SEEN, OBSERVING, int(limit))) or []
    if not rows:
        return out
    out["looked"] = len(rows)
    out["backlog"] = int(engine.scalar(
        "SELECT COUNT(*) AS n FROM radar_candidates WHERE state IN (?,?)",
        (SEEN, OBSERVING), default=0) or 0)
    # (chain, token) PAIRS. `ix_trades_token` and `deployments`' own
    # `UNIQUE (chain, token)` both lead with `chain`, so a bare
    # `token IN (...)` scanned both tables on every escalation pass.
    pairs = [(r["chain"], r["token"]) for r in rows if r.get("chain")]
    if not pairs:
        return out

    # 1. A WALLET WE TRACK BOUGHT IT. The strongest thing this product can
    #    say about a token, and the whole reason the wallet-first engine
    #    exists -- so it outranks every market signal below.
    live = ",".join("?" for _ in U.LIVE_STATES)
    by_wallet: dict = {}
    now_liq: dict = {}
    for batch in _chunks(pairs):
        tok_sql, tok_args = _pairs(("t.chain", "t.token"), batch)
        for b in engine.query(
                f"SELECT t.chain AS chain, t.token AS token, "
                f"COUNT(DISTINCT t.wallet) "
                f"AS n FROM trades t JOIN wallet_universe w "
                f"ON w.chain=t.chain AND w.address=t.wallet "
                f"WHERE t.side='buy' AND ({tok_sql}) "
                f"AND w.status IN ({live}) GROUP BY t.chain, t.token",
                (*tok_args, *U.LIVE_STATES)) or []:
            by_wallet[(b["chain"], b["token"])] = int(b["n"] or 0)

        # 2. THE MARKET MOVED. Today's pool where we have a fresh reading
        #    of it; `deployments.liq_usd` is frozen at detection, so
        #    reading it as "now" compared the launch with itself and this
        #    trigger could never fire.
        clause, args = _pairs(("chain", "token"), batch)
        for f in engine.query(
                f"SELECT chain, token, liq_usd, fdv_usd FROM deployments "
                f"WHERE {clause}", args) or []:
            now_liq[(f["chain"], f["token"])] = f
        for k, p in (_pools_now([{"chain": c, "token": tk}
                                 for c, tk in batch]) or {}).items():
            fresh = _fresh_pool(p)
            if fresh.get("liq_usd") is not None:
                now_liq[k] = fresh

    for r in rows:
        key = (r["chain"], r["token"])
        why = None
        n = by_wallet.get(key, 0)
        if n >= 2:
            why = f"{n} tracked wallets bought it"
        elif n == 1:
            why = "a tracked wallet bought it"
        elif t - int(r["seen_at"] or t) >= SETTLE_S:
            was = float(r["liquidity"] or 0)
            has = float((now_liq.get(key) or {}).get("liq_usd") or 0)
            if was > 0 and has >= was * LIQ_GROWTH:
                why = (f"liquidity grew {has / was:.1f}x since it was "
                       f"first seen")
            elif r["source"] in (MANUAL, WATCHLIST):
                # Somebody chose this one. That IS the evidence, and it has
                # now survived the settle window without being withdrawn.
                why = ("chosen by hand" if r["source"] == MANUAL
                       else "already on the watchlist")
        if not why:
            continue
        if escalate(r["chain"], r["token"], why):
            out["escalated"] += 1
            out["by"][why.split(" since")[0][:40]] = \
                out["by"].get(why.split(" since")[0][:40], 0) + 1
    # STAMPED WHETHER OR NOT ANYTHING CAME OF IT. "We looked and the
    # evidence was not there yet" is the normal outcome and it is what
    # moves a candidate to the back of the queue; stamping only the
    # escalated ones would leave the rest first in line for ever and
    # starve the queue exactly as `seen_at DESC` did.
    for batch in _chunks([(r["chain"], r["token"]) for r in rows]):
        clause, args = _pairs(("chain", "token"), batch)
        engine.execute(
            f"UPDATE radar_candidates SET evaluated_at=? WHERE {clause}",
            (t, *args), write=True)
    return out


# ------------------------------------------------ the exit from the funnel --
#
# THE FUNNEL HAD NO EXIT, and that is the whole of section A1-A5. `sweep`
# found tokens, `evaluate_candidates` promoted the ones the evidence
# justified, and `escalate` wrote `token_watches` -- the engine's own
# record, which the dashboard reads. Nothing then happened.
#
# The judges that alert on a whale DCA, a dormant wallet re-entering or a
# freshie buying run over `audit/watch.py`'s registry, and NOTHING EVER PUT
# A RADAR PROMOTION INTO IT. So a token the radar had decided was worth
# watching was not, in fact, watched: no trade on it was ever looked at,
# and no card could ever be produced for it. The radar was a funnel that
# ended in a table.
#
# WHY A BRIDGE RATHER THAN A CALL INSIDE `escalate`. Opening a real watch
# resolves a pool and reads a market cap -- `watch.add` is async and spends
# provider calls. `escalate` is synchronous and runs inside the evaluation
# pass, where the rule is that the first stage costs nothing. So the
# promotion is RECORDED there and COMPLETED here, from the async worker
# that already drives the radar, bounded per pass.

#: How long a radar-opened watch runs before it expires like any other.
RADAR_WATCH_SECONDS = 12 * 3600

#: How many promotions one pass will open watches for. A bound rather than
#: a drain: each one is a pool resolution and a market read, and a backlog
#: arriving at once must not turn a free first stage into a bill.
WATCH_OPENS_PER_PASS = 5


@safe(list)
def pending_watches(limit: int = WATCH_OPENS_PER_PASS) -> list[dict]:
    """Promotions that have not been given a live watch yet."""
    return engine.query(
        "SELECT * FROM radar_candidates WHERE state=? AND watch_opened_at "
        "IS NULL ORDER BY COALESCE(escalated_at, seen_at) DESC LIMIT ?",
        (ESCALATED, int(limit))) or []


async def open_escalated_watches(client, limit: int = WATCH_OPENS_PER_PASS,
                                 chats: list | None = None) -> dict:
    """Give every radar promotion a LIVE watch, and say that it happened.

    Two things, because they are the same event: the watcher starts
    looking at trades on the token, and `ops/` gets a signal it can route.
    Neither may take the pass down -- a promotion that cannot open a watch
    is reported, not raised, exactly as every other writer here behaves.
    """
    out = {"opened": 0, "failed": 0, "signalled": 0, "pending": 0}
    rows = pending_watches(limit) or []
    out["pending"] = len(rows)
    if not rows:
        return out
    try:
        import config
        from services import watch_service
    except Exception as e:                                   # noqa: BLE001
        print("[radar] watch bridge unavailable", type(e).__name__, str(e)[:90])
        return out
    rooms = [c for c in (chats if chats is not None
                         else (getattr(config, "CHAT_IDS", None) or []))]
    for r in rows:
        token, chain = r.get("token"), r.get("chain")
        opened = None
        for chat_id in rooms:
            try:
                got = await watch_service.start(
                    client, token, chat_id, seconds=RADAR_WATCH_SECONDS)
            except Exception as e:                           # noqa: BLE001
                print("[radar] watch failed", token[:12],
                      type(e).__name__, str(e)[:90])
                continue
            # `extended` is a success: the room was already watching it,
            # which is the outcome this bridge wanted anyway.
            if got and (got.get("ok") or got.get("extended")):
                opened = True
        if opened:
            out["opened"] += 1
        else:
            out["failed"] += 1
        # STAMPED EITHER WAY, so a token no room could watch is not
        # retried on every pass for ever. The failure is counted and
        # printed; a permanent retry loop would be the expensive kind of
        # silence.
        engine.execute(
            "UPDATE radar_candidates SET watch_opened_at=?, updated_at=? "
            "WHERE chain=? AND token=?",
            (_now(), _now(), chain, token), write=True)
        # The ENGINE's watch id, which `escalate` already opened -- the
        # one the dashboard links to. `watch_service.start` answers about
        # a room's watch and carries no id, so taking it from there would
        # put nothing in the card.
        wid = (U.get_watch(chain, token) or {}).get("id")
        if await _announce_promotion(r, wid, rooms):
            out["signalled"] += 1
    return out


async def _announce_promotion(cand: dict, watch_id, rooms: list) -> bool:
    """One routable signal per promotion. Never raises into the pass."""
    try:
        from ops import producers
        sig = producers.radar_promotion(
            cand, watch_id=(watch_id if isinstance(watch_id, int) else None),
            chats=rooms)
        if not sig:
            return False
        got = await producers.emit(sig)
        return bool((got or {}).get("sent") or (got or {}).get("ok"))
    except Exception as e:                                   # noqa: BLE001
        # OPS IS OFF BY DEFAULT. Not being able to announce a promotion is
        # not a reason to fail the promotion, which is already durable.
        print("[radar] promotion not announced",
              type(e).__name__, str(e)[:90])
        return False


# --------------------------------------------------------- the scanner ----
#
# §3: "Do NOT treat Radar as 'Choose a coin category.' Treat Radar as
# 'Define exact measurable conditions under which a token becomes
# interesting.'" The funnel above STORES what matched; this shows the whole
# universe being judged, including what did not and why.
#
# COMPUTED, NEVER STORED. Rejections are not written down -- there are
# hundreds of thousands of them, they change every sweep, and a table of
# "tokens that failed yesterday's threshold" is a table nobody can use.
# The universe is a read we already do and `passes` is pure arithmetic, so
# the scanner view is recomputed on demand and costs one indexed query.
#
# WHICH MEANS AD-HOC BOUNDS ARE FREE. A preset is one saved set of bounds
# (§3F); this takes the same shape either way, so the screen can evaluate
# something nobody has saved yet without writing anything.

def evaluate_universe(bounds: dict | None = None, *, chain: str | None = None,
                      limit: int = PER_PASS,
                      since_hours: int = UNIVERSE_DAYS * 24,
                      against: list | None = None,
                      band_bounds: dict | None = None,
                      skip_unanswerable: bool = False) -> dict:
    """Judge the whole universe. Spends nothing.

    TWO MODES, and the default is the useful one:

    * `against` -- a list of presets. A token QUALIFIES if it matches ANY
      of them, and the row says WHICH. This is what "qualifying tokens"
      should have meant all along: the screen showed the raw feed with
      "meets every condition" against no conditions at all, which reads as
      an endorsement of a minute-old pool holding $900.
    * `bounds` -- one ad-hoc set, for looking at a single filter.

    With neither, every row passes, and the caller is told so rather than
    being handed a list that looks judged.

    Returns every token considered with its verdict and, when it failed,
    the reason from EACH filter it was tried against -- §3E wants "why did
    RayTrack flag this" answerable, and "why did it not" equally so.
    """
    rows = from_deployments(since_hours=since_hours, limit=int(limit),
                            include_watched=True,
                            chain=chain)
    sets = []
    if against:
        for p in against:
            q = dict(p)
            if chain:
                q["chain"] = chain
            sets.append((p.get("name") or "filter", q))
    else:
        q = dict(bounds or {})
        if chain:
            q["chain"] = chain
        sets.append((None, q))
    # THE CONDITIONS THIS UNIVERSE CANNOT ANSWER, named either way and
    # set aside only when asked. A holder floor against a feed that
    # carries no holder counts rejects every row -- correctly, since
    # unknown is not zero -- so ONE of them reports "judged 200, 0
    # qualified" and the board reads as broken rather than as
    # misconfigured. Reported as "earlier it was showing a lot of
    # plays, now its just not showing anything".
    #
    # Never automatic. Dropping a condition somebody set, silently, is
    # the kind of help that makes a filter impossible to trust.
    # JUDGED OVER THE SWEPT UNIVERSE ONLY. "This condition can never
    # match" is a statement about what the LAUNCH FEED carries, and a
    # watched token dragged in from outside the window -- which may
    # have no reading at all -- says nothing about that. Including them
    # made a perfectly good filter report itself broken.
    swept = [r for r in rows if not r.get("watched")] or rows
    dead: dict = {}
    for _name, _q in sets:
        dead.update(unanswerable_bounds(_q, swept))
    if skip_unanswerable and dead:
        sets = [(n, {k: v for k, v in q.items() if k not in dead})
                for n, q in sets]
    unfiltered = not against and not (bounds or {})

    swept_why: set = set()
    out: dict = {"considered": 0, "qualified": 0, "rejected": 0,
                 "why": {}, "rows": [], "filters": [n for n, _ in sets if n],
                 "floor_mc": MIN_MC_USD,
                 # WHAT THE UNIVERSE ACTUALLY GATES ON now: a pool
                 # with something in it. The page said "$100,000 or
                 # more" and that stopped being true.
                 "floor_liq": UNIVERSE_MIN_LIQ_USD,
                 # THE WINDOW ACTUALLY SWEPT, not the constant. The
                 # default was widened to 30 days and the route kept its
                 # own hardcoded 48 hours, so the page printed "pools
                 # from the last 30 days" over a two-day scan -- the
                 # sentence was read from the server precisely so it
                 # could not drift, and it drifted anyway because the
                 # server reported an intention rather than a fact.
                 "window_days": round(since_hours / 24.0, 1),
                 "socials": socials_coverage(rows),
                 # Which bounds this universe cannot answer, so the
                 # page can offer to set them aside rather than only warn.
                 "unanswerable": sorted(dead),
                 # The same keys as words somebody can read.
                 "labels": {k: bound_labels().get(k, k) for k in dead},
                 "skipped_unanswerable": bool(skip_unanswerable and dead),
                 # Conditions the source gate makes impossible, in words.
                 "conflicts": [c for _n, q in sets
                               for c in gate_conflicts(q)],
                 "unfiltered": unfiltered}
    # TWO QUERIES FOR THE WHOLE PAGE, not two per row. This loop asked
    # `U.get_watch` and then `radar_candidates` once PER TOKEN, so a
    # 500-row scan was a thousand round trips -- on a panel the browser
    # polls. Read up front, keyed, and looked up in memory.
    keys = [((r.get("chain") or ""), r.get("token")) for r in rows
            if r.get("token")]
    watched: set = set()
    states: dict = {}
    if keys:
        marks = ",".join("(?,?)" for _ in keys)
        flat: list = []
        for ch, tok in keys:
            flat += [ch, tok]
        try:
            watched = {(w.get("chain"), w.get("token")) for w in (
                engine.query(
                    f"SELECT chain, token FROM token_watches "
                    f"WHERE (chain, token) IN ({marks}) "
                    f"AND status IN ({','.join('?' for _ in U.OPEN_WATCH_STATES)})",
                    (*flat, *U.OPEN_WATCH_STATES)) or [])}
            # The NEWEST candidate per token, which is what the per-row
            # query's `ORDER BY id DESC LIMIT 1` meant.
            for c in (engine.query(
                    f"SELECT chain, token, state, id FROM radar_candidates "
                    f"WHERE (chain, token) IN ({marks}) ORDER BY id ASC",
                    tuple(flat)) or []):
                states[(c.get("chain"), c.get("token"))] = c.get("state")
        except Exception as e:                               # noqa: BLE001
            # A batched read that fails must not take the scan with it:
            # the state column is a decoration on a row whose verdict is
            # already decided.
            print("[radar] state lookup unavailable",
                  type(e).__name__, str(e)[:90])

    for r in rows:
        out["considered"] += 1
        matched, reasons = [], []
        for name, q in sets:
            ok, why = passes(q, r)
            if ok:
                matched.append(name or "matched")
            else:
                reasons.append(f"{name}: {why}" if name else why)
        ok = bool(matched)
        if ok:
            out["qualified"] += 1
        else:
            out["rejected"] += 1
            # ONCE PER TOKEN PER REASON. Nine presets all refusing one
            # pool for thin liquidity is one fact about the feed, not
            # nine -- keying the dict alone still incremented nine times,
            # so the summary read "thin liquidity 9" about ONE token and
            # a panel of twenty launches reported hundreds of failures.
            for key in {why.split(": ", 1)[-1] for why in reasons}:
                out["why"][key] = out["why"].get(key, 0) + 1
                if not r.get("watched"):
                    swept_why.add(key)
        key = (r.get("chain"), r.get("token"))
        state = None
        if key in watched:
            state = "watching"
        elif states.get(key) is not None:
            state = str(states[key]).lower()
        # THE ROW SAYS WHAT IS WRONG WITH THE TOKEN, not what is wrong
        # with it nine times. Prefixing each reason with its preset made
        # the cell "Microcap: thin liquidity; Dev is out: thin liquidity;
        # Fresh: thin liquidity" -- one fact, three times, truncated
        # before the second fact ever appeared. Deduped in order, so a
        # token stopped by two different things still says both.
        seen, plain, blind = set(), [], []
        for why in reasons:
            bare = why.split(": ", 1)[-1]
            if bare in seen:
                continue
            seen.add(bare)
            # A MISSING FIELD IS A FACT ABOUT US, NOT ABOUT THE TOKEN, so
            # it goes last. `passes` is right to refuse -- unknown is not
            # zero -- but a row reading "quiet (no volume_24h in the
            # listing)" when the same token is also far too large says
            # the least useful of the two things first, and only three
            # reasons are shown.
            (blind if "in the listing" in bare else plain).append(bare)
        plain += blind
        out["rows"].append({**r, "passed": ok, "matched": matched,
                            "why": ("; ".join(plain[:3]) if plain
                                    else "matched"),
                            "state": state})
    out["rows"].sort(key=lambda x: (not x["passed"], x.get("age_sec") or 0))
    # A CONDITION THAT CAN ONLY EVER REJECT. `passes` says "(no X in the
    # listing)" when it refuses for a field the universe does not carry,
    # and a filter resting on one of those finds nothing however the
    # market is behaving. The sweep has named this for itself since the
    # funnel was built; the SCREEN never did, so "0 qualified" read as a
    # quiet two days when it was a holders floor against a feed that
    # carries no holder counts.
    # WHERE THE UNIVERSE SITS, by size. Asked for as: "separate them on
    # categories like less than 15k, 50k, 100k then 500k, 1m then 5m
    # like this for market cap or make a distribution."
    #
    # Over what was CONSIDERED, not over what qualified: the point of it
    # is to show that a filter is pointed at an empty band, which a
    # distribution of the survivors cannot do -- it would be empty too.
    #: TWO NUMBERS PER BAND, and the difference between them is the
    #: whole point. `n` is how many were CONSIDERED there -- which is
    #: what shows a filter aimed at an empty band, and cannot be
    #: computed from the survivors. `passed` is how many of those meet
    #: the filter, which is what pressing the band shows.
    #:
    #: Reported twice, from opposite directions: first "I am just
    #: looking at numbers but not able to access them" (the band
    #: counted rejects the list would not show), then "I have put
    #: liquidity minimum 5000, yet there are some plays with liq 4k"
    #: (the first fix made the list show rejects, so it contradicted
    #: the filter). One number cannot answer both; two can.
    bands: dict = {b[1]: 0 for b in MC_BANDS}
    passed_in: dict = {b[1]: 0 for b in MC_BANDS}
    for k in ("unpriced", BELOW_FLOOR):
        bands[k] = passed_in[k] = 0
    for r in out["rows"]:
        mc = r.get("mc")
        if mc is None:
            bands["unpriced"] += 1
            passed_in["unpriced"] += 1 if r.get("passed") else 0
            continue
        # UNDER THE FLOOR IS ITS OWN BAND, not the bottom of the first
        # one. Only a hand-picked token can be here, and counting it as
        # "100k-250k" is both a wrong label and a count the page cannot
        # reproduce from the range the band reports.
        if float(mc) < MIN_MC_USD:
            bands[BELOW_FLOOR] += 1
            passed_in[BELOW_FLOOR] += 1 if r.get("passed") else 0
            continue
        for ceiling, label in MC_BANDS:
            if ceiling is None or float(mc) < ceiling:
                bands[label] += 1
                passed_in[label] += 1 if r.get("passed") else 0
                # A TOKEN IS IN ONE BAND. Without this the loop kept
                # going and a $120k launch was counted into 100k-250k AND
                # 250k-500k AND 500k-1M AND 1M-5M AND 5M+ -- every band
                # at or above its own. So the chips did not add up to the
                # universe, the big bands were inflated by everything
                # smaller, and pressing one showed a list far shorter
                # than the number on it. Reported as "if I click under
                # 250, I still see 5m, 10m market cap coins, and they
                # are confusing": the count promised them.
                break
    # EACH BAND CARRIES ITS OWN RANGE, so clicking one filters by number
    # rather than by parsing its label back into a pair of bounds.
    lo = MIN_MC_USD
    out["bands"] = []
    # A BAND OUTSIDE YOUR OWN RANGE IS A CHIP THAT CANNOT MEAN ANYTHING.
    #
    # The band list used to be the fixed `MC_BANDS` anchored to the module
    # floor, whatever the operator's filter said. With the shipped
    # $250K-$5M range that offered "under 100k", "100k-250k" and "5M+" --
    # three chips entirely outside the range, two of them holding tokens,
    # and "5M+" reading "0 / 2" for ever because the filter can never pass
    # anything above its own ceiling. Reported as "I still see unwanted
    # categories and no plays under 5m+ category".
    #
    # This is the rule already written forty lines up, applied to the
    # chips: a checkbox that cannot fire must not exist. A band is offered
    # when it OVERLAPS [min_mc, max_mc]; the band is still the size
    # question WITHIN that, which is what the earlier report ("if I click
    # under 250, I still see 5m, 10m market cap coins") asked for, so the
    # two rules fit together rather than fighting.
    # `band_bounds` when the caller has one, because pressing a band
    # STRIPS the market-cap range out of `bounds` -- the band becomes the
    # size question -- and building the chip list from the stripped copy
    # put "under 100k" back the moment anybody pressed a chip.
    _bb = band_bounds if band_bounds is not None else (bounds or {})
    mn = _bb.get("min_mc")
    mx = _bb.get("max_mc")

    def _offered(blo, bhi) -> bool:
        # Half-open [blo, bhi); None means unbounded on that side.
        if mx is not None and blo is not None and float(blo) >= float(mx):
            return False          # the whole band sits above the ceiling
        if mn is not None and bhi is not None and float(bhi) <= float(mn):
            return False          # the whole band sits below the floor
        return True

    # Shown only when something is in it AND the range admits it: a band
    # nobody can land in is a chip that says nothing.
    if bands[BELOW_FLOOR] and _offered(None, MIN_MC_USD):
        out["bands"].append({"label": BELOW_FLOOR, "n": bands[BELOW_FLOOR],
                             "passed": passed_in[BELOW_FLOOR],
                             "lo": None, "hi": MIN_MC_USD})
    for ceiling, lb in MC_BANDS:
        if _offered(lo, ceiling):
            out["bands"].append({"label": lb, "n": bands[lb],
                                 "passed": passed_in[lb],
                                 "lo": lo, "hi": ceiling})
        if ceiling is not None:
            lo = ceiling
    out["bands"].append({"label": "unpriced", "n": bands["unpriced"],
                         "passed": passed_in["unpriced"],
                         "lo": None, "hi": None})

    # Same reasoning: a reason only the watched extras produced is not
    # evidence that the filter cannot fire over the feed.
    out["unfireable"] = sorted(
        {w for w in out["why"] if "in the listing" in w
         and w in swept_why},
        key=lambda w: -out["why"][w])
    return out


#: The bounds the scanner offers, grouped as §3C asks, with the unit each
#: is expressed in. ONE list, read by the API and by the page, because two
#: lists of filter names is the drift trap with extra steps -- a bound the
#: screen offers and the filter does not answer is a control that silently
#: does nothing.
#: THE CONTROLS THE SCREEN OFFERS -- a curated four, not all of them.
#:
#: Asked for after the first attempt shipped every bound `passes` can
#: answer as its own min/max pair: "more parameters != better Radar ...
#: it should NOT feel like a database administration screen". So this is
#: a SECOND list, deliberately, and the two are not the same thing:
#: `FILTER_GROUPS` stays the complete set the filter can answer and the
#: presets can carry, and this is the subset worth putting in front of
#: somebody building a radar. Extra API richness goes to scoring and
#: explanation, not to the form.
#:
#: `bound` names a key `passes` really reads -- a test asserts it, the
#: same way it does for FILTER_GROUPS -- so a control here cannot be one
#: the filter ignores.
#:
#: `unavailable` entries are shown DISABLED with the reason printed.
#: `services.md` says a checkbox that cannot fire must not exist, and its
#: own precedent says the way to have one anyway is to print the limit on
#: the form rather than ship a dead control. An operator asking "where is
#: sniper %" deserves the answer on the screen.
CONTROL_TABS = (
    {"key": "protocols", "label": "Protocols", "controls": (
        # FROM THE REGISTRY, not by hand. This list had drifted from the
        # one table that knows what a launchpad is: `raydium` and
        # `uniswap` are not entries there at all, so picking either asked
        # for an origin nothing could ever be attributed to -- a chip that
        # cannot fire, which `services.md` says must not exist -- and
        # `bonk` was not one of Bonk.fun's spellings, so that one missed
        # every row too.
        {"kind": "chips", "label": "Launchpad", "bound": "dex",
         # (value, label) pairs: the key is what the filter stores and
         # the display name is what the button says. The key alone put
         # "meteora dbc" on a button for a platform called "Meteora DBC".
         "options": tuple((o["key"], o["label"])
                          for o in _launchpad_options())},
        # "All the tokens whose dex has been paid ... they have to be
        # shown here." Paying for a DexScreener profile or a boost costs
        # real money and is done by somebody who wants the token found.
        # It is not a verdict on the token -- plenty of paid profiles are
        # exit liquidity with a logo -- but it separates a team that
        # spent on being seen from the forty thousand pools a day nobody
        # is behind.
        {"kind": "tristate", "label": "Paid DexScreener", "bound": "dex_paid",
         "options": (("", "Any"), ("1", "Only tokens that paid"),
                     ("0", "Only tokens that have not")),
         "why": "a profile or a boost somebody bought on DexScreener — "
                "read from its own feed, not from the launch feed"},
    ), "unavailable": (
        {"label": "Quote token",
         "why": "the launch feed names the pool, not what it trades against"},
    )},
    # "add audit on metrics". The Audit tab held three controls and the
    # Metrics tab held nine, and nobody setting up a radar thinks of
    # "market cap" and "has the dev dumped" as two different screens --
    # both are conditions on the token in front of you. One tab, in the
    # order the question gets asked: what is it worth, how does it
    # trade, who is holding it, and is the dev still in.
    #
    # The Audit tab is GONE rather than kept as a duplicate. There is
    # exactly one filter configuration, so the same bound on two tabs
    # would be one value with two homes -- harmless to the data and
    # confusing to read, which is how the per-tab preset model that was
    # rejected got started.
    {"key": "metrics", "label": "Metrics", "controls": (
        # THE FLOOR IS STATED ON THE CONTROL. A box that silently
        # ignores what is typed into it is worse than one that is not
        # there, so the minimum says where it starts and the scanner
        # drops everything under it before judging.
        # LABELLED FOR WHAT IT ACTUALLY FILTERS. The launch feed
        # carries FDV, not market cap, and this bound reads
        # `fdv_usd` -- `from_deployments` has said so in a comment
        # for a long time while the control said "Market cap". For a
        # token with most of its supply locked those are different
        # numbers, and a ceiling set against one was being applied to
        # the other: a $4.76M detection FDV cleared a $500k ceiling
        # by nine times and the launch was never looked at.
        {"kind": "range", "label": "FDV at detection", "unit": "usd",
         "min": "min_mc", "max": "max_mc",
         # NO FLOOR ANY MORE. It was `MIN_MC_USD`, which clamped
         # anything typed below $100,000 back up to it -- so the one
         # number an operator most wants to lower could not be lowered.
         # The universe stopped gating on birth FDV in .332; market cap
         # is this filter's decision now, at whatever level you set.
         "why": "the launch feed reports FDV at detection, not market "
                "cap now — a pool that grew is judged on the newer "
                "reading when we have one",},
        {"kind": "range", "label": "Liquidity", "unit": "usd",
         "min": "min_liquidity", "max": "max_liquidity"},
        {"kind": "range", "label": "Volume 24h", "unit": "usd",
         "min": "min_volume", "max": "max_volume"},
        # AGE IS A CHOICE, NOT A NUMBER TO TYPE. Reported: "It should be
        # a filter on how many hours old, and etc. not a specific
        # number... greater than less than."
        #
        # Right: nobody wants a token "between 7 and 31 hours old". The
        # question is always younger-than or older-than some round
        # figure, and two empty boxes made you invent one. The buckets
        # live HERE rather than in the browser for the same reason every
        # other bound does -- a range the page offers and `passes` does
        # not answer is a control that silently does nothing.
        #
        # Each value is "minHours:maxHours", either side optional, so a
        # pick is still just `min_age_sec` and `max_age_sec` underneath
        # and the filter needed no new field at all.
        {"kind": "picks", "label": "Token age", "unit": "hours",
         "min": "min_age_sec", "max": "max_age_sec",
         "options": (("", "Any"), ("0:1", "< 1h"), ("0:6", "< 6h"),
                     ("0:24", "< 24h"), ("0:72", "< 3d"),
                     ("24:168", "1–7d"), ("168:", "> 7d"))},
        {"kind": "range", "label": "Buys", "unit": "count",
         "min": "min_buys", "max": "max_buys"},
        {"kind": "range", "label": "Sells", "unit": "count",
         "min": "min_sells", "max": "max_sells"},
        {"kind": "range", "label": "Holders", "unit": "count",
         "min": "min_holders", "max": "max_holders"},
        {"kind": "range", "label": "Wallets we track bought", "unit": "count",
         "min": "min_tracked_buyers", "max": None},
        {"kind": "tristate", "label": "Dev sold", "bound": "dev_sold",
         "options": (("", "Any"), ("1", "Has sold"), ("0", "Still holding"))},
        {"kind": "range", "label": "Dev holds", "unit": "pct",
         "min": "min_dev_pct", "max": "max_dev_pct"},
        {"kind": "toggle", "label": "Hide flagged risky", "bound": "hide_risky",
         "why": "Drops tokens our own validator rated high or critical. A "
                "token nobody validated is NOT dropped."},
    ), "unavailable": (
        {"label": "Known bot",
         "why": "bot scoring is per WALLET here, and a launch has no wallet yet"},
        {"label": "Fresh-wallet buys",
         "why": "a buyer's age is read per wallet; the universe is a day of launches"},
        {"label": "Top-10 holders %",
         "why": "needs the holder list, which is a scan per token"},
        {"label": "Snipers %", "why": "needs the first blocks of trades per token"},
        {"label": "Bundles %", "why": "needs the first blocks of trades per token"},
    )},
    # REPORTED: "no tick for x, telegram website, needs a redo". It was
    # an empty tab with an apology on it, and the apology was half
    # right: the launch feed really does not carry socials, but the
    # PRICE index does and `audit/market` has been parsing them all
    # along with nowhere to store them. Four columns later it has.
    #
    # What the apology got wrong is that "we cannot get this" and "we
    # have not got this yet for most rows" are different sentences, and
    # only the second one is true. So the controls exist, and the
    # coverage travels with them (`socials_coverage`) so the tab can say
    # how much of the universe it can actually speak for -- the honest
    # version of a control whose reach is partial, rather than no
    # control at all or one that pretends.
    {"key": "socials", "label": "Socials",
     "note": "Filled by market reads that already happened — a watch sweep "
             "or “Read now”. A token nobody has read is UNKNOWN, not "
             "“has none”, and asking for one of these excludes it.",
     "controls": (
        {"kind": "tristate", "label": "X / Twitter", "bound": "has_twitter",
         "options": (("", "Any"), ("1", "Has one"), ("0", "Has none"))},
        {"kind": "tristate", "label": "Telegram", "bound": "has_telegram",
         "options": (("", "Any"), ("1", "Has one"), ("0", "Has none"))},
        {"kind": "tristate", "label": "Website", "bound": "has_website",
         "options": (("", "Any"), ("1", "Has one"), ("0", "Has none"))},
    ), "unavailable": (
        {"label": "Follower counts / account age",
         "why": "needs X's API, which is not a free tier any more"},
    )},
)


FILTER_GROUPS = (
    {"key": "market", "label": "Market", "bounds": (
        {"key": "mc", "label": "Market cap", "unit": "usd",
         "min": "min_mc", "max": "max_mc"},
        {"key": "liquidity", "label": "Liquidity", "unit": "usd",
         "min": "min_liquidity", "max": "max_liquidity"},
        {"key": "age", "label": "Token age", "unit": "hours",
         "min": "min_age_sec", "max": "max_age_sec"},
        # Both free from the deployment feed's own row since `.260`. They
        # are in MARKET rather than ACTIVITY because they are the pool's
        # numbers, not counts of trades this bot saw -- a token can have
        # $400K of volume and no trade in our `trades` table at all.
        {"key": "volume", "label": "Volume 24h", "unit": "usd",
         "min": "min_volume", "max": "max_volume"},
        {"key": "change_24h", "label": "Price change 24h", "unit": "pct",
         "min": "min_change_24h", "max": "max_change_24h"},
    )},
    {"key": "activity", "label": "Activity", "bounds": (
        {"key": "tx", "label": "Transactions", "unit": "count",
         "min": "min_tx", "max": "max_tx"},
        {"key": "buys", "label": "Buys", "unit": "count",
         "min": "min_buys", "max": "max_buys"},
        {"key": "sells", "label": "Sells", "unit": "count",
         "min": "min_sells", "max": "max_sells"},
        {"key": "buy_ratio", "label": "Buys per sell", "unit": "ratio",
         "min": "min_buy_ratio", "max": None},
        {"key": "unique_buyers", "label": "Unique buyers",
         "unit": "count", "min": "min_unique_buyers",
         "max": "max_unique_buyers"},
        {"key": "tracked_buyers", "label": "Wallets we track",
         "unit": "count", "min": "min_tracked_buyers", "max": None},
    )},
    {"key": "holders", "label": "Holder structure", "bounds": (
        {"key": "holders", "label": "Holders", "unit": "count",
         "min": "min_holders", "max": "max_holders"},
    )},
    {"key": "dev", "label": "Dev", "bounds": (
        {"key": "dex_paid", "label": "Paid DexScreener", "unit": "tristate",
         "min": "dex_paid", "max": None},
        {"key": "dev_sold", "label": "Dev has sold", "unit": "tristate",
         "min": "dev_sold", "max": None},
        {"key": "dev_pct", "label": "Dev holds", "unit": "pct",
         "min": "min_dev_pct", "max": "max_dev_pct"},
        # On the screen since the Audit tab existed and missing from
        # this list the whole time, which made "every bound the filter
        # answers" false by one.
        {"key": "hide_risky", "label": "Hide flagged risky",
         "unit": "tristate", "min": "hide_risky", "max": None},
    )},
    {"key": "source", "label": "Source", "bounds": (
        {"key": "dex", "label": "Launchpad", "unit": "text",
         "min": "dex", "max": None},
    )},
    # Here because this list is "every bound the filter answers", and
    # leaving the three socials off it after `passes` learned them
    # would make the list wrong in the one way it exists to prevent --
    # a preset that silently cannot carry a condition the screen sets.
    {"key": "socials", "label": "Socials", "bounds": (
        {"key": "has_twitter", "label": "Has an X account",
         "unit": "tristate", "min": "has_twitter", "max": None},
        {"key": "has_telegram", "label": "Has a Telegram",
         "unit": "tristate", "min": "has_telegram", "max": None},
        {"key": "has_website", "label": "Has a website",
         "unit": "tristate", "min": "has_website", "max": None},
    )},
)
