"""Who has access, split by the two kinds of chat that behave differently.

A direct message is one person. A group is a room where one code let everybody
in and the owner has no idea who is in it. They are read for different reasons —
"who is using this" versus "where has this ended up" — so they get a page each
rather than one list sorted by nothing in particular.

The rows come from the same access file either way; only the filter and the
wording differ.
"""
import html
import time

import access

PER_PAGE = 5
TABS = (("dm", "💬 Direct messages"), ("group", "👥 Groups"))


def _ago(ts) -> str:
    if not ts:
        return "unknown"
    s = max(0, int(time.time()) - int(ts))
    if s < 3600:
        return f"{max(1, s // 60)}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    d = s // 86400
    return f"{d}d ago" if d < 30 else f"{d // 30}mo ago"


def _name(row: dict) -> str:
    """What to call this row: the room for a group, the person for a DM.

    It was `who or title` for both, and `who` on a group row is whoever
    redeemed the code -- so the groups page listed three people's handles where
    the room names should have been, and there was no way to tell which room a
    Revoke button belonged to. On a direct message the two are the same thing.
    """
    if row.get("type") == "private":
        return html.escape(str(row.get("who") or row.get("title") or row.get("id")))
    return html.escape(str(row.get("title") or row.get("who") or row.get("id")))


def _rows(kind: str) -> list[dict]:
    want_private = kind == "dm"
    rows = [r for r in access.chats()
            if (r.get("type") == "private") == want_private]
    return sorted(rows, key=lambda r: -(r.get("lastSeen") or r.get("added") or 0))


def chooser() -> tuple[str, dict]:
    """Which list, before any list.

    Landing straight on one of them means whoever asked is looking at half the
    answer and has to notice a tab button to find the other half. Two rooms and
    two people are different questions -- "where has this ended up" and "who is
    using it" -- and picking one is a fair first step.
    """
    counts = {k: len(_rows(k)) for k, _ in TABS}
    total = counts["dm"] + counts["group"]
    L = [f"<b>🔑 Access</b> · {total} in total", "",
         f"<b>{counts['group']}</b> group{'' if counts['group'] == 1 else 's'} · "
         f"<b>{counts['dm']}</b> direct message{'' if counts['dm'] == 1 else 's'}",
         "", "<i>Pick one. Every row there has a button to take its access "
         "back, or to schedule the bot out of it.</i>"]
    kb = [[{"text": f"👥 Groups ({counts['group']})", "callback_data": "cl|p|group|0"}],
          [{"text": f"💬 Direct messages ({counts['dm']})", "callback_data": "cl|p|dm|0"}]]
    return "\n".join(L), {"inline_keyboard": kb}


def panel(kind: str = "dm", page: int = 0) -> tuple[str, dict]:
    kind = kind if kind in dict(TABS) else "dm"
    rows = _rows(kind)
    other = "group" if kind == "dm" else "dm"
    title = dict(TABS)[kind]

    counts = {k: len(_rows(k)) for k, _ in TABS}
    L = [f"<b>{title}</b> · {counts[kind]}", ""]

    kb: list[list[dict]] = []
    if not rows:
        L.append("<i>None yet.</i>")
    else:
        pages = max(1, (len(rows) + PER_PAGE - 1) // PER_PAGE)
        page = max(0, min(page, pages - 1))
        for r in rows[page * PER_PAGE:(page + 1) * PER_PAGE]:
            seen = (f"last used {_ago(r['lastSeen'])}" if r.get("lastSeen")
                    else "no activity recorded")
            state = "" if r.get("agreed") else " · <b>setup unfinished</b>"
            L.append(f"<b>{_name(r)}</b>{state}")
            L.append(f"<i>access {_ago(r.get('added'))} · {seen} · code "
                     f"{html.escape(str(r.get('viaCode') or '—'))}</i>")
            L.append(f"<code>{r['id']}</code>")
            L.append("")
            # Revoke asks first. It is one tap from Terminate in a two-column
            # keyboard, and it is not undoable -- access, schedule and greeting
            # all go, and coming back needs a fresh code. A slip on a phone
            # should not be able to do that silently.
            kb.append([{"text": f"🚫 Revoke {_name(r)[:14]}",
                        "callback_data": f"cl|revq|{kind}|{page}|{r['id']}"},
                       {"text": "⏳ Terminate",
                        "callback_data": f"cl|term|{kind}|{page}|{r['id']}"}])
        if pages > 1:
            L.append(f"<i>page {page + 1} of {pages}</i>")
            kb.append([
                {"text": "‹ Prev", "callback_data": f"cl|p|{kind}|{(page - 1) % pages}"},
                {"text": f"{page + 1}/{pages}", "callback_data": "cl|noop|dm|0"},
                {"text": "Next ›", "callback_data": f"cl|p|{kind}|{(page + 1) % pages}"},
            ])

    # The other tab always, with its count, so switching is a decision rather
    # than a guess about whether anything is over there. Back returns to the
    # chooser, which is where both commands now start.
    kb.append([{"text": f"{dict(TABS)[other]} ({counts[other]})",
                "callback_data": f"cl|p|{other}|0"},
               {"text": "🔄 Refresh", "callback_data": f"cl|p|{kind}|{page}"}])
    kb.append([{"text": "↩ Back", "callback_data": "cl|home|dm|0"}])

    L.append("<i>Revoke ends access now. Terminate schedules the bot out of the "
             "chat, which it can do without being an admin there."
             + ("" if kind == "dm" else " Everyone in the group loses access.")
             + "</i>")
    # Telegram refuses an edit whose text has not changed, so a refresh that
    # found nothing new would fail silently and read as a dead button.
    L.append(f"<i>as of {time.strftime('%H:%M:%S UTC', time.gmtime())}</i>")
    return "\n".join(L)[:4096], {"inline_keyboard": kb}


def revoke_confirm(kind: str, page: int, chat_id, row: dict | None = None) -> tuple[str, dict]:
    """Asked before access is taken back, because it cannot be given back.

    Revoke is not a pause. access.forget() drops the row, the schedule and the
    greeting, so returning needs a code somebody has to be issued — which is
    the intended behaviour and exactly why one stray tap should not reach it.
    """
    row = row or next((r for r in access.chats()
                       if str(r["id"]) == str(chat_id)), {})
    name = _name(row) if row else html.escape(str(chat_id))
    where = "person" if row.get("type") == "private" else "group"
    L = [f"🚫 <b>Take back access for {name}?</b>", ""]
    if row:
        L.append(f"<i>{where} · access {_ago(row.get('added'))} · "
                 + (f"last used {_ago(row['lastSeen'])}" if row.get("lastSeen")
                    else "no activity recorded")
                 + f" · code {html.escape(str(row.get('viaCode') or '—'))}</i>")
    L.append(f"<code>{chat_id}</code>")
    L += ["",
          "<i>Access, schedule and greeting all go, and they are told. Coming "
          "back needs a new code."
          + ("" if where == "person" else
             " Everyone in the group loses access, not just whoever redeemed "
             "the code.")
          + " The bot stays in the chat — use <b>Terminate</b> for that.</i>"]
    kb = [[{"text": "🚫 Yes, revoke",
            "callback_data": f"cl|rev|{kind}|{page}|{chat_id}"},
           {"text": "✕ Keep access",
            "callback_data": f"cl|p|{kind}|{page}"}]]
    return "\n".join(L)[:4096], {"inline_keyboard": kb}


def leave_options(kind: str, page: int, chat_id, name: str) -> tuple[str, dict]:
    """How long before the bot walks out of a room it cannot be typed in.

    /terminatebot only ever worked from inside the chat, which is no use for a
    private server somebody is testing the bot in and the owner is not a member
    of. Same schedule, driven from the access list instead.
    """
    text = (f"⏳ <b>Leave {html.escape(str(name))}?</b>\n\n"
            "<i>The bot says so in the room, then leaves on schedule and "
            "forgets the chat — coming back needs a fresh code. It does not "
            "have to be an admin there to go.</i>")
    kb = [[{"text": lbl, "callback_data": f"cl|go|{kind}|{page}|{chat_id}|{d}"}
           for lbl, d in (("Now", "now"), ("1d", "1d"), ("3d", "3d"))],
          [{"text": lbl, "callback_data": f"cl|go|{kind}|{page}|{chat_id}|{d}"}
           for lbl, d in (("7d", "7d"), ("14d", "14d"), ("30d", "30d"))],
          [{"text": "✕ Cancel", "callback_data": f"cl|p|{kind}|{page}"}]]
    return text, {"inline_keyboard": kb}
