"""What each chat wants from deployment intelligence (§21, §22, §32).

The vocabulary lives HERE and nowhere else -- which triggers exist, which
filters exist, what a threshold defaults to, which chains may be selected.
`tracking_service` carries a comment about why, and it applies exactly the
same here: this is reachable from a Telegram inline keyboard, a dashboard
form and a background worker, and three copies of "what does 'rich' mean" is
three chances for an alert to fire on a floor nobody set.

Defaults live in code rather than in DDL for the same reason: a DEFAULT in
the schema is a second place the number is written, and the two drift.

**Off until somebody turns it on.** A chain-wide feed that alerted by default
would start sending the moment this deploys, to every room the bot is in,
about deployments nobody asked to see. §21's example shows `Status: OFF` and
that is the shipped default.
"""
from __future__ import annotations

import time

from audit import chains
from data import engine
from data.repo import safe
from intel import deploy_history as dh

# The five triggers §22 lists. Value is the display name; the card and the
# settings menu both read it from here rather than spelling it themselves.
TRIGGERS = {
    "first_deploy": "First-ever deploy",
    "rich_deploy": "Rich deploy",
    "dormant_deploy": "Dormant deploy",
    "funded_deploy": "Rich-funded deploy",
    "funded_buy": "Rich-funded early buy",
}

FILTERS = {
    "exclude_cex": "Exclude CEX",
    "exclude_bot": "Exclude bots",
    "exclude_mm": "Exclude market makers",
    "exclude_arb": "Exclude arbitrage",
    "exclude_infra": "Exclude infrastructure",
}

THRESHOLDS = {
    "min_wealth": ("Minimum wealth", 50_000.0),
    "min_funding": ("Minimum funding", 50_000.0),
    "dormant_days": ("Dormant threshold", float(dh.DEFAULT_DORMANT_DAYS)),
    "min_score": ("Minimum alert score", 75.0),
}

# Bounds, so a typo cannot make the feed either silent or a firehose. A
# min_score of 0 would send every deployment on five chains.
LIMITS = {
    "min_wealth": (0.0, 1e9),
    "min_funding": (0.0, 1e9),
    "dormant_days": (1.0, 3650.0),
    "min_score": (1.0, 100.0),
}


# §14. The risk policy, kept SMALL on purpose.
#
# The brief says not to expose every possible switch, and two of the obvious
# ones are deliberately absent:
#
#   allow_unknown_lp -- nothing in this build can establish an LP lock, so a
#     chat that turned it off would block every alert on every chain forever.
#     A switch whose only setting is "silence" is a trap, not a control. It
#     comes back the day a lock registry does.
#   require_buy_route / require_sell_route / require_tradeable -- all three
#     asked "must a route be verified", which `alert_mode` now answers on its
#     own. `require_tradeable` in particular CONTRADICTED it: on, an
#     unverified candidate came out BLOCKED; off, the same candidate came out
#     INTELLIGENCE_ONLY, and the card could not say which setting had spoken.
#     One control per decision.
#
# Defaults are conservative. `alert_mode` carries that weight now, and it is
# capability-aware rather than a flat switch: a chain that CAN quote a route
# must verify one before anything is actionable, and a chain that cannot is
# labelled INTELLIGENCE_ONLY rather than being silently treated as either
# safe or broken.
RISK_POLICY = {
    "block_sell_failures": (
        "Block refused sell legs", False,
        "Drop the alert when the sell leg was refused. This is evidence, not "
        "proof: a pool minutes old may simply not have its reverse leg "
        "indexed yet."),
    "min_liquidity": (
        "Minimum liquidity", 1_000.0,
        "Below this the pool is nominal and a quote through it means little."),
    "max_allowed_risk": (
        "Highest risk allowed", "HIGH",
        "LOW, MEDIUM, HIGH or CRITICAL. Blockers are refused regardless."),
    # §13. The one setting that decides what reaches Telegram at all.
    # Default conservative: only candidates whose route was verified. On a
    # chain that CAN verify, an unverified result is a real gap and is held
    # back; on a chain that cannot, the deployment is intelligence-only and
    # says so rather than being dressed as a trade.
    "alert_mode": (
        "Alert mode", "actionable_only",
        "actionable_only sends only verified-route deployments. "
        "actionable_and_intel also sends the intelligence-only ones -- "
        "useful on Ethereum, Base, BNB and Robinhood, where no route can be "
        "quoted at all and nothing would otherwise send."),
    "allow_unknown_security": (
        "Allow unmeasured security", True,
        "Off means a chain that cannot answer a security question never "
        "alerts. Most chains cannot answer most of them."),
}

RISK_LIMITS = {"min_liquidity": (0.0, 1e9)}
RISK_LEVELS = ("LOW", "MEDIUM", "HIGH", "CRITICAL")
ALERT_MODES = ("actionable_only", "actionable_and_intel")


# §2/§7. Which launch platforms a chat wants, as a REAL setting the detector
# and the alert evaluator both read -- not a frontend toggle.
#
# Empty means EVERY protocol, including tokens nothing could attribute. That
# is the right default and the opposite of the obvious one: a fresh chat
# selecting nothing must not silently receive nothing, and "unknown" is the
# majority state for anything the creation programs do not cover.
#
# Selecting protocols NARROWS; it never replaces the wallet triggers. §7:
# "Pump.fun + rich deploy" means both, and a protocol filter that stood in
# for a trigger would send every launch on that platform regardless of who
# made it.
def _protocol_keys() -> list[str]:
    """The registry's own keys. Read, never copied -- a second list here is a
    second place a protocol can be added to and forgotten in."""
    from intel import launchpads
    return [p["key"] for p in launchpads.ALL
            if p["protocol_type"] != launchpads.AGGREGATOR]


def default_protocols() -> list[str]:
    """Empty: no protocol filter. NOT every key -- see `protocol_allows`."""
    return []


# Launches no platform could be established for: every EVM launch, since
# platforms are only identified on Solana, and any Solana launch neither a
# program nor a label named. A key in the SAME list as the platforms rather
# than a second setting beside it, so "mute Boop.fun and keep everything else"
# is said in the one place the filter is read -- and muting one launchpad
# cannot silently take every EVM alert with it.
UNATTRIBUTED = "unattributed"


def _selectable() -> list[str]:
    """What the list may hold: the supported platforms, then no-platform."""
    return _protocol_keys() + [UNATTRIBUTED]


def protocol_allows(settings: dict, protocol: str | None) -> bool:
    """Does this chat's protocol filter admit this launch?

    An empty selection admits everything, including UNKNOWN. A non-empty one
    admits only what it names -- so a launch nothing could attribute gets
    through only when the list names UNATTRIBUTED. Ticking Pump.fun asks for
    launches established to be Pump.fun, not ones that might be; muting
    Boop.fun from /deployerstatus keeps UNATTRIBUTED, because it means
    "everything but Boop.fun".
    """
    picked = (settings or {}).get("protocols") or []
    if not picked:
        return True
    if not protocol:
        return UNATTRIBUTED in picked
    return protocol in picked


def default_chains() -> list[str]:
    return [c.key for c in chains.ALL if c.can(chains.DEPLOY_FEED)]


def defaults() -> dict:
    return {
        "enabled": False,
        "chains": default_chains(),
        "triggers": {k: True for k in TRIGGERS},
        "filters": {k: True for k in FILTERS},
        "thresholds": {k: v for k, (_, v) in THRESHOLDS.items()},
        "risk": {k: v for k, (_, v, _w) in RISK_POLICY.items()},
        "protocols": default_protocols(),
    }


def _creation(key: str) -> dict | None:
    """What the creation scan says it can do on this chain."""
    try:
        from services import deploy_mints
        return (deploy_mints.COVERAGE or {}).get(key)
    except Exception:
        return None


def vocabulary() -> dict:
    """What the dashboard form and the Telegram menu are both built from."""
    return {
        "triggers": [{"key": k, "name": v} for k, v in TRIGGERS.items()],
        "filters": [{"key": k, "name": v} for k, v in FILTERS.items()],
        "thresholds": [{"key": k, "name": n, "default": d,
                        "min": LIMITS[k][0], "max": LIMITS[k][1]}
                       for k, (n, d) in THRESHOLDS.items()],
        # B10: whether this chain sees the CREATION or only a pool. Read
        # from `deploy_mints`' own coverage table rather than restated here,
        # because the page's previous sentence -- "a new-pool feed across all
        # five chains" -- was written before the creation scan existed and
        # nothing made it wrong when that changed.
        "chains": [{"key": c.key, "name": c.name,
                    "can_wealth": c.can(chains.PORTFOLIO),
                    "can_history": c.can(chains.WALLET_HISTORY),
                    "creation_detection": _creation(c.key) is not None
                    and _creation(c.key).get("creation") == "full",
                    "creation_note": (_creation(c.key) or {}).get("note")}
                   for c in chains.ALL if c.can(chains.DEPLOY_FEED)],
        "dormant_options": list(dh.ALLOWED_DAYS),
        # The SUPPORTED platforms only -- what can be ticked. Read from the
        # registry, never copied, so the dashboard and the Telegram menu offer
        # the same list and a retired platform cannot reappear in either.
        "protocols": [_protocol_vocab(k) for k in _protocol_keys()],
        # Part 26: the values the list filters accept, read from the modules
        # that WRITE them, so a filter can never offer a word no row carries.
        "filter_values": _filter_values(),
    }


def _filter_values() -> dict:
    from intel import actionability, deploy_risk, token_validation as tv
    return {
        "tradeability": [{"key": k, "meaning": v}
                         for k, v in tv.TRADEABILITY_MEANING.items()],
        "risk": [deploy_risk.LOW, deploy_risk.MEDIUM, deploy_risk.HIGH,
                 deploy_risk.CRITICAL, deploy_risk.UNKNOWN_LEVEL],
        "actionability": [actionability.ACTIONABLE,
                          actionability.INTELLIGENCE_ONLY,
                          actionability.BLOCKED],
    }


def _protocol_vocab(key: str) -> dict:
    from intel import launchpads
    p = launchpads.get(key, include_retired=False) or {}
    return {"key": key, "name": p.get("display_name", key),
            "attribution": p.get("attribution_capability"),
            "issues_through": p.get("issues_through")}


@safe(None)
def _row(chat_id) -> dict | None:
    # GUARDED LIKE ITS SIBLINGS. `int(None)` raised on every call with no
    # chat, and `@safe` swallowed it -- so the normal "no chat, use the
    # defaults" path ran through an exception and a log line every time.
    # `autonomous/events.py :: get` guards the same way for the same
    # reason.
    if not chat_id:
        return None
    return engine.one("SELECT * FROM deployintel_settings WHERE chat_id=?",
                      (int(chat_id),))


def get(chat_id) -> dict:
    """Settings for one chat, merged over the defaults.

    Merged rather than replaced so a trigger added in a later release is ON
    for a chat that saved its settings before that trigger existed -- the
    alternative is a new feature silently off for everyone who ever opened
    the menu.
    """
    out = defaults()
    row = _row(chat_id)
    if not row:
        return out
    out["enabled"] = bool(row.get("enabled"))
    for key, decoded in (("chains", engine.decode(row.get("chains"))),
                         ("triggers", engine.decode(row.get("triggers"))),
                         ("filters", engine.decode(row.get("filters"))),
                         ("risk", engine.decode(row.get("risk"))),
                         ("protocols", engine.decode(row.get("protocols"))),
                         ("thresholds", engine.decode(row.get("thresholds")))):
        if isinstance(decoded, dict):
            out[key].update(decoded)
        elif isinstance(decoded, list) and key == "chains":
            out[key] = [c for c in decoded if c in default_chains()]
        elif isinstance(decoded, list) and key == "protocols":
            out[key] = [p for p in decoded if p in _selectable()]
    return out


@safe(False)
def save(chat_id, *, updated_by=None, **fields) -> bool:
    """Write one chat's settings. Unknown keys are ignored, not stored."""
    cur = get(chat_id)
    if "enabled" in fields:
        cur["enabled"] = bool(fields["enabled"])
    if isinstance(fields.get("chains"), list):
        cur["chains"] = [c for c in fields["chains"] if c in default_chains()]
    if isinstance(fields.get("protocols"), list):
        # Unknown keys dropped rather than stored: a filter naming a protocol
        # the registry does not have would match nothing forever and read as
        # a broken setting.
        cur["protocols"] = [p for p in fields["protocols"]
                            if p in _selectable()]
    for group, allowed in (("triggers", TRIGGERS), ("filters", FILTERS)):
        upd = fields.get(group)
        if isinstance(upd, dict):
            cur[group].update({k: bool(v) for k, v in upd.items()
                               if k in allowed})
    upd = fields.get("thresholds")
    if isinstance(upd, dict):
        for k, v in upd.items():
            if k not in THRESHOLDS:
                continue
            try:
                fv = float(v)
            except (TypeError, ValueError):
                continue
            lo, hi = LIMITS[k]
            # Clamped rather than refused. A value out of range is somebody
            # meaning "as much as possible"; dropping it silently would leave
            # the old number in place while the form showed the new one.
            cur["thresholds"][k] = max(lo, min(hi, fv))

    upd = fields.get("risk")
    if isinstance(upd, dict):
        for k, v in upd.items():
            if k not in RISK_POLICY:
                continue
            if k == "max_allowed_risk":
                lv = str(v).upper()
                if lv in RISK_LEVELS:
                    cur["risk"][k] = lv
                continue
            if k == "alert_mode":
                if str(v) in ALERT_MODES:
                    cur["risk"][k] = str(v)
                continue
            if k in RISK_LIMITS:
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                lo, hi = RISK_LIMITS[k]
                cur["risk"][k] = max(lo, min(hi, fv))
                continue
            cur["risk"][k] = bool(v)

    engine.execute(
        "INSERT INTO deployintel_settings(chat_id,enabled,chains,triggers,"
        "filters,thresholds,risk,protocols,updated_at,updated_by) "
        "VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chat_id) DO UPDATE SET enabled=excluded.enabled, "
        "chains=excluded.chains, triggers=excluded.triggers, "
        "filters=excluded.filters, thresholds=excluded.thresholds, "
        "risk=excluded.risk, protocols=excluded.protocols, "
        "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
        (int(chat_id), bool(cur["enabled"]), engine.encode(cur["chains"]),
         engine.encode(cur["triggers"]), engine.encode(cur["filters"]),
         engine.encode(cur["thresholds"]), engine.encode(cur["risk"]),
         engine.encode(cur["protocols"]), int(time.time()),
         int(updated_by) if updated_by else None), write=True)
    return True


def toggle(chat_id, group: str, key: str, *, updated_by=None) -> dict:
    """Flip one checkbox and return the new settings, for the inline menu."""
    cur = get(chat_id)
    if group in ("triggers", "filters") and key in cur[group]:
        save(chat_id, updated_by=updated_by,
             **{group: {key: not cur[group][key]}})
    elif group == "chains":
        picked = set(cur["chains"])
        picked.symmetric_difference_update({key})
        save(chat_id, updated_by=updated_by, chains=sorted(picked))
    elif group == "enabled":
        save(chat_id, updated_by=updated_by, enabled=not cur["enabled"])
    elif group == "protocols" and key in _selectable():
        picked = list(cur.get("protocols") or [])
        if key in picked:
            picked.remove(key)
        else:
            picked.append(key)
        save(chat_id, updated_by=updated_by, protocols=picked)
    return get(chat_id)


def select_all_protocols(chat_id, *, updated_by=None) -> dict:
    """Tick every SUPPORTED platform. Retired ones are not in the list to tick.

    NOT the same as no filter: every box ticked still leaves out launches no
    platform could be established for, which `clear_protocols` does not. The
    menu labels the two differently for exactly that reason.
    """
    save(chat_id, updated_by=updated_by, protocols=_protocol_keys())
    return get(chat_id)


def clear_protocols(chat_id, *, updated_by=None) -> dict:
    """No platform filter at all -- every launch, attributed or not."""
    save(chat_id, updated_by=updated_by, protocols=[])
    return get(chat_id)


def alerting(settings: dict) -> dict:
    """Would each launchpad -- and no-platform -- alert here? One bool each.

    What the /deployerstatus mute buttons are drawn from. An empty selection
    is "any", so everything reads as on.
    """
    picked = (settings or {}).get("protocols") or []
    return {k: (not picked) or k in picked for k in _selectable()}


def mute_toggle(chat_id, key: str, *, updated_by=None) -> dict:
    """Mute or unmute ONE launchpad and leave every other launch alone.

    The opposite gesture to ticking in /deployintel, on the same list: muting
    Boop.fun from "any" stores everything except Boop.fun, no-platform
    included. Unmuting the last muted one stores empty again, so "any" stays
    one state rather than two spellings of it.

    The last one on cannot be muted. Empty already means "any", so storing
    nothing would switch everything back ON -- the opposite of what was
    pressed. The card points at /deployintel's Disable for that instead.
    """
    if key not in _selectable():
        return get(chat_id)
    on = {k for k, v in alerting(get(chat_id)).items() if v}
    on.symmetric_difference_update({key})
    keep = [k for k in _selectable() if k in on]
    if not keep:
        return get(chat_id)
    save(chat_id, updated_by=updated_by,
         protocols=[] if len(keep) == len(_selectable()) else keep)
    return get(chat_id)


@safe([])
def enabled_chats() -> list[dict]:
    """Every chat the worker has to consider. One query per poll, not per chat."""
    rows = engine.query(
        "SELECT chat_id, chains, triggers, filters, thresholds, risk, "
        "protocols "
        "FROM deployintel_settings WHERE enabled=?", (True,))
    out = []
    for r in rows:
        s = get(r["chat_id"])
        if s["enabled"] and s["chains"]:
            out.append({"chat_id": r["chat_id"], "settings": s})
    return out
