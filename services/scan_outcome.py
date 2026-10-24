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
    MALFORMED_RESPONSE     a provider answered with something unreadable
    NOT_SAVED              the scan ran but its result could not be saved
    INTERNAL_ERROR         our own failure (a bug)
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
# Two failures that read as "internal error" -- our own bug -- and were not
# (Track D, 2026-10-14: "malformed provider responses ... and persistence
# failures each get an honest outcome and never read as success"). A
# Cloudflare page where Helius' JSON should be is the PROVIDER answering
# badly; a store that would not take the run is not the scan failing.
MALFORMED_RESPONSE = "MALFORMED_RESPONSE"
NOT_SAVED = "NOT_SAVED"

CODES = (PROVIDER_RATE_LIMITED, QUOTA_OR_KEY, TIMEOUT, INVALID_ADDRESS,
         UNSUPPORTED_CHAIN, EMPTY, PARTIAL, MALFORMED_RESPONSE, NOT_SAVED,
         INTERNAL_ERROR, COMPLETE)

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
    MALFORMED_RESPONSE: "unreadable answer",
    NOT_SAVED: "not saved",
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
# A key that is NOT THERE and a key the provider REFUSED are two findings
# with two different actions (the Track D review: Helius' "invalid api key"
# -- a wrong or revoked key, so the variable IS set -- read "the provider
# key is not set ... Set the provider key on the server", sending the
# operator to set a variable that already exists). `classify` files both
# QUOTA_OR_KEY, not retryable; `sentence` tells them apart, refused first.
_KEY_INVALID = ("invalid api key", "api key invalid", "api key is not valid",
                "invalid api-key", "invalid apikey")
_KEY_MISSING = ("is not set", "api key is not", "no api key",
                "missing api key", "unavailable: set ")
_NO_KEY = _KEY_INVALID + _KEY_MISSING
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
# THE PROVIDER ANSWERED, BADLY. A 200 carrying an HTML error page where JSON
# should be ("Expecting value: line 1 column 1"), or JSON of the wrong shape
# (`audit.answers.MalformedResponse`, raised by the holder readers). It was
# "internal error" -- a bug of ours -- and nobody would retry a bug. Never a
# bare KeyError / TypeError: those ARE our own failures.
_MALFORMED = ("malformedresponse", "jsondecodeerror", "decodingerror",
              "expecting value: line", "is not valid json",
              "could not read the answer")
# THE RESULT WAS NOT KEPT: our own writers' words (`wallet_discovery.analyse`
# / `run_pipeline` / `record_scan`), when only the text survived (a queue
# row, a Telegram error string).
_NOT_SAVED = ("could not be saved", "could not be written to the store",
              "durable store is unavailable", "store would not open a run")
# THE STORE REFUSING A WRITE, in its own words (the Track D review: a
# "database is locked" raised inside `analyse` -- any write there but
# `_persist`, which is @safe -- was filed INTERNAL_ERROR, "failed inside
# RayTrack (our error, not the provider's)", the very persistence failure
# NOT_SAVED exists for). SQLite's and the OS's phrases for a store that is
# busy, full, read-only or gone; never a bare "OperationalError", which is
# also what a bad SQL statement -- our bug -- raises.
_STORE_DOWN = ("database is locked", "database table is locked",
               "database or disk is full", "disk is full",
               "no space left on device", "attempt to write a readonly database",
               "unable to open database file", "disk i/o error",
               "server closed the connection unexpectedly",
               "could not connect to server", "terminating connection")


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


def _malformed(exc, low: str) -> bool:
    """Did a provider ANSWER with something we could not read? By type when
    we have the exception -- our holder readers' `MalformedResponse`, a JSON
    body that is not JSON, httpx failing to decode it -- else by the words."""
    try:
        from audit.answers import MalformedResponse
        if exc is not None and isinstance(exc, MalformedResponse):
            return True
    except Exception:                                        # noqa: BLE001
        pass
    try:
        import json
        if exc is not None and isinstance(exc, json.JSONDecodeError):
            return True
    except Exception:                                        # noqa: BLE001
        pass
    try:
        import httpx
        if exc is not None and isinstance(exc, httpx.DecodingError):
            return True
    except Exception:                                        # noqa: BLE001
        pass
    return any(p in low for p in _MALFORMED)


def store_failure(exc=None, *, error: str | None = None) -> bool:
    """Did the durable store refuse a write -- locked, full, read-only, its
    connection gone -- rather than our own code failing? By the store's
    words (`_STORE_DOWN`), a Postgres driver's connection-level error, or
    the OS saying the disk is full. A bad statement (`no such column`) is
    our bug and stays INTERNAL_ERROR."""
    low = _text(exc, error)
    if any(p in low for p in _STORE_DOWN):
        return True
    if exc is None:
        return False
    mod = str(getattr(type(exc), "__module__", "") or "")
    if mod.startswith("psycopg") and type(exc).__name__ in (
            "OperationalError", "InterfaceError"):
        return True
    import errno as _errno
    return isinstance(exc, OSError) and getattr(exc, "errno", None) in (
        _errno.ENOSPC, _errno.EROFS, getattr(_errno, "EDQUOT", -1))


def outcome(code: str, why: str | None = None, *,
            retryable: bool | None = None, helius: bool = False) -> dict:
    """One outcome, in the shape every surface stores and reads."""
    code = code if code in CODES else INTERNAL_ERROR
    if retryable is None:
        retryable = code in (PROVIDER_RATE_LIMITED, QUOTA_OR_KEY, TIMEOUT,
                             INTERNAL_ERROR, PARTIAL, MALFORMED_RESPONSE,
                             NOT_SAVED)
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
    # AN ANSWER WE COULD NOT READ is the provider's, never our bug -- and
    # never quota evidence, so no Helius notice rides it.
    if _malformed(exc, low):
        return outcome(MALFORMED_RESPONSE, why)
    if any(p in low for p in _NOT_SAVED) or store_failure(exc, error=error):
        return outcome(NOT_SAVED, why)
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


# ------------------------------------------------------- the sentence --
#
# ONE USER-FACING SENTENCE PER OUTCOME (Track D, 2026-10-14: "what happened,
# what was preserved and the action, e.g. 'Holder scan was rate-limited by
# Helius. Previously saved results are preserved. The job will retry after
# the provider cooldown. Check Helius usage/quota if this continues.'").
# The page printed the label and the raw exception text; the raw text now
# lives only in collapsed technical details, and this is what is read.
# Rules it keeps: a key is suggested ONLY on key/quota evidence (a missing
# variable, a refused key, a used-up allowance) and named by its env var,
# never shown; the Helius advice only on Helius evidence; "preserved" is
# said only when the caller knows a saved result exists.

#: Provider names, from the words a why carries (`_STATUS_CTX` reads the same
#: names). First match wins; none -> "the data provider".
_PROVIDERS = (("helius", "Helius"), ("blockscout", "the chain's explorer"),
              ("explorer", "the chain's explorer"),
              ("dexscreener", "DexScreener"),
              ("geckoterminal", "GeckoTerminal"), ("jupiter", "Jupiter"),
              ("etherscan", "Etherscan"), ("solscan", "Solscan"),
              ("zerion", "Zerion"), ("alchemy", "Alchemy"),
              ("coingecko", "CoinGecko"))
_ENV_NAME = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_KEY\b")
_DOWN_WORDS = ("would not answer", "not answering", "bad gateway",
               "service unavailable", "gateway timeout", "server error",
               "temporarily unavailable", "connection", "disconnected")


def provider_of(oc: dict | None) -> str | None:
    """Who the outcome is about, from its own words (or its Helius mark)."""
    o = oc or {}
    low = str(o.get("why") or "").lower()
    for word, name in _PROVIDERS:
        if word in low:
            return name
    return "Helius" if o.get("helius") else None


def sentence(oc: dict | None, *, preserved: bool | None = None,
             in_job: bool = False, gave_up: bool = False,
             job_live: bool = False, kept: str | None = None,
             subject: str = "Holder scan", act: bool = True) -> str:
    """The outcome as ONE line a person reads: what happened, what was kept,
    what to do. `preserved` True = a saved result of this contract exists
    and is untouched; False = none exists yet; None = not known here (said
    as "nothing saved earlier was changed", which a failure always makes
    true). `kept` replaces that clause when the caller knows better (a
    walk's holders were read and saved). `in_job` = a Rescan job owns the
    retry; `gave_up` = the job's row has ENDED (FAILED after its attempts,
    or permanent), so nothing will retry it by itself -- the job's Retry
    does (the QA pass: a contract that gave up three times read "The job
    will retry it"). `job_live` = that job is still running: its Retry is
    not offered until it ends (the route answers 409), so the row's own
    Rescan is the way now (the Track D review: "press Retry" pointed at a
    button that did not exist yet)."""
    o = oc or {}
    code = o.get("code") or INTERNAL_ERROR
    why = str(o.get("why") or "")
    low = why.lower()
    who = provider_of(o)
    helius = bool(o.get("helius")) or who == "Helius"
    retry = o.get("retryable")
    env = o.get("env") or (_ENV_NAME.search(why).group(0)
                           if _ENV_NAME.search(why) else None)
    the = who or "the data provider"
    happened = action = ""
    # A row the job gave up on is retried by a person (the job's Retry),
    # never "the job will"; a row still waiting is retried by the job.
    by_hand = in_job and gave_up

    def gave(when: str = "") -> str:
        # While the job still runs, the job's Retry is not there yet: the
        # row's own Rescan is, and the Retry once the job has finished.
        if job_live:
            return (f"The job gave up on it; {when}rescan it here, or press "
                    f"Retry once the job has finished")
        return f"The job gave up on it; {when}press Retry to put it back in the line"
    if kept is None:
        kept = ("Previously saved results are preserved" if preserved
                else "There is no earlier result of this contract yet"
                if preserved is False else "Nothing saved earlier was changed")
    if code == PROVIDER_RATE_LIMITED:
        if any(w in low for w in _DOWN_WORDS) or _STATUS_5XX.search(low):
            happened = f"{subject} failed: {the} was not answering"
        elif any(w in low for w in _RATE) or _STATUS_RATE.search(low):
            happened = f"{subject} was rate-limited by {the}"
        else:
            happened = f"{subject} was refused by {the}"
        action = (gave("once the provider has cooled down, ") if by_hand else
                  "The job will retry after the provider cooldown" if in_job
                  else "Rescan it once the provider has cooled down")
        if helius:
            action += ". Check Helius usage/quota if this continues"
    elif code == QUOTA_OR_KEY:
        if retry:
            happened = (f"{subject} stopped: the "
                        f"{'Helius' if helius else 'provider'} allowance is "
                        f"used up")
            action = ("The job is paused and resumes when the allowance "
                      "recovers" if in_job else
                      "Rescan it once the allowance recovers")
            if helius:
                action += (". Check Helius usage/quota; additional capacity "
                           "or another configured key may be needed")
        elif any(p in low for p in _KEY_INVALID) or (
                not any(p in low for p in _KEY_MISSING)):
            # The key IS set and was refused (a wrong or revoked key, a 401
            # / 403 from a keyed provider): never "set the variable".
            happened = (f"{subject} was refused: {who or 'the provider'} did "
                        f"not accept the configured key")
            action = (f"Check that {env} holds a valid "
                      f"{who or 'provider'} key, then rescan" if env else
                      f"Check the {who or 'provider'} key's status and "
                      f"usage, then rescan")
        else:
            happened = (f"{subject} could not run: "
                        f"{env or 'the provider key'} is not set")
            action = (f"Set {env} on the server, then rescan" if env
                      else "Set the provider key on the server, then rescan")
    elif code == TIMEOUT:
        happened = f"{subject} timed out waiting for {the}"
        action = (gave() if by_hand else
                  "The job will retry it" if in_job
                  else "Rescan it in a moment")
    elif code == INVALID_ADDRESS:
        if retry:
            happened = "No index could say which chain that contract trades on yet"
            action = "Rescan it once an index lists the token"
        else:
            happened = "That address is not a token contract on this chain"
            action = ("Check the contract address and the chain; asking "
                      "again changes nothing")
    elif code == UNSUPPORTED_CHAIN:
        happened = "This chain cannot be scanned on a free provider"
        action = "Nothing to retry: scan it on a supported chain"
    elif code == EMPTY:
        if retry:
            src = who or "the explorer"
            happened = (f"{src[:1].upper()}{src[1:]} answered with no "
                        f"holders, which can be a bad minute rather than an "
                        f"empty token")
            action = (gave() if by_hand else
                      "The job will ask again" if in_job
                      else "Rescan it in a moment to confirm")
        else:
            happened = "The holder list answered with no holders"
            action = "No action needed"
            if not preserved:
                kept = ""
    elif code == PARTIAL:
        if "cut short" in low:
            happened = ("Holders were read, but a refusal cut the "
                        "top-traders walk short")
        elif "top traders not walked" in low or "walk" in low:
            happened = ("Holders were read, but the top-traders walk did "
                        "not finish")
        else:
            happened = f"{subject} read only part of the holder list"
        kept = "What was read is saved"
        action = ("Rescan it here, or once the job has finished, Retry asks "
                  "again for only what is missing" if in_job and job_live
                  else "Retry asks again for only what is missing" if in_job
                  else "Rescan to fill the gap")
        if helius and ("429" in low or "rate" in low or "quota" in low):
            action += ". Check Helius usage/quota if this continues"
    elif code == MALFORMED_RESPONSE:
        happened = (f"{subject} failed: {the} answered with data RayTrack "
                    f"could not read")
        action = (gave() if by_hand else
                  "The job will retry it" if in_job
                  else "Rescan it in a moment")
    elif code == NOT_SAVED:
        happened = f"{subject} ran, but its result could not be saved to the store"
        action = ("Rescan it; if this repeats, check the store on the "
                  "Health page")
    elif code == COMPLETE:
        return f"{subject} completed."
    else:
        if ("interrupted" in low or "restart" in low
                or "stopped without finishing" in low):
            happened = f"{subject} was interrupted (a restart, or it stopped) before it finished"
        elif "past every deadline" in low or "closed as dead" in low:
            happened = f"{subject} hung past every deadline and was closed"
        else:
            happened = f"{subject} failed inside RayTrack (our error, not the provider's)"
        action = (gave() if by_hand else
                  "The job will retry it" if in_job else
                  "Rescan it; if it fails again, the technical details say where")
    # `act=False` is the FACT alone -- what happened and what was kept --
    # for a reader that says the action itself: Discovery's row on a chain
    # refused NOW read "Rescan it in a moment" beside a Rescan greyed for
    # that refusal (the Discovery adoption's L1), so it says the refusal
    # in the action's place (`fact`).
    return ". ".join(p for p in (happened, kept, action if act else "") if p) + "."


#: HOW URGENTLY A PERSON IS NEEDED, for the page's status-first summary
#: (Track D review, after 165.jpg: "severity tiles first, then the work
#: list" -- a permanent bad address was listed first and pushed the Helius
#: 429 under "1 more"). critical = nothing moves until somebody fixes a key
#: or an allowance; high = RayTrack's own failure (not saved, a bug);
#: medium = a refusal, a timeout, an unreadable answer, a gap -- worth
#: asking again; low = permanent or waiting on the world (a bad address, an
#: unsupported chain), nothing to do now. None = nothing to attend to.
SEVERITY_ORDER = ("critical", "high", "medium", "low")


def severity(oc: dict | None) -> str | None:
    o = oc or {}
    code = o.get("code")
    if not code or code == COMPLETE or o.get("pending"):
        return None
    if code == QUOTA_OR_KEY:
        return "critical"
    if code in (NOT_SAVED, INTERNAL_ERROR):
        return "high"
    if code in (PROVIDER_RATE_LIMITED, TIMEOUT, MALFORMED_RESPONSE, PARTIAL):
        return "medium"
    if code == EMPTY:
        return "medium" if o.get("retryable") else None
    return "low"


def with_sentence(oc: dict | None, **ctx) -> dict | None:
    """`oc` with its `sentence` (see `sentence`), its `fact` (the same line
    without the action, for a reader that says the action itself -- a row
    on a chain refused NOW) and its `severity`, for a reader to serve.
    Never stored: a wording change reaches old rows."""
    if not isinstance(oc, dict) or not oc.get("code"):
        return oc
    return {**oc, "sentence": sentence(oc, **ctx),
            "fact": sentence(oc, act=False, **ctx), "severity": severity(oc)}


def helius_block(kind: str = "holders") -> dict | None:
    """The CURRENT Helius blocker for one kind of read, or None. "holders"
    = a person's Solana holder scan (the alert key, `HELIUS_API_KEY`);
    "walk" = a top-traders walk, and "queue" = a holder scan the queue runs
    (a bulk paste, Rescan all) -- both on the HISTORY ring
    (`HELIUS_BACKFILL_API_KEY` when set, then the pool; never the alert key
    -- `wallet_discovery.read_holders_and_token(background=)`). Reads the quota state only -- never a request,
    never the probe (`helius_quota.blocked` changes nothing).

    A MISSING key is not a blocker here: the scan's own client refuses at
    once ("HELIUS_API_KEY is not set", no request) and `classify` files it
    QUOTA_OR_KEY, not retryable, naming the variable."""
    try:
        from audit import helius_quota as HQ
        import os as _os
        if kind in ("walk", "queue"):
            try:
                from providers import solana_history as _sh
                value = _sh._key()
            except Exception:                                # noqa: BLE001
                value = (_os.environ.get("HELIUS_API_KEY") or "").strip()
        else:
            value = (_os.environ.get("HELIUS_API_KEY") or "").strip()
        key = HQ.label_for(value)
        env = HQ.env_name(key)
        # A POOL (HELIUS_API_KEYS): blocked only when EVERY key this read
        # could fail over to is used up -- one dry key is not a blocker.
        if HQ.all_blocked(value):
            return {**outcome(QUOTA_OR_KEY, HQ.reason(key), retryable=True,
                              helius=True),
                    "env": env, "retry_at": HQ.next_probe_at(key)}
    except Exception:                                        # noqa: BLE001
        return None
    return None


def blocked_now() -> dict:
    """WHAT REFUSES A HOLDER SCAN RIGHT NOW, per chain whose state RayTrack
    reads -- for Discovery's severity tiles (the Track D re-review, N3: the
    "Blocked" tile counted STORED quota refusals whatever the allowance was
    doing, so a /scan refused long ago read "nothing moves until it is"
    beside an allowance that answered, and the page said "0 Blocked" while
    it was used up). {"solana": outcome | None}: the Helius key not set, or
    its allowance used up (`helius_block`: the quota state only, never a
    request, never the probe); None = read, and nothing refuses now. A
    chain ABSENT was not read -- unknown, never "answering" -- and {} is a
    read that failed. Each outcome carries `sentence` (said as the state
    now, not as a try) and `short`, for a one-line pill."""
    try:
        from services.coverage import chain_features
        cell = (chain_features("solana") or {}).get("discover") or {}
        state = cell.get("state")
        if state == "UNSUPPORTED":
            return {}
        # In `run_pipeline`'s order: the allowance refuses a press first.
        block = helius_block("holders")
        if block:
            env = block.get("env") or "HELIUS_API_KEY"
            return {"solana": {
                **block, "severity": "critical",
                "short": "Helius allowance used up",
                "sentence": (f"The Helius allowance is used up ({env}), so "
                             f"every Solana holder scan is refused until it "
                             f"recovers: a Rescan of a Solana contract will not "
                             f"start before then. Check Helius usage/quota; "
                             f"additional capacity or another configured key "
                             f"may be needed.")}}
        if state == "UNAVAILABLE":
            env = (cell.get("env") or ["HELIUS_API_KEY"])[0]
            oc = outcome(QUOTA_OR_KEY, f"{env} is not set", retryable=False,
                         helius=True)
            return {"solana": {
                **oc, "env": env, "severity": "critical",
                "short": f"{env} not set",
                "sentence": (f"{env} is not set, so a Solana holder scan "
                             f"cannot run: set it on the server, then rescan "
                             f"the Solana contracts listed here.")}}
        # UNKNOWN is a read that did not answer: never "answering".
        return {"solana": None} if state == "OK" else {}
    except Exception:                                        # noqa: BLE001
        return {}
