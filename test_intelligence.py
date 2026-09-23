"""Golden intelligence tests: fixed input, known verdict.

§27 and §28. These exist to protect the judgement calls from a future change
that looks harmless. `tests.py` is the main suite and is organised around bugs
that actually shipped; this file is organised around **conclusions that must
not drift** — a fourteen-day gap on a wallet that usually pauses two days is a
strong dormancy signal, and if an edit ever makes it a weak one, that is a
product change and it should have to delete a test to make it.

Every fixture is deterministic and offline. `conftest.py` blocks the network
for the whole run, so a helper that grows a provider call fails loudly here
rather than quietly spending money.

Run with `pytest`. Nothing here needs a key, a database file or a service.
"""
from __future__ import annotations

import os
import tempfile
import time

import pytest

DAY = 86400
NOW = 1_780_000_000


# --------------------------------------------------------------- fixtures --
#
# §27's list, as functions rather than a table: each builds the *shape* of a
# wallet's history, and the shape is what the scorers actually read. A dict of
# pre-baked outputs would test nothing except that the dict was copied.

def _gaps(days: list[int], end: int = NOW) -> list[int]:
    """Timestamps ending at `end`, separated by the given day gaps.

    Written backwards from the end because every rule below is about the gap
    BEFORE the entry, and building forwards makes the interesting number the
    one you have to compute.
    """
    out = [end]
    for d in reversed(days):
        out.append(out[-1] - d * DAY)
    return sorted(out)


@pytest.fixture
def true_dormant() -> dict:
    """Traded every ~2 days for months, then stopped for 14."""
    return {"history": _gaps([2, 2, 3, 2, 1, 2, 3, 2, 2, 1, 2, 2, 14]),
            "entry": NOW}


@pytest.fixture
def infrequent_trader() -> dict:
    """Always traded about every 11 days. A 14-day gap is a Tuesday."""
    return {"history": _gaps([11, 12, 10, 13, 11, 9, 12, 11, 14]),
            "entry": NOW}


@pytest.fixture
def active_swing_trader() -> dict:
    """Trades constantly. There is no gap to speak of."""
    return {"history": _gaps([1, 1, 1, 2, 1, 1, 1, 1, 2, 1, 1, 1]),
            "entry": NOW}


@pytest.fixture
def thin_history() -> dict:
    """Two trades. Nothing here establishes a rhythm to be unusual against."""
    return {"history": _gaps([14]), "entry": NOW}


# ------------------------------------------------------------- golden: gaps --

def test_a_long_gap_against_a_short_rhythm_is_dormancy(true_dormant):
    """§28's first example, exactly: 14d current, ~2d median, 0 trades in gap.

    This is the whole product. If it ever stops being HIGH confidence, the
    dormant alert has changed meaning and every historical row means something
    different from the new ones.
    """
    from intel import dormancy

    got = dormancy.assess(true_dormant["history"], true_dormant["entry"])
    assert got["confidence"] is not None
    assert got["confidence"] >= 60, got
    assert got["classification"] in (dormancy.DORMANT, dormancy.RE_ENTRY)
    assert got["verdict"] in ("verified", "probable")


def test_the_same_gap_against_a_long_rhythm_is_not(infrequent_trader):
    """§28's second example: 14d current, ~11d median.

    Same duration, opposite verdict — which is the point of comparing a wallet
    against ITSELF rather than against a threshold. A rule that called this
    dormant would call every slow trader dormant forever.
    """
    from intel import dormancy

    got = dormancy.assess(infrequent_trader["history"],
                          infrequent_trader["entry"])
    assert got["confidence"] is not None
    assert got["confidence"] < 60, got
    assert got["classification"] != dormancy.DORMANT


def test_a_wallet_that_never_stopped_is_not_dormant(active_swing_trader):
    from intel import dormancy

    got = dormancy.assess(active_swing_trader["history"],
                          active_swing_trader["entry"])
    assert got["classification"] != dormancy.DORMANT
    assert (got["confidence"] or 0) < 55


def test_two_trades_is_not_a_rhythm_to_be_unusual_against(thin_history):
    """A thin history must not produce a confident verdict in EITHER direction.

    The failure this guards is the tempting one: with one prior trade the
    "median gap" is that single gap, so any longer pause looks infinitely
    unusual. The scorer has to notice it has nothing to compare against.
    """
    from intel import dormancy

    got = dormancy.assess(thin_history["history"], thin_history["entry"])
    assert (got["confidence"] or 0) <= 60, got


def test_trading_during_the_quiet_period_contradicts_the_gap():
    """A wallet that kept trading through its supposed dormancy is a rotator.

    `episodes` is what decides this, and it is the difference between "we saw
    no buys on THIS token" and "this wallet did nothing anywhere".
    """
    from intel import dormancy

    # Looks like a 14-day gap on the token, but the wallet traded throughout.
    busy = _gaps([2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2])
    # `trades_in_gap` is decisive when the caller knows it, and the caller
    # does here: the wallet kept trading.
    got = dormancy.assess(busy, NOW, trades_in_gap=6)
    assert got["classification"] != dormancy.DORMANT


def test_the_verdict_word_and_the_number_never_disagree():
    """One band function, used by the scorer and by anything reading a stored
    row. They drifted once: a row with confidence 83 printed "unknown" next to
    "VERIFIED" on the same line."""
    from intel import dormancy

    assert dormancy.verdict_for(90) == "verified"
    assert dormancy.verdict_for(75) == "verified"
    assert dormancy.verdict_for(74.9) == "probable"
    assert dormancy.verdict_for(40) == "weak"
    assert dormancy.verdict_for(10) == "contradicted"
    assert dormancy.verdict_for(None) is None

    got = dormancy.assess(_gaps([2, 2, 2, 2, 2, 2, 14]), NOW)
    assert got["verdict"] == dormancy.verdict_for(got["confidence"])


# --------------------------------------------------- golden: the three axes --

def test_one_perfect_trade_never_outranks_a_long_record():
    """The brief's own rule, pinned as an ordering rather than a formula."""
    from intel import discovery

    one_hit = {"observations": 3, "unique_tokens": 1, "graded": 1, "wins": 1,
               "avg_signal": 99, "days_since_last": 1, "bot_score": 5}
    long_record = {"observations": 30, "unique_tokens": 12, "graded": 22,
                   "wins": 15, "avg_signal": 78, "days_since_last": 2,
                   "bot_score": 8}
    assert discovery.score(one_hit).value < discovery.score(long_record).value
    assert not discovery.recommend(one_hit)["recommended"]
    assert discovery.recommend(long_record)["recommended"]


def test_trust_falls_when_the_evidence_does_not_change_the_wallet():
    """Two wallets with the SAME record, one of which we know less about."""
    from intel import trust

    known = {"observations": 30, "unique_tokens": 10, "trades": 120,
             "closed_positions": 25, "tx_count": 800, "tx_count_exact": True,
             "data_quality": "ok", "graded": 15, "outcome_spread": 40}
    unknown = dict(known, tx_count=None, data_quality=None,
                   closed_positions=None)
    assert trust.score(known).value > (trust.score(unknown).value or 0)
    assert "closed positions" in trust.score(unknown).missing


def test_a_machine_is_never_a_discovery():
    from intel import discovery

    base = {"observations": 40, "unique_tokens": 20, "graded": 30, "wins": 24,
            "avg_signal": 88, "days_since_last": 1}
    assert (discovery.score({**base, "bot_score": 95}).value
            < discovery.score({**base, "bot_score": 5}).value)


# ------------------------------------------------------ golden: relationships --

@pytest.mark.integration
def test_a_crowd_is_not_a_relationship():
    """§14: never relate wallets merely because they touched the same thing.

    Fifty wallets on one launch relate nobody. Two wallets on four quiet
    tokens within hours relate each other. This asserts both halves, because
    a guard that is too strict is as wrong as one that is too loose.
    """
    from data import store as ds

    ds.reset_for_tests(os.path.join(tempfile.mkdtemp(), "rel.db"))
    from data import engine, repo
    from services import wallet_intel

    now = int(time.time())
    for i, tok in enumerate(["T1", "T2", "T3", "T4"]):
        repo.upsert_token("solana", tok, symbol=tok)
        for w, off in (("WalA", 0), ("WalB", 600), ("WalFar", 60 * DAY)):
            aid = repo.record_alert("solana", tok, "whale", symbol=tok,
                                    chat_id=-1,
                                    wallets=[{"wallet": w, "buy_usd": 1000,
                                              "signal_score": 70}])
            engine.execute("UPDATE wallet_observations SET observed_at=? "
                           "WHERE alert_id=?", (now - i * DAY + off, aid),
                           write=True)

    repo.upsert_token("solana", "BUSY", symbol="BUSY")
    for k in range(50):
        aid = repo.record_alert("solana", "BUSY", "whale", symbol="BUSY",
                                chat_id=-1,
                                wallets=[{"wallet": f"Crowd{k:02d}",
                                          "buy_usd": 500, "signal_score": 60}])
        engine.execute("UPDATE wallet_observations SET observed_at=? "
                       "WHERE alert_id=?", (now + k, aid), write=True)

    wallet_intel.derive_cotrading()
    pairs = engine.query("SELECT wallet_a, wallet_b, score, confidence "
                         "FROM wallet_relationships") or []
    names = {(r["wallet_a"], r["wallet_b"]) for r in pairs}

    assert ("wala", "walb") in names or ("WalA", "WalB") in names, pairs
    assert not any("crowd" in a.lower() or "crowd" in b.lower()
                   for a, b in names), "a busy launch related somebody"
    assert not any("far" in a.lower() or "far" in b.lower()
                   for a, b in names), "wallets two months apart were related"
    # Never `strong`, and never `confirmed`: co-occurrence does not support a
    # claim about ownership and a score at the top of the scale would read as
    # one. Stored on the module's single 0-100 scale since .197 -- the cap is
    # the same cap, said in the one unit this column now holds, and stays
    # below the 85 a `same_deployer` row scores.
    assert all(r["score"] <= 75.0 for r in pairs)
    assert all(r["confidence"] in ("possible", "likely") for r in pairs)


# ------------------------------------------------------------- the guardrails --

def test_the_network_is_blocked_in_a_normal_run():
    """The guard that makes `pytest` free. If this stops failing, a test run
    can reach a provider again and nobody will notice until the bill."""
    import socket

    from conftest import NetworkBlocked

    s = socket.socket()
    try:
        with pytest.raises(NetworkBlocked):
            s.connect(("api.helius.xyz", 443))
    finally:
        s.close()


def test_loopback_still_works():
    """Blocking everything would break TestClient and every local database,
    which is how a network guard gets deleted a week later."""
    import socket

    s = socket.socket()
    try:
        # Nothing is listening; the point is that the GUARD does not fire.
        s.settimeout(0.2)
        try:
            s.connect(("127.0.0.1", 9))
        except OSError:
            pass                        # refused or timed out: both are fine
    finally:
        s.close()


@pytest.mark.live
def test_a_live_test_is_skipped_by_default():
    """Marked live, so a normal run never reaches this line. Present so the
    marker itself is exercised rather than only documented."""
    raise AssertionError("a live test ran without --live")
