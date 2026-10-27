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


# THE KEY POOL (owner, 2026-10-20: "I want to add 4 keys ... I want them to
# read everything basically, one stops the other one takes over"). More
# Helius keys in HELIUS_API_KEYS, comma- or space-separated. Each is judged
# on its own state ("pool1", "pool2", ... in the order set), and every READ
# runs on a RING: its own key first, then the pool in order, then the other
# configured key -- a call refused "max usage reached" is asked again on the
# next key, and a key already used up is skipped without a request. The
# webhook stays on HELIUS_API_KEY: it is registered to that one account.
POOL_ENV = "HELIUS_API_KEYS"
POOL_PREFIX = "pool"


def _split(raw: str) -> list[str]:
    out: list[str] = []
    for part in str(raw or "").replace(";", ",").replace("\n", ",").split(","):
        for v in part.split():
            v = v.strip()
            if v and v not in out:
                out.append(v)
    return out


def pool_values() -> list[str]:
    """The pool's keys, in order, without the two named keys (a key set in
    both places is judged once, under its name). Values never leave here
    except to the client that spends them."""
    named = {(os.environ.get(n) or "").strip() for n in ENV.values()}
    return [v for v in _split(os.environ.get(POOL_ENV) or "") if v not in named]


def _fp(label: str) -> str | None:
    """A one-way digest of the key behind `label` -- never the value or a
    prefix of it -- so a stored exhaustion can tell the key was replaced."""
    import hashlib
    v = _value(label)
    if not v:
        return None
    return hashlib.sha256(("helius:" + v).encode()).hexdigest()[:16]


def _value(label: str) -> str:
    if label in ENV:
        return (os.environ.get(ENV[label]) or "").strip()
    if label.startswith(POOL_PREFIX):
        try:
            i = int(label[len(POOL_PREFIX):]) - 1
        except ValueError:
            return ""
        vals = pool_values()
        return vals[i] if 0 <= i < len(vals) else ""
    return ""


def env_name(label: str) -> str:
    """The variable the owner sets this key in -- a NAME, never a value."""
    if label in ENV:
        return ENV[label]
    if label.startswith(POOL_PREFIX):
        return f"{POOL_ENV} (key {label[len(POOL_PREFIX):]})"
    return ENV[ALERT]


def _norm(key) -> str:
    k = str(key or "")
    return k if (k in ENV or (k.startswith(POOL_PREFIX) and k[len(POOL_PREFIX):].isdigit())) else ALERT


def configured() -> list[str]:
    """Every configured key's label: alert, backfill, then pool1..N."""
    out = [k for k in (ALERT, BACKFILL) if _value(k)]
    out += [f"{POOL_PREFIX}{i}" for i in range(1, len(pool_values()) + 1)]
    return out


def ring(api_key: str | None) -> list[tuple]:
    """[(label, value)] a client holding `api_key` may spend, in order: its
    own key, then the pool, then the other named key -- EXCEPT that a
    history read on its own key (HELIUS_BACKFILL_API_KEY) never falls over
    onto the ALERT key: that key's credits are what keep alerts arriving,
    and protecting them is why history has a key of its own. The alert path
    may fall over onto everything. One entry with no pool and no second key
    -- exactly the old behaviour."""
    own = label_for(api_key)
    first = [(own, (api_key or "").strip())]
    pool = [(f"{POOL_PREFIX}{i}", v) for i, v in enumerate(pool_values(), 1)]
    other = [(k, _value(k)) for k in (ALERT, BACKFILL)
             if k != own and _value(k) and not (own == BACKFILL and k == ALERT)]
    seen, out = set(), []
    for lab, v in first + pool + other:
        if v and v not in seen:
            seen.add(v)
            out.append((lab, v))
    return out


def all_blocked(api_key: str | None, now: int | None = None) -> bool:
    """Is EVERY key a client with `api_key` could fail over to used up (and
    not yet due a probe)? What a caller deciding whether to start work asks:
    one dry key in a pool is not a blocker."""
    r = ring(api_key) or [(label_for(api_key), "")]
    return all(blocked(lab, now) for lab, _v in r)


def first_usable(api_key: str | None, now: int | None = None) -> str:
    """The label of the first key in the ring that is not blocked (the
    caller's own when all are)."""
    for lab, _v in ring(api_key):
        if not blocked(lab, now):
            return lab
    return label_for(api_key)


class QuotaExhausted(RuntimeError):
    """A Helius call skipped, or refused, because the key's allowance is
    used up. Carries the key's label; its text starts with `REASON`."""

    def __init__(self, key: str = ALERT, why: str | None = None):
        self.key = _norm(key)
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


#: A KEY HELIUS WILL NOT TAKE AT ALL (owner, 2026-10-26: "if helius key is
#: unusable, it should return a telegram message as alert that key needs to
#: be refilled in the desired place"). A mistyped, revoked or deleted key
#: answered 401 on every call and no notice ever said which one. Phrases,
#: and a 401: a 403 is also a plan refusing ONE method, never a dead key.
_KEY_REFUSED = ("invalid api key", "api key is invalid", "invalid apikey",
                "invalid api-key", "api key not found", "unauthorized",
                "invalid key", "key is not valid")
#: The `why` prefix a refused key carries, so a notice can tell "refused"
#: from "used up" without a second state.
REFUSED = "key refused"


def is_key_refused(text, status: int | None = None) -> bool:
    """Did Helius refuse the KEY itself (not its allowance)?"""
    if status == 401:
        return True
    s = " ".join(str(text or "").lower().split())
    return bool(s) and any(p in s for p in _KEY_REFUSED)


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
    for v in _split(os.environ.get(POOL_ENV) or ""):
        s = s.replace(v, "…")
    return s[:160]


# ------------------------------------------------------------- the state --

def _blank() -> dict:
    return {"state": OK, "since": None, "next_probe_at": None,
            "calls_skipped": 0, "why": None, "probing": False,
            "probe_started": None, "flips": 0, "last_probe_at": None}


_LOCK = threading.Lock()
_S: dict = {k: _blank() for k in KEYS}


def _st(key: str) -> dict:
    """One key's state, made on first sight (a pool key). Under _LOCK."""
    key = _norm(key)
    if key not in _S:
        _S[key] = _blank()
    return _S[key]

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
    stored: the backfill key when it is set and this IS it, a pool key by
    its place in HELIUS_API_KEYS, else the alert key."""
    k = (api_key or "").strip()
    bk = (os.environ.get(ENV[BACKFILL]) or "").strip()
    if bk and k == bk:
        return BACKFILL
    ak = (os.environ.get(ENV[ALERT]) or "").strip()
    if k and k != ak:
        vals = pool_values()
        if k in vals:
            return f"{POOL_PREFIX}{vals.index(k) + 1}"
    return ALERT


def reason(key: str = ALERT) -> str:
    """'Helius quota exhausted (HELIUS_API_KEY)' -- the why a skipped caller
    records, naming the env var the owner must set a new key in."""
    return f"{REASON} ({env_name(_norm(key))})"


def admit(key: str = ALERT, now: int | None = None) -> str:
    """May a call on this key go out? GO, PROBE (this caller is the one
    cheap probe -- report back with `clear`, `trip` or `release_probe`) or
    SKIP (no request; the skip is counted)."""
    key = _norm(key)
    with _LOCK:
        s = _st(key)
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
    key = _norm(key)
    with _LOCK:
        s = _st(key)
        if s["state"] != EXHAUSTED:
            return False
        t = int(now or _now())
        return bool(s["probing"]) or t < int(s["next_probe_at"] or 0)


def next_probe_at(key: str = ALERT) -> int | None:
    with _LOCK:
        return _st(key).get("next_probe_at")


def state(key: str = ALERT) -> dict:
    """A copy of one key's state."""
    with _LOCK:
        return dict(_st(key))


def _event(key: str, s: dict, at: int) -> dict:
    """One flip, as the notice and the log read it. Names, never values."""
    return {"key": key, "env": env_name(key), "state": s["state"],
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
    key = _norm(key)
    t = int(now or _now())
    with _LOCK:
        s = _st(key)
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
    key = _norm(key)
    t = int(now or _now())
    with _LOCK:
        s = _st(key)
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
    key = _norm(key)
    t = int(now or _now())
    with _LOCK:
        s = _st(key)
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
    if is_quota_body(body):
        trip(key, body, now=now)
        return True
    if is_key_refused(body, status):
        # The same skip-and-probe as a used-up key (the ring moves on, one
        # probe an hour), worded as what it is.
        trip(key, f"{REFUSED}: {_words(body) or f'HTTP {status}'}", now=now)
        return True
    return False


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
                "calls_skipped": s["calls_skipped"], "flips": s["flips"],
                "key_fp": _fp(k)}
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
        if _norm(k) != k or not isinstance(row, dict) \
                or row.get("state") != EXHAUSTED:
            continue
        if not _value(k):
            continue
        # THE MARK BELONGS TO THE KEY THAT EARNED IT (owner, 2026-10-27:
        # new keys put in HELIUS_API_KEYS still read "max usage reached"
        # after the restart). The ring reaches a pool key only when the keys
        # before it run dry, so the "probe at first use" below never came,
        # and a replaced key wore its predecessor's exhaustion. A mark from
        # before the digest (no `key_fp`) cannot say which key earned it and
        # is dropped too: a key still used up trips again on its first call
        # (at worst one repeated notice), where a kept mark hid a new key.
        if row.get("key_fp") != _fp(k):
            continue
        with _LOCK:
            _st(k).update(state=EXHAUSTED, since=int(row.get("since") or t),
                         why=row.get("why"), next_probe_at=t,
                         calls_skipped=int(row.get("calls_skipped") or 0),
                         flips=int(row.get("flips") or 1), probing=False,
                         probe_started=None)
        got.append(k)
    return got


def _public(k: str, s: dict) -> dict:
    return {"state": s["state"], "since": s["since"],
            "next_probe_at": s["next_probe_at"], "key": k, "env": env_name(k),
            "calls_skipped": s["calls_skipped"], "why": s["why"],
            "probing": bool(s["probing"])}


def status() -> dict:
    """/health `providers.helius_quota`: the worst key's state on top
    (EXHAUSTED before OK, the alert key first), every judged key under
    `keys`. The backfill key is listed only while it is configured (or
    still marked exhausted). Env var names only, never a value."""
    pool = [f"{POOL_PREFIX}{i}" for i in range(1, len(pool_values()) + 1)]
    with _LOCK:
        for k in pool:
            _st(k)
        rows = {k: _public(k, s) for k, s in _S.items()}
    keys = {ALERT: rows[ALERT]}
    if dedicated() or rows[BACKFILL]["state"] == EXHAUSTED:
        keys[BACKFILL] = rows[BACKFILL]
    for k in pool:
        keys[k] = rows[k]
    top = next((keys[k] for k in (ALERT, BACKFILL)
                if k in keys and keys[k]["state"] == EXHAUSTED), keys[ALERT])
    usable = [k for k in keys if keys[k]["state"] != EXHAUSTED]
    # The pool's answer in one line: how many keys can still read. A dry
    # alert key with a pool behind it is NOT a stopped bot.
    return {**top, "cooldown_s": cooldown_s(), "keys": keys,
            "pool": {"env": POOL_ENV, "pool_keys": len(pool),
                     "configured": len(keys), "usable": len(usable),
                     "all_exhausted": not usable}}


def reset_for_tests() -> None:
    with _LOCK:
        _S.clear()
        for k in KEYS:
            _S[k] = _blank()
