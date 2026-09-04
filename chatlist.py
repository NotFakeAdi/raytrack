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
    return html.escape(str(row.get("who") or row.get("title") or row.get("id")))


def _rows(kind: str) -> list[dict]:
    want_private = kind == "dm"
    rows = [r for r in access.chats()
            if (r.get("type") == "private") == want_private]
    return sorted(rows, key=lambda r: -(r.get("lastSeen") or r.get("added") or 0))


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
            kb.append([{"text": f"🚫 Revoke {_name(r)[:22]}",
                        "callback_data": f"cl|rev|{kind}|{page}|{r['id']}"}])
        if pages > 1:
            L.append(f"<i>page {page + 1} of {pages}</i>")
            kb.append([
                {"text": "‹ Prev", "callback_data": f"cl|p|{kind}|{(page - 1) % pages}"},
                {"text": f"{page + 1}/{pages}", "callback_data": "cl|noop|dm|0"},
                {"text": "Next ›", "callback_data": f"cl|p|{kind}|{(page + 1) % pages}"},
            ])

    # The other tab always, with its count, so switching is a decision rather
    # than a guess about whether anything is over there.
    kb.append([{"text": f"{dict(TABS)[other]} ({counts[other]})",
                "callback_data": f"cl|p|{other}|0"},
               {"text": "🔄 Refresh", "callback_data": f"cl|p|{kind}|{page}"}])

    L.append("<i>Revoking takes the code with it — they need a new one to return."
             + ("" if kind == "dm" else " Everyone in the group loses access.")
             + "</i>")
    # Telegram refuses an edit whose text has not changed, so a refresh that
    # found nothing new would fail silently and read as a dead button.
    L.append(f"<i>as of {time.strftime('%H:%M:%S UTC', time.gmtime())}</i>")
    return "\n".join(L)[:4096], {"inline_keyboard": kb}
