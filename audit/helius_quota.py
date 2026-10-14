"""Helius quota exhaustion: one process-wide state per key.

PRODUCTION, 2026-10-14: /health read api.helius {calls 2748, failures 2748,
rate_limited 2748} since the last restart, and the transfers webhook's why
said "429: max usage reached". The Helius account's credit allowance was
used up. Every history read, top-traders walk, holdings read and webhook
sync was refused -- and every one was retried, the client backing off five
times per call: 2,748 refused calls in about forty minutes, with nothing on
the dashboard or in the Home group saying why wallets stopped being judged.

A used-up allowance is not a 429 burst. A burst clears in seconds and the
client's backoff is right for it (`providers.md`: "a 429 cools down"); an
allowance clears when the owner sets a new key or the month turns, and
retrying it is pure waste. So a "max usage reached" body (and the other
quota-exhausted wordings below, matched conservatively -- a plain "rate
limited" never matches) flips the key to EXHAUSTED for
`HELIUS_QUOTA_COOLDOWN_S` (default 3600). During it every caller skips the
call at once -- no request -- and records `reason(key)` as its why. When the
cooldown has run out ONE caller probes with ONE cheap call (`getSlot`, a
credit; `audit.helius.quota_probe`) while everyone else keeps skipping; an
answer recovers the key, another "max usage reached" starts a new cooldown.

TWO KEYS, TWO STATES. History reads may run on HELIUS_BACKFILL_API_KEY
(`providers/solana_history._key`). When it is set that key is judged on its
own ("backfill"), so running it dry never pauses the alert key ("alert"),
and the reverse. Unset, history reads spend the alert key and share its
state, which is the truth: it is one allowance.

`audit/` imports nothing from `data/`, `ops/` or `services/`, so the Home
group notice and the persistence across restarts are hooks app.py installs
(`ON_FLIP`, `ON_CHANGE`). A flip fires ON_FLIP exactly once -- OK to
EXHAUSTED, EXHAUSTED to OK -- never per call. Nothing here holds, prints or
stores a key VALUE: only the env var NAMES in `ENV`.
"""
from __future__ import annotations

import os
import threading
import time

ALERT = "alert"
BACKFILL = "backfill"
KEYS = (ALERT, BACKFILL)
#: Which env var each state belongs to -- the name the owner must set a new
#: key in. Names only; a value never enters this module.
ENV = {ALERT: "HELIUS_API_KEY", BACKFILL: "HELIUS_BACKFILL_API_KEY"}

OK = "OK"
EXHAUSTED = "EXHAUSTED"

#: What a skipped caller records as its why. A refusal of the account, said
#: as one -- never "no trades", never FAILED as a finding.
REASON = "Helius quota exhausted"

DEFAULT_COOLDOWN_S = 3600
#: A probe that answered neither "working" nor "used up" -- a timeout, a
#: plain 429 burst, a 5xx -- proves nothing either way. The key stays
#: EXHAUSTED and is asked again after this, not after a whole cooldown.
PROBE_RETRY_S = 300
#: A probe that never reported back (its task was cancelled mid-call) must
#: not hold the key shut for ever: after this another caller may probe.
PROBE_STALE_S = 120

#: The schema_meta key app.py persists `snapshot()` under.
STORE_KEY = "helius_quota"

#: `admit`'s answers.
GO, PROBE, SKIP = "go", "probe", "skip"


class QuotaExhausted(RuntimeError):
    """A Helius call skipped, or refused, because the key's allowance is
    used up. Carries the key's label; its text starts with `REASON`."""

    def __init__(self, key: str = ALERT, why: str | None = None):
        self.key = key if key in ENV else ALERT
        super().__init__(reason(self.key) + (f": {why}" if why else ""))


# ------------------------------------------------------------ the bodies --

#: Wordings that mean the ACCOUNT is out of allowance. Phrases, not words:
#: a burst's "rate limited" / "too many requests" must never match, or a
#: busy minute would shut the key for an hour.
_PHRASES = ("max usage reached", "usage limit", "quota exceeded",
            "quota exhausted", "credit limit", "out of credits",
            "insufficient credits", "not enough credits",
            "credits exhausted", "credits have been exhausted",
            "no credits")
#: "credit" alone is not enough: it must sit beside a word saying they ran
#: out ("your credits are used up", "credits depleted").
_CREDIT_WORDS = ("exhaust", "insufficient", "out of", "no remaining",
                 "used up", "run out", "ran out", "depleted", "not enough")


def is_quota_body(text) -> bool:
    """Is this refusal's body the account's allowance being used up?"""
    s = " ".join(str(text or "").lower().split())
    if not s:
        return False
    if any(p in s for p in _PHRASES):
        return True
    return "credit" in s and any(w in s for w in _CREDIT_WORDS)


def _words(text) -> str | None:
    """A refusal's body as it may be shown: one line, every configured
    secret and key pattern removed, short."""
    s = " ".join(str(text or "").split())
    if not s:
        return None
    # A JSON body says it in one field ({"error": {"message": "max usage
    # reached"}}): that sentence, not the envelope, is what /health shows.
    try:
        import json
        d = json.loads(s)
        err = d.get("error") if isinstance(d, dict) else None
        msg = ((err.get("message") if isinstance(err, dict) else err)
               or (d.get("message") if isinstance(d, dict) else None))
        if isinstance(msg, str) and msg.strip():
            s = " ".join(msg.split())
    except Exception:                                        # noqa: BLE001
        pass
    try:
        from audit.redact import mask_secrets, redact
        s = redact(mask_secrets(s))
    except Exception:                                        # noqa: BLE001
        pass
    for name in ENV.values():
        v = (os.environ.get(name) or "").strip()
        if v:
            s = s.replace(v, "…")
    return s[:160]


# ------------------------------------------------------------- the state --

def _blank() -> dict:
    return {"state": OK, "since": None, "next_probe_at": None,
            "calls_skipped": 0, "why": None, "probing": False,
            "probe_started": None, "flips": 0, "last_probe_at": None}


_LOCK = threading.Lock()
_S: dict = {k: _blank() for k in KEYS}

#: Called with one event dict per flip (see `_event`). app.py installs the
#: ops producer here; with ops/ deleted the list is empty and the gate
#: still works.
ON_FLIP: list = []
#: Called with `snapshot()` whenever the persisted part changes. app.py
#: installs the schema_meta writer, so a restart neither forgets the
#: exhaustion nor announces it a second time.
ON_CHANGE: list = []


def _now() -> int:
    return int(time.time())


def cooldown_s() -> int:
    """`HELIUS_QUOTA_COOLDOWN_S`, read at CALL time (a module copy needs a
    restart to change). At least a minute: shorter would be the retry loop
    this module exists to stop."""
    try:
        v = int(float(os.environ.get("HELIUS_QUOTA_COOLDOWN_S")
                      or DEFAULT_COOLDOWN_S))
    except (TypeError, ValueError):
        v = DEFAULT_COOLDOWN_S
    return max(60, v)


def dedicated() -> bool:
    """True when history reads have a key of their own."""
    return bool((os.environ.get(ENV[BACKFILL]) or "").strip())


def label_for(api_key: str | None) -> str:
    """Whose state a client spending `api_key` belongs to. Compared, never
    stored: the backfill key when it is set and this IS it, else the alert
    key."""
    bk = (os.environ.get(ENV[BACKFILL]) or "").strip()
    return BACKFILL if bk and (api_key or "").strip() == bk else ALERT


def reason(key: str = ALERT) -> str:
    """'Helius quota exhausted (HELIUS_API_KEY)' -- the why a skipped caller
    records, naming the env var the owner must set a new key in."""
    return f"{REASON} ({ENV.get(key, ENV[ALERT])})"


def admit(key: str = ALERT, now: int | None = None) -> str:
    """May a call on this key go out? GO, PROBE (this caller is the one
    cheap probe -- report back with `clear`, `trip` or `release_probe`) or
    SKIP (no request; the skip is counted)."""
    key = key if key in _S else ALERT
    with _LOCK:
        s = _S[key]
        if s["state"] != EXHAUSTED:
            return GO
        t = int(now or _now())
        stale = (s["probing"] and t - int(s["probe_started"] or 0)
                 >= PROBE_STALE_S)
        if (not s["probing"] or stale) and t >= int(s["next_probe_at"] or 0):
            s["probing"], s["probe_started"], s["last_probe_at"] = True, t, t
            return PROBE
        s["calls_skipped"] += 1
        return SKIP


def blocked(key: str = ALERT, now: int | None = None) -> bool:
    """EXHAUSTED and not yet due a probe. Changes nothing -- for a caller
    deciding whether to start a whole walk, which must not use up the probe
    by asking."""
    key = key if key in _S else ALERT
    with _LOCK:
        s = _S[key]
        if s["state"] != EXHAUSTED:
            return False
        t = int(now or _now())
        return bool(s["probing"]) or t < int(s["next_probe_at"] or 0)


def next_probe_at(key: str = ALERT) -> int | None:
    with _LOCK:
        return (_S.get(key) or _S[ALERT]).get("next_probe_at")


def state(key: str = ALERT) -> dict:
    """A copy of one key's state."""
    with _LOCK:
        return dict(_S.get(key) or _S[ALERT])


def _event(key: str, s: dict, at: int) -> dict:
    """One flip, as the notice and the log read it. Names, never values."""
    return {"key": key, "env": ENV[key], "state": s["state"],
            "since": s["since"], "at": at,
            "next_probe_at": s["next_probe_at"],
            "calls_skipped": s["calls_skipped"], "why": s["why"],
            "dedicated": dedicated(),
            # The flip's own identity: one EXHAUSTED and one OK per episode,
            # so a redelivery folds into the message already sent.
            "event": f"helius_quota:{key}:{s['state']}:{s['since']}"}


def trip(key: str = ALERT, why=None, now: int | None = None) -> bool:
    """The key answered "max usage reached". Starts (or, after a failed
    probe, restarts) the cooldown. True only on the FLIP from OK."""
    key = key if key in _S else ALERT
    t = int(now or _now())
    with _LOCK:
        s = _S[key]
        flipped = s["state"] != EXHAUSTED
        if flipped:
            s.update(state=EXHAUSTED, since=t, calls_skipped=0,
                     flips=s["flips"] + 1)
        s.update(next_probe_at=t + cooldown_s(), probing=False,
                 probe_started=None, why=_words(why) or s["why"])
        event = _event(key, s, t) if flipped else None
        snap = _snapshot_locked()
    _changed(snap)
    if event:
        _fire(event)
    return flipped


def clear(key: str = ALERT, now: int | None = None) -> bool:
    """The probe answered: the key works again. True only on the FLIP back
    to OK; the recovery event carries how many calls were skipped."""
    key = key if key in _S else ALERT
    t = int(now or _now())
    with _LOCK:
        s = _S[key]
        if s["state"] != EXHAUSTED:
            s.update(probing=False, probe_started=None)
            return False
        skipped, began, why = s["calls_skipped"], s["since"], s["why"]
        s.update(state=OK, since=t, next_probe_at=None, probing=False,
                 probe_started=None, why=None, calls_skipped=0)
        event = _event(key, {**s, "since": began, "calls_skipped": skipped,
                             "why": why}, t)
        event["recovered_at"] = t
        snap = _snapshot_locked()
    _changed(snap)
    _fire(event)
    return True


def release_probe(key: str = ALERT, why=None, now: int | None = None) -> None:
    """A probe that proved nothing (timeout, burst, 5xx). Still EXHAUSTED;
    the next probe is PROBE_RETRY_S away."""
    key = key if key in _S else ALERT
    t = int(now or _now())
    with _LOCK:
        s = _S[key]
        if s["state"] == EXHAUSTED:
            s.update(probing=False, probe_started=None,
                     next_probe_at=t + min(cooldown_s(), PROBE_RETRY_S))


def observe(key: str, body, *, status: int | None = None,
            now: int | None = None) -> bool:
    """Read one refusal. Trips the key and returns True when the body is
    the allowance being used up; anything else (a burst, a 5xx, a success)
    is left to the caller and changes nothing here."""
    try:
        if status is not None and int(status) < 400:
            return False
    except (TypeError, ValueError):
        pass
    if not is_quota_body(body):
        return False
    trip(key, body, now=now)
    return True


# --------------------------------------------------------- hooks and IO --

def _fire(event: dict) -> None:
    # One line per FLIP, never per call: the log noise was half the report.
    print(f"[helius] quota {event['state']} on the {event['key']} key "
          f"({event['env']})" + (f": {event['why']}" if event.get("why")
                                 and event["state"] == EXHAUSTED else ""))
    for fn in list(ON_FLIP):
        try:
            fn(dict(event))
        except Exception as e:                               # noqa: BLE001
            print("[helius] quota notice hook failed:", type(e).__name__)


def _changed(snap: dict) -> None:
    for fn in list(ON_CHANGE):
        try:
            fn(dict(snap))
        except Exception:                                    # noqa: BLE001
            pass


def _snapshot_locked() -> dict:
    return {k: {"state": s["state"], "since": s["since"], "why": s["why"],
                "calls_skipped": s["calls_skipped"], "flips": s["flips"]}
            for k, s in _S.items() if s["state"] == EXHAUSTED}


def snapshot() -> dict:
    """What survives a restart: the EXHAUSTED keys, without a key value."""
    with _LOCK:
        return _snapshot_locked()


def restore(snap: dict | None, now: int | None = None) -> list:
    """Bring back the keys a previous process saw exhausted, so the restart
    does not announce the same exhaustion again. The probe is due AT ONCE:
    the usual reason for a restart here is the owner having set a new key,
    and one cheap call at the first use finds out -- recovering it (with
    the notice) or keeping the episode it already announced. A key whose
    env var is no longer set is not restored."""
    t = int(now or _now())
    got = []
    for k, row in (snap or {}).items():
        if k not in _S or not isinstance(row, dict) \
                or row.get("state") != EXHAUSTED:
            continue
        if not (os.environ.get(ENV[k]) or "").strip():
            continue
        with _LOCK:
            _S[k].update(state=EXHAUSTED, since=int(row.get("since") or t),
                         why=row.get("why"), next_probe_at=t,
                         calls_skipped=int(row.get("calls_skipped") or 0),
                         flips=int(row.get("flips") or 1), probing=False,
                         probe_started=None)
        got.append(k)
    return got


def _public(k: str, s: dict) -> dict:
    return {"state": s["state"], "since": s["since"],
            "next_probe_at": s["next_probe_at"], "key": k, "env": ENV[k],
            "calls_skipped": s["calls_skipped"], "why": s["why"],
            "probing": bool(s["probing"])}


def status() -> dict:
    """/health `providers.helius_quota`: the worst key's state on top
    (EXHAUSTED before OK, the alert key first), every judged key under
    `keys`. The backfill key is listed only while it is configured (or
    still marked exhausted). Env var names only, never a value."""
    with _LOCK:
        rows = {k: _public(k, s) for k, s in _S.items()}
    keys = {ALERT: rows[ALERT]}
    if dedicated() or rows[BACKFILL]["state"] == EXHAUSTED:
        keys[BACKFILL] = rows[BACKFILL]
    top = next((keys[k] for k in (ALERT, BACKFILL)
                if k in keys and keys[k]["state"] == EXHAUSTED), keys[ALERT])
    return {**top, "cooldown_s": cooldown_s(), "keys": keys}


def reset_for_tests() -> None:
    with _LOCK:
        for k in KEYS:
            _S[k] = _blank()
