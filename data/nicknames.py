"""The one human label for a wallet (section 38).

A nickname is a label, never an identity: the address stays the key
everywhere. Before this a name lived only in one person's `/add` list
(`personal.py`), so the same wallet was "UncleWhale" in that person's DM and
a bare address on the home group's card, on the dashboard and in every
export. This is the canonical store every surface reads.

READ PATH. Cards read names on the alert path, and the alert path must add no
query (a test counts them), so the whole map is loaded once into the process
and kept current by every write through this module. `get` and `many` never
touch the database after the first load. The map is small: one row per wallet
a person chose to name.

WHAT IT IS NOT. Not `wallet_universe.name` (a universe row enrols the wallet
in the evaluator) and not `personal.py`'s per-list name, which stays the
person's own label inside their own list. `personal.add` with an explicit
name is one writer of this store; it is never overwritten by a default
label such as "Early winner buyer".
"""
from __future__ import annotations

import re
import threading
import time

from data import engine
from data.repo import safe

#: Same ceiling as personal.NAME_MAX, so a name fits a card line.
NAME_MAX = 32

_EVM = re.compile(r"^0x[0-9a-fA-F]{40}$")

_lock = threading.Lock()
_map: dict[str, str] | None = None


def family(address: str) -> str:
    return "evm" if _EVM.match((address or "").strip()) else "solana"


def norm(address: str) -> str:
    """EVM lower-cased, Solana never (it is case-sensitive base58)."""
    a = (address or "").strip()
    return a.lower() if _EVM.match(a) else a


def clean(raw) -> str:
    """One line, bounded, and never markup: a stored name goes onto HTML
    cards, so angle brackets and ampersands are removed here as well as
    escaped at render."""
    name = " ".join(str(raw or "").split())[:NAME_MAX]
    return name.replace("<", "").replace(">", "").replace("&", "and").strip()


@safe({})
def _load() -> dict:
    rows = engine.query("SELECT address, nickname FROM wallet_nicknames") or []
    return {r["address"]: r["nickname"] for r in rows if r.get("nickname")}


def _ensure() -> dict:
    global _map
    if _map is None:
        with _lock:
            if _map is None:
                _map = _load() or {}
    return _map


def reload() -> None:
    """Forget the in-process map; the next read loads it again. Tests and a
    fresh store use this."""
    global _map
    with _lock:
        _map = None


def get(address: str) -> str | None:
    """The wallet's nickname, or None. No query after the first load."""
    if not address:
        return None
    return _ensure().get(norm(address))


def many(addresses) -> dict:
    """{address: nickname} for the named ones among `addresses`, keyed by the
    address exactly as the caller passed it."""
    m = _ensure()
    out = {}
    for a in addresses or ():
        if not a:
            continue
        n = m.get(norm(a))
        if n:
            out[a] = n
    return out


def all_names() -> dict:
    """The whole map, {address: nickname}, for the dashboard's one fetch."""
    return dict(_ensure())


@safe(False)
def set(address: str, name, *, by: str | None = None,
        now: int | None = None) -> bool:
    """Name a wallet (or rename it). An empty name clears it. Returns False
    for something that is not an address or a failed write."""
    a = norm(address)
    if not a or len(a) < 32:
        return False
    nick = clean(name)
    if not nick:
        return clear(a)
    ok = engine.execute(
        "INSERT INTO wallet_nicknames(address,family,nickname,set_by,set_at) "
        "VALUES(?,?,?,?,?) ON CONFLICT (family, address) DO UPDATE SET "
        "nickname=excluded.nickname, set_by=excluded.set_by, "
        "set_at=excluded.set_at",
        (a, family(a), nick, (str(by)[:64] if by else None),
         int(now or time.time())), write=True)
    if ok is not False:
        with _lock:
            if _map is not None:
                _map[a] = nick
    return ok is not False


@safe(False)
def clear(address: str) -> bool:
    a = norm(address)
    if not a:
        return False
    engine.execute("DELETE FROM wallet_nicknames WHERE family=? AND address=?",
                   (family(a), a), write=True)
    with _lock:
        if _map is not None:
            _map.pop(a, None)
    return True


def set_if_unnamed(address: str, name, *, by: str | None = None) -> bool:
    """Name a wallet only if nobody has named it yet: what an automatic
    caller (an import, a default label) may do, so it never overwrites a
    name a person chose."""
    if get(address):
        return False
    return set(address, name, by=by)
