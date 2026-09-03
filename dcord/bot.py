"""The Discord gateway client.

Three ways in, one way through. A slash command, a "." command typed as text,
and a button press all become the same shape the Telegram router already
expects, and are handed to commands.handle / commands.handle_callback. Nothing
about a scan, a watch or an alert is reimplemented here.

Slash commands and the text prefix both exist on purpose. Slash is what Discord
autocompletes and what a newcomer finds; the prefix is what someone who has
typed /scan forty times actually wants, and it is the only form that survives
being copied out of a message and pasted back in.
"""
from __future__ import annotations

import asyncio
import re

import discord
from discord import app_commands

import access
import commands as router
import config
import helpmenu
import store

from . import api

# The paste-a-mint flow and the "." prefix both read message text, which Discord
# treats as privileged: MESSAGE CONTENT INTENT has to be switched on for the
# application in the developer portal. Asking for it without having enabled it
# is refused at login rather than degrading quietly, which is the better failure
# -- a bot that connects and then ignores every "." command looks broken in a
# way nobody can diagnose from the outside. start() says which switch to flip.
INTENTS = discord.Intents.default()
INTENTS.message_content = True
INTENTS.guilds = True
INTENTS.members = False

PREFIX = config.DISCORD_PREFIX or "."
_PREFIXED = re.compile(r"^" + re.escape(PREFIX) + r"([A-Za-z])")

TIER_CHOICES = [app_commands.Choice(name="A-tier", value="A"),
                app_commands.Choice(name="B-tier", value="B")]


class Phooka(discord.Client):
    def __init__(self, http_client=None):
        super().__init__(intents=INTENTS,
                         allowed_mentions=discord.AllowedMentions.none())
        self.tree = app_commands.CommandTree(self)
        self.http_client = http_client
        self._synced = False

    # -- lifecycle ----------------------------------------------------------
    async def setup_hook(self) -> None:
        register(self.tree)

    async def on_ready(self) -> None:
        api.bind(self)
        a, b = store.counts()
        print(f"[discord] connected as {self.user} — {a + b} wallets tracked, "
              f"prefix '{PREFIX}', routing to {len(config.CHAT_IDS)} channel(s)")
        if not self._synced:
            self._synced = True
            await self._sync()
        try:
            await self.change_presence(activity=discord.Activity(
                type=discord.ActivityType.watching,
                name=f"{a + b} wallets on Solana"))
        except Exception:
            pass

    async def _sync(self) -> None:
        """Publish the slash commands.

        A global sync can take up to an hour to appear, which during setup looks
        exactly like a bot that does not work. Naming your servers in
        DISCORD_GUILD_IDS makes it instant there, and the global copy still goes
        out for everywhere else.
        """
        try:
            for gid in config.GUILD_IDS:
                guild = discord.Object(id=gid)
                self.tree.copy_global_to(guild=guild)
                got = await self.tree.sync(guild=guild)
                print(f"[discord] {len(got)} commands published to guild {gid}")
            got = await self.tree.sync()
            print(f"[discord] {len(got)} commands published globally "
                  f"({'may take up to an hour to appear' if not config.GUILD_IDS else 'already live in your guilds'})")
        except Exception as e:
            print("[discord] command sync failed:", type(e).__name__, e)

    # -- text ---------------------------------------------------------------
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:      # our own messages are bot messages too
            return
        content = (message.content or "").strip()
        if not content:
            return

        # A leading mention is a prefix too: "@Phooka scan <mint>" is what
        # people try first in a server, and answering it costs nothing.
        if self.user:
            content = re.sub(rf"^<@!?{self.user.id}>\s*", "", content).strip()

        text = _PREFIXED.sub(r"/\1", content)
        await self.route(message.channel, message.author, text,
                         message_id=message.id,
                         reply_to=(message.reference.message_id
                                   if message.reference else None))

    # -- buttons ------------------------------------------------------------
    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type is not discord.InteractionType.component:
            return                      # slash commands arrive via the tree
        data = interaction.data or {}
        custom_id = data.get("custom_id")
        if not custom_id or interaction.message is None:
            return

        key = str(interaction.id)
        api.remember_interaction(key, interaction)
        _note_kind(interaction.channel)
        cq = {
            "id": key,
            "data": custom_id,
            "from": {"id": interaction.user.id},
            "message": {"message_id": interaction.message.id,
                        "chat": {"id": interaction.channel_id}},
        }
        try:
            await router.handle_callback(self.http_client, cq)
        except Exception as e:
            print("[discord] callback", type(e).__name__, e)
        # A press the router did not recognise still has to be answered, or the
        # person sees "interaction failed" for a button that did nothing wrong.
        try:
            if not interaction.response.is_done():
                await interaction.response.defer()
        except discord.HTTPException:
            pass

    # -- joins --------------------------------------------------------------
    async def on_guild_join(self, guild: discord.Guild) -> None:
        """Say what this is, in the first channel that will have us.

        Whoever added the bot is owed an immediate answer about whether it works
        here and what to do if not. A bot that lands in a server and says
        nothing is one nobody works out how to turn on.
        """
        channel = guild.system_channel
        if channel is None or not channel.permissions_for(guild.me).send_messages:
            channel = next((c for c in guild.text_channels
                            if c.permissions_for(guild.me).send_messages), None)
        if channel is None:
            return
        chat = {"id": channel.id, "type": "supergroup", "title": guild.name}
        if access.is_allowed(channel.id) or _guild_allowed(guild.id):
            await api.tg(self.http_client, "sendMessage", chat_id=channel.id,
                         text=helpmenu.panel("home"),
                         reply_markup=helpmenu.keyboard("home"))
        else:
            await api.tg(self.http_client, "sendMessage", chat_id=channel.id,
                         text=access.locked_message(chat, config.BOT_OWNER))

    # -- the one door -------------------------------------------------------
    async def route(self, channel, user, text: str, *, message_id=None,
                    reply_to=None) -> None:
        """Everything a person types ends up here, in Telegram's shape."""
        _note_kind(channel)
        is_dm = isinstance(channel, discord.DMChannel)
        # A guild named in DISCORD_GUILD_IDS unlocks every channel in it. The
        # access check only knows about chats, so the channel is registered the
        # first time it is used rather than being a second allowlist to keep in
        # step with the first.
        guild = getattr(channel, "guild", None)
        if guild is not None and _guild_allowed(guild.id):
            access.allow_chat(channel.id)
        msg = {
            "message_id": message_id,
            "chat": {
                "id": channel.id,
                "type": "private" if is_dm else "supergroup",
                "title": getattr(channel, "name", None) or str(user),
            },
            "from": {"id": user.id, "username": getattr(user, "name", None)},
            "text": text,
        }
        if reply_to:
            msg["reply_to_message"] = {"message_id": reply_to}
        try:
            await router.handle(self.http_client, msg)
        except Exception as e:
            print("[discord] handle", type(e).__name__, e)


def _guild_allowed(guild_id) -> bool:
    return bool(config.GUILD_IDS) and int(guild_id) in config.GUILD_IDS


def _note_kind(channel) -> None:
    """Tell config which channels are DMs, so /audit and the help text know
    whether they are talking to a room or to one person."""
    if channel is not None:
        config.note_chat_kind(channel.id,
                              isinstance(channel, discord.DMChannel))


# --- slash commands ----------------------------------------------------------
#
# Each one composes the same text a "." command would and hands it to the same
# router. Nothing is implemented twice, so the two forms cannot drift apart.

async def _run(interaction: discord.Interaction, text: str) -> None:
    """Answer the interaction, then let the reply arrive as a normal message.

    The ephemeral defer is deleted the moment the router has been handed the
    command. Interaction replies are webhook messages with their own edit
    endpoint and a fifteen-minute life, and a scan needs to edit its progress
    message for minutes and leave a card behind afterwards -- so the work speaks
    through ordinary channel messages, and the interaction is only the ack.
    """
    try:
        await interaction.response.defer(ephemeral=True, thinking=True)
    except discord.HTTPException:
        pass

    bot: Phooka = interaction.client       # type: ignore[assignment]
    channel = interaction.channel
    if channel is None:
        return
    await bot.route(channel, interaction.user, text)
    try:
        await interaction.delete_original_response()
    except discord.HTTPException:
        pass


def register(tree: app_commands.CommandTree) -> None:
    # Ordered the way someone meets the bot: help, then the things you ask it,
    # then what tracking is doing, then changing it, then the plumbing.

    @tree.command(name="help", description="start here — what this bot does")
    async def _help(i: discord.Interaction):
        await _run(i, "/help")

    @tree.command(name="scan", description="audit a token's holders")
    @app_commands.describe(mint="the token's mint address")
    async def _scan(i: discord.Interaction, mint: str):
        await _run(i, f"/scan {mint.strip()}")

    @tree.command(name="walletcheck", description="everything about one wallet")
    @app_commands.describe(address="the wallet address")
    async def _walletcheck(i: discord.Interaction, address: str):
        await _run(i, f"/walletcheck {address.strip()}")

    @tree.command(name="audit", description="what a scan measures, and how to read one")
    async def _audit(i: discord.Interaction):
        await _run(i, "/audit")

    @tree.command(name="watch",
                  description="watch a token for whale, dormant and fresh buys")
    @app_commands.describe(mint="the token's mint address",
                           duration="how long — 30m, 6h, 3d. Up to 14 days.")
    async def _watch(i: discord.Interaction, mint: str, duration: str | None = None):
        await _run(i, f"/watch {mint.strip()}" + (f" {duration.strip()}" if duration else ""))

    @tree.command(name="unwatch", description="stop watching a token")
    @app_commands.describe(mint="the token's mint address")
    async def _unwatch(i: discord.Interaction, mint: str):
        await _run(i, f"/unwatch {mint.strip()}")

    @tree.command(name="watchlist", description="tokens on watch here, and how long each has left")
    async def _watchlist(i: discord.Interaction):
        await _run(i, "/watchlist")

    @tree.command(name="status", description="what's tracked, and the last 24 hours")
    async def _status(i: discord.Interaction):
        await _run(i, "/status")

    @tree.command(name="list", description="tracked wallets")
    @app_commands.describe(tier="only A-tier or only B-tier", page="page number")
    @app_commands.choices(tier=TIER_CHOICES)
    async def _list(i: discord.Interaction, tier: app_commands.Choice[str] | None = None,
                    page: int | None = None):
        await _run(i, "/list" + (f" {tier.value}" if tier else "")
                   + (f" {page}" if page else ""))

    @tree.command(name="top", description="best tracked wallets by realised profit")
    @app_commands.describe(tier="only A-tier or only B-tier", page="page number")
    @app_commands.choices(tier=TIER_CHOICES)
    async def _top(i: discord.Interaction, tier: app_commands.Choice[str] | None = None,
                   page: int | None = None):
        await _run(i, "/top" + (f" {tier.value}" if tier else "")
                   + (f" {page}" if page else ""))

    @tree.command(name="wallet", description="stats for a wallet this bot tracks")
    @app_commands.describe(address="the wallet address")
    async def _wallet(i: discord.Interaction, address: str):
        await _run(i, f"/wallet {address.strip()}")

    @tree.command(name="walletalerts",
                  description="pause or resume tracked-wallet alerts in this channel")
    async def _walletalerts(i: discord.Interaction):
        await _run(i, "/walletalerts")

    @tree.command(name="settings", description="alert thresholds, and what each one decides")
    async def _settings(i: discord.Interaction):
        await _run(i, "/settings")

    @tree.command(name="add", description="track a wallet (admins)")
    @app_commands.describe(address="the wallet address", tier="A alerts alone, B only in a cluster")
    @app_commands.choices(tier=TIER_CHOICES)
    async def _add(i: discord.Interaction, address: str,
                   tier: app_commands.Choice[str] | None = None):
        await _run(i, f"/add {address.strip()}" + (f" {tier.value}" if tier else ""))

    @tree.command(name="remove", description="stop tracking a wallet (admins)")
    @app_commands.describe(address="the wallet address")
    async def _remove(i: discord.Interaction, address: str):
        await _run(i, f"/remove {address.strip()}")

    @tree.command(name="tier", description="change a tracked wallet's tier (admins)")
    @app_commands.describe(address="the wallet address", tier="A or B")
    @app_commands.choices(tier=TIER_CHOICES)
    async def _tier(i: discord.Interaction, address: str, tier: app_commands.Choice[str]):
        await _run(i, f"/tier {address.strip()} {tier.value}")

    @tree.command(name="set", description="tune an alert threshold (admins)")
    @app_commands.describe(key="which threshold", value="the new value")
    async def _set(i: discord.Interaction, key: str, value: str):
        await _run(i, f"/set {key.strip()} {value.strip()}")

    @_set.autocomplete("key")
    async def _set_key_ac(i: discord.Interaction, current: str):
        cur = (current or "").lower()
        return [app_commands.Choice(name=k, value=k)
                for k in config.TUNABLE if cur in k][:25]

    @tree.command(name="redeem", description="unlock this channel with a code")
    @app_commands.describe(code="the code you were given")
    async def _redeem(i: discord.Interaction, code: str):
        await _run(i, f"/redeem {code.strip()}")

    @tree.command(name="id", description="show this channel's id and yours")
    async def _id(i: discord.Interaction):
        await _run(i, "/id")

    @tree.command(name="newcode", description="mint an unlock code (owner)")
    @app_commands.describe(note="what this code is for")
    async def _newcode(i: discord.Interaction, note: str | None = None):
        await _run(i, "/newcode" + (f" {note}" if note else ""))

    @tree.command(name="chats", description="channels unlocked by code (owner)")
    async def _chats(i: discord.Interaction):
        await _run(i, "/chats")


async def _connect(bot: Phooka, token: str) -> None:
    """Hold the gateway open, and name the two setup mistakes out loud.

    Both of these are configuration, not bugs, and both otherwise surface as a
    stack trace inside a background task where nobody reads them.
    """
    try:
        await bot.start(token)
    except discord.PrivilegedIntentsRequired:
        print("[discord] MESSAGE CONTENT INTENT is off. Developer Portal -> "
              "your application -> Bot -> Privileged Gateway Intents -> turn on "
              "MESSAGE CONTENT INTENT, then restart. Without it the bot cannot "
              f"read '{PREFIX}' commands or see a pasted mint address.")
    except discord.LoginFailure:
        print("[discord] DISCORD_BOT_TOKEN was rejected. Developer Portal -> "
              "your application -> Bot -> Reset Token, and copy the whole thing.")
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print("[discord] gateway stopped:", type(e).__name__, e)


async def start(token: str, http_client) -> tuple[Phooka, asyncio.Task]:
    """Start the gateway in the background and hand back the client."""
    bot = Phooka(http_client)
    api.bind(bot)
    return bot, asyncio.create_task(_connect(bot, token), name="discord-gateway")
