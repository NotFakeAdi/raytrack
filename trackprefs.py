"""Which tracked wallets a chat wants to hear about, and whether it wants to.

The wallet list itself stays one shared registry: the stats, the tiers and the
Helius webhook are all built around a single set of addresses, and forking that
per chat would fork the whole tracker. What is per chat is the SUBSCRIPTION --
which of those wallets this room cares about, and whether it wants messages at
all.

That split keeps the expensive half shared and the opinionated half local. A
room can follow everything, follow a handful it picked, or follow nothing while
still using the audit side.

Nothing is delivered to a chat that has not opted in. A bot added to a group and
left alone stays quiet, which is the polite default and also the honest one:
nobody asked it to start talking.
"""
import json
import os
import time

import config

FILE = config.DATA_DIR / "trackprefs.json"

ALL = "all"        # follow every wallet in the registry, including future ones
CUSTOM = "custom"  # follow only what this chat picked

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


def _default(chat_id) -> dict:
    """What a chat looks like before anyone has chosen anything.

    The rooms named in TELEGRAM_CHAT_IDS are the ones this was built for and
    were receiving alerts before any of this existed, so they keep receiving
    them. Everywhere else starts silent and opted out.
    """
    grandfathered = bool(config.CHAT_IDS) and chat_id in config.CHAT_IDS
    return {"mode": ALL, "wallets": [], "alerts": grandfathered,
            "onboarded": grandfathered}


def prefs(chat_id) -> dict:
    return {**_default(chat_id), **_db.get(str(chat_id), {})}


def is_onboarded(chat_id) -> bool:
    return prefs(chat_id).get("onboarded", False)


def wants_alerts(chat_id) -> bool:
    p = prefs(chat_id)
    return bool(p.get("alerts")) and p.get("onboarded")


def follows(chat_id, wallet: str) -> bool:
    p = prefs(chat_id)
    if not (p.get("alerts") and p.get("onboarded")):
        return False
    if p.get("mode") == ALL:
        return True
    return wallet in (p.get("wallets") or [])


def followed(chat_id) -> list[str] | None:
    """The chat's own list, or None when it follows everything."""
    p = prefs(chat_id)
    return None if p.get("mode") == ALL else list(p.get("wallets") or [])


def set_prefs(chat_id, **fields) -> dict:
    row = {**_db.get(str(chat_id), {}), **fields}
    _db[str(chat_id)] = row
    _save()
    return prefs(chat_id)


def onboard(chat_id, keep: bool, alerts: bool, seed: list[str]) -> dict:
    """Answer the question asked when a chat first unlocks.

    keep=False starts the room empty rather than deleting anything: the wallets
    are shared, and one room clearing its own list must not take them away from
    another.
    """
    return set_prefs(chat_id, onboarded=True, alerts=alerts,
                     mode=ALL if keep else CUSTOM,
                     wallets=[] if keep else list(seed or []))


def follow(chat_id, wallet: str) -> bool:
    """Add one wallet to this chat's list, switching it off "everything" if
    needed -- picking a wallet is how somebody says they want a subset."""
    p = prefs(chat_id)
    wallets = list(p.get("wallets") or [])
    if p.get("mode") == ALL:
        return False  # already following it, by definition
    if wallet in wallets:
        return False
    wallets.append(wallet)
    set_prefs(chat_id, mode=CUSTOM, wallets=wallets)
    return True


def unfollow(chat_id, wallet: str, everything: list[str]) -> bool:
    """Drop one wallet here only.

    A chat following everything that removes one is really saying "everything
    except this", so the list is materialised at that moment and the wallet
    taken out of it. Otherwise the next wallet added globally would silently
    re-add the one they just removed.
    """
    p = prefs(chat_id)
    wallets = list(everything) if p.get("mode") == ALL else list(p.get("wallets") or [])
    if wallet not in wallets:
        return False
    wallets.remove(wallet)
    set_prefs(chat_id, mode=CUSTOM, wallets=wallets)
    return True


def chats_following(wallet: str, chat_ids) -> list:
    return [c for c in chat_ids if follows(c, wallet)]


def touched(chat_id) -> float:
    return float(_db.get(str(chat_id), {}).get("at") or 0)


def stamp(chat_id) -> None:
    set_prefs(chat_id, at=time.time())


# ---------------------------------------------------------- per-chat tuning --
#
# The thresholds decide when a room is interrupted, and rooms disagree about
# that: one wants every two-SOL buy, another only wants conviction clusters.
# They used to be one global set, so tuning for one chat retuned everybody.
#
# Only the knobs that can be applied when the message is about to be sent live
# here. Cluster formation and the per-token cooldown are computed once for
# everyone before any chat is considered, and making those per chat would mean
# running the whole pipeline once per room.
PER_CHAT_KEYS = ("min_buy_sol", "min_sell_sol", "alert_a_sells",
                 "cluster_min_wallets", "cluster_min_usd")


def setting(chat_id, key: str):
    """This chat's value, or the global default it has not overridden."""
    import config as _c
    attr, _ = _c.TUNABLE[key]
    own = (prefs(chat_id).get("settings") or {})
    return own[key] if key in own else getattr(_c, attr)


def overrides(chat_id) -> dict:
    return dict(prefs(chat_id).get("settings") or {})


def set_setting(chat_id, key: str, raw: str) -> tuple[bool, str]:
    """Set one threshold for this chat only."""
    import config as _c
    key = key.lower()
    if key not in _c.TUNABLE:
        return False, f"unknown setting. try: {', '.join(PER_CHAT_KEYS)}"
    if key not in PER_CHAT_KEYS:
        return False, (f"<b>{key}</b> is the same for everybody — it decides how "
                       "clusters form and how often a token may alert at all, "
                       "which happens once before any chat is considered.")
    _, caster = _c.TUNABLE[key]
    try:
        val = raw.strip().lower() in ("true", "1", "yes", "on") if caster is bool             else caster(raw)
    except ValueError:
        return False, f"'{raw}' is not a valid {caster.__name__}"

    own = dict(prefs(chat_id).get("settings") or {})
    own[key] = val
    set_prefs(chat_id, settings=own)
    return True, f"<b>{key}</b> is now <b>{val}</b> here."


def clear_setting(chat_id, key: str) -> bool:
    own = dict(prefs(chat_id).get("settings") or {})
    if key not in own:
        return False
    del own[key]
    set_prefs(chat_id, settings=own)
    return True


def passes(chat_id, leg: dict | None, cluster_n: int = 0,
           cluster_usd: float | None = None) -> bool:
    """Does this alert clear the bar THIS chat set?

    Applied at the send, so one pipeline run can serve rooms that disagree.

    A confluence (`cluster_n` = its INDEPENDENT wallet count) is judged on
    combined USD, not SOL: the SOL figure came from the legacy event log,
    where a USDC-paid buy reads 0. `cluster_usd` None means nothing in it
    could be priced, which does not clear a dollar bar -- unknown is not a
    size.
    """
    if not leg:
        return True
    if cluster_n:
        return (cluster_n >= setting(chat_id, "cluster_min_wallets")
                and cluster_usd is not None
                and cluster_usd >= setting(chat_id, "cluster_min_usd"))
    side, sol = leg.get("side"), leg.get("sol") or 0
    if side == "sell":
        return bool(setting(chat_id, "alert_a_sells")) and sol >= setting(chat_id, "min_sell_sol")
    return sol >= setting(chat_id, "min_buy_sol")
