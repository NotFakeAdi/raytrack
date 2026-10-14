"""What a scan's outcome WAS, in one vocabulary (owner, 2026-10-14 master
prompt, section 3.2: "store and display a truthful outcome per scan /
contract, distinguishable").

Before this, every way a holder scan could end was one of two words --
`done` or `failed` -- and `failed` carried whatever text the exception
had. A Helius allowance used up, a 429 burst, a provider that never
answered, a typo'd mint and a bug all read "failed"; a quota refusal of
the holder page even read "No holders found. Check the mint address." --
a finding made out of our own failed read. The codes below are the ONE
vocabulary the run row (`stages.outcome`), the re-scan queue
(`discovery_queue.outcome`) and the page all speak.

    PROVIDER_RATE_LIMITED  a provider refused (429, overload, a 5xx, an
                           explorer that would not answer)
    QUOTA_OR_KEY           a key missing, invalid, or its allowance used up
    TIMEOUT                a provider did not answer in time
    INVALID_ADDRESS        not a token address the chain knows
    UNSUPPORTED_CHAIN      no free source can run this scan on that chain
    EMPTY                  a valid scan that found zero holders
    PARTIAL                part answered, part did not (never success)
    INTERNAL_ERROR         our own failure (a bug, a store write)
    COMPLETE               everything asked for answered

`retryable` says whether asking again can change the answer: a rate limit,
a timeout or a used-up allowance can; a typo'd address cannot. A MISSING
key is QUOTA_OR_KEY but not retryable -- nothing changes until somebody
sets the variable, and the why names it.

THE HELIUS SENTENCE is shown ONLY on genuine Helius evidence -- the quota
state (`audit.helius_quota`) or an error raised by the Helius client --
never for a DexScreener 429, a timeout elsewhere or a bug, and never with
a key value (env var NAMES only).

Pure: no provider, no store. `audit/` imports nothing from here.
"""
from __future__ import annotations

import asyncio
import re

PROVIDER_RATE_LIMITED = "PROVIDER_RATE_LIMITED"
QUOTA_OR_KEY = "QUOTA_OR_KEY"
TIMEOUT = "TIMEOUT"
INVALID_ADDRESS = "INVALID_ADDRESS"
UNSUPPORTED_CHAIN = "UNSUPPORTED_CHAIN"
EMPTY = "EMPTY"
PARTIAL = "PARTIAL"
INTERNAL_ERROR = "INTERNAL_ERROR"
COMPLETE = "COMPLETE"

CODES = (PROVIDER_RATE_LIMITED, QUOTA_OR_KEY, TIMEOUT, INVALID_ADDRESS,
         UNSUPPORTED_CHAIN, EMPTY, PARTIAL, INTERNAL_ERROR, COMPLETE)

#: Outcomes that are a finished, trustworthy answer. PARTIAL is NOT here:
#: partial is never success.
SUCCESS = (COMPLETE, EMPTY)

#: Short words the page prints beside the code.
LABELS = {
    # "refused", not "rate-limited": the code also carries a 5xx and an
    # explorer that is down, and calling an outage a rate limit is a claim
    # the error does not make. The why says which.
    PROVIDER_RATE_LIMITED: "provider refused",
    QUOTA_OR_KEY: "quota or key",
    TIMEOUT: "timed out",
    INVALID_ADDRESS: "invalid address",
    UNSUPPORTED_CHAIN: "unsupported chain",
    EMPTY: "no holders",
    PARTIAL: "partial",
    INTERNAL_ERROR: "internal error",
    COMPLETE: "complete",
}

#: The owner's sentence, word for word (3.2). Only on Helius evidence.
HELIUS_MESSAGE = (
    "Helius requests are being rate-limited or the available quota may be "
    "exhausted. Check Helius usage and key status; additional capacity or "
    "another configured key may be needed.")

# Words that mean each thing in an exception's text. Phrases, matched on
# the lower-cased "TypeName: message" (the Telegram path hands a string).
_QUOTA = ("helius quota exhausted", "heliusquotaexhausted", "quotaexhausted",
          "max usage reached", "usage limit", "quota exceeded",
          "out of credits", "insufficient credits", "credits exhausted")
_NO_KEY = ("is not set", "api key is not", "no api key", "missing api key",
           "invalid api key", "api key invalid", "unavailable: set ")
# A bare refusal status. From a KEYED provider (Helius) it means the key was
# refused; from a keyless one (DexScreener behind Cloudflare, an explorer)
# it is a refusal for load, worth asking again -- filing a DexScreener 403
# as "key" failed the contract for good over a busy minute.
_REFUSED = ("unauthorized", "forbidden")
_RATE = ("too many requests", "rate limit", "rate-limit",
         "ratelimit", "rate_limited", "overloaded", "after retries")
# A STATUS IS A NUMBER SOMEBODY SAID ABOUT HTTP (the review of 2026-10-14).
# A bare "500" / " 403" / "429" anywhere in the text read our own
# "could not rank the top 500 holders: KeyError" as a provider refusal --
# which then held the whole chain (`discovery_queue.cooling_chains`) -- and
# "read 401 holders" from the Helius client as a refused KEY, permanent,
# with the Helius notice. A status counts only right after a word that
# names HTTP, a status, an error, a refusal or a provider ("Helius 502
# after retries", "HTTP 503", "status code 429", "Server error '502",
# "refused (403)"); the providers' own phrases ("bad gateway", "too many
# requests", "forbidden") stand on their own above and below.
_STATUS_CTX = (r"(?:\bhttp(?:/[\d.]+)?|\bstatus(?:[ _]?code)?|\berror|"
               r"\brefused|\bhelius|\bblockscout|\bexplorer|\brpc|"
               r"\bdexscreener|\bgeckoterminal|\bjupiter|\betherscan|"
               r"\bsolscan|\bzerion|\balchemy|\bcoingecko|\bupstream|"
               r"\bprovider)[\s:=(\[#'\"-]{1,4}")


# Two more places a status is said about HTTP, and only those (the final
# review): LEADING the message as "503: upstream connect error" -- right at
# the start or after "TypeName: ", and followed by ": " -- which is how
# `providers/core.py` words every refusal (`why=f"{status}: {text}"`); and a
# JSON-RPC error's own code ("eth_getLogs: {'code': 429, ...}",
# `audit/evm.py`). Narrowing the bare number had turned both into "internal
# error", our own failure, which they are not. "the top 500 holders" has
# neither shape.
_STATUS_LEAD = r"(?:^|: )"
_RPC_CODE = r"""['"]code['"]\s*:\s*"""


def _status(*codes: int) -> "re.Pattern":
    alt = "(?:" + "|".join(str(c) for c in codes) + ")"
    return re.compile(_STATUS_CTX + alt + r"(?!\.?\d)"
                      + "|" + _STATUS_LEAD + alt + r"(?=: )"
                      + "|" + _RPC_CODE + alt + r"(?!\d)")


_STATUS_REFUSED = _status(401, 403)
_STATUS_RATE = _status(429)
_TIMEOUT = ("timeout", "timed out", "time out", "deadline exceeded",
            "gave up after")
# A PROVIDER REFUSAL IS NEVER A VERDICT (evm-chains.md). Checked BEFORE the
# address words below: `audit/evm.py`'s holder refusal reads "...that is the
# explorer refusing, not a token with no holders", and a bare "not a token"
# among the invalid words filed Base's routine Blockscout refusal as a
# permanently INVALID address -- 400 on the route, "permanent: asking again
# changes nothing" on the job. A 5xx is the host failing, not our bug: "HTTP
# 500" / "502 Bad Gateway" read INTERNAL_ERROR, and `ExplorerDown` ("...is not
# answering right now") did too.
_PROVIDER_DOWN = ("would not answer", "not answering", "explorer refusing",
                  "bad gateway", "service unavailable", "gateway timeout",
                  "internal server error", "server error '5",
                  "temporarily unavailable",
                  # A dropped connection is the host being unavailable too
                  # (`audit.evm._refusal`), when only its text survived.
                  "connecterror", "connection refused", "connection reset",
                  "remoteprotocolerror", "server disconnected")
# A 5xx status said about HTTP ("Helius 502: ...", "HTTP 504", "status 500",
# "refused (503)"), never a count or an amount in our own error's text.
_STATUS_5XX = _status(500, 502, 503, 504)
# "That contract does not answer on Base." is the explorer ANSWERING with a
# 404 for both endpoints (`EvmChain.get_token`; a refusal raises
# `ExplorerDown` instead): no contract there, so asking again changes
# nothing. It was INTERNAL_ERROR and retried three times.
_INVALID = ("does not exist on solana", "check the mint address",
            "not a mint", "invalid param", "wrongsize", "invalid address",
            "is not a token contract", "invalid mint", "invalid pubkey",
            "is not a valid", "not a solana mint", "that is an evm address",
            "does not answer on")
_UNSUPPORTED = ("unknown chain", "cannot supply wallet history",
                "no holder list on a free provider", "unsupported chain",
                "not supported on this chain", "can watch and price but "
                "cannot scan")


def _text(exc=None, error=None) -> str:
    parts = []
    if exc is not None:
        parts.append(f"{type(exc).__name__}: {exc}")
    if error:
        parts.append(str(error))
    return " ".join(" ".join(parts).split()).lower()


def _is_helius(exc, low: str) -> bool:
    """Is this the Helius client's own refusal? By type when we have the
    exception, else by the client's words in the text."""
    try:
        from audit import helius as _h
        from audit import helius_quota as _hq
        if exc is not None and isinstance(exc, (_h.HeliusError,
                                                _hq.QuotaExhausted)):
            return True
    except Exception:                                        # noqa: BLE001
        pass
    return ("helius" in low) or ("heliusquotaexhausted" in low)


def _provider_down(exc, low: str) -> bool:
    """Did a provider refuse or fail (an explorer down, a 5xx, a dropped
    connection), rather than answer? By type when we have the exception --
    `audit.evm.ExplorerDown`, an httpx transport error that is not a
    timeout -- else by the words."""
    try:
        from audit import evm as _evm
        if exc is not None and isinstance(exc, _evm.ExplorerDown):
            return True
    except Exception:                                        # noqa: BLE001
        pass
    try:
        import httpx
        if (exc is not None and isinstance(exc, httpx.TransportError)
                and not isinstance(exc, httpx.TimeoutException)):
            return True
    except Exception:                                        # noqa: BLE001
        pass
    return (any(p in low for p in _PROVIDER_DOWN)
            or bool(_STATUS_5XX.search(low)))


def outcome(code: str, why: str | None = None, *,
            retryable: bool | None = None, helius: bool = False) -> dict:
    """One outcome, in the shape every surface stores and reads."""
    code = code if code in CODES else INTERNAL_ERROR
    if retryable is None:
        retryable = code in (PROVIDER_RATE_LIMITED, QUOTA_OR_KEY, TIMEOUT,
                             INTERNAL_ERROR, PARTIAL)
    out = {"code": code, "label": LABELS[code], "retryable": bool(retryable),
           "why": (str(why)[:300] if why else None), "helius": bool(helius)}
    if helius:
        out["message"] = HELIUS_MESSAGE
    return out


def classify(exc=None, *, error: str | None = None) -> dict:
    """A failure, as one outcome. `exc` when the caller caught one; `error`
    when it only has the text (the Telegram /scan path stores a string).
    Order matters: a quota refusal also says "429", and a quota refusal is
    not a burst."""
    low = _text(exc, error)
    why = None
    try:
        from audit.redact import redact as _redact
        why = _redact(str(error or (f"{type(exc).__name__}: {exc}"
                                     if exc is not None else "")))[:300]
    except Exception:                                        # noqa: BLE001
        why = str(error or exc or "")[:300]
    helius = _is_helius(exc, low)
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return outcome(TIMEOUT, why or "the provider did not answer in time")
    try:
        from audit import helius_quota as _hq
        if isinstance(exc, _hq.QuotaExhausted):
            return outcome(QUOTA_OR_KEY, why, retryable=True, helius=True)
    except Exception:                                        # noqa: BLE001
        pass
    if any(p in low for p in _QUOTA):
        return outcome(QUOTA_OR_KEY, why, retryable=True,
                       helius=helius or "helius" in low)
    # THE PROVIDER FAILED -- before any word about the address, because a
    # refusal's own sentence says what the token is NOT ("not a token with
    # no holders"), and that is no verdict on it.
    if _provider_down(exc, low):
        return outcome(PROVIDER_RATE_LIMITED, why, helius=helius)
    # A holder list that ANSWERED with nobody on it is a valid, empty
    # scan -- not a failure. Solana's mint was read first, so the list is
    # the answer; the EVM explorer says itself that it may be a bad
    # minute, so that one is worth asking again.
    if "no holders found" in low:
        return outcome(EMPTY, why, retryable=False)
    if "returned no holders" in low:
        return outcome(EMPTY, why, retryable=True)
    if "no index will say which chain" in low:
        return outcome(INVALID_ADDRESS,
                       why or "no index knows which chain it trades on yet",
                       retryable=True)
    if any(p in low for p in _INVALID):
        return outcome(INVALID_ADDRESS, why, retryable=False)
    if any(p in low for p in _UNSUPPORTED):
        return outcome(UNSUPPORTED_CHAIN, why, retryable=False)
    if any(p in low for p in _NO_KEY):
        # A missing or refused key: nothing changes until the variable is
        # set, so it is not retried on a timer.
        return outcome(QUOTA_OR_KEY, why, retryable=False, helius=helius)
    if any(p in low for p in _REFUSED) or _STATUS_REFUSED.search(low):
        if helius:
            return outcome(QUOTA_OR_KEY, why, retryable=False, helius=True)
        return outcome(PROVIDER_RATE_LIMITED, why)
    if any(p in low for p in _TIMEOUT):
        return outcome(TIMEOUT, why)
    if any(p in low for p in _RATE) or _STATUS_RATE.search(low):
        return outcome(PROVIDER_RATE_LIMITED, why, helius=helius)
    return outcome(INTERNAL_ERROR, why)


def of_holders(n_holders: int | None, *, partial_why: str | None = None) -> dict:
    """A holder read that ANSWERED: COMPLETE, EMPTY (a valid scan with zero
    holders -- an answer, not a failure) or PARTIAL with what is missing."""
    if partial_why:
        return outcome(PARTIAL, partial_why)
    if not n_holders:
        return outcome(EMPTY, "the holder list answered with no holders")
    return outcome(COMPLETE)


#: The walk link's states that mean "not part of this scan" -- the walk is
#: not applicable (EVM, switched off, notable-only), so it neither helps
#: nor hurts the contract's outcome.
_WALK_NA = ("UNSUPPORTED", "OFF", "NOT_REQUESTED")
_WALK_PENDING = ("QUEUED", "RUNNING")
_WALK_DONE = ("DONE", "OK", "REUSED")


def combine(holders: dict | None, walk: dict | None) -> dict:
    """The CONTRACT's outcome: its holder scan and its top-traders walk.
    A holder failure is the contract's failure; holders answered but the
    walk failed is PARTIAL (never success); a walk still queued or running
    leaves the holder outcome standing with `pending` set; a walk that
    does not apply (EVM, notable-only, off) changes nothing."""
    h = dict(holders or outcome(INTERNAL_ERROR, "no outcome was recorded"))
    if h.get("code") not in SUCCESS:
        return h
    w = walk or {}
    state = str(w.get("state") or "").upper()
    if not state or state in _WALK_NA:
        return h
    if state in _WALK_PENDING:
        return {**h, "pending": "top traders still being walked"}
    if state in _WALK_DONE and w.get("stopped"):
        # Finished, but a refusal cut it short (`coverage.stopped`): the
        # request reads DONE and part of the history was never read. That
        # is a gap, not an answer -- PARTIAL, worth walking again.
        cut = w.get("stopped")
        walked = classify(error=str(cut))
        return outcome(PARTIAL, f"holders read; top-traders walk cut short "
                                f"by a refusal: {cut}",
                       retryable=True, helius=walked.get("helius", False))
    if state in _WALK_DONE:
        return h
    why = w.get("why") or "the top-traders walk failed"
    walked = classify(error=why)
    return outcome(PARTIAL, f"holders read; top traders not walked: {why}",
                   retryable=True, helius=walked.get("helius", False))


def helius_block(kind: str = "holders") -> dict | None:
    """The CURRENT Helius blocker for one kind of read, or None. "holders"
    = a Solana holder scan (the alert key, `HELIUS_API_KEY`); "walk" = a
    top-traders walk (the history key: `HELIUS_BACKFILL_API_KEY` when set,
    else the alert key). Reads the quota state only -- never a request,
    never the probe (`helius_quota.blocked` changes nothing).

    A MISSING key is not a blocker here: the scan's own client refuses at
    once ("HELIUS_API_KEY is not set", no request) and `classify` files it
    QUOTA_OR_KEY, not retryable, naming the variable."""
    try:
        from audit import helius_quota as HQ
        if kind == "walk":
            try:
                from providers import solana_history as _sh
                key = HQ.label_for(_sh._key())
            except Exception:                                # noqa: BLE001
                key = HQ.ALERT
        else:
            key = HQ.ALERT
        env = HQ.ENV.get(key, HQ.ENV[HQ.ALERT])
        if HQ.blocked(key):
            return {**outcome(QUOTA_OR_KEY, HQ.reason(key), retryable=True,
                              helius=True),
                    "env": env, "retry_at": HQ.next_probe_at(key)}
    except Exception:                                        # noqa: BLE001
        return None
    return None
