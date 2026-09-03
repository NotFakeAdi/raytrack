"""Broadcasting a tracked-wallet alert to Discord.

The cards themselves are not rebuilt here -- alerts.buy_card, sell_card and
cluster are shared with the Telegram bot and produce the same text for both.
This is only the delivery half of alerts.send: which channels an alert is owed
to right now, and what comes back so a follow-up can reply to the right message
an hour later.
"""
from __future__ import annotations

import alertprefs
import alerts as cards
import enrich
import store
from config import CHAT_IDS

from . import api


async def send(client, text: str, mint: str) -> list[tuple[int, int]]:
    """Post one alert to every channel that still wants them.

    Returns [(channel_id, message_id)] for the ones that landed, which is what
    the follow-up scheduler keys off: an hour later it re-prices the token and
    replies underneath the original card in each channel separately.
    """
    if left := store.muted():
        print(f"[alert] muted {left}m, dropped")
        return []
    if not CHAT_IDS:
        print("[alert] no DISCORD_CHANNEL_IDS set; dropped:\n" + text[:400])
        return []

    body = text.rstrip() + "\n\n" + cards.TESTING_NOTICE
    markup = {"inline_keyboard": enrich.links(mint)}

    landed: list[tuple[int, int]] = []
    # Channels that have paused the tracking half are skipped here rather than
    # at the source: a cluster still forms, follow-ups still fall due, and a
    # channel that resumes tomorrow rejoins a running system.
    for chat_id in alertprefs.awake(CHAT_IDS):
        r = await api.tg(client, "sendMessage", chat_id=chat_id, text=body,
                         reply_markup=markup)
        mid = ((r.get("result") or {}) or {}).get("message_id")
        if r.get("ok") and mid:
            landed.append((chat_id, mid))
        else:
            print(f"[alert] channel {chat_id} -> {r.get('description')}")
    return landed
