"""Who is using the bot in direct messages, and the button to stop them.

A private bot handed out by code accumulates people quietly: each one unlocked a
DM the owner never sees again. This is the list, with how long each has had
access and when they last used it, and one button per person to take it back.

Revoking is a full exit rather than a mute — access, the setup agreement and the
record of having been greeted all go, so the same person starting again gets the
greeting and needs a fresh code. A revocation that leaves someone half-in is a
revocation somebody has to remember the details of later.
"""
import html
import time

import access

PER_PAGE = 5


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
    who = row.get("who") or row.get("title") or row.get("id")
    return html.escape(str(who))


def panel(page: int = 0) -> tuple[str, dict]:
    rows = access.dm_chats()
    if not rows:
        return ("👤 <b>DM USERS</b>\n\nNobody has unlocked a direct message yet.",
                {"inline_keyboard": []})

    pages = max(1, (len(rows) + PER_PAGE - 1) // PER_PAGE)
    page = max(0, min(page, pages - 1))
    chunk = rows[page * PER_PAGE:(page + 1) * PER_PAGE]

    L = [f"👤 <b>DM USERS</b> · {len(rows)}", ""]
    kb = []
    for r in chunk:
        held = _ago(r.get("added"))
        # "last used never since" was the old wording, which parses as nothing.
        # A blank here means the stamp was never written, not that they did
        # nothing -- so it says which.
        seen = f"last used {_ago(r['lastSeen'])}" if r.get("lastSeen") else "no activity recorded"
        state = "set up" if r.get("agreed") else "<b>setup unfinished</b>"
        L.append(f"<b>{_name(r)}</b> — {state}")
        L.append(f"<i>access {held} · {seen} · code "
                 f"{html.escape(str(r.get('viaCode') or '—'))}</i>")
        L.append(f"<code>{r['id']}</code>")
        L.append("")
        kb.append([{"text": f"🚫 Revoke {_name(r)[:24]}",
                    "callback_data": f"du|rev|{r['id']}"}])

    stamp = time.strftime("%H:%M:%S UTC", time.gmtime())
    if pages > 1:
        L.append(f"<i>page {page + 1} of {pages}</i>")
        kb.append([
            {"text": "‹ Prev", "callback_data": f"du|p|{(page - 1) % pages}"},
            {"text": f"{page + 1}/{pages}", "callback_data": "du|noop|0"},
            {"text": "Next ›", "callback_data": f"du|p|{(page + 1) % pages}"},
        ])
    L.append("<i>Revoking takes the code back too — they need a new one to return.</i>")
    # The clock is not decoration. Telegram refuses an edit whose text is
    # identical to what is there already, so a refresh that found no changes
    # would fail silently and read as a dead button.
    L.append(f"<i>as of {stamp}</i>")
    kb.append([{"text": "🔄 Refresh", "callback_data": f"du|p|{page}"}])
    return "\n".join(L)[:4096], {"inline_keyboard": kb}


def revoked_notice(owner: str) -> str:
    """What somebody is told when their access is taken away.

    Names who to ask rather than saying "ask for a new code", because the person
    reading it has just lost the only thing that was answering them and has no
    other way to find out who to talk to. A mistake is recoverable; not knowing
    who made it is not.
    """
    return ("🔒 <b>Access removed.</b>" + '\n\n'
            + "This bot is private, and your access to it has been withdrawn. "
              "It will not answer you any more." + '\n\n'
            + "If that was a mistake, message "
            + f'<a href="https://t.me/{owner}">@{owner}</a>'
            + " and ask for a new code.")


NOT_YOURS = (
    "🔒 <b>That one is not for you.</b>\n\n"
    "<code>/dmuser</code> lists everyone using this bot privately, so it is "
    "limited to whoever runs it.\n\n"
    "<i>Everything you can use is in</i> <code>/help</code>."
)
