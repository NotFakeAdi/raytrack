"""Every GeckoTerminal GET, with CoinGecko's onchain API behind it.

The owner, 2026-10-21: the Providers page showed geckoterminal "Rate limited"
(103 calls in the hour, 11 failed, 9 refused) and he had three CoinGecko keys
-- "the backup keys used when the main one finishes and the process never
stops". GeckoTerminal's public API is keyless and limited PER IP (~30 a
minute), and this bot is one IP, so every scan, chart, candle pass and watch
sampler shares one allowance. CoinGecko serves the SAME index under
`/api/v3/onchain/...` -- the same JSON:API bodies, the same network ids, the
same parameters -- with an allowance per KEY.

So every GeckoTerminal GET goes through `get` here, and nowhere else builds an
api.geckoterminal.com URL (a test greps for it; `validate_chains.py` is the
one exception, a manual probe of the public host itself):

  1. the public host first -- free, and what every caller had before;
  2. on its 429 (or while the 429's cooldown is still running) the SAME path
     on CoinGecko onchain with the first usable key: COINGECKO_API_KEY, then
     each of COINGECKO_API_KEYS (comma-separated), in that order;
  3. a key's own 429 cools THAT key (doubling, capped at an hour) and the
     call moves to the next key; a 401 (a missing, invalid or wrong-host key)
     cools it for the full hour, since retrying a refused key is noise. A
     401 for a request the plan does not serve cools nothing (`_key_refused`).

NO KEY CONFIGURED IS TODAY'S BEHAVIOUR EXACTLY: one public request with the
caller's own arguments, its response returned untouched, and a public
cooldown that steers nothing (there is nowhere to steer to). When every key
is cooling the public host is asked again, cooldown or not -- the process
never stops, it only gets slower.

THE PATH MAPPING (checked against docs.coingecko.com's demo reference,
2026-10-21). The suffix after the base is identical on both hosts, and so is
every query parameter a caller sends:

  networks/{net}/tokens/{addr}/pools          page (demo: 20 a page, pages
                                              1-10; callers ask page 1)
  networks/{net}/tokens/multi/{addrs}         up to 30 addresses on demo --
                                              `market.GECKO_MULTI_MAX` is 30
  networks/{net}/pools/{pool}/ohlcv/{tf}      tf day|hour|minute; aggregate,
                                              before_timestamp, limit (<=1000),
                                              currency, token -- the same
                                              names. Demo serves the past six
                                              months, which is the public
                                              host's own wall (`prices.
                                              RETENTION`, 190 days)

A path matching none of these is NOT sent to CoinGecko: the public answer is
returned as it was. `second` candles are a paid-plan timeframe and are not
routed (no caller asks for them).

What a caller sees: `get` returns (response, source). `source` is
"geckoterminal" or "coingecko onchain" (FALLBACK_SOURCE), and a caller that
records where a number came from records that. A refusal still looks like a
refusal -- each caller's own status handling runs on the response -- so a
refused read is still None, never [].

Counts only, never a key: `health()` is what /health prints (as
`market_cooldown.geckoterminal`), with keys reported by SLOT (1, 2, 3) and
env var NAMES. A key goes in a request header and nowhere else; nothing here
prints, stores or raises with one.

Imports nothing from data/, intel/, services/, ai/, dashboard/ or nansen/:
`audit/` must run with any of them deleted.
"""
from __future__ import annotations

import os
import re
import time

PUBLIC = "https://api.geckoterminal.com/api/v2"
DEMO = "https://api.coingecko.com/api/v3/onchain"
PRO = "https://pro-api.coingecko.com/api/v3/onchain"

SOURCE = "geckoterminal"
FALLBACK_SOURCE = "coingecko onchain"

KEY_ENV = "COINGECKO_API_KEY"
POOL_ENV = "COINGECKO_API_KEYS"

#: The public limit is per MINUTE, so a minute is the natural first wait.
#: Doubled while 429s keep coming, and capped short: the keys' allowance is
#: a monthly quota, and the free host should carry the traffic again as soon
#: as it will.
PUBLIC_COOLDOWN = 60.0
PUBLIC_COOLDOWN_MAX = 300.0
#: A key's own 429. Doubling to an hour (`providers.core.KEY_COOLDOWN_MAX`):
#: a spent monthly allowance answers every call at once, and asking it every
#: minute is noise.
KEY_COOLDOWN = 60.0
KEY_COOLDOWN_MAX = 3600.0

# The endpoints both hosts serve under the same path (see the docstring).
_ROUTED = (
    re.compile(r"^/networks/[^/]+/tokens/multi/[^/]+$"),
    re.compile(r"^/networks/[^/]+/tokens/[^/]+/pools$"),
    re.compile(r"^/networks/[^/]+/pools/[^/]+/ohlcv/(day|hour|minute)$"),
)

_public: dict = {"until": 0.0, "strikes": 0}
# Per KEY VALUE (so a reordered env keeps each key's own cooldown), reported
# by slot. The values are dict keys in memory and are never printed.
_kst: dict = {}
COUNTS: dict = {"public_calls": 0, "public_429": 0, "public_errors": 0,
                "routed_past_public": 0, "fallback_calls": 0,
                "fallback_429": 0, "fallback_answered": 0,
                "fallback_errors": 0}


def url(path: str) -> str:
    """The public URL for `path` -- what the callers used to build."""
    return PUBLIC + path


def keys() -> list:
    """Every configured key, in turn order: the single var, then the pool."""
    out: list = []
    for v in [os.environ.get(KEY_ENV) or ""] + re.split(
            r"[\s,;]+", os.environ.get(POOL_ENV) or ""):
        v = v.strip()
        if v and v not in out:
            out.append(v)
    return out


def _pro() -> bool:
    return os.environ.get("COINGECKO_PRO") == "1"


def _ks(k: str) -> dict:
    return _kst.setdefault(k, {"until": 0.0, "strikes": 0, "calls": 0,
                               "rate_limited": 0, "refused": 0,
                               "answered": 0, "errors": 0})


def routed(path: str) -> bool:
    """Whether CoinGecko onchain serves `path` exactly as the public host."""
    p = (path or "").split("?", 1)[0]
    return any(r.match(p) for r in _ROUTED)


def index_of(source):
    """The INDEX a market row's `source` names. "coingecko onchain" is
    GeckoTerminal's index on another host -- the same pools, the same caps
    -- so a baseline from one and a reading from the other are one index,
    and a reader that already asked GeckoTerminal has asked this too."""
    return SOURCE if source == FALLBACK_SOURCE else source


def _usable(now: float) -> list:
    return [(i, k) for i, k in enumerate(keys(), 1)
            if _ks(k)["until"] <= now]


def _retry_after(r) -> float | None:
    try:
        v = float((getattr(r, "headers", None) or {}).get("retry-after"))
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _cool(st: dict, base: float, cap: float,
          asked: float | None) -> tuple[float, bool]:
    """(seconds left, whether this 429 STARTED a cooldown). One strike per
    cooldown: five concurrent calls meeting one 429 window are one refusal,
    not five doublings -- or a burst would park the free host at its cap
    and spend the keys' monthly allowance on traffic it would have taken."""
    now = time.time()
    if st["until"] > now:
        return st["until"] - now, False
    st["strikes"] += 1
    wait = min(cap, max(base, asked or 0) * 2 ** (st["strikes"] - 1))
    st["until"] = now + wait
    return wait, True


def _note(attempts, what) -> None:
    if attempts is not None:
        attempts.append(what)


async def get(client, path: str, *, attempts: list | None = None, **kw):
    """(response, source) for one GeckoTerminal GET of `path` ("/networks/
    ..."), public first and CoinGecko onchain behind it. `kw` is the
    caller's own `client.get` arguments, passed unchanged to the public host.

    `attempts`, when given, gets one entry per HTTP request made -- its
    status, or the transport error's name -- so a caller with a call budget
    counts a fallback call as the call it is.

    A transport error on the public host raises, as it always did. On the
    fallback it ends the key walk (it is not the key's fault) and the public
    answer, if there was one, is returned.
    """
    now = time.time()
    usable = _usable(now)
    route = routed(path)
    public = None
    if usable and route and _public["until"] > now:
        COUNTS["routed_past_public"] += 1
    else:
        public = await _ask_public(client, path, attempts, kw)
        if public.status_code != 429:
            if public.status_code == 200:
                _public["strikes"] = 0
            return public, SOURCE
        COUNTS["public_429"] += 1
        wait, began = _cool(_public, PUBLIC_COOLDOWN, PUBLIC_COOLDOWN_MAX,
                            _retry_after(public))
        usable = _usable(time.time())
        if not (usable and route):
            return public, SOURCE
        if began:
            print(f"[gecko] GeckoTerminal 429: CoinGecko onchain answers "
                  f"for {wait:.0f}s ({len(usable)} key(s) usable)")

    base, header = (PRO, "x-cg-pro-api-key") if _pro() \
        else (DEMO, "x-cg-demo-api-key")
    last = None
    for slot, key in usable:
        st = _ks(key)
        if st["until"] > time.time():
            continue        # cooled by a concurrent call while this one waited
        fkw = dict(kw)
        headers = dict(fkw.get("headers") or {})
        headers.setdefault("accept", "application/json")
        headers[header] = key
        fkw["headers"] = headers
        try:
            r = await client.get(base + path, **fkw)
        except Exception as e:                               # noqa: BLE001
            st["calls"] += 1
            st["errors"] += 1
            COUNTS["fallback_calls"] += 1
            COUNTS["fallback_errors"] += 1
            _note(attempts, type(e).__name__)
            if public is not None:
                return public, SOURCE
            if last is not None:
                return last, FALLBACK_SOURCE
            # The type kept, the text dropped: a transport error names the
            # host, never a header, but nothing from a keyed call is quoted.
            try:
                err = type(e)("CoinGecko onchain did not answer")
            except Exception:                                # noqa: BLE001
                err = ConnectionError("CoinGecko onchain did not answer")
            raise err from None
        st["calls"] += 1
        COUNTS["fallback_calls"] += 1
        _note(attempts, r.status_code)
        if r.status_code == 401 and not _key_refused(r):
            # This REQUEST is not on the plan (the owner, 2026-10-26: four
            # demo keys benched for the hour within 0.3s, one of them
            # straight after three answers). Every key on the plan would
            # refuse it alike, so it is this call's answer, and no key cools.
            return r, FALLBACK_SOURCE
        if r.status_code in (429, 401):
            if r.status_code == 429:
                st["rate_limited"] += 1
                COUNTS["fallback_429"] += 1
                wait, began = _cool(st, KEY_COOLDOWN, KEY_COOLDOWN_MAX,
                                    _retry_after(r))
            else:
                st["refused"] += 1
                st["strikes"] += 1
                wait, began = KEY_COOLDOWN_MAX, True
                st["until"] = time.time() + wait
            if began:
                print(f"[gecko] CoinGecko key {slot} answered "
                      f"{r.status_code}: cooling {wait:.0f}s, next key")
            last = r
            continue
        if r.status_code == 200:
            st["strikes"] = 0
            st["answered"] += 1
            COUNTS["fallback_answered"] += 1
        return r, FALLBACK_SOURCE
    if public is not None:
        return public, SOURCE
    if last is not None:
        return last, FALLBACK_SOURCE
    # The public host was skipped (cooling) and every key cooled before this
    # call reached it: ask the public host anyway -- never return nothing.
    return await _ask_public(client, path, attempts, kw), SOURCE


def _key_refused(r) -> bool:
    """Whether a 401 is about the KEY: missing or invalid (10002), or on the
    wrong host (10010/10011), as measured 2026-10-26. A 401 with any other
    code (10005 endpoint, 10012 time range) is the request's; one with no
    readable code is still taken as the key's, as before."""
    try:
        b = r.json() or {}
        st = b.get("status") or (b.get("error") or {}).get("status") or {}
    except Exception:                                        # noqa: BLE001
        return True
    return (st.get("error_code") in (None, 401, 10002, 10010, 10011)
            or "api key" in str(st.get("error_message") or "").lower())


async def _ask_public(client, path: str, attempts, kw):
    """One public request, counted; a transport error raises as it always
    did."""
    try:
        r = await client.get(PUBLIC + path, **kw)
    except Exception as e:                                   # noqa: BLE001
        COUNTS["public_calls"] += 1
        COUNTS["public_errors"] += 1
        _note(attempts, type(e).__name__)
        raise
    COUNTS["public_calls"] += 1
    _note(attempts, r.status_code)
    return r


def health() -> dict:
    """The route's counters: counts and env var NAMES only, never a key."""
    now = time.time()
    ks = keys()
    slots = []
    for i, k in enumerate(ks, 1):
        st = _ks(k)
        slots.append({"slot": i, "calls": st["calls"],
                      "rate_limited": st["rate_limited"],
                      "refused": st["refused"], "answered": st["answered"],
                      "errors": st["errors"],
                      "cooling_for": round(max(0.0, st["until"] - now), 1)})
    return {
        "public": {"calls": COUNTS["public_calls"],
                   "rate_limited": COUNTS["public_429"],
                   "errors": COUNTS["public_errors"],
                   "cooling_for": round(max(0.0, _public["until"] - now), 1),
                   "routed_past": COUNTS["routed_past_public"]},
        "fallback": {"source": FALLBACK_SOURCE,
                     "env": [KEY_ENV, POOL_ENV],
                     "plan": "pro" if _pro() else "demo",
                     "keys": len(ks),
                     "keys_cooling": sum(1 for s in slots
                                         if s["cooling_for"] > 0),
                     "calls": COUNTS["fallback_calls"],
                     "rate_limited": COUNTS["fallback_429"],
                     "answered": COUNTS["fallback_answered"],
                     "errors": COUNTS["fallback_errors"],
                     "slots": slots},
    }


def _reset() -> None:
    """Tests: forget every cooldown and count."""
    _public.update(until=0.0, strikes=0)
    _kst.clear()
    for k in COUNTS:
        COUNTS[k] = 0
