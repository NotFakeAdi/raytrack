"""/trackedwallets: the list ONE person keeps in ONE chat.

Kept out of commands.py, which is a router rather than a place to draw things.

Every screen here is built for an owner -- (scope chat, user) -- and never
reads anybody else's list. The old panel read the shared registry and printed
"Following 1 of 89" with a "Follow all 84" button; a new member of a group saw
somebody else's wallets and could subscribe the whole room to them in one tap.

Callback data is `tw|<scope>|<action>|<arg>|<check>`. The OWNER is always the
scope in the data plus the id of whoever pressed the button -- never the
message's author -- so a button that ends up in front of somebody else can
only ever open that person's own list. `check` is the first six characters of
the address, so a list that changed between drawing and tapping cannot flip
the wrong wallet.
"""
from __future__ import annotations

import html
import time

import personal
import trackprefs
from audit.render import fit, nickname

CAP = 4096
PER_PAGE = 6
# One wallet per row (.176): two per row clipped "1 · chonketha whale" to
# "1 · chonketha wha…". A full-width button holds about this much on a phone.
LABEL_MAX = 28


def esc(s) -> str:
    return html.escape(str(s), quote=False)


def _date(ts) -> str:
    return time.strftime("%b %d, %Y", time.gmtime(int(ts))) if ts else "unknown"


def _label(n: int, name: str, addr: str) -> str:
    base = name or f"{addr[:4]}…{addr[-4:]}"
    if len(base) > LABEL_MAX:
        base = base[:LABEL_MAX - 1].rstrip() + "…"
    return f"{n} · {base}"


def _cb(scope, owner, action: str, arg="", check="") -> str:
    """The owner rides on the button: in a group everyone sees the card, and
    only the person whose list it is may change it (commands.py checks)."""
    return f"tw|{int(scope)}|{action}|{arg}|{check}|{int(owner or 0)}"


def _effective(scope, e: dict) -> list[str]:
    """The categories this entry REALLY alerts on (`trackprefs.kinds_on`):
    its ticked boxes plus the follow-ups it was never shown. The list read
    the raw `alerts_on`, so an entry with every box unticked but never
    shown the follow-ups said "nothing is sent" while its position updates
    still went out -- and one with truly nothing ticked said "Alerts ON"."""
    try:
        return trackprefs.kinds_on(scope, e.get("alerts_on"),
                                   e.get("alerts_offered"))
    except Exception:                                        # noqa: BLE001
        return list(e.get("alerts_on") or [])


def _alerting(scope, e: dict) -> bool:
    """Alerts switched on AND at least one category that can fire."""
    return bool(e.get("alerts")) and bool(_effective(scope, e))


def _state_line(e: dict, scope=None) -> str:
    if e.get("chain") != "solana":
        return "Saved · live alerts not available on EVM"
    alerts = ("ON" if _alerting(scope, e) else
              "ON · nothing ticked" if e.get("alerts") else "OFF")
    return (f"Tracking <b>{'ON' if e.get('tracking') else 'OFF'}</b> · "
            f"Alerts <b>{alerts}</b>")


def _bars(e: dict) -> str | None:
    """This wallet's OWN dollar bars (`thresholds`), which `trackprefs.clears`
    applies before the room's /settings -- the list said "behind its dollar
    bar (/settings)" for an entry whose own bar governed."""
    mine = e.get("thresholds") or {}
    out: dict[str, str] = {}
    for kind, spec in trackprefs.ALERT_KINDS.items():
        key = spec.get("usd_key")
        if key and key not in out and mine.get(key) is not None:
            out[key] = f"{_BAR_WORD.get(kind, kind)} ${float(mine[key]):,.0f}"
    return ", ".join(out.values()) or None


#: How a category's bar is named in the list ("buy $1,000").
_BAR_WORD = {"buy": "buy", "sell": "sell", "new_position": "new position",
             "dca": "DCA", "large_change": "change", "exit": "exit",
             "airdrop": "airdrop", "mint": "mint"}


def _name(e: dict, addr: str) -> str:
    """The name this list shows: the person's own name for the wallet, or
    -- when they gave none -- its ONE nickname (section 38), so a wallet
    the owner named is not "Unnamed" in somebody's list."""
    return (e or {}).get("name") or nickname(addr) or ""


def _alerts_line(e: dict, scope=None) -> str | None:
    """Which categories alert, when alerts are on: the EFFECTIVE set
    (`kinds_on`), so the follow-ups a list was never shown are named and
    "nothing is sent" is said only when nothing is. A list saved before
    categories existed alerts as it always did, and says so."""
    if e.get("chain") != "solana" or not e.get("alerts"):
        return None
    own = _bars(e)
    if e.get("alerts_on") is None:
        # `kinds_on` adds the follow-ups to a list saved before categories.
        return ("<i>Alerts on its buys (and sells where this chat switched "
                "them on), plus the follow-ups on a bag it alerted, each behind "
                + (f"this wallet's own bar where set ({esc(own)}), else "
                   "this chat's" if own else "this chat's bars")
                + ".</i>")
    names = [trackprefs.ALERT_KINDS[k]["label"] for k in _effective(scope, e)
             if k in trackprefs.ALERT_KINDS]
    if not names:
        return "<i>No alert category is ticked, so nothing is sent.</i>"
    # A box its person was SHOWN and ticked has no bar but the wallet's own
    # number (2026-10-21); an /add's unseen defaults keep /settings' bars.
    shown = bool(set(e.get("alerts_on") or []) & set(e.get("alerts_offered") or []))
    if shown:
        tail = (f"at every size unless this wallet's own number is set "
                f"({esc(own)})" if own else "at every size (dust aside)")
    else:
        tail = (f"behind this wallet's own bar where set ({esc(own)}), else "
                "/settings" if own else "behind its dollar bar (/settings)")
    return ("Alerts on: <b>" + esc(", ".join(names)) + "</b> <i>· each "
            + tail + "</i>")


def panel(scope, user_id, page: int = 0, note: str | None = None,
          where: str | None = None) -> tuple[str, dict]:
    """The owner's list, one page of it. `where` names a group list's chat."""
    rows = personal.listing(scope, user_id)
    L = ["👤 <b>MY TRACKED WALLETS</b>"]
    # A group list lives in the group (.176): it is shown there and its
    # alerts post there. Still one person's list -- only they can change it.
    L.append(f"<i>Your list in {esc(where)} — alerts post here. "
             f"Only you can change it.</i>" if where
             else "<i>Only you can see this list.</i>")
    if note:
        L += ["", note]
    kb: list[list[dict]] = []
    if not rows:
        L += ["", "Nothing saved yet.", "",
              "Add one with <code>/add &lt;address&gt; &lt;name&gt;</code>",
              "<i>e.g.</i> <code>/add 7xKX…9fGh UncleWhale</code>", "",
              "<i>Naming a wallet does not start alerts — you choose that "
              "after saving it.</i>"]
        kb.append([{"text": "🏠 Home", "callback_data": "h|home"}])
        return fit(L), {"inline_keyboard": kb}

    pages = max(1, (len(rows) + PER_PAGE - 1) // PER_PAGE)
    page = max(0, min(int(page), pages - 1))
    start = page * PER_PAGE
    chunk = rows[start:start + PER_PAGE]
    alerting = sum(1 for _, e in rows if _alerting(scope, e))
    L.append(f"{len(rows)} saved · {alerting} with alerts on")
    for i, (addr, e) in enumerate(chunk, start=start):
        L += ["", f"<b>{i + 1}. {esc(_name(e, addr) or 'Unnamed')}</b>",
              f"<code>{esc(addr)}</code>", _state_line(e, scope)]
    L += ["", "<i>Tap a wallet to change its tracking or alerts.</i>"]

    btns = [{"text": _label(i + 1, _name(e, addr), addr),
             "callback_data": _cb(scope, user_id, "o", i, addr[:6])}
            for i, (addr, e) in enumerate(chunk, start=start)]
    kb += [[b] for b in btns]
    if pages > 1:
        kb.append([
            {"text": "‹ Prev", "callback_data": _cb(scope, user_id, "p", (page - 1) % pages)},
            {"text": f"{page + 1}/{pages}", "callback_data": _cb(scope, user_id, "noop")},
            {"text": "Next ›", "callback_data": _cb(scope, user_id, "p", (page + 1) % pages)},
        ])
    kb.append([{"text": "🗑 Remove all", "callback_data": _cb(scope, user_id, "xq")},
               {"text": "🏠 Home", "callback_data": "h|home"}])
    return fit(L), {"inline_keyboard": kb}


def _at(scope, user_id, idx, check) -> tuple[str, dict] | None:
    rows = personal.listing(scope, user_id)
    try:
        addr, e = rows[int(idx)]
    except (ValueError, IndexError):
        return None
    return (addr, e) if addr.startswith(check or "") else None


def detail(scope, user_id, idx, check) -> tuple[str, dict] | None:
    hit = _at(scope, user_id, idx, check)
    if not hit:
        return None
    addr, e = hit
    page = int(idx) // PER_PAGE
    sol = e.get("chain") == "solana"
    L = [f"👤 <b>{esc(_name(e, addr) or 'Unnamed wallet')}</b>",
         f"<code>{esc(addr)}</code>", "",
         f"Chain: <b>{'Solana' if sol else 'EVM (Ethereum · Base · BNB · Robinhood)'}</b>",
         f"Saved: {_date(e.get('added'))}"]
    if sol:
        # Since when its trades are complete (`tracked_since`, stamped when
        # tracking switched on), which `added` -- when it was NAMED -- is not.
        since = (f" since {_date(e['tracked_since'])}"
                 if e.get("tracking") and e.get("tracked_since") else "")
        L += [f"Tracking: <b>{'ON' if e.get('tracking') else 'OFF'}</b>"
              + (f" — its trades are recorded{since}" if e.get("tracking") else ""),
              f"Alerts: <b>{'ON' if e.get('alerts') else 'OFF'}</b>"
              + (f" — since {_date(e.get('activated'))}" if e.get("alerts") else "")]
        if e.get("alerts"):
            L.append(_alerts_line(e, scope) or "")
            L.append("<i>Only what it does from now on is sent. Nothing earlier "
                     "is replayed.</i>")
    else:
        # A switch that cannot fire must not exist: nothing streams EVM wallet
        # trades live, so there is no alert toggle to offer here.
        L += ["Live alerts: <b>not available</b> — EVM wallets are not streamed.",
              "<i>Investigate it any time with</i> "
              f"<code>/walletcheck {esc(addr)}</code>"]
    L += ["", "<i>No tier: a name you chose is not a rating.</i>"]
    kb = []
    if sol:
        kb.append([
            {"text": "⏹ Stop tracking" if e.get("tracking") else "▶ Track",
             "callback_data": _cb(scope, user_id, "t", idx, addr[:6])},
            {"text": "🔕 Alerts off" if e.get("alerts") else "🔔 Alerts on",
             "callback_data": _cb(scope, user_id, "a", idx, addr[:6])},
        ])
    kb.append([{"text": "🗑 Remove", "callback_data": _cb(scope, user_id, "rq", idx, addr[:6])},
               {"text": "‹ Back", "callback_data": _cb(scope, user_id, "p", page)}])
    return fit(L), {"inline_keyboard": kb}


def remove_confirm(scope, user_id, idx, check) -> tuple[str, dict] | None:
    hit = _at(scope, user_id, idx, check)
    if not hit:
        return None
    addr, e = hit
    text = "\n".join([f"🗑 <b>Remove {esc(e.get('name') or 'this wallet')}?</b>",
                      f"<code>{esc(addr)}</code>", "",
                      "<i>Only your list changes. What RayTrack already recorded "
                      "about the wallet is kept.</i>"])
    return text, {"inline_keyboard": [[
        {"text": "🗑 Yes, remove", "callback_data": _cb(scope, user_id, "r", idx, addr[:6])},
        {"text": "‹ Keep it", "callback_data": _cb(scope, user_id, "o", idx, addr[:6])}]]}


def remove_all_confirm(scope, user_id) -> tuple[str, dict]:
    n = len(personal.listing(scope, user_id))
    text = "\n".join([f"🗑 <b>Remove all {n} of your saved wallets?</b>", "",
                      "<i>Only your list is emptied. Nobody else's changes, and "
                      "recorded history is kept.</i>"])
    return text, {"inline_keyboard": [[
        {"text": "🗑 Yes, remove all", "callback_data": _cb(scope, user_id, "xa")},
        {"text": "‹ Keep them", "callback_data": _cb(scope, user_id, "p", 0)}]]}


def added_card(entry: dict, address: str, outcome: str, scope,
               user_id) -> tuple[str, dict]:
    """What /add answers, where it was asked. Offers tracking; starts nothing."""
    name = esc(_name(entry, address) or "Unnamed")
    head = {"added": "✅ <b>Saved</b>", "renamed": "✏️ <b>Renamed</b>",
            "unchanged": "ℹ️ <b>Already saved</b>"}.get(outcome, "✅ <b>Saved</b>")
    L = [f"{head} · {name}", f"<code>{esc(address)}</code>", "",
         _state_line(entry, scope)]
    if _alerts_line(entry, scope):
        L.append(_alerts_line(entry, scope))
    kb = []
    idx = next((i for i, (a, _) in enumerate(
        personal.listing(scope, user_id)) if a == address), None)
    if entry.get("chain") == "solana" and not entry.get("alerts") and idx is not None:
        L += ["", "<i>Nothing is sent until you turn alerts on.</i>"]
        kb.append([{"text": "🔔 Track + alerts",
                    "callback_data": _cb(scope, user_id, "a", idx, address[:6])},
                   {"text": "▶ Track only",
                    "callback_data": _cb(scope, user_id, "t", idx, address[:6])}])
    kb.append([{"text": "👤 My tracked wallets", "callback_data": _cb(scope, user_id, "p", 0)}])
    return fit(L), {"inline_keyboard": kb}


def handle(scope, user_id, action: str, arg: str, check: str,
           where: str | None = None) -> tuple[str, dict]:
    """One button press, for its owner. Always returns a screen to draw."""
    note = None
    if action in ("o", "t", "a", "rq", "r"):
        hit = _at(scope, user_id, arg, check)
        if not hit:
            return panel(scope, user_id, where=where, note="⚠️ <i>That list changed — here "
                                              "it is as it is now.</i>")
        addr, e = hit
        if action == "t":
            personal.set_state(scope, user_id, addr, tracking=not e.get("tracking"))
        elif action == "a":
            personal.set_state(scope, user_id, addr, alerts=not e.get("alerts"))
        elif action == "rq":
            return remove_confirm(scope, user_id, arg, check)
        elif action == "r":
            personal.remove(scope, user_id, addr)
            return panel(scope, user_id, int(arg) // PER_PAGE, where=where,
                         note=f"🗑 <i>Removed {esc(e.get('name') or addr[:6])}.</i>")
        return (detail(scope, user_id, arg, check)
                or panel(scope, user_id, where=where))
    if action == "xq":
        return remove_all_confirm(scope, user_id)
    if action == "xa":
        n = personal.remove_all(scope, user_id)
        note = f"🗑 <i>Removed all {n}.</i>"
    page = int(arg) if action == "p" and str(arg).lstrip("-").isdigit() else 0
    return panel(scope, user_id, page, note=note, where=where)
