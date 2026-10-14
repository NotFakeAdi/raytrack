"""The GOOD-WALLET ROSTER: which wallets RayTrack calls good today, and what
changed (the owner's request, `.399`).

    "...then our system filters out good wallets accordingly, and sends log
    in Home group basically an update alert of what wallet was added to good
    category and what was removed etc."

ONE STORE, ONE CATEGORY. Wallets live in one place -- the registry
(`wallets`) with each sighting's provenance (`wallet_observations`) and each
wallet's stored verdict (`wallet_verdicts`). The roster is a CATEGORY over
that store, `wallet_roster`, one row per wallet that is good right now, and
never a second wallet list: a wallet that stops being good loses its roster
row and keeps everything else -- registry entry, verdict, trades, plays,
tracking. Dormant wallets are never deleted by anything here.

ONE DEFINITION OF GOOD (`judge` / `is_good`), read from STORED verdict
columns only -- never a ledger replay, never a provider:
  * GOOD     trader quality CONSISTENT, PROVEN or EXCEPTIONAL; or LIFETIME
             quality PROVEN or EXCEPTIONAL (a proven wallet in a weak
             quarter is still a proven wallet -- section 29 keeps the
             lifetime ladder apart from recent form for exactly this); or
             the QUIET ROUTE (`quiet_route`, 2026-10-14): a 90-day form
             that is silence (`silent_form`) with a lifetime CONSISTENT+
             record -- "proven dormant" when DORMANT, else "consistent ·
             quiet". Silence only: a weak quarter never qualifies;
  * vetoed   by DO_NOT_FOLLOW on any basis, by a POOR concern, and above
             all by infrastructure / not-a-trader (`follow_basis`
             `not_a_trader`) -- an exchange is never a good trader;
  * UNKNOWN  no verdict, or a verdict carrying neither quality: unknown is
             not good AND NOT BAD. It never enters the roster and never
             knocks a wallet out of it.

WHERE IT IS DECIDED. `wallet_evaluator.refresh_verdicts` -- the one place a
verdict is written -- calls `observe` after each write. `observe` compares
the new stored row against the ROSTER TABLE, not against the previous
verdict: the previous row may have been reached under an older rules
version, in an older vocabulary, and "changed since last time" must mean
"changed since the roster last said so". The roster row is the lock: the
INSERT that adds and the DELETE that removes each record their event only
when they changed a row.

THE SILENT BASELINE -- why the first run does not flood the Home group.
A change is recorded `silent=1`, and never announced, while EITHER
  * a re-assessment wave is running: some stored verdict the sweep can
    reach still carries `quality_version` < `wallet_verdicts.VERSION`
    (a rules change re-assesses every wallet, and "re-graded under new
    rules" is not news about any wallet); or
  * the roster has not had its complete build at this VERSION. The table
    starts empty, so without this every wallet already good would be
    "added" the first time its verdict refreshed. `build` reconciles the
    roster against every stored verdict at once, silently, as soon as no
    wave is running, and stamps the version it built at (`schema_meta`
    `wallet_roster_baseline`). A later VERSION bump runs the same cycle.
`baseline()` says which state holds; /health reports it.

THE UPDATE (`digest_pass`, on the wallet-alpha clock). At most every
`ROSTER_DIGEST_MIN` minutes: the unannounced, non-silent changes, NETTED --
a wallet added and removed inside one window (or removed and re-added) said
nothing and is dropped -- become ONE card (`render.roster_update_card`) to
the Home group through ops delivery (`wallet_alpha_alerts.roster_update`,
category WALLET_ROSTER_UPDATE). Changes are marked announced ONLY once the
delivery layer accepted the card; with ops off or every send failing they
stay pending and /health says why.

FOUR SECTIONS, ONE CARD (owner, 2026-10-14: "distinguish a wallet newly
discovered, newly promoted, and a previously good wallet demoted"):
  * PROMOTED (🟢) an ADDED change, with where it was found (`found_from`)
    and its win rate beside the realised P&L;
  * DEMOTED  (🔴) a REMOVED change whose record turned (`judge`'s why, in
    words);
  * QUIET    (💤) a REMOVED change while the wallet is quiet and unvetoed
    (`went_quiet`): its lifetime record is under CONSISTENT, so the quiet
    route could not hold it (one with a lifetime CONSISTENT+ record stays
    good). It keeps everything, is never counted in the head's "−N" and is
    never worded as a removal;
  * NEW      (👁️) wallets FIRST judged since the last accepted card
    (`wallet_verdicts.first_assessed_at`) that a scan, a Discovery run, a
    top-traders walk or a winner's early buyers found (`DISCOVERY_KINDS`):
    a COUNT on the card's sub line, naming at most the top few worth
    watching -- never one card per wallet. Discoveries alone send a card
    only when one is worth watching; otherwise the count waits, the cursor
    unmoved, and rides the next card.
"""
from __future__ import annotations

import asyncio
import time

import config
from data import engine
from data.models import norm_address
from data.repo import safe
from services import wallet_quality as _wq

GOOD, NOT_GOOD, UNKNOWN = "GOOD", "NOT_GOOD", "UNKNOWN"
ADDED, REMOVED = "ADDED", "REMOVED"

#: The baseline's states: a re-assessment WAVE is running, the roster has not
#: been BUILDING at this verdict version yet, or LIVE (changes are announced).
WAVE, BUILDING, LIVE = "WAVE", "BUILDING", "LIVE"

#: `schema_meta` keys: the verdict VERSION the roster was last fully built
#: at, and when the last update card was accepted.
BASELINE_KEY = "wallet_roster_baseline"
DIGEST_KEY = "wallet_roster_digest_at"
#: The discovered section's cursor: verdicts first judged AFTER this time
#: and not yet on an accepted card. Moved only when delivery accepted one.
DISCOVERED_KEY = "wallet_roster_discovered_at"

#: Pending changes one update reads. Anything past it waits for the next.
PENDING_MAX = 5000

#: First verdicts one card's discovered section reads. A bulk re-scan can
#: judge thousands in one window: past this the count is a FLOOR ("at
#: least"), never a total.
DISCOVERED_MAX = 1000

#: Wallets the discovered section names (the rest are its count).
DISCOVERED_TOP = 3

#: Where a wallet must have been FOUND to count as discovered
#: (`services.found_from` kinds): a /scan, a Discovery run, a top-traders
#: walk, a winner's early buyers. A wallet judged because an alert or a
#: person's tracking named it was not discovered by anything.
DISCOVERY_KINDS = ("scan", "discovery", "top_traders", "early_buyer")

#: Latest changes the dashboard lists.
RECENT_DEFAULT = 30


def _now() -> int:
    return int(time.time())


def _list(raw) -> list:
    got = engine.decode(raw) if isinstance(raw, str) else raw
    return [str(x) for x in (got or []) if x] if isinstance(got, list) else []


def _rank(state, floor: str) -> bool:
    return (state in _wq.QUALITY_RANK
            and _wq.QUALITY_RANK[state] >= _wq.QUALITY_RANK[floor])


# ------------------------------------------------------------- the rule --

#: The vetoes `judge` applies before any rung, in its order.
VETO_NOT_A_TRADER = "not_a_trader"
VETO_DO_NOT_FOLLOW = "do_not_follow"
VETO_POOR = "poor"


def veto(v: dict | None) -> str | None:
    """THE veto, ONE rule: which of `judge`'s vetoes holds for a verdict row
    -- not_a_trader (infrastructure or a non-trading wallet), do_not_follow
    (any basis), poor (a POOR concern) -- or None.

    `judge`, `went_quiet` and the roster funnel (`services/roster_funnel`)
    all call this. The funnel used to re-derive it (DO_NOT_FOLLOW or POOR,
    and no `not_a_trader`), so its "vetoed" count could drift from the rule
    that decides the roster. `VETO_SQL` is its SQL twin; the tier test holds
    the two together."""
    v = v or {}
    if v.get("follow_basis") == "not_a_trader":
        return VETO_NOT_A_TRADER
    if v.get("follow_state") == "DO_NOT_FOLLOW":
        return VETO_DO_NOT_FOLLOW
    if "POOR" in _list(v.get("concerns")):
        return VETO_POOR
    return None


#: How a GOOD verdict got there (`judge`'s `route`): trader quality
#: CONSISTENT+, lifetime PROVEN+, or the QUIET route -- a lifetime
#: CONSISTENT+ record whose 90-day form is silence (`quiet_route`).
ROUTE_QUALITY, ROUTE_LIFETIME, ROUTE_QUIET = "quality", "lifetime", "quiet"

#: The quiet route's labels: a DORMANT wallet (quiet against its own
#: rhythm) is the owner's "Good / Proven Dormant"; any other silence is a
#: consistent record that is quiet. Card and dashboard lower-case them.
LABEL_PROVEN_DORMANT = "PROVEN DORMANT"
LABEL_CONSISTENT_QUIET = "CONSISTENT · QUIET"


def quiet_route(v: dict | None) -> bool:
    """THE QUIET ROUTE (owner, 2026-10-14, decided from the roster funnel's
    counterfactual B): a wallet whose 90-day form is SILENCE
    (`silent_form`: QUIET, or DORMANT with no readable 90 days) is judged on
    its LIFETIME ladder -- lifetime CONSISTENT or better qualifies, no
    positive 90-day form needed. CONSISTENT trader quality needs a POSITIVE
    90-day form, and a wallet with no recent closes has none, so before
    this every good wallet that went quiet fell off the roster and a proven
    dormant -- the wallet this product exists to catch waking up -- could
    never be on it. Silence only: a WEAK or FLAT quarter is a record and
    never qualifies. Vetoes are `judge`'s and apply first; a lucky one-trade
    record is capped below CONSISTENT on both ladders, so it never gets here.

    `judge` and `went_quiet` both read this, so a wallet good BECAUSE it is
    quiet with a strong lifetime is never also "went quiet"."""
    v = v or {}
    return (silent_form(v.get("recent_form"), v.get("activity_state"))
            and _rank(v.get("lifetime_quality"), "CONSISTENT"))


def judge(v: dict | None, *, quiet: bool = True) -> dict:
    """{state: GOOD | NOT_GOOD | UNKNOWN, label, why, route} for one STORED
    verdict row. `label` is the quality word a card prints (the verdict's
    own vocabulary); `why` one short reason, never invented; `route` how a
    GOOD verdict got there (ROUTE_*), None otherwise.

    GOOD = trader quality CONSISTENT+ OR lifetime PROVEN+ OR the quiet
    route (`quiet_route`), after the vetoes (`veto`). `quiet=False` turns
    the quiet route off for the roster funnel's counterfactual only
    (`services/roster_funnel.py`); every real caller passes nothing."""
    v = v or {}
    tq, lq = v.get("trader_quality"), v.get("lifetime_quality")
    if not tq and not lq:
        return {"state": UNKNOWN, "label": None, "why": "not assessed yet",
                "route": None}
    concerns = _list(v.get("concerns"))
    follow_why = v.get("follow_why")
    vetoed = veto(v)
    if vetoed == VETO_NOT_A_TRADER:
        return {"state": NOT_GOOD, "label": "NOT A TRADER", "route": None,
                "why": follow_why or "infrastructure or a non-trading wallet"}
    if vetoed == VETO_DO_NOT_FOLLOW:
        if v.get("follow_basis") == "insufficient_evidence":
            # Thin data, worded "not yet": missing history is not a bad
            # record, and the card must not say it is one.
            label = "NOT YET"
        else:
            label = next((c for c in _wq.DO_NOT_FOLLOW_CONCERNS
                          if c in concerns), "DO NOT FOLLOW")
        return {"state": NOT_GOOD, "label": label, "route": None,
                "why": follow_why or "do not follow"}
    if vetoed == VETO_POOR:
        return {"state": NOT_GOOD, "label": "POOR", "route": None,
                "why": follow_why or "a poor record"}
    if _rank(tq, "CONSISTENT"):
        return {"state": GOOD, "label": tq, "route": ROUTE_QUALITY,
                "why": v.get("why") or follow_why or f"trader quality {tq}"}
    form = v.get("recent_form")
    if _rank(lq, "PROVEN"):
        bits = [f"lifetime {lq}"
                + (f", recent form {form}" if form else "")]
        if v.get("why"):
            bits.append(v["why"])
        return {"state": GOOD, "label": f"LIFETIME {lq}",
                "route": ROUTE_LIFETIME, "why": "; ".join(bits)}
    if quiet and quiet_route(v):
        dormant = v.get("activity_state") == "DORMANT"
        # The reason names the LIFETIME record it is judged on and the
        # silence that put it there -- never a recent form it does not have.
        bits = [f"lifetime {lq} record, "
                + ("dormant" if dormant else "quiet")
                + f" (recent form {form})"]
        if v.get("why"):
            bits.append(v["why"])
        return {"state": GOOD, "route": ROUTE_QUIET,
                "label": (LABEL_PROVEN_DORMANT if dormant
                          else LABEL_CONSISTENT_QUIET),
                "why": "; ".join(bits)}
    return {"state": NOT_GOOD, "label": tq or f"LIFETIME {lq}", "route": None,
            "why": follow_why or (f"trader quality {tq} — CONSISTENT or "
                                  f"better is the line" if tq else
                                  f"lifetime {lq}, below PROVEN")}


def is_good(v: dict | None) -> tuple[bool, str]:
    """(good?, why) -- THE definition of a good wallet. Unknown is False
    here and is still not bad: `observe` leaves the roster alone for it."""
    j = judge(v)
    return j["state"] == GOOD, j["why"]


def went_quiet(v: dict | None) -> bool:
    """True when a wallet that is not good (any longer) left while QUIET --
    the one rule for the card's 💤 section. Its 90-day form is silence
    (`silent_form`) and no veto holds it, yet it is not good: since the
    quiet route, that means its LIFETIME record is under CONSISTENT, so
    silence could not carry it. It keeps everything (the module docstring);
    the card says "went quiet", never "removed".

    The COMPLEMENT of the quiet route, on purpose: a wallet good BECAUSE it
    is quiet with a lifetime CONSISTENT+ record (`quiet_route`) stays on the
    roster as "proven dormant" / "consistent · quiet" and is never called
    gone quiet. Never for a vetoed wallet (not a trader, DO NOT FOLLOW,
    POOR: that is a verdict, not silence), never for a WEAK / FLAT form (a
    bad quarter is a record), and never for a row from before recent form
    and activity were stored -- unknown is not claimed as quiet."""
    v = v or {}
    if judge(v)["state"] != NOT_GOOD:
        return False
    if veto(v) or quiet_route(v):
        return False
    return silent_form(v.get("recent_form"), v.get("activity_state"))


def silent_form(form: str | None, activity: str | None) -> bool:
    """The 90-day form is SILENCE, not a record: QUIET (fewer than
    FORM_MIN_POSITIONS closes in 90 days), or a DORMANT wallet whose 90-day
    form could not be read (UNKNOWN). A WEAK or FLAT quarter is a record and
    never silence. The ONE rule for the quiet route (`quiet_route`, so
    `judge`), `went_quiet` and the roster funnel's dormancy section, so the
    three cannot disagree about which wallets are quiet."""
    return form == "QUIET" or (activity == "DORMANT" and form == "UNKNOWN")


# ------------------------------------------------------- worth watching --
#
# THE SECOND TIER (owner, 2026-10-10: "out of 2.4k wallets from discovery it
# shows only one? earlier it was showing 50 ish"). The roster above is strict
# -- 3 CONSISTENT and 4 PROVEN of 2,649 judged wallets on production -- and
# .406 took away the MEASURED-based "Who is good" table the owner had been
# reading, so the Good wallets page fell from ~50 rows to one. WORTH WATCHING
# gives those wallets back WITHOUT a second meaning of good: it is never
# announced, never on the roster, never counted as good anywhere.
#
#   * evidence MEASURED or better (the ranking gate: enough graded positions
#     that the record is a record), AND
#   * a POSITIVE stored realised P&L (unknown is not a profit), AND
#   * not vetoed -- the SAME vetoes `judge` applies: DO_NOT_FOLLOW on any
#     basis, a POOR concern, infrastructure (`follow_basis` not_a_trader),
#   * and not already on the roster (the tiers never overlap).
#
# SQL over the STORED verdict columns, alias `v`, because the lists and
# their counts are one indexed read each; `test_worth_watching_...` holds
# its vetoes to `judge`'s, so the two cannot drift apart. The rungs `judge`
# promotes on (trader / lifetime / the quiet route) have NO SQL twin, on
# purpose: the tier excludes the roster ROW (`ON_ROSTER_SQL`), so a wallet
# good by any route -- the quiet route included -- is never worth watching,
# and a route added to `judge` needs no second copy here.

#: The veto `judge` applies before any rung, as SQL. NULL-safe: a verdict
#: with no follow verdict or no concerns is not vetoed by its absence.
VETO_SQL = ("COALESCE(v.follow_state, '') <> 'DO_NOT_FOLLOW' "
            "AND COALESCE(v.follow_basis, '') <> 'not_a_trader' "
            "AND COALESCE(CAST(v.concerns AS TEXT), '') NOT LIKE '%\"POOR\"%'")

#: On the roster, as SQL over alias `v` (the roster ROW, never a re-reading).
ON_ROSTER_SQL = ("EXISTS (SELECT 1 FROM wallet_roster r0 WHERE "
                 "r0.chain = v.chain AND r0.wallet = v.wallet)")

#: The evidence floor of the worth-watching tier.
WATCH_FLOOR = "MEASURED"


def watch_sql() -> tuple[str, list]:
    """(where, args): worth watching, over the stored verdicts aliased `v`."""
    rungs = list(_wq.EVIDENCE_STATES[_wq.EVIDENCE_RANK[WATCH_FLOOR]:])
    return (f"v.evidence_state IN ({','.join('?' * len(rungs))}) "
            f"AND v.realised_usd > 0 AND {VETO_SQL} "
            f"AND NOT {ON_ROSTER_SQL}", rungs)


def watch_why(v: dict) -> str:
    """Why a wallet is worth watching, in the stored verdict's own words:
    its evidence rung, its realised P&L and its trader quality."""
    bits = [f"{v.get('evidence_state')} evidence"]
    if v.get("realised_usd") is not None:
        # A partly priced record sums only the sells it could price (review):
        # say so rather than present it as the wallet's realised P&L.
        part = (v.get("realised_state") or "") == "partial"
        bits.append(f"{_wq._fmt_usd(float(v['realised_usd']))} realised"
                    + (" on the sells it could price" if part else ""))
    if v.get("trader_quality"):
        bits.append(f"trader {v['trader_quality']}")
    return " · ".join(bits)


# ------------------------------------------------------------ baseline --

#: An older-version verdict the sweep will reach: a registry wallet with a
#: recorded trade (`wallet_evaluator.sweep_verdicts`' own predicate). One
#: it can never reach must not hold the roster silent for ever.
_WAVE_SQL = ("FROM wallet_verdicts v WHERE v.quality_version < ? "
             "AND EXISTS (SELECT 1 FROM wallets w WHERE w.chain=v.chain "
             "AND w.address=v.wallet) "
             "AND EXISTS (SELECT 1 FROM trades t WHERE t.chain=v.chain "
             "AND t.wallet=v.wallet)")


def _meta(key: str):
    return engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                         (key,), default=None)


@safe(None)
def _set_meta(key: str, value: str, now: int) -> None:
    engine.execute(
        "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
        "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at", (key, value, int(now)), write=True)


@safe({"state": BUILDING, "older": None, "built_version": None,
       "built_at": None})
def baseline(count: bool = False) -> dict:
    """Which baseline state holds now (module docstring). `count` adds how
    many reachable verdicts are still on an older version (for /health);
    otherwise one existence read. A store that will not answer is
    BUILDING -- silent -- never LIVE."""
    from data import wallet_verdicts as V
    if count:
        older = int(engine.scalar(f"SELECT COUNT(*) AS n {_WAVE_SQL}",
                                  (V.VERSION,), default=0) or 0)
    else:
        older = 1 if engine.one(f"SELECT 1 AS x {_WAVE_SQL} LIMIT 1",
                                (V.VERSION,)) else 0
    raw = str(_meta(BASELINE_KEY) or "")
    ver, _, at = raw.partition(":")
    built_version = int(ver) if ver.isdigit() else None
    built_at = int(at) if at.isdigit() else None
    state = (WAVE if older else
             LIVE if built_version == V.VERSION else BUILDING)
    return {"state": state, "older": older if count else None,
            "built_version": built_version, "built_at": built_at}


def silent_now() -> bool:
    """True while changes must be recorded and NOT announced."""
    return (baseline() or {}).get("state") != LIVE


# ------------------------------------------------------------- writing --

def _event(chain: str, wallet: str, change: str, before, after, why,
           silent: bool, now: int) -> None:
    engine.execute(
        "INSERT INTO wallet_roster_events(chain,wallet,change,ts,"
        "before_label,after_label,why,silent,announced_at) "
        "VALUES(?,?,?,?,?,?,?,?,NULL)",
        (chain, wallet, change, int(now), before, after,
         (str(why)[:300] if why else None), 1 if silent else 0), write=True)


@safe(None)
def observe(chain: str, wallet: str, row: dict | None, *,
            previous: dict | None = None, silent: bool | None = None,
            now: int | None = None) -> str | None:
    """Bring one wallet's roster membership in line with its STORED verdict
    `row`. Returns ADDED, REMOVED or None (no change).

    Compared against the ROSTER TABLE, never the previous verdict;
    `previous` (the verdict this write replaced) only supplies the word an
    ADDED change prints as "before". `silent` None reads the baseline."""
    ch = (chain or "").strip().lower()
    addr = norm_address(ch, wallet)
    if not ch or not addr:
        return None
    j = judge(row)
    if j["state"] == UNKNOWN:
        return None
    t = int(now or _now())
    if j["state"] == GOOD:
        took = engine.affected(
            "INSERT INTO wallet_roster(chain,wallet,entered_at,label,reason,"
            "updated_at) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT (chain, wallet) DO NOTHING",
            (ch, addr, t, j["label"], j["why"], t))
        if took:
            if silent is None:
                silent = silent_now()
            before = judge(previous)["label"] if previous else None
            _event(ch, addr, ADDED, before, j["label"], j["why"], silent, t)
            return ADDED
        # Still good: keep the word current, so a later removal says what it
        # WAS rather than what it was the day it entered.
        engine.execute(
            "UPDATE wallet_roster SET label=?, reason=?, updated_at=? "
            "WHERE chain=? AND wallet=?",
            (j["label"], j["why"], t, ch, addr), write=True)
        return None
    cur = engine.one("SELECT label FROM wallet_roster WHERE chain=? AND "
                     "wallet=?", (ch, addr))
    if not cur:
        return None
    if not engine.affected("DELETE FROM wallet_roster WHERE chain=? AND "
                           "wallet=?", (ch, addr)):
        return None
    if silent is None:
        silent = silent_now()
    _event(ch, addr, REMOVED, cur.get("label"), j["label"], j["why"],
           silent, t)
    return REMOVED


#: Every column `judge` reads. `activity_state` is the quiet route's
#: DORMANT half: without it the build would judge a dormant wallet with an
#: unread 90 days not good and take it off the roster the sweep put it on.
_VERDICT_COLS = ("chain, wallet, trader_quality, lifetime_quality, "
                 "recent_form, activity_state, follow_state, follow_basis, "
                 "follow_why, concerns, why")


@safe({"ok": False, "why": "the store did not answer"})
def build(now: int | None = None) -> dict:
    """The roster's COMPLETE build: every stored verdict judged at once and
    the roster made to match, every change recorded SILENT, then the
    baseline stamped at this verdict VERSION. Stored reads only (one read
    of the verdicts, one of the roster); writes only the differences.

    Refused while a re-assessment wave is running: a build over verdicts
    from two rule versions is not complete."""
    from data import wallet_verdicts as V
    t = int(now or _now())
    b = baseline()
    if b["state"] == WAVE:
        return {"ok": False, "why": "verdicts are still being re-assessed "
                                    "under the current rules"}
    have = {(r["chain"], r["wallet"]): r.get("label") for r in engine.query(
        "SELECT chain, wallet, label FROM wallet_roster") or []}
    out = {"ok": True, "added": 0, "removed": 0, "kept": 0, "unknown": 0}
    for v in engine.query(f"SELECT {_VERDICT_COLS} FROM wallet_verdicts") or []:
        j = judge(v)
        key = (v["chain"], v["wallet"])
        if j["state"] == UNKNOWN:
            out["unknown"] += 1
        elif j["state"] == GOOD and key not in have:
            if observe(v["chain"], v["wallet"], v, silent=True, now=t) == ADDED:
                out["added"] += 1
        elif j["state"] == GOOD:
            out["kept"] += 1
            if have[key] != j["label"]:
                observe(v["chain"], v["wallet"], v, silent=True, now=t)
        elif key in have:
            if observe(v["chain"], v["wallet"], v, silent=True,
                       now=t) == REMOVED:
                out["removed"] += 1
    _set_meta(BASELINE_KEY, f"{V.VERSION}:{t}", t)
    # A roster starting from nothing (a fresh store) starts its discovered
    # count here too: the build announces no wallet already good, and the
    # first card must not call every verdict on the volume "new". A store
    # that already had a cursor keeps it.
    if not str(_meta(DISCOVERED_KEY) or "").isdigit():
        _set_meta(DISCOVERED_KEY, str(t), t)
    out["version"] = V.VERSION
    return out


# --------------------------------------------------------------- update --

def interval_s() -> int:
    """`ROSTER_DIGEST_MIN` in seconds, read at CALL time (a /set must take
    effect without a restart)."""
    return max(1, int(getattr(config, "ROSTER_DIGEST_MIN", 60) or 60)) * 60


@safe(None)
def last_digest_at() -> int | None:
    raw = str(_meta(DIGEST_KEY) or "")
    return int(raw) if raw.isdigit() else None


@safe(list)
def pending(limit: int = PENDING_MAX) -> list[dict]:
    """Unannounced, non-silent changes, oldest first."""
    return engine.query(
        "SELECT id, chain, wallet, change, ts, before_label, after_label, "
        "why FROM wallet_roster_events WHERE announced_at IS NULL "
        "AND silent=0 ORDER BY id ASC LIMIT ?", (int(limit),)) or []


def net(events: list[dict]) -> list[dict]:
    """The window's NET changes, one per wallet. A wallet whose membership
    is the same at the end of the window as at its start -- added then
    removed, or removed then re-added -- said nothing and is dropped.
    Otherwise its change is the last one, with the word it had BEFORE the
    window and the word it has now."""
    by: dict = {}
    for e in sorted(events or [], key=lambda x: int(x["id"])):
        by.setdefault((e["chain"], e["wallet"]), []).append(e)
    out = []
    for (chain, wallet), evs in by.items():
        was_in = evs[0]["change"] == REMOVED
        now_in = evs[-1]["change"] == ADDED
        if was_in == now_in:
            continue
        last = evs[-1]
        out.append({"chain": chain, "wallet": wallet,
                    "change": last["change"], "at": int(last["ts"]),
                    "before": evs[0].get("before_label"),
                    "after": last.get("after_label"),
                    "why": last.get("why")})
    return out


@safe(None)
def good_count(chain: str | None = None) -> int | None:
    if chain:
        return int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_roster "
                                 "WHERE chain=?", ((chain or "").lower(),),
                                 default=0) or 0)
    return int(engine.scalar("SELECT COUNT(*) AS n FROM wallet_roster",
                             default=0) or 0)


def _names(addrs) -> dict:
    """{address: nickname} from the ONE nickname store; {} if it will not
    answer, so a card is never lost to a name."""
    try:
        from data import nicknames
        return nicknames.many([a for a in addrs if a]) or {}
    except Exception:                                        # noqa: BLE001
        return {}


#: The stored verdict fields a card row carries: the realised P&L, the win
#: rate (lifetime and 90 days) and its sample, and the form and activity
#: `went_quiet` and the demotion reason read.
_ROW_FIELDS = ("realised_usd", "realised_state", "graded_positions",
               "win_rate_pct", "win_rate_90d_pct", "graded_90d",
               "recent_form", "activity_state")


def _sources(chain: str, wallets: list) -> dict:
    """{wallet: source} -- where a scan or a play FOUND each wallet, the
    first `found_from` entry of a DISCOVERY kind (plays first, then the
    newest), as structured fields; the card builds the words. A wallet
    found only by an alert or a person's tracking gets no key. Never
    raises: a card is not lost to its provenance."""
    try:
        from services import found_from
        got = found_from.for_wallets(chain, wallets) or {}
    except Exception as e:                                   # noqa: BLE001
        print("[wallet roster sources]", type(e).__name__, str(e)[:100])
        return {}
    out: dict = {}
    for w, f in got.items():
        e = next((x for x in f.get("entries") or []
                  if x.get("kind") in DISCOVERY_KINDS), None)
        if e:
            out[w] = {k: e.get(k) for k in ("kind", "label", "symbol",
                                             "token", "rank")}
    return out


def _discovery_since() -> int:
    """The discovered cursor. Unset reads 0, which is honest: only this
    release writes `first_assessed_at`, so 0 means "since the column
    existed" and no wallet judged before it is ever counted (its column is
    NULL). A fresh store's `build` seeds it."""
    raw = str(_meta(DISCOVERED_KEY) or "")
    return int(raw) if raw.isdigit() else 0


@safe(None)
def discovered(since: int, until: int) -> dict | None:
    """The card's NEW section: wallets FIRST judged in (since, until] that a
    scan or a play found (`DISCOVERY_KINDS`). ONE read of the verdicts
    (tiered against the roster table and `watch_sql`, best first), then
    `found_from` per chain -- stored reads only, no provider.

    {since, until, total, at_least, good, watch, watch_at_least, top}:
    `at_least` when DISCOVERED_MAX was hit (the total is then a floor);
    `top` the best DISCOVERED_TOP worth watching by realised P&L, each with
    its name, verdict word, record and source. None when a read failed --
    the card then omits the section, never "0 new"."""
    w_sql, w_args = watch_sql()
    cols = ("chain", "wallet", "trader_quality", "lifetime_quality",
            "recent_form", "follow_state", "follow_basis", "follow_why",
            "concerns", "why", *(f for f in _ROW_FIELDS if f != "recent_form"))
    sel = ", ".join(f"v.{c} AS {c}" for c in cols)
    # The CASE's placeholders come BEFORE the WHERE's in the text, so its
    # args go first.
    rows = engine.query(
        f"SELECT {sel}, CASE WHEN r.wallet IS NOT NULL THEN 0 "
        f"WHEN {w_sql} THEN 1 ELSE 2 END AS tier "
        f"FROM wallet_verdicts v LEFT JOIN wallet_roster r "
        f"ON r.chain = v.chain AND r.wallet = v.wallet "
        f"WHERE v.first_assessed_at > ? AND v.first_assessed_at <= ? "
        f"ORDER BY tier, CASE WHEN v.realised_usd IS NULL THEN 1 ELSE 0 END, "
        f"v.realised_usd DESC LIMIT ?",
        (*w_args, int(since), int(until), DISCOVERED_MAX))
    if rows is None:
        return None
    rows = list(rows)
    by_chain: dict = {}
    for r in rows:
        by_chain.setdefault(r["chain"], []).append(r["wallet"])
    src: dict = {}
    for ch, ws in by_chain.items():
        for w, s in _sources(ch, ws).items():
            src[(ch, w)] = s
    kept = [r for r in rows if (r["chain"], r["wallet"]) in src]
    tier = {0: 0, 1: 0, 2: 0}
    for r in kept:
        tier[int(r.get("tier") or 0)] += 1
    hit = len(rows) >= DISCOVERED_MAX
    top = [r for r in kept if int(r.get("tier") or 0) == 1][:DISCOVERED_TOP]
    names = _names([r["wallet"] for r in top])
    return {
        "since": int(since), "until": int(until), "total": len(kept),
        "at_least": hit, "good": tier[0], "watch": tier[1],
        # The tiers are read best first: the watch count is exact unless
        # the limit cut inside it (no not-good row made the read).
        "watch_at_least": hit and not any(int(r.get("tier") or 0) == 2
                                          for r in rows),
        "top": [{"chain": r["chain"], "wallet": r["wallet"],
                 "name": names.get(r["wallet"]),
                 "after": judge(r)["label"],
                 **{f: r.get(f) for f in _ROW_FIELDS},
                 "source": src[(r["chain"], r["wallet"])]} for r in top],
    }


def _card_rows(changes: list[dict]) -> tuple[list, list, list]:
    """The netted changes as the card's three change sections -- added,
    demoted, quiet (`went_quiet` on the CURRENT stored verdict) -- each row
    with its nickname, its stored record (`_ROW_FIELDS`) and, for an added
    wallet, where it was found. One verdict read per chain, one nickname
    read, `found_from` once per chain for the added."""
    from data import wallet_verdicts as V
    by_chain: dict = {}
    for c in changes:
        by_chain.setdefault(c["chain"], []).append(c["wallet"])
    verdicts: dict = {}
    for ch, ws in by_chain.items():
        for w, v in (V.for_alert(ch, ws) or {}).items():
            verdicts[(ch, w)] = v
    src: dict = {}
    for ch in by_chain:
        ins = [c["wallet"] for c in changes
               if c["chain"] == ch and c["change"] == ADDED]
        for w, s in (_sources(ch, ins) if ins else {}).items():
            src[(ch, w)] = s
    names = _names([c["wallet"] for c in changes])
    added, removed, quiet = [], [], []
    for c in changes:
        key = (c["chain"], c["wallet"])
        v = verdicts.get(key) or {}
        row = {**c, "name": names.get(c["wallet"]),
               **{f: v.get(f) for f in _ROW_FIELDS}}
        if c["change"] == ADDED:
            row["source"] = src.get(key)
            added.append(row)
        elif went_quiet(v):
            quiet.append(row)
        else:
            removed.append(row)
    added.sort(key=lambda r: (r["realised_usd"] is None,
                              -(r["realised_usd"] or 0.0)))
    removed.sort(key=lambda r: r["at"])
    quiet.sort(key=lambda r: r["at"])
    return added, removed, quiet


@safe(None)
def mark_announced(ids: list, now: int) -> None:
    ids = [int(i) for i in ids or []]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" for _ in part)
        engine.execute(
            f"UPDATE wallet_roster_events SET announced_at=? "
            f"WHERE id IN ({marks}) AND announced_at IS NULL",
            (int(now), *part), write=True)


def prepare(now: int | None = None) -> dict:
    """Everything the update needs from the store, synchronously (the
    caller runs it in a thread): the baseline build when due, the interval
    check, the pending changes netted and split (promoted / demoted /
    quiet), the wallets newly judged since the cursor (`discovered`), and
    the card. Sends nothing."""
    from audit import render
    t = int(now or _now())
    b = baseline()
    built = None
    if b["state"] == BUILDING:
        built = build(now=t)
        b = baseline()
    every = interval_s()
    last = last_digest_at()
    if last and t - last < every:
        return {"state": "WAITING", "baseline": b["state"], "built": built,
                "next_at": last + every}
    events = pending()
    # Discoveries are read only on a LIVE roster: while a wave or the first
    # build runs, the count waits (the cursor unmoved) like the changes do.
    since = _discovery_since()
    disc = discovered(since, t) if b["state"] == LIVE else None
    # Discoveries alone are worth a card only when one is worth watching;
    # a count of not-good wallets waits for the next card instead.
    worth = bool(disc and disc.get("watch"))
    if not events and not worth:
        return {"state": "NOTHING", "baseline": b["state"], "built": built}
    ids = [int(e["id"]) for e in events]
    changes = net(events)
    if not changes and not worth:
        # Every wallet that moved came back inside the window: there is
        # nothing to say, and nothing left to say it about later either.
        mark_announced(ids, t)
        return {"state": "NETTED", "netted": len(ids),
                "baseline": b["state"], "built": built}
    added, removed, quiet = _card_rows(changes)
    if disc:
        # A wallet promoted in this window is named once, as promoted.
        shown = {(r["chain"], r["wallet"]) for r in added}
        disc = {**disc, "top": [r for r in disc.get("top") or []
                                if (r["chain"], r["wallet"]) not in shown]}
    # The card's Dashboard link (CARD SYSTEM v3 meta): the good-wallets
    # page, where every wallet past the card's three is listed -- or, on a
    # card that is ONLY wallets newly judged, the worth-watching list they
    # are on.
    page = ("good-wallets" if (added or removed or quiet)
            else "worth-watching")
    text = render.roster_update_card(added, removed, good=good_count(),
                                     dashboard=_dashboard(page),
                                     quiet=quiet, discovered=disc)
    return {"state": "READY", "baseline": b["state"], "built": built,
            "ids": ids, "added": len(added), "removed": len(removed),
            "quiet": len(quiet),
            "discovered": disc.get("total") if disc else None,
            # The cursor moves to THIS read's end, and only once delivery
            # accepted the card that carried its count (`digest_pass`).
            "discovered_until": t if disc is not None else None,
            "netted": len(ids) - len(changes), "text": text,
            # The fact is THIS window's changes; the time makes a retry
            # after a failed send a new delivery rather than "already".
            "event": (f"roster:{ids[0]}-{ids[-1]}:{t}" if ids
                      else f"roster:new:{since}-{t}:{t}")}


def _dashboard(page: str = "good-wallets") -> str | None:
    """The dashboard's good-wallets page (or `page`) for the card's meta
    line, or None without `PUBLIC_URL` -- a link to nowhere is worse than
    none."""
    try:
        import config
        base = (config.PUBLIC_URL or "").rstrip("/")
    except Exception:                                        # noqa: BLE001
        return None
    return f"{base}/admin/{page}" if base else None


#: The last update's outcome, for /health. In memory: a restart forgets the
#: sentence, and the next pass writes it again.
_STATE: dict = {"at": None, "state": None, "why": None, "sent": None}


async def digest_pass(now: int | None = None, *, send=None) -> dict:
    """The wallet-alpha clock's step: at most one Good-wallets update card.

    `send(text, event=, meta=)` delivers it and says whether it was
    `accepted`; by default `wallet_alpha_alerts.roster_update`, the ONE
    services module that dispatches. Store work runs in a thread."""
    t = int(now or _now())
    prep = await asyncio.to_thread(prepare, t)
    if prep.get("state") != "READY":
        if prep.get("state") == "NETTED":
            _STATE.update(at=t, state="NETTED", why=None, sent=None)
        return prep
    if send is None:
        from services import wallet_alpha_alerts as A
        send = A.roster_update
    counts = {k: prep.get(k) for k in ("added", "removed", "quiet",
                                        "discovered")}
    try:
        got = dict(await send(prep["text"], event=prep["event"],
                              meta=dict(counts)) or {})
    except Exception as e:                                   # noqa: BLE001
        got = {"accepted": False, "why": f"{type(e).__name__}: {str(e)[:80]}"}
    out = {k: v for k, v in prep.items() if k != "text"}
    if got.get("accepted"):
        if prep["ids"]:
            await asyncio.to_thread(mark_announced, prep["ids"], t)
        await asyncio.to_thread(_set_meta, DIGEST_KEY, str(t), t)
        if prep.get("discovered_until") is not None:
            # The count the card carried is said: the next card counts from
            # here. A card that was not accepted moves nothing.
            await asyncio.to_thread(_set_meta, DISCOVERED_KEY,
                                    str(prep["discovered_until"]), t)
        _STATE.update(at=t, state="SENT", why=None, sent=counts)
        out["state"] = "SENT"
    else:
        # Kept PENDING: the next pass tries again, and /health says why.
        why = got.get("why") or got.get("state") or "not accepted"
        _STATE.update(at=t, state="PENDING", why=str(why)[:200], sent=None)
        out.update(state="PENDING", why=_STATE["why"])
    out.pop("ids", None)
    return out


# ---------------------------------------------------------------- reads --

@safe({"ok": False, "reason": "the roster could not be read"})
def recent(chain: str | None = None, limit: int = RECENT_DEFAULT) -> dict:
    """The dashboard's read: how many wallets are good now and the latest
    changes. Stored reads only -- no provider, no ledger."""
    ch = (chain or "").strip().lower() or None
    n = max(1, min(int(limit or RECENT_DEFAULT), 100))
    where, args = ("WHERE chain=? ", (ch,)) if ch else ("", ())
    rows = engine.query(
        f"SELECT id, chain, wallet, change, ts, before_label, after_label, "
        f"why, silent, announced_at FROM wallet_roster_events {where}"
        f"ORDER BY ts DESC, id DESC LIMIT ?", (*args, n)) or []
    names = _names([r["wallet"] for r in rows])
    quiet = _quiet_now([r for r in rows if r["change"] == REMOVED])
    b = baseline()
    return {
        "ok": True,
        "good": good_count(ch),
        "baseline": b.get("state"),
        "last_digest_at": last_digest_at(),
        "interval_min": interval_s() // 60,
        "events": [{"id": int(r["id"]), "chain": r["chain"],
                    "wallet": r["wallet"],
                    "nickname": names.get(r["wallet"]),
                    "change": r["change"], "at": int(r["ts"]),
                    "before": r.get("before_label"),
                    "after": r.get("after_label"), "why": r.get("why"),
                    "silent": bool(r.get("silent")),
                    # The card's 💤 rule, so the page never says "Removed"
                    # where the Home group read "went quiet".
                    "quiet": (r["chain"], r["wallet"]) in quiet,
                    "announced_at": r.get("announced_at")}
                   for r in rows],
    }


def _quiet_now(rows: list) -> set:
    """{(chain, wallet)} of the REMOVED rows whose CURRENT stored verdict
    `went_quiet` -- one verdict read per chain. A failed read is an empty
    set: the page then says "Removed", which the event is."""
    from data import wallet_verdicts as V
    by: dict = {}
    for r in rows:
        by.setdefault(r["chain"], set()).add(r["wallet"])
    out: set = set()
    for ch, ws in by.items():
        for w, v in (V.for_alert(ch, list(ws)) or {}).items():
            if went_quiet(v):
                out.add((ch, w))
    return out


@safe({"error": "the roster could not be read"})
def health(now: int | None = None) -> dict:
    """/health: counts only."""
    t = int(now or _now())
    day = t - 86400
    by = {r["change"]: int(r["n"] or 0) for r in engine.query(
        "SELECT change, COUNT(*) AS n FROM wallet_roster_events "
        "WHERE ts>=? GROUP BY change", (day,)) or []}
    b = baseline(count=True)
    out = {
        "good": good_count(),
        "added_24h": by.get(ADDED, 0),
        "removed_24h": by.get(REMOVED, 0),
        "pending": int(engine.scalar(
            "SELECT COUNT(*) AS n FROM wallet_roster_events "
            "WHERE announced_at IS NULL AND silent=0", default=0) or 0),
        "last_digest_at": last_digest_at(),
        "baseline": b.get("state"),
        "older_verdicts": b.get("older"),
        # Wallets FIRST judged since the last accepted card -- before the
        # scan/play filter the card's NEW section applies, so a ceiling on
        # that section's count, not the count itself.
        "new_verdicts_since_card": int(engine.scalar(
            "SELECT COUNT(*) AS n FROM wallet_verdicts "
            "WHERE first_assessed_at > ?", (_discovery_since(),),
            default=0) or 0),
    }
    if _STATE.get("state") == "PENDING" and out["pending"]:
        out["why_pending"] = _STATE.get("why")
    return out
