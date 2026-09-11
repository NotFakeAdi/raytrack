"""The /trackedwallets panel, and the question a chat is asked when it unlocks.

Kept out of commands.py, which is already the longest file in the project and
is a router rather than a place to draw things.
"""
import html

import alertprefs
import store
import trackprefs

CAP = 4096


def esc(s) -> str:
    return html.escape(str(s), quote=False)


PER_PAGE = 8


def _stamp(ts) -> str:
    import time
    return time.strftime("%H:%M UTC on %b %d", time.gmtime(int(ts)))


def onboard_card(count: int) -> tuple[str, dict]:
    """Asked once, when a chat first unlocks.

    The bot arrives already following eighty-four wallets somebody else chose.
    Assuming a new room wants all of them, and wants to be interrupted by them,
    is two assumptions -- so it asks both in one card rather than starting to
    talk and waiting to be told to stop.
    """
    text = "\n".join([
        "📡 <b>Tracked wallets</b>",
        "",
        f"I follow <b>{count} wallets</b> and message when they buy. That list "
        "came with me — you did not pick it.",
        "",
        "<b>Keep it and get alerts</b> — messages here when those wallets buy.",
        "<b>Keep it, stay quiet</b> — the list stays, no messages. "
        "<code>/trackedwallets</code> turns them on later.",
        "<b>Start empty</b> — follow nothing, add your own with "
        "<code>/add &lt;address&gt;</code>.",
        "",
        "<i>Auditing works either way: /scan, /walletcheck and /watch never "
        "depended on this.</i>",
    ])
    # "setup" rather than the panel's own on/off, which carry the same words and
    # would otherwise send somebody toggling alerts back to a first-run screen.
    kb = {"inline_keyboard": [
        [{"text": "✅ Keep them, alerts on", "callback_data": "tw|setup|on|keep"}],
        [{"text": "🔕 Keep them, stay quiet", "callback_data": "tw|setup|off|keep"}],
        [{"text": "🧹 Start empty", "callback_data": "tw|setup|off|empty"}],
    ]}
    return text, kb


def panel(chat_id, page: int = 0, note: str | None = None) -> tuple[str, dict]:
    """What this chat follows, and the switches for changing it.

    `note` is one line of trusted HTML under the title -- what the last button
    did, and who pressed it, for the buttons that change the whole room.
    """
    everything = sorted(store.all())
    own = trackprefs.followed(chat_id)
    following = everything if own is None else [w for w in own if w in everything]
    p = trackprefs.prefs(chat_id)
    on = trackprefs.wants_alerts(chat_id)

    L = ["📡 <b>TRACKED WALLETS</b>", ""]
    if note:
        L += [note, ""]
    if own is None:
        L.append(f"Following <b>all {len(everything)}</b>, including any added later.")
    else:
        L.append(f"Following <b>{len(following)}</b> of {len(everything)}, "
                 "picked by this chat.")
    # Two different offs, and the card has to keep them apart: switched off is a
    # decision, paused is a timer. They were separate commands until they were
    # not, and one panel that says "off" for both would make the timer invisible.
    until = alertprefs.paused_until(chat_id)
    if not on:
        L.append("Alerts are <b>off</b> here.")
    elif until is None:
        L.append("Alerts are <b>on</b> here.")
    elif not until:
        L.append("Alerts are on, but <b>paused</b> until you resume them.")
    else:
        L.append(f"Alerts are on, but <b>paused</b> until {_stamp(until)}.")

    if not following:
        L += ["", "<i>Nothing followed yet. Add one with</i> "
                  "<code>/add &lt;address&gt;</code>"]
    else:
        pages = max(1, (len(following) + PER_PAGE - 1) // PER_PAGE)
        page = max(0, min(page, pages - 1))
        chunk = following[page * PER_PAGE:(page + 1) * PER_PAGE]
        L += ["", f"<i>{page * PER_PAGE + 1}–{page * PER_PAGE + len(chunk)} "
                  f"of {len(following)}</i>"]
        for addr in chunk:
            w = store.get(addr) or {}
            tier = w.get("tier", "?")
            pnl = w.get("realized_sol_pnl")
            note = f" · {pnl:+,.1f} SOL" if isinstance(pnl, (int, float)) and pnl else ""
            L.append(f"<b>{tier}</b>{note}")
            L.append(f"<code>{esc(addr)}</code>")

    L += ["", "<i>Add with</i> <code>/add &lt;address&gt;</code><i>, drop one with</i> "
              "<code>/remove &lt;address&gt;</code><i>. Removing only affects this "
              "chat.</i>"]

    rows = [[{"text": "🔕 Turn alerts off" if on else "🔔 Turn alerts on",
              "callback_data": f"tw|{'off' if on else 'on'}|keep"}]]
    # Pausing only makes sense while they are on. Offering "pause" beside "off"
    # to somebody who already turned them off is two words for nothing.
    if on and until is None:
        rows.append([{"text": f"⏸ {label}", "callback_data": f"tw|pause|{secs}"}
                     for label, secs in alertprefs.OFFERS])
    elif on:
        rows.append([{"text": "▶ Resume now", "callback_data": "tw|resume|0"}])
    # Remove all is THIS chat only, like /remove: the wallets stay tracked for
    # every other room, and "Follow all" is the way back. It asks first
    # (tw|rmq) because one tap silences the room's wallet alerts.
    tail = []
    if own is not None:
        tail.append({"text": f"📋 Follow all {len(everything)}",
                     "callback_data": "tw|all|keep"})
    if following:
        tail.append({"text": "🗑 Remove all", "callback_data": "tw|rmq|0"})
    if tail:
        rows.append(tail)
    if following and len(following) > PER_PAGE:
        pages = (len(following) + PER_PAGE - 1) // PER_PAGE
        rows.append([
            {"text": "‹ Prev", "callback_data": f"tw|page|{(page - 1) % pages}"},
            {"text": f"{page + 1}/{pages}", "callback_data": "tw|noop|0"},
            {"text": "Next ›", "callback_data": f"tw|page|{(page + 1) % pages}"},
        ])
    return "\n".join(L)[:CAP], {"inline_keyboard": rows}


def remove_all_confirm(chat_id) -> tuple[str, dict]:
    """Asked before a chat stops following every tracked wallet."""
    everything = sorted(store.all())
    own = trackprefs.followed(chat_id)
    n = len(everything) if own is None else len([w for w in own if w in everything])
    text = "\n".join([
        "🗑 <b>Remove all tracked wallets from this chat?</b>",
        "",
        f"This chat stops following all <b>{n}</b>, and their buy alerts stop "
        "here.",
        "",
        "<i>Other chats keep theirs, and the wallets stay tracked. "
        "📋 Follow all brings them back in one tap.</i>",
    ])
    kb = {"inline_keyboard": [[
        {"text": "🗑 Yes, remove all", "callback_data": "tw|rma|0"},
        {"text": "↩ Keep them", "callback_data": "tw|page|0"},
    ]]}
    return text, kb


def remove_all(chat_id) -> int:
    """Stop following every wallet HERE. Returns how many were followed.

    The shared registry is not touched -- the same rule /remove follows, and
    the one the panel states. Emptying the registry would silence every other
    room and take the wallets off the webhook.
    """
    everything = set(store.all())
    own = trackprefs.followed(chat_id)
    n = len(everything) if own is None else len([w for w in own if w in everything])
    trackprefs.set_prefs(chat_id, mode=trackprefs.CUSTOM, wallets=[],
                         onboarded=True)
    return n


def landing(chat_id) -> tuple[str, dict]:
    """Where to go now that setup is done.

    Answering the last question used to drop you straight into the wallet list,
    which is one of three things you might have wanted and the least likely of
    them. Somebody who has just read three pages about a bot mostly wants to
    look around it.
    """
    on = trackprefs.wants_alerts(chat_id)
    own = trackprefs.followed(chat_id)
    kept = "following all of them" if own is None else f"following {len(own)}"

    text = '\n'.join([
        "✅ <b>All set.</b>",
        "",
        f"Tracked wallets: {kept}. Alerts are <b>{'on' if on else 'off'}</b>"
        + (" — nothing arrives unless you turn them on." if not on else " here."),
        "",
        "<b>Where do you want to start?</b>",
    ])
    kb = {"inline_keyboard": [
        [{"text": "📖 Show me around", "callback_data": "go|home"}],
        [{"text": "🔍 Audit something", "callback_data": "go|audit"},
         {"text": "📡 Tracked wallets", "callback_data": "go|track"}],
    ]}
    return text, kb
