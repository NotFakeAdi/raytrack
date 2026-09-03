"""A Telegram Bot API-shaped facade over discord.py.

commands.py and audit/command.py speak one small dialect of chat: send a
message, edit that message, hang a keyboard off it, answer a button. Those four
verbs map onto Discord exactly, so rather than forking the router this module
answers to the same call signature the Telegram one does:

    await tg(client, "sendMessage", chat_id=..., text=..., reply_markup=...)
    -> {"ok": True, "result": {"message_id": 123}}

Everything upstream keeps working unchanged, which is the point: a change to a
scan or a card lands on both bots at once. `client` is the shared httpx client
and is ignored here -- it is in the signature because the Telegram version needs
it, and dropping it would mean editing every call site.

Mentions are disabled on every message this sends. Token symbols and wallet
names come off the chain, and a token that names itself @everyone should not be
able to ring a whole server.
"""
from __future__ import annotations

import time

import discord

from . import fmt

_bot: discord.Client | None = None
_channels: dict[int, discord.abc.Messageable] = {}

# Button interactions waiting to be acknowledged, keyed by the fake callback id
# handed to the router. Discord gives an interaction three seconds to be
# answered, and the router answers immediately -- but it does so by calling
# answerCallbackQuery, which on Telegram takes an id rather than an object.
_pending: dict[str, tuple[discord.Interaction, float]] = {}
PENDING_TTL = 900

NO_PINGS = discord.AllowedMentions.none()


def bind(bot: discord.Client) -> None:
    global _bot
    _bot = bot


def remember_interaction(key: str, interaction: discord.Interaction) -> None:
    _pending[key] = (interaction, time.time())
    if len(_pending) > 200:
        cutoff = time.time() - PENDING_TTL
        for k, (_, at) in list(_pending.items()):
            if at < cutoff:
                _pending.pop(k, None)


async def channel(chat_id) -> discord.abc.Messageable | None:
    """Resolve a channel id, from cache where possible.

    A DM channel is not in the gateway cache until the user has spoken, so the
    fetch is not optional: alerts are routed to ids from the environment, and
    the first one of the day would otherwise go nowhere.
    """
    if _bot is None:
        return None
    cid = int(chat_id)
    if hit := _channels.get(cid):
        return hit
    ch = _bot.get_channel(cid)
    if ch is None:
        try:
            ch = await _bot.fetch_channel(cid)
        except Exception as e:
            print(f"[discord] channel {cid} unreachable:", type(e).__name__, e)
            return None
    _channels[cid] = ch
    return ch


def _ok(message_id=None) -> dict:
    return {"ok": True, "result": {"message_id": message_id} if message_id else True}


async def _send(payload: dict) -> dict:
    ch = await channel(payload.get("chat_id"))
    if ch is None:
        return {"ok": False, "description": "channel unreachable"}

    embeds = fmt.to_embeds(payload.get("text") or "")
    view = fmt.to_view(payload.get("reply_markup"))

    reference = None
    if rid := payload.get("reply_to_message_id"):
        try:
            # fail_if_not_exists mirrors allow_sending_without_reply: a card
            # whose parent has been deleted still has to arrive.
            reference = discord.MessageReference(
                message_id=int(rid), channel_id=ch.id,
                guild_id=getattr(getattr(ch, "guild", None), "id", None),
                fail_if_not_exists=False)
        except Exception:
            reference = None

    kwargs: dict = {"embeds": embeds, "allowed_mentions": NO_PINGS}
    if view is not None:
        kwargs["view"] = view
    if reference is not None:
        kwargs["reference"] = reference
    try:
        msg = await ch.send(**kwargs)
    except discord.HTTPException as e:
        print("[discord] send failed:", e.status, getattr(e, "text", "")[:200])
        return {"ok": False, "description": str(e)}
    return _ok(msg.id)


async def _edit(payload: dict) -> dict:
    ch = await channel(payload.get("chat_id"))
    mid = payload.get("message_id")
    if ch is None or not mid:
        return {"ok": False, "description": "message unreachable"}
    embeds = fmt.to_embeds(payload.get("text") or "")
    # An explicit empty keyboard means "take the buttons away", which is how the
    # scan and watch flows retire their controls once they are spent. No
    # reply_markup at all means "leave whatever is there", which is what a
    # progress repaint wants -- passing view=None on every edit would strip the
    # buttons off a message that is only changing its text.
    markup = payload.get("reply_markup")
    kwargs: dict = {"embeds": embeds, "allowed_mentions": NO_PINGS}
    if markup is not None:
        kwargs["view"] = fmt.to_view(markup)
    try:
        await ch.get_partial_message(int(mid)).edit(**kwargs)
    except discord.HTTPException as e:
        # An unchanged message or a rate limit; the caller treats both as fine.
        print("[discord] edit failed:", e.status, getattr(e, "text", "")[:160])
        return {"ok": False, "description": str(e)}
    return _ok(mid)


async def _answer(payload: dict) -> dict:
    """Acknowledge a button press.

    Discord counts an unanswered interaction as a failure after three seconds
    and shows the person a red "interaction failed", even when the work behind
    it went on to succeed. Deferring is the cheapest honest answer: it clears
    the spinner and leaves the message to be edited in place, which is exactly
    what every button here does next.
    """
    entry = _pending.pop(str(payload.get("callback_query_id")), None)
    if not entry:
        return _ok()
    interaction, _ = entry
    try:
        if payload.get("text"):
            await interaction.response.send_message(
                fmt.strip_md(fmt.to_markdown(payload["text"]))[:1900],
                ephemeral=True)
        elif not interaction.response.is_done():
            await interaction.response.defer()
    except discord.HTTPException:
        pass
    return _ok()


async def _delete(payload: dict) -> dict:
    ch = await channel(payload.get("chat_id"))
    if ch is None:
        return {"ok": False}
    try:
        await ch.get_partial_message(int(payload["message_id"])).delete()
    except Exception:
        return {"ok": False}
    return _ok()


_METHODS = {
    "sendMessage": _send,
    "editMessageText": _edit,
    "editMessageCaption": _edit,
    "answerCallbackQuery": _answer,
    "deleteMessage": _delete,
}


async def tg(client, method: str, **payload) -> dict:
    """The one entry point. `client` is the httpx client, unused on Discord."""
    fn = _METHODS.get(method)
    if fn is None:
        # setMyCommands, setWebhook and friends have no Discord equivalent and
        # are handled at start-up instead. Silently fine rather than an error:
        # the caller treats a failure here as a failed message.
        return _ok()
    try:
        return await fn(payload)
    except Exception as e:
        print("[discord]", method, type(e).__name__, e)
        return {"ok": False, "description": str(e)}
