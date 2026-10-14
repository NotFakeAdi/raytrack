"""The policy: which category goes where, in what mode, above what priority.

This is the layer §31 asks for between DECISION and DELIVERY. Nothing here
decides that something is interesting -- `audit/watch.py` and the wallet
alpha engine did that, and this package would be
a second opinion about it if it tried. What this decides is who hears it.

The resolution order is the whole design, and it is deliberately short:

  1. a route for this exact CATEGORY on this destination, if one exists
  2. otherwise the route for its FAMILY
  3. otherwise nothing -- NOT_CONFIGURED, which is not OFF and not ON

Three rather than one because the operator configures families (§8: "do
not make the operator configure 20 individual variables") and then wants to
turn one category down without leaving the other nine unconfigured. Falling
through to "nothing" rather than to a default is the §55 requirement: with
no routing configured the system must not silently broadcast, and an
unconfigured category has to be visibly unconfigured rather than quietly
on.

`decide()` is pure. It takes rows and returns a verdict with a sentence,
and it does not read the clock, the store or the network -- which is what
makes the routing table testable without a database and what lets the
dashboard show "what would happen" without sending anything.
"""
from __future__ import annotations

import time

from data import engine
from data.repo import safe

from . import contract as c
from . import destinations as D


def _now() -> int:
    return int(time.time())


# ------------------------------------------------------------- the rules --

# Priority ordering, most urgent first, so "at least P2" is a comparison
# and not a lookup table nobody maintains.
_RANK = {c.P0: 0, c.P1: 1, c.P2: 2, c.P3: 3}


def at_least(priority: str, floor: str | None) -> bool:
    """Is `priority` as urgent as `floor`? An unknown floor never blocks."""
    if not floor or floor not in _RANK:
        return True
    return _RANK.get(priority, 99) <= _RANK[floor]


def family_of(category: str) -> str | None:
    return c.FAMILY_OF.get(category)


def priority_of(category: str, override: str | None = None) -> str:
    """The category's priority. An override must be a real level.

    A caller passing "HIGH" or "urgent" gets the default rather than an
    unrecognised string that `at_least` would then treat as no floor at
    all -- which would make a typo in a producer silently escalate
    everything it emits.
    """
    if override in _RANK:
        return override
    return c.DEFAULT_PRIORITY.get(category, c.P2)


def decide(category: str, priority: str, dest: dict,
           routes: list[dict]) -> dict:
    """Would this signal go to this destination, and why? PURE.

    Returns `mode` (one of contract.MODES), `deliver` (immediately?),
    `state` and a `why` that reads as a sentence, because every refusal in
    this repository has to be recoverable afterwards as words and not as a
    missing row.
    """
    fam = family_of(category)
    if fam is None:
        return {"mode": c.OFF, "deliver": False, "state": c.UNKNOWN,
                "why": f"{category} is not a routeable category"}
    if not dest:
        return {"mode": c.OFF, "deliver": False, "state": c.UNKNOWN,
                "why": "no such destination"}
    if not dest.get("authorized"):
        return {"mode": c.OFF, "deliver": False, "state": c.BLOCKED,
                "why": "this room is no longer one the bot is authorised "
                       "for, so nothing may be sent to it"}
    if dest.get("paused"):
        return {"mode": c.OFF, "deliver": False, "state": c.DEST_PAUSED,
                "why": "this destination is paused"}

    # A family rule stores "" rather than NULL, so `not r["category"]`
    # is the family test and an exact match is the override.
    exact = next((r for r in routes if r.get("category") == category), None)
    broad = next((r for r in routes
                  if not r.get("category") and r.get("family") == fam), None)
    rule = exact or broad
    if not rule:
        return {"mode": c.OFF, "deliver": False, "state": c.NOT_CONFIGURED,
                "why": f"nothing routes {c.FAMILY_LABEL.get(fam, fam)} here. "
                       f"Unconfigured is not the same as off: no rule has "
                       f"been set either way"}

    mode = rule.get("mode") or c.OFF
    via = "category" if exact else "family"
    if mode == c.OFF:
        return {"mode": c.OFF, "deliver": False, "state": c.OFF,
                "rule_id": rule.get("id"), "via": via,
                "why": f"{c.FAMILY_LABEL.get(fam, fam)} is switched off for "
                       f"this destination"}
    if not at_least(priority, rule.get("min_priority")):
        return {"mode": mode, "deliver": False, "state": c.OFF,
                "rule_id": rule.get("id"), "via": via,
                "why": f"{priority} is below this destination's floor of "
                       f"{rule.get('min_priority')} for "
                       f"{c.FAMILY_LABEL.get(fam, fam)}"}
    if mode == c.CRITICAL_ONLY and priority != c.P0:
        return {"mode": mode, "deliver": False, "state": c.OFF,
                "rule_id": rule.get("id"), "via": via,
                "why": f"this destination takes only P0 from "
                       f"{c.FAMILY_LABEL.get(fam, fam)}, and this is "
                       f"{priority}"}
    if mode == c.DIGEST:
        return {"mode": mode, "deliver": False, "state": c.DIGEST,
                "rule_id": rule.get("id"), "via": via,
                "cooldown_s": rule.get("cooldown_s"),
                "why": "held for the digest"}
    return {"mode": c.IMMEDIATE, "deliver": True, "state": c.IMMEDIATE,
            "rule_id": rule.get("id"), "via": via,
            "cooldown_s": rule.get("cooldown_s"),
            "why": f"{c.FAMILY_LABEL.get(fam, fam)} is immediate here"}


# ----------------------------------------------------------------- store --

@safe([])
def routes_for(dest_id: int) -> list[dict]:
    return engine.query(
        "SELECT * FROM notification_routes WHERE destination_id=?",
        (int(dest_id),)) or []


@safe([])
def all_routes() -> list[dict]:
    return engine.query(
        "SELECT r.*, d.kind, d.address, d.name, d.authorized, d.paused "
        "FROM notification_routes r "
        "JOIN notification_destinations d ON d.id = r.destination_id "
        "ORDER BY r.destination_id, r.family, r.category") or []


@safe(False)
def set_route(dest_id: int, family: str, mode: str, operator: str, *,
              category: str | None = None, min_priority: str | None = None,
              cooldown_s: int | None = None, now: int | None = None) -> bool:
    """Write one rule. Refuses anything not in the vocabulary.

    `operator` is positional-required: a change to where alerts go is an
    action a person took, and a row that cannot name who took it is a row
    nobody can undo with confidence.
    """
    if not (operator or "").strip():
        return False
    if family not in c.FAMILIES or mode not in c.MODES:
        return False
    if category and c.FAMILY_OF.get(category) != family:
        return False
    if min_priority is not None and min_priority not in _RANK:
        return False
    dest = D.by_id(dest_id)
    # An unauthorised destination cannot be routed to. Checked here as well
    # as at delivery: a rule pointing at a room the bot was thrown out of
    # is a rule somebody will later read as working.
    if not dest or not dest.get("authorized"):
        return False
    now = int(now or _now())
    # "" is "the whole family". NULL would make every write a fresh row:
    # a unique index treats two NULLs as different values, so the upsert
    # below would never match and a room could accumulate a rule per edit.
    category = category or ""
    engine.execute(
        "INSERT INTO notification_routes(destination_id,family,category,"
        "mode,min_priority,cooldown_s,updated_at,updated_by) "
        "VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT (destination_id, family, category) DO UPDATE SET "
        "mode=excluded.mode, min_priority=excluded.min_priority, "
        "cooldown_s=excluded.cooldown_s, updated_at=excluded.updated_at, "
        "updated_by=excluded.updated_by",
        (int(dest_id), family, category, mode, min_priority, cooldown_s,
         now, str(operator)[:64]), write=True)
    return True


@safe(False)
def clear_route(dest_id: int, family: str, operator: str,
                category: str | None = None) -> bool:
    if not (operator or "").strip():
        return False
    return bool(engine.affected(
        "DELETE FROM notification_routes WHERE destination_id=? "
        "AND family=? AND category=?",
        (int(dest_id), family, category or "")))


@safe({})
def apply_preset(dest_id: int, preset: str, operator: str,
                 now: int | None = None) -> dict:
    """§8. One choice instead of eleven.

    A family in `contract.DEFAULT_OFF_FAMILIES` is never switched on by a
    preset, including ALL_HIGH_VALUE (it held LEARNING until that layer
    was retired). §9's last line makes that a rule rather than a default,
    so it is enforced here where the bulk write happens rather than left
    to whoever writes the next preset.
    """
    p = c.PRESETS.get((preset or "").upper())
    if not p:
        return {"ok": False, "why": f"no preset named {preset}"}
    if not (operator or "").strip():
        return {"ok": False, "why": "a preset is applied BY somebody"}
    wrote, skipped = 0, []
    for fam, mode in p["families"].items():
        if fam in c.DEFAULT_OFF_FAMILIES:
            skipped.append(fam)
            continue
        if set_route(dest_id, fam, mode, operator, now=now):
            wrote += 1
    return {"ok": wrote > 0, "preset": preset.upper(), "routes": wrote,
            "held_off": skipped,
            "why": (f"{wrote} route(s) set from the {p['label']} preset"
                    + (f"; {', '.join(skipped)} left off, which a preset "
                       f"may never turn on" if skipped else ""))}


# ----------------------------------------------------------- the question --

@safe([])
def targets(category: str, priority: str | None = None) -> list[dict]:
    """Every destination this category would reach right now, with reasons.

    Returns the NOT-delivering ones too. "Where does a whale buy go" and
    "why did this whale buy not reach the trading group" are the same
    question asked at two moments, and a function that answered only the
    first would leave the second to a log nobody kept.
    """
    pr = priority_of(category, priority)
    out = []
    for dest in D.all_rows():
        verdict = decide(category, pr, dest, routes_for(int(dest["id"])))
        out.append({"destination_id": int(dest["id"]), "kind": dest["kind"],
                    "address": dest["address"], "name": dest.get("name"),
                    "priority": pr, **verdict})
    return out


@safe({})
def configured() -> dict:
    """Is routing set up at all? §55's bootstrap question.

    "Configured" means at least one authorised destination has at least
    one rule that is not OFF. A table full of OFF rows is a decision
    somebody made and is therefore configured; an empty table is not.
    """
    rows = all_routes()
    live = [r for r in rows if r.get("mode") != c.OFF and r.get("authorized")]
    dests = D.all_rows(include_unauthorized=False)
    families = sorted({r["family"] for r in live})
    missing = [f for f in c.FAMILIES
               if f not in families and f not in c.DEFAULT_OFF_FAMILIES]
    return {
        "configured": bool(live),
        "destinations": len(dests),
        "rules": len(rows),
        "live_rules": len(live),
        "families_routed": families,
        "families_unrouted": missing,
        "why": ("alert destinations are not configured"
                if not live else
                f"{len(live)} rule(s) across "
                f"{len({r['destination_id'] for r in live})} destination(s)"),
    }


def vocabulary() -> dict:
    """Everything a settings screen needs, from the contract not the UI.

    The UI never hardcodes a category, a mode or a preset: it renders what
    this returns. A family added to the contract and not to the screen is
    the kind of drift that produced three different ideas of what the
    dashboard contained before `nav.ts` became the one list.
    """
    # ONE read of the derived producer map, not one per category: it walks
    # every category to build itself, so asking it forty times made this
    # function forty times more work than the screen it serves.
    from . import producers
    reg = producers.registry()
    return {
        "families": [{"key": f, "label": c.FAMILY_LABEL[f],
                      "default_off": f in c.DEFAULT_OFF_FAMILIES,
                      "categories": [
                          {"key": k, "priority": c.DEFAULT_PRIORITY.get(k),
                           "producer": (reg.get(k) or {}).get("producer"),
                           "why": (reg.get(k) or {}).get("why"),
                           "state": (reg.get(k) or {}).get("state")}
                          for k in c.CATEGORIES if c.FAMILY_OF[k] == f]}
                     for f in c.FAMILIES],
        "modes": [{"key": m, "means": c.MODE_MEANING[m]} for m in c.MODES],
        "priorities": [{"key": p, "means": c.PRIORITY_MEANING[p]}
                       for p in c.PRIORITIES],
        "presets": [{"key": k, "label": v["label"], "why": v["why"],
                     "families": v["families"]}
                    for k, v in c.PRESETS.items()],
        "destination_kinds": list(c.DESTINATION_KINDS),
    }


# ------------------------------------------------- the first-run routing --
#
# §7 of the product brief: qualifying events MUST reach the configured home
# Telegram group by default, with no dashboard opt-in, and the default has
# to survive a restart, a worker restart and a redeploy.
#
# WHICH SITS AGAINST A RULE THIS REPOSITORY ALREADY HAD. `services.md`: "An
# alert is a signal, not a subscription. Nothing is sent to a room that did
# not ask." Those reconcile in exactly one place -- the HOME rooms, the ones
# named in `TELEGRAM_CHAT_IDS`, which are the owner's own and are how the
# bot was configured in the first place. A room that redeemed an access code
# is NOT that, and gets nothing here; it still has to be routed by hand.
#
# ONCE, BY MARKER. Seeding on every boot would undo the operator: switching
# a family off would come back on at the next deploy. Absent rows are the
# exceptions; the marker is the memory.

_SEEDED_KEY = "ops_home_routes_seeded"

#: What a trading room wants, and what belongs in a DM instead. Operational
#: noise (incidents, repairs, model chatter) is the admin's business and
#: would be an interruption in a room reading alerts.
HOME_DEFAULTS = {
    c.WALLET: c.IMMEDIATE,
    c.CLUSTER: c.IMMEDIATE,
    c.FUNDING: c.IMMEDIATE,
    c.MARKET: c.IMMEDIATE,
    c.INTELLIGENCE: c.IMMEDIATE,
    # An explicit OFF rather than NOT_CONFIGURED, which reads as an
    # oversight.
    c.SYSTEM: c.OFF,
    c.SELF_HEAL: c.OFF,
    c.QA: c.OFF,
}

ADMIN_DEFAULTS = {
    c.SYSTEM: c.IMMEDIATE,
    c.SELF_HEAL: c.IMMEDIATE,
    c.QA: c.DIGEST,
}

#: Single CATEGORIES the home room gets although their family is off there.
#: One: a provider allowance used up (Helius "max usage reached", 2026-10-14
#: -- wallets stopped being judged and nobody was told). Only the owner can
#: fix it, by setting a key, and the owner reads the home group. An exact
#: category rule, so the rest of SYSTEM -- every cooldown the supervisor
#: observes -- stays off the trading room. Seeded ONCE per category by its
#: own marker (the family marker predates it on every live deploy), and
#: never over a rule an operator set: switching it off keeps it off.
HOME_CATEGORY_DEFAULTS = {
    c.PROVIDER_QUOTA: c.IMMEDIATE,
}


def _seed_home_categories() -> int:
    """`HOME_CATEGORY_DEFAULTS` into each env-named home room, once."""
    seeded = 0
    homes = [d for d in D.all_rows(include_unauthorized=False)
             if d.get("provenance") == c.FROM_ENV]
    if not homes:
        return 0
    for cat, mode in HOME_CATEGORY_DEFAULTS.items():
        marker = f"{_SEEDED_KEY}:{cat}"
        if engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                         (marker,), default=None):
            continue
        for d in homes:
            if any((r.get("category") or "") == cat
                   for r in routes_for(int(d["id"]))):
                continue
            if set_route(int(d["id"]), c.FAMILY_OF[cat], mode,
                         "first-run default", category=cat):
                seeded += 1
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (marker, str(_now()), _now()), write=True)
    return seeded


def _marked() -> bool:
    return bool(engine.scalar(
        "SELECT value FROM schema_meta WHERE key=?", (_SEEDED_KEY,),
        default=None))


@safe(dict)
def ensure_home_defaults(force: bool = False) -> dict:
    """Give the home room a routing table the first time, and only then.

    Returns what it did, because "no rule has been set either way" and "we
    set them and they are OFF" are different states and the dashboard has
    to be able to say which.
    """
    out = {"seeded": 0, "destinations": 0, "skipped": "already seeded"}
    # Before the family marker's early return: a category default added
    # after a room was first seeded must still reach it, once.
    try:
        out["categories_seeded"] = _seed_home_categories()
    except Exception as e:                                   # noqa: BLE001
        out["categories_error"] = type(e).__name__
    # THE MARKER IS NOT THE GUARD, and treating it as one is why nothing
    # had ever been delivered.
    #
    # This used to return here whenever the marker was set, and the
    # marker was written at the FOOT of this function whether or not it
    # had found a single destination. So one early pass -- before
    # `TELEGRAM_CHAT_IDS` was read, or before `D.sync` had authorised
    # anything -- seeded nothing, declared itself done, and locked the
    # room out for ever. Production: 19 signals dispatched in 24 hours,
    # 0 sent, `decide()` answering NOT_CONFIGURED every time because the
    # routing table was empty.
    #
    # What actually protects an operator's choices is the `have` check
    # below, which skips any family already ruled on. So a home room
    # with NO rules at all is seeded regardless of the marker: that
    # state can only mean the bootstrap never reached it, and there is
    # nothing of anybody's to overwrite.
    if _marked() and not force and not _home_unrouted():
        return out
    out["skipped"] = ""
    for d in D.all_rows(include_unauthorized=False):
        prov = d.get("provenance")
        if prov == c.FROM_ENV:
            table = HOME_DEFAULTS
        elif prov == c.FROM_ADMIN_DM:
            table = ADMIN_DEFAULTS
        else:
            # A room that redeemed an access code asked for the BOT, not for
            # every alert the bot can produce. It stays unconfigured.
            continue
        # Never over an existing rule: an operator who has already routed
        # this room has said what they want, and a "default" that overrides
        # them is not a default.
        have = {(r.get("family"), r.get("category") or "")
                for r in routes_for(int(d["id"]))}
        out["destinations"] += 1
        for fam, mode in table.items():
            if (fam, "") in have:
                continue
            if set_route(int(d["id"]), fam, mode, "first-run default"):
                out["seeded"] += 1
    # ONLY ONCE IT HAS ACTUALLY SEEN A ROOM. Marking a pass that found
    # no destinations is what made this unrecoverable the first time.
    if out["destinations"]:
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (_SEEDED_KEY, str(_now()), _now()), write=True)
    else:
        out["skipped"] = "no authorised destination to seed yet"
    return out


@safe(False)
def _home_unrouted() -> bool:
    """Is there a home room carrying no routing rule at all?

    Not "fewer rules than the defaults" -- a room where somebody has
    switched families off has rules, and this must never undo that. Only
    the empty case, which the bootstrap is the sole writer of.
    """
    for d in D.all_rows(include_unauthorized=False):
        if d.get("provenance") in (c.FROM_ENV, c.FROM_ADMIN_DM)                 and not routes_for(int(d["id"])):
            return True
    return False
