"""Is RayTrack streaming tracked wallets' OWN webhook? One answer.

Reported with a tracked buy that went ~12x: "the bot didn't alert ... if
wallet sold any, or it took profits, or transferred". The main Helius
webhook was registered for SWAP transactions only (SWAP and UNKNOWN since
2026-10-21, `MAIN_TYPES`), and it is shared with the watched pools and mints
-- adding every type there would deliver it for every watched pool, at a
credit each. So tracked wallets get a SECOND webhook
(`commands.sync_transfers_webhook`) carrying exactly
`personal.tracked_addresses("solana")`.

EVERY TRANSACTION TYPE (`TYPES`, owner's report of 2026-10-10: a tracked
wallet's exits at 2.5x and 0.1x showed on the dashboard and no card went
to the room). It was TRANSFER only, so a sell Helius did not type as SWAP
(pump.fun and aggregator sells arrive as UNKNOWN about as often) reached
neither webhook: it entered `trades` only through a history backfill, which
never alerts. While this webhook is SYNCED it carries the tracked wallets'
swaps too, so the MAIN webhook drops them (`commands.main_webhook_addresses`)
-- one delivery, one credit, per transaction. When it is not SYNCED the
tracked wallets go back on the main SWAP webhook, so swaps never stop.

This module only holds what the syncs last learned, so the readers agree
without importing the Telegram router: the Track vocabulary offers the
"Tokens moved out" box ONLY while the state is SYNCED (a checkbox that
cannot fire must not exist), `app` alerts a transfer only while the switch
is on, the main webhook's address set reads `streaming()`, and /health
shows the state and which webhook carries the tracked wallets -- never the
key, never the URL.

In memory: after a restart the state is UNKNOWN until the boot sync answers,
and the box is simply not offered for that minute.
"""
from __future__ import annotations

import os
import threading
import time

SYNCED, UNSUPPORTED, OFF, ERROR, UNKNOWN = (
    "SYNCED", "UNSUPPORTED", "OFF", "ERROR", "UNKNOWN")

#: The query the second webhook's URL carries, so `app.hook` can tell its
#: deliveries from the main webhook's without a second route. KEPT as
#: "transfers" although the webhook now carries every type: a new URL is a
#: new webhook at Helius, and the old one would go on delivering beside it.
FEED = "transfers"

#: What the tracked wallets' webhook asks Helius for. Part of the durable
#: fingerprint (`commands.sync_transfers_webhook`), so changing it is pushed
#: ONCE -- one 100-credit edit -- and never again on an unchanged boot.
TYPES = ("ANY",)

#: Successful transactions only. With every type on, a tracked sniper's
#: failed attempts (slippage, failed bundles) would each be delivered and
#: billed a credit, and `flows.read` drops a failed transaction unread.
TXN_STATUS = "success"

#: The trade legs the tracked feed may hand to the alert path. Every type
#: streams so a pump.fun trade Helius types UNKNOWN (about as often as SWAP,
#: `flows.NON_TRADE_TYPES`) is no longer missed -- but an NFT_SALE or an
#: ADD_LIQUIDITY also has the shape of a buy, and those never alerted
#: before (review: a tracked wallet minting an LP position got a BUY card).
LIVE_TRADE_TYPES = ("SWAP", "UNKNOWN", "")

#: What the MAIN webhook (watched pools and mints, plus the tracked wallets
#: while their own feed is not live) asks Helius for. It was SWAP alone, and
#: a pump.fun buy arrives as UNKNOWN about as often as SWAP (`flows.
#: NON_TRADE_TYPES`), so watched-token buys typed UNKNOWN were never
#: delivered and nothing recorded it (the 2026-10-21 watchlist audit). The
#: watch pass still takes only LIVE_TRADE_TYPES (`app.watch_buys`), and
#: `txnStatus` success keeps failed attempts off the bill.
#:
#: The DEFAULT only: `main_types()` is what is sent. UNKNOWN is a measured
#: miss but an unmeasured cost -- every UNKNOWN transaction touching a
#: watched pool or mint is a billed delivery, arbitrage and MEV included,
#: shipped a week after the Helius allowance ran out -- so it is one env
#: var to take back (`HELIUS_MAIN_TYPES=SWAP`), no deploy (the 2026-10-21
#: review). The fingerprint carries the types, so a change is one edit.
MAIN_TYPES = ("SWAP", "UNKNOWN")
MAIN_TYPES_ENV = "HELIUS_MAIN_TYPES"


def main_types() -> tuple[str, ...]:
    """The transaction types the main webhook asks Helius for:
    `HELIUS_MAIN_TYPES` (comma-separated) when it is set to something a
    Helius type could be, else `MAIN_TYPES`. SWAP is always kept: a main
    webhook without it delivers no watched buy at all, and a typo in a
    variable must not switch the watch list off. Read per call, in memory."""
    raw = os.getenv(MAIN_TYPES_ENV, "")
    picked = []
    for t in raw.split(","):
        t = t.strip().upper()
        if t and t.replace("_", "").isalpha() and t not in picked:
            picked.append(t)
    if not picked:
        return MAIN_TYPES
    if "SWAP" not in picked:
        picked.insert(0, "SWAP")
    return tuple(picked)

_lock = threading.Lock()
_state: dict = {"state": UNKNOWN, "addresses": 0, "last_sync": None,
                "why": None, "fingerprint": None}

#: What the last MAIN webhook push carried, for /health: how many addresses
#: and whether the tracked wallets were among them. None until one is made.
_main: dict = {"addresses": None, "with_tracked": None, "at": None,
               "ok": None, "why": None, "fingerprint": None,
               "edited": None}


def enabled() -> bool:
    """TRACK_TRANSFERS, default on. Off: no second webhook, no transfer
    alerts, no box -- and no credits spent on its deliveries; the tracked
    wallets' swaps ride the main SWAP webhook again."""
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


def note_main(addresses: int, *, with_tracked: bool, ok: bool | None,
              why: str | None = None, fingerprint: str | None = None,
              edited: bool | None = None) -> None:
    """Record what the MAIN webhook was last told (`commands.sync_webhook`):
    its address count, whether the tracked wallets rode it, and -- for the
    retry and /health -- the fingerprint of what Helius now holds (kept only
    on a push that landed or needed none) and `why` when nothing was pushed.
    `ok` None = no push was attempted (no key / URL, nothing to stream)."""
    with _lock:
        _main.update(addresses=int(addresses), with_tracked=bool(with_tracked),
                     at=int(time.time()),
                     ok=(None if ok is None else bool(ok)),
                     why=(str(why)[:200] if why else None), edited=edited)
        if ok:
            _main["fingerprint"] = fingerprint
            # What Helius holds now (the fingerprint carries the same), so
            # /health says what was ASKED for, not what the code would ask.
            _main["types"] = list(main_types())


def main_fingerprint() -> str | None:
    """The fingerprint of what the main webhook last held for sure (in
    memory: None after a restart until a sync answers)."""
    with _lock:
        return _main.get("fingerprint") if _main.get("ok") else None


#: `schema_meta` key of the MAIN webhook's last pushed fingerprint -- the
#: transfers webhook's lesson (META_KEY): the in-memory one is gone after
#: every deploy, and Helius' list view omits the address list, so without a
#: durable copy every boot paid a 100-credit edit for a webhook that had not
#: changed. Read and written OFF the event loop (`asyncio.to_thread` in
#: `commands.sync_webhook`).
MAIN_META_KEY = "main_webhook_fp"


def stored_main() -> str | None:
    """The main webhook's fingerprint last pushed to Helius, or None."""
    try:
        from data import engine
        return engine.scalar("SELECT value FROM schema_meta WHERE key=?",
                             (MAIN_META_KEY,), default=None)
    except Exception:                                        # noqa: BLE001
        return None


def store_main(value: str) -> None:
    """Remember the main webhook's pushed fingerprint. Best effort: a store
    that will not write costs one edit at the next boot."""
    try:
        from data import engine
        engine.execute(
            "INSERT INTO schema_meta(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (MAIN_META_KEY, str(value), int(time.time())), write=True)
    except Exception:                                        # noqa: BLE001
        pass


def carriers() -> list[str]:
    """Which webhooks carry the tracked wallets right now, in words: their
    own (every type) while it is SYNCED, the main one (SWAP and UNKNOWN)
    when its last push included them. Empty when neither is known to --
    after a restart, before the boot sync answers."""
    out = []
    if streaming():
        out.append("tracked webhook (every transaction type)")
    with _lock:
        main = dict(_main)
    if main.get("ok") and main.get("with_tracked"):
        out.append("main webhook (" + " and ".join(
            main.get("types") or main_types()) + ")")
    return out


def state() -> dict:
    """{state, addresses, last_sync, why, enabled, types, tracked_wallets_on,
    main_webhook} for /health and the vocabulary. No fingerprint, no key,
    no URL."""
    with _lock:
        out = {k: v for k, v in _state.items() if k != "fingerprint"}
        main = dict(_main)
    out["enabled"] = enabled()
    if not out["enabled"]:
        out["state"] = OFF
    out["types"] = list(TYPES)
    main.pop("fingerprint", None)
    # What the last push ASKED for (note_main keeps it); before one, what
    # the next would ask for.
    main["types"] = list(main.get("types") or main_types())
    out["main_webhook"] = main
    out["tracked_wallets_on"] = carriers()
    return out


def streaming() -> bool:
    """Is the tracked wallets' own webhook live right now? What decides
    whether the "Tokens moved out" box is offered, and whether the main
    webhook may leave the tracked wallets off (`commands.
    main_webhook_addresses`). Reads the state directly: `state()` reads
    this."""
    with _lock:
        st = _state.get("state")
    return enabled() and st == SYNCED


def reset_for_tests(st: str = UNKNOWN) -> None:
    with _lock:
        _state.update(state=st, addresses=0, last_sync=None, why=None,
                      fingerprint=None)
        _main.update(addresses=None, with_tracked=None, at=None, ok=None,
                     why=None, fingerprint=None, edited=None)
