"""Wallet flags, set by the people reading the alerts.

The bot infers what it can from chain data and GMGN, and there is a lot it
cannot infer. Whether a wallet belongs to a named caller, whether it is a desk
quoting both sides, whether it is an exchange's hot wallet -- these are things
somebody recognises and the bot never will.

So they can be asserted. A flag is a human saying "I know this one", recorded
with who said it, and applied to every alert that wallet produces afterwards.

Shared rather than per chat. A wallet is the same wallet everywhere, and the
whole value is that recognising one once means nobody has to recognise it again.
Attribution is kept so a wrong flag has an author to ask.

Two of the kinds change what happens rather than only what is printed: a wallet
flagged BOT or MM stops producing alerts, because that is the point of noticing
it is one.
"""
import json
import os
import time

import config

FILE = config.DATA_DIR / "flags.json"

# What a person can assert, and what the bot does with it. The label is the one
# the rest of the system already uses, so a flag lights up the same badge an
# inference would.
KINDS: dict[str, dict] = {
    "kol":      {"label": "kol", "name": "KOL", "quiet": False,
                 "help": "a named caller — the entry stops being private"},
    "smart":    {"label": "smart_money", "name": "Smart money", "quiet": False,
                 "help": "worth following"},
    "bot":      {"label": "bot", "name": "Bot", "quiet": True,
                 "help": "automated — silenced"},
    "mm":       {"label": "mm", "name": "Market maker", "quiet": True,
                 "help": "quotes both sides, so its balance is inventory — silenced"},
    "exchange": {"label": "exchange", "name": "Exchange", "quiet": True,
                 "help": "custodial, so the balance is customers' — silenced"},
    "insider":  {"label": "insider_linked", "name": "Insider", "quiet": False,
                 "help": "connected to the people who launched it"},
    "team":     {"label": "team", "name": "Team", "quiet": False,
                 "help": "the project's own wallet"},
    "scam":     {"label": "scam", "name": "Scam", "quiet": True,
                 "help": "known bad — silenced"},
    # Classifications, not tiers. Each says what a wallet DOES; whoever sets
    # one is named on every card that shows it, so an uncertain call reads as
    # somebody's call rather than as a fact the bot measured.
    "arb":      {"label": "arb", "name": "Arbitrage", "quiet": True,
                 "help": "trades price gaps between pools — silenced"},
    "mev":      {"label": "mev", "name": "MEV", "quiet": True,
                 "help": "sandwiches or back-runs other trades — silenced"},
    "sniper":   {"label": "sniper", "name": "Sniper", "quiet": False,
                 "help": "buys in the first blocks of a launch"},
    "deployer": {"label": "deployer", "name": "Deployer", "quiet": False,
                 "help": "launches tokens"},
    "funding":  {"label": "funding", "name": "Funding wallet", "quiet": False,
                 "help": "sends the money other wallets trade with"},
    "bridge":   {"label": "bridge", "name": "Bridge", "quiet": True,
                 "help": "a bridge or service address — silenced"},
    "lp":       {"label": "lp", "name": "Liquidity provider", "quiet": True,
                 "help": "its balance is pool inventory — silenced"},
    "airdrop":  {"label": "airdrop", "name": "Airdrop / distribution",
                 "quiet": True,
                 "help": "hands a token out to many wallets — silenced"},
}

ALIASES = {
    "influencer": "kol", "caller": "kol", "smartmoney": "smart", "smart_money": "smart",
    "marketmaker": "mm", "market_maker": "mm", "maker": "mm",
    "cex": "exchange", "dex": "exchange", "bundler": "insider", "dev": "team",
    "rug": "scam", "scammer": "scam", "automated": "bot",
    "arbitrage": "arb", "sandwich": "mev", "deployer_wallet": "deployer",
    "dev_wallet": "deployer", "funder": "funding", "liquidity": "lp",
    "distribution": "airdrop", "distributor": "airdrop",
}

_db: dict = {}


def _load() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save() -> None:
    try:
        tmp = FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_db, f, indent=2)
        os.replace(tmp, FILE)
    except Exception:
        pass


_db = _load()


def normalise(kind: str) -> str | None:
    k = (kind or "").strip().lower().replace("-", "_")
    k = ALIASES.get(k, k)
    return k if k in KINDS else None


def get(wallet: str) -> dict | None:
    return _db.get(str(wallet))


def is_quiet(wallet: str) -> bool:
    """Whether this wallet has been flagged as something not worth alerting on."""
    f = get(wallet)
    return bool(f and KINDS.get(f.get("kind"), {}).get("quiet"))


def label_for(wallet: str) -> str | None:
    f = get(wallet)
    return KINDS.get((f or {}).get("kind"), {}).get("label")


def set_flag(wallet: str, kind: str, note: str, by: str, chat_id) -> tuple[bool, str]:
    global _db
    k = normalise(kind)
    if not k:
        return False, ("I do not know that one. Try: "
                       + ", ".join(f"<code>{x}</code>" for x in KINDS))
    _db = _load()
    _db[str(wallet)] = {"kind": k, "note": (note or "").strip()[:120],
                        "by": by, "chat": chat_id, "at": int(time.time())}
    _save()
    return True, KINDS[k]["name"]


def clear(wallet: str) -> bool:
    global _db
    _db = _load()
    if str(wallet) not in _db:
        return False
    del _db[str(wallet)]
    _save()
    return True


def all_flags() -> list[dict]:
    return sorted(({"wallet": w, **v} for w, v in _load().items()),
                  key=lambda f: -(f.get("at") or 0))
