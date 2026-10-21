"""Secrets out of error text before it is printed, stored or served.

An httpx status error carries the full request URL in its message, and several
provider URLs carry a credential: Helius puts its key in the query string,
Telegram puts the bot token in the path, and an RPC configured from the
environment (Alchemy, Infura, QuickNode) usually puts its key in the path too.
The deploy pipeline stored `str(e)[:90]` into the database and into the error
block that the PUBLIC /health serves, so the first failure against a keyed URL
would have published part of the key.

Keeps the host, which is what anybody debugging needs, and drops the rest of
the URL. Imports nothing, so every layer can use it -- `audit/` included.
"""
from __future__ import annotations

import re

_USERINFO = re.compile(r"(\w+://)[^/@\s'\"]+@")
_URL = re.compile(r"(\w+://[^/\s'\"?#]+)[^\s'\"]*")
_BOT = re.compile(r"bot\d{5,}:[A-Za-z0-9_-]{20,}")
_PAIR = re.compile(r"((?:api[-_]?key|apikey|access[-_]?token|token|secret|"
                   r"password|key)=)[^&\s'\"]+", re.I)


def redact(x) -> str:
    """The text of `x` -- an exception or a string -- with credentials removed."""
    s = x if isinstance(x, str) else str(x)
    s = _USERINFO.sub(r"\1", s)
    s = _URL.sub(r"\1/…", s)
    s = _BOT.sub("bot…", s)
    return _PAIR.sub(r"\1…", s)


# ------------------------------------------------------------ the logs ----
#
# `redact()` protects the error text this codebase stores and serves. The LOGS
# were not covered: about forty-five `print(..., type(e).__name__, e)` lines
# print the raw exception, and an httpx error's text is the full request URL --
# which for Telegram carries the bot token in the path and for Helius the API
# key in the query string. Railway's logs are private, but a pasted log excerpt
# is how a key leaves the building.
#
# Rather than chase every print, the process's stdout and stderr are wrapped
# once at boot. Two passes per write: every configured secret VALUE is replaced
# outright, and the patterns `redact` already knows (bot tokens, api-key= and
# friends) catch a key that arrived from somewhere other than the environment.
# URLs are otherwise left intact -- a log line that loses its host and path is
# a log line nobody can debug from.

SECRET_ENV = ("TELEGRAM_BOT_TOKEN", "HELIUS_API_KEY", "HELIUS_BACKFILL_API_KEY",
              "HELIUS_API_KEYS",
              "GMGN_API_KEY",
              # Every GeckoTerminal 429 now retries on a CoinGecko key
              # (`audit/gecko.py`); its pool is the `*_API_KEYS` pass below.
              "COINGECKO_API_KEY",
              "ADMIN_API_TOKEN", "WEBHOOK_AUTH", "WEBHOOK_SECRET",
              "HELIUS_WEBHOOK_SECRET",
              "TELEGRAM_WEBHOOK_SECRET", "ANTHROPIC_API_KEY",
              "DISCORD_BOT_TOKEN", "DATABASE_URL")


def _secret_values() -> list[str]:
    import os
    vals = []
    for name in SECRET_ENV:
        v = (os.getenv(name) or "").strip()
        # Short values are not masked: a four-character "secret" would eat
        # every occurrence of those four characters in the log.
        if len(v) >= 8:
            vals.append(v)
    # The Helius key POOL is a LIST: each key is a secret of its own, or a
    # URL quoting one key would pass a scrubber looking for the whole list.
    # Every provider's pool too (`ALCHEMY_API_KEYS`, `ZERION_API_KEYS`, ...:
    # `providers.core.Provider.pool_env`, owner 2026-10-21).
    import re as _re0
    for name in [n for n in os.environ if n.endswith("_API_KEYS")]:
        for v in _re0.split(r"[\s,;]+", os.getenv(name) or ""):
            if len(v.strip()) >= 8:
                vals.append(v.strip())
    # A database URL's password, on its own, in case a driver prints it apart
    # from the URL.
    import re as _re
    db = (os.getenv("DATABASE_URL") or "")
    m = _re.match(r"\w+://[^:/@]+:([^@]+)@", db)
    if m and len(m.group(1)) >= 6:
        vals.append(m.group(1))
    return sorted(set(vals), key=len, reverse=True)


def mask_secrets(text: str, secrets: list[str] | None = None) -> str:
    """`text` with every configured secret value and key pattern removed."""
    if not text:
        return text
    for v in (secrets if secrets is not None else _secret_values()):
        if v in text:
            text = text.replace(v, "…")
    text = _BOT.sub("bot…", text)
    return _PAIR.sub(r"\1…", text)


class _MaskedStream:
    """A text stream that masks secrets on the way out and is otherwise the
    stream it wraps. Everything but `write` is delegated untouched."""

    def __init__(self, inner, secrets: list[str]):
        self._inner = inner
        self._secrets = secrets

    def write(self, s):
        try:
            return self._inner.write(mask_secrets(s, self._secrets))
        except Exception:                                    # noqa: BLE001
            return self._inner.write(s)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def install_log_redaction() -> bool:
    """Wrap sys.stdout and sys.stderr once. Safe to call more than once."""
    import sys
    secrets = _secret_values()
    changed = False
    for name in ("stdout", "stderr"):
        cur = getattr(sys, name)
        if isinstance(cur, _MaskedStream):
            cur._secrets = secrets
            continue
        setattr(sys, name, _MaskedStream(cur, secrets))
        changed = True
    return changed
