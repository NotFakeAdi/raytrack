"""The flagged wallets, as a page you can work rather than a list you read.

`/flags` printed them, which is fine until there are thirty and one of them is
wrong. Removing that one meant copying a 44-character address back out of the
message and typing /unflag in front of it, which is exactly the kind of chore
that leaves bad flags in place.

So: a page. Five at a time, each with the address, what it was called, who said
so and when, and a button that takes it back. Plus one button that adds a flag
by hand, for the case where you are already looking at the list and realise you
know another one -- the same force_reply prompt the watch durations use, so two
people working the list at once cannot answer each other's question.

Who may remove what is decided here rather than in the button: the panel is
shared, and the person tapping is not always the person who flagged.
"""
import html
import time

import flags

PER_PAGE = 5

# message_id of a manual-entry prompt -> the person it was asked of. The reply
# has to come back attached to that exact message, so two people flagging at
# once stay separate.
_asking: dict[tuple, dict] = {}


def _ago(ts) -> str:
    if not ts:
        return "just now"
    s = max(0, int(time.time()) - int(ts))
    if s < 3600:
        return f"{max(1, s // 60)}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    d = s // 86400
    return f"{d}d ago" if d < 30 else f"{d // 30}mo ago"


def ask_manual(chat_id, mid, user_id) -> None:
    _asking[(chat_id, mid)] = {"user": user_id, "at": time.time()}


def take_manual(chat_id, mid, user_id) -> bool:
    """Claim a pending prompt, once, by the person it was asked of."""
    row = _asking.get((chat_id, mid))
    if not row or (row["user"] and user_id and row["user"] != user_id):
        return False
    del _asking[(chat_id, mid)]
    return True


ASK = ("🏷 <b>Which wallet, and what is it?</b>\n\n"
       "<i>Reply with the address and the kind</i> — "
       "<code>7xKq…dR2 kol OGTANT</code>\n"
       "<i>Kinds:</i> " + ", ".join(f"<code>{k}</code>" for k in flags.KINDS))


def may_remove(row: dict, who: str, is_admin: bool) -> bool:
    return bool(is_admin or (row.get("by") and row.get("by") == who))


def panel(page: int = 0) -> tuple[str, dict]:
    rows = flags.all_flags()
    L = [f"🏷 <b>FLAGGED WALLETS</b> · {len(rows)}", ""]
    kb: list[list[dict]] = []

    if not rows:
        L += ["<i>Nothing flagged yet.</i>", "",
              "<i>Flag a wallet when you recognise it and the bot cannot — a "
              "named caller, a desk, an exchange. Every alert from it says so "
              "afterwards, and the noisy kinds stop alerting entirely.</i>"]
    else:
        pages = max(1, (len(rows) + PER_PAGE - 1) // PER_PAGE)
        page = max(0, min(page, pages - 1))
        for f in rows[page * PER_PAGE:(page + 1) * PER_PAGE]:
            kind = flags.KINDS.get(f["kind"], {})
            name = kind.get("name", f["kind"])
            hush = " · <i>silenced</i>" if kind.get("quiet") else ""
            L.append(f"<b>{html.escape(name)}</b>{hush}")
            if f.get("note"):
                L.append(f"<i>{html.escape(f['note'])}</i>")
            L.append(f"<code>{html.escape(f['wallet'])}</code>")
            L.append(f"<i>by {html.escape(str(f.get('by') or 'someone'))} · "
                     f"{_ago(f.get('at'))}</i>")
            L.append("")
            kb.append([{"text": f"🗑 {name} · {f['wallet'][:4]}…{f['wallet'][-4:]}",
                        "callback_data": f"fl|rm|{page}|{f['wallet']}"}])
        if pages > 1:
            L.append(f"<i>page {page + 1} of {pages}</i>")
            kb.append([
                {"text": "‹ Prev", "callback_data": f"fl|p|{(page - 1) % pages}"},
                {"text": f"{page + 1}/{pages}", "callback_data": "fl|noop|0"},
                {"text": "Next ›", "callback_data": f"fl|p|{(page + 1) % pages}"},
            ])

    kb.append([{"text": "➕ Flag a wallet", "callback_data": f"fl|add|{page}"},
               {"text": "🔄 Refresh", "callback_data": f"fl|p|{page}"}])
    L.append("<i>A flag can be taken back by whoever set it, or by an admin.</i>")
    # Telegram rejects an edit that changes nothing, so a refresh finding no
    # news would fail silently and read as a dead button.
    L.append(f"<i>as of {time.strftime('%H:%M:%S UTC', time.gmtime())}</i>")
    return "\n".join(L)[:4096], {"inline_keyboard": kb}
