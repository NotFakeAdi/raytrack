"""Deterministic fixtures for the pattern miner (brief section 47).

Everything is written through the columns the real writers use, so a pattern
found here is a pattern that would be found in production from the same rows.
"""
import time

from data import engine as dbe, repo


def _alert(chain, token, wallet, *, at, kind, intel, outcome_pct,
           horizon="24h", symbol="FIX", readable=True):
    """One alert with its frozen feature row and its graded horizon."""
    aid = repo.record_alert(chain, token, kind, symbol=symbol,
                            trigger_price=0.001, trigger_mcap=100_000.0,
                            trigger_liquidity=20_000.0, payload={})
    dbe.execute("UPDATE alerts SET triggered_at=? WHERE id=?", (int(at), aid),
                write=True)
    cols = dict(intel)
    cols.setdefault("wallet", wallet)
    cols.setdefault("computed_at", int(at))
    names = ["alert_id", "chain", "token"] + list(cols)
    dbe.execute(
        f"INSERT INTO alert_intel({','.join(names)}) "
        f"VALUES({','.join('?' * len(names))})",
        (aid, chain, token, *cols.values()), write=True)
    if outcome_pct is not None and readable:
        price = 0.001 * (1.0 + outcome_pct / 100.0)
        repo.record_performance(aid, horizon, price_usd=price,
                                mcap_usd=100_000.0 * (1 + outcome_pct / 100),
                                liquidity_usd=20_000.0,
                                trigger_price=0.001, trigger_mcap=100_000.0)
        dbe.execute("UPDATE alert_performance SET measured_at=? "
                    "WHERE alert_id=? AND horizon=?",
                    (int(at) + 86400, aid, horizon), write=True)
    elif not readable:
        repo.record_performance(aid, horizon, price_usd=None, mcap_usd=None,
                                trigger_price=0.001, trigger_mcap=100_000.0)
    return aid


def _fund(chain, src, dst, at, usd=2400.0):
    dbe.execute(
        "INSERT INTO funding_edges(chain,src,dst,asset,amount,usd,tx_hash,ts,"
        "confidence,is_exchange) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (chain, src, dst, "SOL", 12.0, usd, f"f{src[:6]}{dst[:6]}{at}",
         int(at), "high", 0), write=True)


def _trade(chain, wallet, token, at, usd=5_000.0, side="buy"):
    dbe.execute(
        "INSERT INTO trades(chain,tx_hash,wallet,token,side,qty,usd,price_usd,"
        "ts,venue,source) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (chain, f"t{wallet[:8]}{token[:6]}{at}{side}", wallet, token, side,
         1000.0, usd, 0.001, int(at), "raydium", "fixture"), write=True)


DORMANT_WHALE = {
    "wallet_worth_usd": 260_000.0, "worth_kind": "total",
    "dormancy_verdict": "dormant", "dormancy_class": "deep",
    "gap_ratio": 6.0, "gap_sec": 90 * 86400,
    "buy_usd": 60_000.0, "mcap_usd": 80_000.0, "liquidity_usd": 40_000.0,
    "token_age_sec": 1800.0, "age_basis": "first recorded trade",
    "graded_positions": 14, "win_rate": 0.62, "signal_band": "strong",
    "position_before_usd": 0.0,
}
ORDINARY = {
    "wallet_worth_usd": 4_000.0, "worth_kind": "total",
    "buy_usd": 900.0, "mcap_usd": 2_500_000.0, "liquidity_usd": 300_000.0,
    "token_age_sec": 40 * 86400.0, "age_basis": "first recorded trade",
    "graded_positions": 2, "win_rate": 0.0, "signal_band": "weak",
    "position_before_usd": 0.0,
}
FRESH_SMALL = {
    "wallet_worth_usd": 25_000.0, "worth_kind": "total",
    "buy_usd": 1_200.0, "mcap_usd": 900_000.0, "liquidity_usd": 120_000.0,
    "token_age_sec": 10 * 86400.0, "age_basis": "first recorded trade",
    "graded_positions": 1, "signal_band": "weak", "position_before_usd": 0.0,
}


def build(now=None, chain="solana"):
    """Seed every fixture the brief names. Returns what it wrote."""
    now = int(now or time.time())
    day = 86400
    made = {"A": 0, "B": 0, "C": 0, "D": 0, "E": 0, "F": 0, "noise": 0}
    funder = "F1xtureFunder" + "f" * 31

    # ---- A: funding -> activation -> early buy -> GOOD outcome ----------
    # Twenty-four of them, so the combination clears the sample floor in the
    # discovery half alone.
    for i in range(24):
        at = now - (40 * day) + i * day
        w = f"A1phaWa11et{i:02d}" + "a" * 30
        t = f"A1phaT0ken{i:02d}" + "t" * 31
        _fund(chain, funder, w, at - 1800)
        _trade(chain, w, t, at - 120)
        _trade(chain, w, t, at)
        _alert(chain, t, w, at=at, kind="dormant", intel=DORMANT_WHALE,
               outcome_pct=90.0 + i)
        made["A"] += 1

    # ---- B: the SAME sequence, poor outcome ----------------------------
    for i in range(8):
        at = now - (38 * day) + i * day
        w = f"Bet4Wa11et{i:02d}" + "b" * 31
        t = f"Bet4T0ken{i:02d}" + "t" * 32
        _fund(chain, funder, w, at - 1800)
        _trade(chain, w, t, at)
        _alert(chain, t, w, at=at, kind="dormant", intel=DORMANT_WHALE,
               outcome_pct=-60.0)
        made["B"] += 1

    # ---- C: three wallets, one funder, entries within seconds ----------
    shared = "C0mm0nFunder" + "c" * 32
    t = "C1usterT0ken" + "t" * 32
    base = now - 20 * day
    for i in range(3):
        w = f"C1usterWa11et{i}" + "c" * 30
        _fund(chain, shared, w, base - 3600)
        _trade(chain, w, t, base + i * 4)
        made["C"] += 1

    # ---- D: a wallet with a rhythm, then one buy far outside it --------
    w = "D3viantWa11et" + "d" * 31
    for i in range(20):
        _trade(chain, w, "D3vT0ken" + "t" * 33, now - 30 * day + i * 3600,
               usd=500.0)
    _trade(chain, w, "D3vT0ken" + "t" * 33, now - 2 * day, usd=95_000.0)
    made["D"] = 21

    # ---- E: one deployer, repeated launches, repeated funding ----------
    dep = "E1ffDep1oyer" + "e" * 32
    for i in range(6):
        at = now - (30 * day) + i * 4 * day
        from data import deploy_store
        deploy_store.record_deployment(
            {"chain": chain, "token": f"E1ffT0ken{i}" + "t" * 32,
             "kind": "pool_created", "source": "geckoterminal/new_pools",
             "pool": f"E1ffP00l{i}" + "p" * 33, "deployed_at": at,
             "detected_at": at + 60, "liq_usd": 40_000.0},
            {"deployer": dep, "quality": "good"})
        _fund(chain, funder, dep, at - 7200)
        made["E"] += 1

    # ---- F: a FALSE pattern -- three samples, all positive -------------
    # Everything about it looks perfect except the sample, which is the only
    # thing that matters. It must not clear the floor.
    for i in range(3):
        at = now - (10 * day) + i * day
        w = f"Fa1seWa11et{i}" + "f" * 31
        t = f"Fa1seT0ken{i}" + "t" * 32
        _alert(chain, t, w, at=at, kind="whale",
               intel={**FRESH_SMALL, "conviction_class": "high",
                      "signal_band": "exceptional"},
               outcome_pct=400.0)
        made["F"] += 1

    # ---- G: a population of wallets with REAL trading records ----------
    # Archetypes are granted from the tails of the population's own
    # distribution, so there has to be a population and each member needs
    # enough of its own record to have a distribution at all.
    for k in range(14):
        w = f"G0halWa11et{k:02d}" + "g" * 30
        tok = f"G0halT0ken{k:02d}" + "t" * 31
        # k decides the behaviour: early/late entry, big/small, holds/flips.
        late = 30 if k < 4 else (3600 if k < 9 else 6 * 3600)
        size = 40_000.0 if k < 4 else (5_000.0 if k < 9 else 400.0)
        launch = now - (25 * day) + k * 3600
        _trade(chain, f"Se3der{k}" + "s" * 35, tok, launch, usd=100.0)
        for j in range(12):
            _trade(chain, w, tok, launch + late + j * 900, usd=size)
            if k >= 9:
                # The late, small wallets flip out quickly.
                _trade(chain, w, tok, launch + late + j * 900 + 300,
                       usd=size, side="sell")
        made["G"] = made.get("G", 0) + 1

    # ---- noise: the ordinary population the baseline is taken over -----
    for i in range(70):
        at = now - (45 * day) + i * (day // 2)
        w = f"N01seWa11et{i:02d}" + "n" * 30
        t = f"N01seT0ken{i:02d}" + "t" * 31
        # One in six does well, which is the baseline hit rate.
        pct = 60.0 if i % 6 == 0 else -10.0
        _alert(chain, t, w, at=at, kind="whale", intel=ORDINARY,
               outcome_pct=pct)
        made["noise"] += 1

    # ---- and a few whose market could not be read ----------------------
    for i in range(6):
        at = now - (12 * day) + i * day
        _alert(chain, f"Unread4b1e{i}" + "t" * 31, f"Unr34dW{i}" + "u" * 34,
               at=at, kind="whale", intel=ORDINARY, outcome_pct=None,
               readable=False)
    made["unreadable"] = 6
    return made
