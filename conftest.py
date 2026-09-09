"""What `pytest` is allowed to do, and what it must never do.

§26: **a normal test run must not spend a single provider credit.** That is not
a convention anyone can hold — a helper three layers down grows a real fetch,
nobody notices, and the bill arrives before the test failure does. So it is
enforced here, once, for every test.

Three things this file does:

**Blocks the network.** Any outbound connection to a non-loopback address
raises `NetworkBlocked` with the address it tried to reach. Loopback stays open
because `TestClient`, a local SQLite file and a preview server are all
legitimate and none of them costs anything. A test that genuinely needs a
provider marks itself `@pytest.mark.live` and is skipped unless `--live` is
passed.

**Refuses to read the key file.** `HELIUS_API_KEY` is set to an obvious dummy
so a module that reads it at import gets a string rather than a crash, and so
that any request built from it is unmistakably a test artefact if one ever
escapes.

**Keeps collection to the suite.** Ten files in this directory are named
`test_*.py` (or close enough) and are manual scripts, not pytest modules: they
run work at import time and several reach a provider by design. `collect_ignore`
below names them, so they stay runnable by hand and a genuinely new pytest
module is still picked up automatically.

The blocking is deliberately loud rather than a silent stub. A test that
quietly gets `None` from a provider still passes, and then the thing it was
supposed to prove has not been proven.
"""
from __future__ import annotations

import os
import socket

import pytest

# Set before anything imports config: a module that reads the key at import
# time gets this rather than reaching for a file that may not exist.
os.environ.setdefault("HELIUS_API_KEY", "test-key-not-a-real-credential")
os.environ.setdefault("ADMIN_API_TOKEN", "test-admin-token")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "")

# Scripts that LOOK like pytest modules and are not. Each runs its work at
# import time -- seeding a store, driving a bot, printing a report -- so
# collecting them executes the whole thing during collection, before a single
# test has run. Two of them also reach a provider by design.
#
# Listed here rather than as `--ignore` flags so that a genuinely new
# `test_*.py` is still collected automatically: the exclusion is a fact about
# these files, not a rule about the directory.
collect_ignore = [
    "test_e2e.py",       # feeds real swaps through the webhook; needs a key
    "test_parse.py",     # parses a fixture against a live key
    "test_policy.py",    # drives the alert policy end to end; needs a key
    "test_cards.py",     # renders every card and prints them
    "test_commands.py",  # drives the Telegram router at import
    "test_discord.py",   # needs the Discord front end installed
    "send_test.py",      # sends a real Telegram message
    "selftest.py",       # the deploy-time self check
    "run_tests.py",      # the wrapper around tests.py
    "validate_chains.py",  # a provider capability report; makes live calls
]

_ALLOWED_HOSTS = {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}


class NetworkBlocked(RuntimeError):
    """Raised instead of making a real connection during a normal test run."""


def _is_local(address) -> bool:
    """Loopback and unix sockets only. Anything else is the outside world."""
    if not isinstance(address, tuple) or not address:
        return True                      # AF_UNIX and friends: not the internet
    host = address[0]
    return isinstance(host, str) and host in _ALLOWED_HOSTS


@pytest.fixture(autouse=True, scope="session")
def _no_outbound_network(request):
    """Fail loudly on any outbound connection, unless --live was passed.

    Patched on the socket class rather than on httpx or requests, because the
    point is to catch the call nobody remembered to mock -- including one made
    by a library this file has never heard of.
    """
    if request.config.getoption("--live"):
        yield
        return

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guard(self, address, *a, **kw):
        if not _is_local(address):
            raise NetworkBlocked(
                f"a test tried to reach {address!r}. Normal test runs must not "
                f"touch a provider — mock it, or mark the test "
                f"@pytest.mark.live and run with --live.")
        return real_connect(self, address, *a, **kw)

    def guard_ex(self, address, *a, **kw):
        if not _is_local(address):
            raise NetworkBlocked(f"a test tried to reach {address!r}")
        return real_connect_ex(self, address, *a, **kw)

    socket.socket.connect = guard
    socket.socket.connect_ex = guard_ex
    try:
        yield
    finally:
        socket.socket.connect = real_connect
        socket.socket.connect_ex = real_connect_ex


def pytest_addoption(parser):
    parser.addoption(
        "--live", action="store_true", default=False,
        help="allow tests marked @pytest.mark.live to reach real providers. "
             "This SPENDS CREDITS and is never on by default.")


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "live: needs a real provider. Skipped unless --live is passed, "
        "because a default test run must cost nothing.")
    config.addinivalue_line(
        "markers", "integration: touches a real database file, but no network.")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--live"):
        return
    skip = pytest.mark.skip(
        reason="needs a live provider; run with --live to spend credits")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)
