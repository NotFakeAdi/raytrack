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
