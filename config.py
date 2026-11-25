"""Configuration, loaded from environment. Never hardcode secrets."""
import os, pathlib, shutil
from dotenv import load_dotenv

load_dotenv()
ROOT = pathlib.Path(__file__).parent

# Railway containers have an ephemeral filesystem: anything written inside the
# app directory is lost on redeploy. Mount a volume and point DATA_DIR at it
# (e.g. /data) so runtime wallet edits and alert state survive.
DATA_DIR = pathlib.Path(os.getenv("DATA_DIR", str(ROOT)))
DATA_DIR.mkdir(parents=True, exist_ok=True)


def storage_is_persistent() -> bool:
    """Is DATA_DIR actually a mounted volume, or just a directory in the image?

    Comparing DATA_DIR against the app root is not enough and reported a false
    positive for a long time: DATA_DIR=/data satisfies "not the app root" even
    with no volume attached, so the app claimed its database would survive a
    redeploy while the host wiped it every time.

    A real mount sits on a different device than the image's filesystem, so the
    device ids differ. Railway also names the mount point in the environment
    when one exists, which is cheaper and exact, so that is checked first.
    """
    mount = os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
    if mount:
        try:
            return DATA_DIR.resolve() == pathlib.Path(mount).resolve() or                    pathlib.Path(mount).resolve() in DATA_DIR.resolve().parents
        except Exception:
            return True
    try:
        return os.stat(DATA_DIR).st_dev != os.stat(ROOT).st_dev
    except Exception:
        return False

WALLETS_FILE = DATA_DIR / "wallets.json"
SEED_FILE = ROOT / "wallets.json"
if not WALLETS_FILE.exists() and SEED_FILE.exists():
    shutil.copy(SEED_FILE, WALLETS_FILE)      # first boot on a fresh volume


def _f(k, d): return float(os.getenv(k, d))
def _i(k, d): return int(os.getenv(k, d))

# Which product objective this build was written against. Bumped only when
# `docs/RAYTRACK_OBJECTIVE.md` changes what RayTrack is FOR -- not when a
# feature lands. Reported on /health so a running process can be asked which
# product it thinks it is, rather than inferred from a release string.
#   1  chain-wide token monitoring + broad AI
#   2  wallet-first alpha engine (see docs/RAYTRACK_OBJECTIVE.md)
RAYTRACK_PRODUCT_OBJECTIVE_VERSION = 2

HELIUS_KEY      = os.getenv("HELIUS_API_KEY", "")
TELEGRAM_TOKEN  = os.getenv("TELEGRAM_BOT_TOKEN", "")
WEBHOOK_SECRET  = os.getenv("WEBHOOK_AUTH", "")             # Helius -> us
TG_SECRET       = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")  # Telegram -> us
# Who a locked chat is told to ask for a code. Without the @.
BOT_OWNER       = os.getenv("BOT_OWNER_HANDLE", "breezesk").lstrip("@")
PUBLIC_URL      = os.getenv("PUBLIC_URL", "").rstrip("/")

# --- which chat platform this process is speaking to -------------------------
# One codebase, two front ends. Everything below the transport -- the scanner,
# the watches, the wallet store, the alert policy -- is identical, so the only
# thing that changes is where a "chat id" comes from and how a message is
# drawn. Set PLATFORM=discord (or just leave DISCORD_BOT_TOKEN set and
# TELEGRAM_BOT_TOKEN unset) and the Discord entry point takes over.
DISCORD_TOKEN   = os.getenv("DISCORD_BOT_TOKEN", "")
# Typed prefix for text commands. Discord reserves "/" for application
# commands, so a plain-text command needs a character of its own.
DISCORD_PREFIX  = os.getenv("DISCORD_PREFIX", ".")
# Numeric Discord user id of the owner, so a locked channel can @mention them
# rather than printing a handle nobody can click.
BOT_OWNER_ID    = os.getenv("BOT_OWNER_ID", "").strip()

# Our own @handle, so "/status@phookabot" can be told from "/status@someotherbot".
# Filled in at boot from getMe; the env var is only a head start for the first
# few seconds and for anything that runs outside the app.
BOT_USERNAME = os.getenv("BOT_USERNAME", "").lstrip("@")

# Whether plain "/command" reaches us in a group, or only "/command@thisbot".
#
# Telegram's privacy mode, read from getMe at boot rather than guessed. With it
# on -- the default -- a bot that is not a group admin never receives a command
# unless it is addressed by name, so the command does not fail: it never
# arrives, and nothing can answer it. That is invisible from inside the group,
# which is why it is worth saying out loud where the bot IS reached.
BOT_READS_ALL = False

PLATFORM = (os.getenv("PLATFORM", "").strip().lower()
            or ("discord" if DISCORD_TOKEN and not TELEGRAM_TOKEN else "telegram"))
IS_DISCORD = PLATFORM == "discord"


def _ids(raw: str, rejects: list | None = None) -> list[int]:
    """The ids in a comma list. A token that is not an integer is skipped --
    and, when `rejects` is given, KEPT there, because a home-room id with a
    typo used to vanish without a word: every alert then went to the
    fallback group (or nowhere) and nothing said why (owner section 46)."""
    out = []
    for p in raw.replace(";", ",").split(","):
        p = p.strip()
        if not p:
            continue
        try:
            out.append(int(p))
        except ValueError:
            if rejects is not None:
                rejects.append(p)
    return out


#: Tokens of TELEGRAM_CHAT_IDS / TELEGRAM_ADMIN_IDS that are not chat ids.
#: Only their COUNT is ever published (/health `config_errors`, the boot
#: line, the supervisor's incident): a malformed value can still be most of
#: a real id, and ids are not printed on /health.
CHAT_ID_REJECTS: list[str] = []
ADMIN_ID_REJECTS: list[str] = []

# Where alerts go. Comma-separated: a group, a DM, or both. On Discord a
# "chat" is a channel, which keeps every id in the system one kind of thing --
# the access codes, the alert routing and the watch seats all key off it.
if IS_DISCORD:
    CHAT_IDS = _ids(os.getenv("DISCORD_CHANNEL_IDS", os.getenv("DISCORD_CHANNEL_ID", "")),
                    CHAT_ID_REJECTS)
    ADMIN_IDS = _ids(os.getenv("DISCORD_ADMIN_IDS", ""), ADMIN_ID_REJECTS)
else:
    CHAT_IDS = _ids(os.getenv("TELEGRAM_CHAT_IDS", os.getenv("TELEGRAM_CHAT_ID", "")),
                    CHAT_ID_REJECTS)
    # Who may run mutating commands (/add, /remove, /set, /mute).
    ADMIN_IDS = _ids(os.getenv("TELEGRAM_ADMIN_IDS", ""), ADMIN_ID_REJECTS)

# Loud at boot, by count. Fails diagnostically rather than quietly: the
# fallback group receiving everything because one id had a stray character
# is the failure this line names.
if CHAT_ID_REJECTS:
    print(f"[boot] {'DISCORD_CHANNEL_IDS' if IS_DISCORD else 'TELEGRAM_CHAT_IDS'}: "
          f"ignored {len(CHAT_ID_REJECTS)} malformed id(s)")
if ADMIN_ID_REJECTS:
    print(f"[boot] {'DISCORD_ADMIN_IDS' if IS_DISCORD else 'TELEGRAM_ADMIN_IDS'}: "
          f"ignored {len(ADMIN_ID_REJECTS)} malformed id(s)")


def config_errors() -> int:
    """How many configured ids were refused. A count, never the values."""
    return len(CHAT_ID_REJECTS) + len(ADMIN_ID_REJECTS)

# Guilds whose every channel is allowed, so a server does not have to redeem a
# code per channel. Discord only; empty means "per-channel, like Telegram".
GUILD_IDS = _ids(os.getenv("DISCORD_GUILD_IDS", "")) if IS_DISCORD else []

# The owner's testing / grandfather ("Godfather") group. It was a constant in
# ops/destinations (FALLBACK_HOME_CHAT) and only reachable as the last-resort
# home room; tracked-wallet alerts need it too, and services/ may not import
# ops/, so the one value lives here and both read it. Tracking may ONLY go to
# the home rooms (CHAT_IDS) and this group -- `personal.tracking_rooms()`.
# Set GODFATHER_CHAT_ID="" to have no such group.
_GODFATHER = _ids(os.getenv("GODFATHER_CHAT_ID", "-1004402212651"))
GODFATHER_CHAT_ID = _GODFATHER[0] if _GODFATHER else None

# Further groups the Track modal may send a wallet's alerts to, beside the
# Home / Godfather group. The owner, 2026-10-10: "-5362269758, also add this
# group". Comma-separated; TRACKING_GROUP_IDS="" for none.
TRACKING_GROUP_IDS = _ids(os.getenv("TRACKING_GROUP_IDS", "-5362269758"))


def is_group(chat_id) -> bool:
    """Is this a room with other people in it, or one person's DM?

    Telegram encodes it in the sign of the id. Discord ids are all positive, so
    the platform layer registers DM channels here as it meets them and this
    answers from that.
    """
    if not IS_DISCORD:
        try:
            return int(chat_id) < 0
        except (TypeError, ValueError):
            return False
    return int(chat_id) not in _DM_CHATS


_DM_CHATS: set[int] = set()


def note_chat_kind(chat_id, is_dm: bool) -> None:
    """Told by the Discord layer which channels are DMs."""
    try:
        cid = int(chat_id)
    except (TypeError, ValueError):
        return
    _DM_CHATS.add(cid) if is_dm else _DM_CHATS.discard(cid)

# --- alert policy -----------------------------------------------------------
# A-tier: every buy at or above this size. Tuned from history: 1.0 SOL keeps
# 56% of A-tier buys (~183 alerts/day); raise to 2.0 for ~103/day.
MIN_BUY_SOL       = _f("MIN_BUY_SOL", 1.0)
ALERT_A_SELLS     = os.getenv("ALERT_A_SELLS", "false").lower() == "true"
MIN_SELL_SOL      = _f("MIN_SELL_SOL", 2.0)

# Tracked-wallet alerts in DOLLARS, one bar per category (owner section 40).
# A priced leg is measured against these; an UNPRICED one falls back to the
# SOL bars above and is never treated as $0. A room's explicit SOL override
# (`/set min_buy_sol 5`) still wins over these defaults -- it was a choice.
MIN_BUY_USD          = _f("MIN_BUY_USD", 200.0)     # an important buy
MIN_SELL_USD         = _f("MIN_SELL_USD", 400.0)    # an important sell
MIN_NEW_POSITION_USD = _f("MIN_NEW_POSITION_USD", 500.0)  # a new position
MIN_DCA_USD          = _f("MIN_DCA_USD", 1000.0)    # bought across the DCA adds
MIN_CHANGE_USD       = _f("MIN_CHANGE_USD", 1000.0)  # a large position change
MIN_EXIT_USD         = _f("MIN_EXIT_USD", 100.0)    # a take-profit, trim or exit

# --- tracked-wallet confluence (owner sections 44/45, services/confluence) ---
# Several tracked wallets buying -- or selling -- one token inside a window
# is ONE fact and ONE card. The old CONVICTION cluster sized in SOL from the
# legacy event log (a USDC-paid buy read $0), counted linked wallets as
# independent, and re-alerted on a fixed count; CLUSTER_WINDOW_MIN,
# CLUSTER_MIN_SOL and CLUSTER_ESCALATE_AT went with it rather than staying
# as knobs that move nothing.
#: Independent wallets a BUY confluence needs (per chat: /set).
CLUSTER_MIN_WALLETS = _i("CLUSTER_MIN_WALLETS", 2)
#: Combined USD a confluence must reach before a room hears it (per chat).
CLUSTER_MIN_USD = _f("CLUSTER_MIN_USD", 1000)
#: Buys/sells this many minutes apart are one move.
CONFLUENCE_WINDOW_MIN = _i("CONFLUENCE_WINDOW_MIN", 60)
#: A wallet counts only once it has put in (or taken out) this much USD in
#: the window: a $12 nibble is not conviction, and an unpriced trade is
#: listed as unpriced, never as $0.
CONFLUENCE_MIN_USD = _f("CONFLUENCE_MIN_USD", 250)
#: Independent wallets a DISTRIBUTION warning needs. Higher than for buys:
#: two wallets trimming is routine, three cutting together is a warning.
CONFLUENCE_MIN_SELLERS = _i("CONFLUENCE_MIN_SELLERS", 3)
#: Minutes before the same confluence -- same token, same side, this many
#: independent wallets or fewer -- may be announced again. The window bucket
#: alone let two members who keep buying every 20 minutes earn a fresh tier-2
#: card every second window: the same wallets buying on is not a new fact.
#: More independent wallets (a tier rise) still go at once. Kept in window
#: buckets: the quiet lasts at least this long, less than two windows more.
CONFLUENCE_COOLDOWN_MIN = _i("CONFLUENCE_COOLDOWN_MIN", 240)
#: A wallet whose KNOWN bag grew less than this % inside the window is a light
#: top-up and does not count. 0 = off (the default: the owner chooses a bar).
#: A bag RayTrack has no record of is never "small" -- unknown always counts.
CONFLUENCE_MIN_ADD_PCT = _f("CONFLUENCE_MIN_ADD_PCT", 0)

# --- the good-wallet roster (services/wallet_roster) ---
#: Minutes between Home-group updates naming the wallets that entered or
#: left the good category. Changes inside one window are ONE card, and a
#: wallet that came and went inside it is netted out.
ROSTER_DIGEST_MIN = _i("ROSTER_DIGEST_MIN", 60)

#: The roster funnel (`services/roster_funnel.py`): why so few wallets are
#: good, as counts on /health. At most this many stored verdicts per pass
#: (most evidence first), inside this many seconds, the first pass this long
#: after boot, then daily. A cut is said, never silent.
ROSTER_FUNNEL_MAX = _i("ROSTER_FUNNEL_MAX", 5000)
ROSTER_FUNNEL_BUDGET_S = _i("ROSTER_FUNNEL_BUDGET_S", 900)
ROSTER_FUNNEL_BOOT_DELAY_S = _i("ROSTER_FUNNEL_BOOT_DELAY_S", 600)
#: Books per replay batch, and the stored trade count over which a book is
#: never read (counted apart as too_large; also the most stored trades one
#: batch reads). Both bound how long one batch's trade fetch holds the
#: store's one connection lock beside the webhook's synchronous writes.
ROSTER_FUNNEL_BATCH = _i("ROSTER_FUNNEL_BATCH", 20)
ROSTER_FUNNEL_MAX_TRADES = _i("ROSTER_FUNNEL_MAX_TRADES", 10000)

TOKEN_COOLDOWN_MIN  = _i("TOKEN_COOLDOWN_MIN", 45)

# Minutes after an alert to re-price the token and reply with the outcome.
# 0 disables follow-ups entirely.
FOLLOWUP_MIN = _i("FOLLOWUP_MIN", 60)

# --- the 24h wallet intelligence report -------------------------------------
#
# Off by default, and that is the same decision tracking made: a bot that starts
# sending a daily report to every room that ever unlocked it, because somebody
# deployed, is a bot people mute. A room opts in by being listed here.
#
# DAILY_REPORT_CHATS is deliberately its own list rather than reusing CHAT_IDS.
# The home rooms get the changelog and the usage digest; which rooms want a
# wallet report is a different question, and the one room this was built for is
# the wallet testing group rather than wherever the bot happens to live.
# Empty with the feature enabled means "every chat that has active tracking",
# which is the honest default for a report whose whole scope is what a room
# tracks -- a room tracking nothing gets nothing either way.
DAILY_REPORT = os.getenv("DAILY_REPORT", "false").lower() == "true"
DAILY_REPORT_CHATS = _ids(os.getenv("DAILY_REPORT_CHATS", ""))
# The UTC hour the period boundary falls on. The report covers the 24 hours
# ending at this boundary, so 0 means "yesterday, midnight to midnight".
DAILY_REPORT_HOUR = max(0, min(23, _i("DAILY_REPORT_HOUR", 0)))

# How the room is told. Both on, because the report is useless unread.
#
# PIN is the one that actually reaches everybody. Telegram's Bot API has no call
# that lists a group's members -- `getChatMember` answers about one user you
# already know and `getChatMemberCount` returns a number -- so there is no way
# to @-mention everyone, and `pinChatMessage` notifying all chat members is the
# only mechanism that does. It needs the bot to be an admin with
# can_pin_messages; where it is not, the report still goes out unpinned.
#
# MENTION names the administrators, who are the members that CAN be named. It is
# a separate switch because the two fail differently: a room may want the ping
# without a row of names at the top of every report.
DAILY_REPORT_PIN = os.getenv("DAILY_REPORT_PIN", "true").lower() == "true"
DAILY_REPORT_MENTION = os.getenv("DAILY_REPORT_MENTION", "true").lower() == "true"

DB_PATH = os.getenv("DB_PATH", str(DATA_DIR / "raytrack.db"))

# Runtime-tunable knobs, changeable from Telegram with /set.
TUNABLE = {
    "min_buy_sol":         ("MIN_BUY_SOL", float),
    "min_sell_sol":        ("MIN_SELL_SOL", float),
    "alert_a_sells":       ("ALERT_A_SELLS", bool),
    "min_buy_usd":         ("MIN_BUY_USD", float),
    "min_sell_usd":        ("MIN_SELL_USD", float),
    "min_new_usd":         ("MIN_NEW_POSITION_USD", float),
    "min_dca_usd":         ("MIN_DCA_USD", float),
    "min_change_usd":      ("MIN_CHANGE_USD", float),
    "min_exit_usd":        ("MIN_EXIT_USD", float),
    "token_cooldown_min":  ("TOKEN_COOLDOWN_MIN", int),
    "followup_min":        ("FOLLOWUP_MIN", int),
    # Tracked-wallet confluence, together.
    "cluster_min_wallets":    ("CLUSTER_MIN_WALLETS", int),
    "cluster_min_usd":        ("CLUSTER_MIN_USD", float),
    "confluence_window_min":  ("CONFLUENCE_WINDOW_MIN", int),
    "confluence_min_usd":     ("CONFLUENCE_MIN_USD", float),
    "confluence_min_sellers": ("CONFLUENCE_MIN_SELLERS", int),
    "confluence_cooldown_min": ("CONFLUENCE_COOLDOWN_MIN", int),
    "confluence_min_add_pct": ("CONFLUENCE_MIN_ADD_PCT", float),
    # The good-wallet roster's Home-group update cadence.
    "roster_digest_min":      ("ROSTER_DIGEST_MIN", int),
}

# Quote/base currencies -- the other side of a trade, never the signal.
QUOTE_MINTS = {
    "So11111111111111111111111111111111111111112",   # wSOL
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
    "USD1ttGY1N17NEEHLmELoaybftRBUSErhqYiQzvEmuB",  # USD1 (audit.watch.STABLE_MINTS)
    "CASHx9KJUStyftLFWGvEVf59SGeG9sh5FfcnZMVPCASH",  # CASH (audit.watch.STABLE_MINTS)
    "27G8MtK7VtTcCHkpASjSDdkWWYfoqT6ggEuKidVJidD4",  # JLP
    "mSoLzYCxHdYgdzU16g5QSh3i5K3z3KZK7ytfqcJm7So",   # mSOL
    "J1toso1uCk3RLmjorhTtrVwY9HJ7X8V9yYac6Y7kGCPn",  # jitoSOL
    "7vfCXTUXx5WJV5JADk17DUJ4ksgau7utNKj4b963voxs",  # ETH (wormhole)
}


# ------------------------------------------------- the accumulators ----
#
# The subsystems that GROW the store without being asked, each its own
# switch, all OFF unless the environment says otherwise.
#
# Measured 2026-11-25: the store was 10.8 GB with zero free pages, the
# container held 3.8 GB (910 MB anonymous, the rest page cache for that file)
# and one /health spent 32.7 s reading store stats. Nothing switched off here
# is needed to alert, to watch, or to answer a scan -- each exists to BUILD a
# permanent wallet record between scans, and that record is what cost the
# money.
#
# What is NOT here, deliberately: the discovery queue (it is what drives a
# bulk scan, `_bulk_reports`) and the wallet backfill (the top-traders walk
# inside a scan asks it for history, `top_traders.request(winner=True)`).
# Both serve a scan the owner asked for, so both stay on.
#
# Each name is a switch rather than a deletion, because "it is off" and "it
# is gone" are different claims and only one of them can be undone from
# Railway's variables page without a deploy.
def _on(name: str, default: bool = False) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


#: Candles behind the wallet pages' entry-timing and MFE cells: 1,159,913
#: rows, and three GeckoTerminal calls every twenty seconds for ever. Off,
#: those cells read empty rather than wrong.
CANDLES_ENABLED = _on("CANDLES_ENABLED")

#: Digging a winner's first buyers and recording its top traders. The
#: heaviest Helius consumer in the alpha loop, and it recorded nothing at
#: all across 2026-11-25 (0 looked, 0 dug, 0 recorded).
EXCAVATION_ENABLED = _on("EXCAVATION_ENABLED")

#: Roster upkeep: rescoring every discovered wallet and deriving who traded
#: alongside whom. Both walk the whole wallet table and both appear in the
#: slow-write log. The roster's MEMBERS are untouched -- only the machinery
#: that kept re-deriving them stops.
ROSTER_UPKEEP_ENABLED = _on("ROSTER_UPKEEP_ENABLED")


def accumulators() -> dict:
    """Which growers are on, for /health. Read from the same constants the
    workers read, so the page cannot disagree with the behaviour."""
    return {"candles": CANDLES_ENABLED,
            "excavation": EXCAVATION_ENABLED,
            "roster_upkeep": ROSTER_UPKEEP_ENABLED}


def short(addr: str, n: int = 4) -> str:
    return f"{addr[:n]}…{addr[-n:]}"
