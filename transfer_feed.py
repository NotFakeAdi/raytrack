"""Is RayTrack streaming tracked wallets' plain TRANSFERS? One answer.

Reported with a tracked buy that went ~12x: "the bot didn't alert ... if
wallet sold any, or it took profits, or transferred". The main Helius
webhook is registered for SWAP transactions only, and it is shared with the
watched pools and mints -- adding TRANSFER there would deliver every
transfer of every watched pool, at a credit each. So tracked wallets get a
SECOND webhook (`commands.sync_transfers_webhook`), TRANSFER only, carrying
exactly `personal.tracked_addresses("solana")`.

This module only holds what that sync last learned, so three readers agree
without importing the Telegram router: the Track vocabulary offers the
"Tokens moved out" box ONLY while the state is SYNCED (a checkbox that
cannot fire must not exist), `app` alerts a transfer only while the switch
is on, and /health shows the state -- never the key, never the URL.

In memory: after a restart the state is UNKNOWN until the boot sync answers,
and the box is simply not offered for that minute.
"""
from __future__ import annotations

import os
import threading
import time

SYNCED, UNSUPPORTED, OFF, ERROR, UNKNOWN = (
    "SYNCED", "UNSUPPORTED", "OFF", "ERROR", "UNKNOWN")

#: The query the second webhook's URL carries, so `app.hook` can tell a
#: transfer delivery from a swap one without a second route.
FEED = "transfers"

_lock = threading.Lock()
_state: dict = {"state": UNKNOWN, "addresses": 0, "last_sync": None,
                "why": None, "fingerprint": None}


def enabled() -> bool:
    """TRACK_TRANSFERS, default on. Off: no second webhook, no transfer
    alerts, no box -- and no credits spent on transfer deliveries."""
    return os.getenv("TRACK_TRANSFERS", "1").strip().lower() not in (
        "0", "false", "no", "off")


def note(state: str, *, addresses: int | None = None, why: str | None = None,
         fingerprint: str | None = None, synced: bool = False) -> dict:
    """Record what the last sync learned. `why` is already redacted."""
    with _lock:
        _state["state"] = state
        if addresses is not None:
            _state["addresses"] = int(addresses)
        _state["why"] = (str(why)[:200] if why else None)
        if fingerprint is not None or state != SYNCED:
            _state["fingerprint"] = fingerprint
        if synced:
            _state["last_sync"] = int(time.time())
        return dict(_state)


def fingerprint() -> str | None:
    with _lock:
        return _state.get("fingerprint")


#: `schema_meta` key holding the fingerprint of the address set Helius was
#: last told, or "removed" once the webhook was deleted. Durable because the
#: in-memory one is gone after every deploy, and the only other check --
#: comparing against Helius' webhook LIST -- can never match: the list view
#: omits `accountAddresses` (selftest.py, changelog 2026.09.04.3), so every
#: boot paid a 100-credit edit for a webhook that had not changed.
META_KEY = "transfers_webhook_fp"
REMOVED = "removed"


def stored() -> str | None:
    """The fingerprint last pushed to Helius, "removed", or None (never
    synced, or the store would not answer)."""
    try:
        from data import engine
        return engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                             (META_KEY,), default=None)
    except Exception:                                        # noqa: BLE001
        return None


def store(value: str) -> None:
    """Remember what Helius was last told. Best effort: a store that will
    not write costs one edit at the next boot, never a missed sync."""
    try:
        from data import engine
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (META_KEY, str(value), int(time.time())), write=True)
    except Exception:                                        # noqa: BLE001
        pass


def state() -> dict:
    """{state, addresses, last_sync, why, enabled} for /health and the
    vocabulary. No fingerprint, no key, no URL."""
    with _lock:
        out = {k: v for k, v in _state.items() if k != "fingerprint"}
    out["enabled"] = enabled()
    if not out["enabled"]:
        out["state"] = OFF
    return out


def streaming() -> bool:
    """Is the transfers webhook live right now? What decides whether the
    "Tokens moved out" box is offered."""
    return enabled() and state()["state"] == SYNCED


def reset_for_tests(st: str = UNKNOWN) -> None:
    with _lock:
        _state.update(state=st, addresses=0, last_sync=None, why=None,
                      fingerprint=None)
