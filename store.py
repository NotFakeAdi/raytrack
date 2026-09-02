"""Tracked-wallet storage. Persists to DATA_DIR so runtime edits survive
redeploys (point DATA_DIR at a Railway volume).
"""
import json, threading, time
from config import WALLETS_FILE, TUNABLE
import config

_lock = threading.RLock()
_cache: dict[str, dict] | None = None

# Runtime overrides for policy knobs, also persisted alongside wallets.
SETTINGS_FILE = WALLETS_FILE.parent / "settings.json"


def _read() -> dict[str, dict]:
    try:
        with open(WALLETS_FILE, encoding="utf8") as fh:
            return {w["address"]: w for w in json.load(fh)}
    except Exception:
        return {}


def all() -> dict[str, dict]:
    global _cache
    with _lock:
        if _cache is None:
            _cache = _read()
        return dict(_cache)


def _flush() -> None:
    rows = sorted(_cache.values(), key=lambda w: (w.get("tier", "Z"),
                                                  -(w.get("realized_sol_pnl") or 0)))
    tmp = WALLETS_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf8") as fh:
        json.dump(rows, fh, indent=1)
    tmp.replace(WALLETS_FILE)          # atomic: never leave a half-written list


def add(address: str, tier: str = "B", **stats) -> tuple[bool, str]:
    with _lock:
        all()
        if address in _cache:
            return False, f"already tracked ({_cache[address].get('tier')}-tier)"
        _cache[address] = {"address": address, "tier": tier.upper(),
                           "added_ts": int(time.time()), **stats}
        _flush()
        return True, f"added as {tier.upper()}-tier"


def remove(address: str) -> tuple[bool, str]:
    with _lock:
        all()
        if address not in _cache:
            return False, "not tracked"
        tier = _cache.pop(address).get("tier", "?")
        _flush()
        return True, f"removed ({tier}-tier)"


def set_tier(address: str, tier: str) -> tuple[bool, str]:
    with _lock:
        all()
        if address not in _cache:
            return False, "not tracked"
        _cache[address]["tier"] = tier.upper()
        _flush()
        return True, f"moved to {tier.upper()}-tier"


def get(address: str) -> dict | None:
    return all().get(address)


def counts() -> tuple[int, int]:
    w = all().values()
    a = sum(1 for x in w if x.get("tier") == "A")
    return a, len(w) - a


def reload() -> None:
    global _cache
    with _lock:
        _cache = None


# --- runtime settings -------------------------------------------------------

def load_settings() -> None:
    """Apply any persisted /set overrides onto the config module."""
    try:
        with open(SETTINGS_FILE, encoding="utf8") as fh:
            saved = json.load(fh)
    except Exception:
        return
    for key, val in saved.items():
        if key in TUNABLE:
            setattr(config, TUNABLE[key][0], val)


def set_setting(key: str, raw: str) -> tuple[bool, str]:
    key = key.lower()
    if key not in TUNABLE:
        return False, f"unknown setting. try: {', '.join(sorted(TUNABLE))}"
    attr, caster = TUNABLE[key]
    try:
        val = raw.strip().lower() in ("true", "1", "yes", "on") if caster is bool \
            else caster(raw)
    except ValueError:
        return False, f"'{raw}' is not a valid {caster.__name__}"
    setattr(config, attr, val)
    with _lock:
        try:
            saved = json.load(open(SETTINGS_FILE, encoding="utf8"))
        except Exception:
            saved = {}
        saved[key] = val
        with open(SETTINGS_FILE, "w", encoding="utf8") as fh:
            json.dump(saved, fh, indent=1)
    return True, f"{key} = {val}"


def current_settings() -> dict:
    return {k: getattr(config, attr) for k, (attr, _) in TUNABLE.items()}


# --- mute -------------------------------------------------------------------
_muted_until = 0.0


def mute(minutes: int) -> None:
    global _muted_until
    _muted_until = time.time() + minutes * 60


def unmute() -> None:
    global _muted_until
    _muted_until = 0.0


def muted() -> int:
    """Minutes remaining, 0 if live."""
    left = _muted_until - time.time()
    return max(0, int(left / 60)) if left > 0 else 0
