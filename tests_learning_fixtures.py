"""Deterministic fixtures for the learning layer (phase 4).

Everything is written through the columns the real writers use, so a dataset
built from these rows is built the same way one built from production would
be. Two choices here are load-bearing and easy to get wrong in a fixture:

**Observation time is set explicitly, close behind chain time.** `record_trade`
stamps `observed_ts` with the CURRENT clock, which is right in production and
wrong in a fixture: every historical trade would look like something this bot
learned today, and in the KNOWLEDGE world no example would have any history
at all. The fixture moves it to `ts + a short delay`, which is what a live
webhook actually produces.

**The market series is dense enough to answer the short horizons.** Readings
every thirty minutes, so 5m and 15m are genuinely UNAVAILABLE, 30m and up
are answerable, and the maturity ladder has something to say at most rungs
rather than being uniformly empty.
"""
import time

from data import engine as dbe, repo

DAY = 86400
CHAIN = "solana"


def addr(prefix, i, n=44):
    s = f"{prefix}{i}"
    return s + "x" * (n - len(s))


def _trade(wallet, token, at, *, usd=500.0, side="buy", price=0.05,
           observed_after=45, tag=""):
    from types import SimpleNamespace as NS
    repo.record_trade(NS(
        chain=CHAIN, tx_hash=f"lf{tag}{wallet[:6]}{token[:6]}{at}",
        wallet=wallet, token=token, side=side, qty=usd / price, usd=usd,
        price_usd=price, quote_symbol="SOL", ts=int(at), venue="raydium",
        source="webhook"))
    # What a live webhook produces: stored moments after the chain did it.
    #
    # Unconditional. The first version guarded this with `AND observed_ts IS
    # NULL`, on the assumption that `record_trade` left the column empty --
    # it does not, it stamps the CURRENT clock, which is right in production
    # and useless in a fixture. The UPDATE matched nothing, every fixture
    # trade looked like something the bot learned today, and in the
    # KNOWLEDGE world no example had any wallet history at all. The feature
    # family came back UNAVAILABLE on every row, which is exactly what a
    # store with no coverage looks like.
    dbe.execute(
        "UPDATE trades SET observed_ts=? WHERE chain=? AND wallet=? AND "
        "token=? AND ts=?",
        (int(at) + int(observed_after), CHAIN, wallet, token, int(at)),
        write=True)


def _readings(token, start, end, *, every=1800, price0=0.05, drift=0.0,
              liq0=40_000.0, liq_end=None):
    """A market series. `drift` is the fraction moved over the whole span."""
    span = max(1, int(end) - int(start))
    n = 0
    at = int(start)
    while at <= int(end):
        frac = (at - int(start)) / span
        price = price0 * (1.0 + drift * frac)
        liq = liq0 if liq_end is None else liq0 + (liq_end - liq0) * frac
        dbe.execute(
            "INSERT INTO token_performance_snapshots(chain,token,ts,"
            "price_usd,mcap_usd,liquidity_usd,volume24h,source) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (CHAIN, token, at, price, price * 10_000_000, liq, 25_000.0,
             "fixture"), write=True)
        at += every
        n += 1
    return n


def build(now=None, *, wallets=40, tokens=24, per_wallet=14):
    """A store with enough history for the dataset builder to have opinions.

    Sized so the population survives eligibility, maturity AND the combined
    split's purge with enough left to fit on -- which takes far more raw rows
    than it looks like it should, and discovering that late is how a phase
    ends with "insufficient data" and no way to tell whether that is the
    data or the code.
    """
    from autonomous import events as aev

    now = int(now or time.time())
    made = {"trades": 0, "readings": 0, "events": 0, "deployments": 0,
            "funding": 0}

    # Tokens: a launch, a market series, and a deployer.
    #
    # `launched` is kept because the first version paired wallets with tokens
    # by arithmetic alone, and half the events referenced a token that had
    # not launched yet. Their forward windows were genuinely empty, so the
    # outcomes came back UNAVAILABLE -- correct behaviour over an impossible
    # world, and it looked exactly like thin market coverage.
    launched = {}
    for t in range(tokens):
        token = addr("LT", t)
        # Spread over a fixed window whatever `tokens` is. The first
        # version was `now - (60 - t) * DAY`, which put every launch
        # past the sixtieth token in the FUTURE -- their market series
        # was empty, and the dataset looked like it had no price
        # history rather than like a fixture with a sign error.
        launch = now - (58 - (t % 50)) * DAY
        launched[t] = launch
        deployer = addr("LD", t % 6)
        repo.record_deployment = getattr(repo, "record_deployment", None)
        dbe.execute(
            "INSERT INTO deployments(chain,token,deployer,deployed_at,"
            "detected_at,source,kind,liq_usd,stage) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (CHAIN, token, deployer, launch, launch + 120, "fixture",
             "pool_created", 30_000.0 + 1000 * t, "CONFIRMED"), write=True)
        made["deployments"] += 1
        # Half the tokens rise, half fall -- so a classification target has
        # two classes rather than one, which is the difference between a
        # model and a constant.
        drift = 0.6 if t % 2 == 0 else -0.4
        liq_end = 60_000.0 if t % 3 else 8_000.0
        made["readings"] += _readings(
            token, launch, now, price0=0.05 + 0.001 * t, drift=drift,
            liq0=40_000.0, liq_end=liq_end)

    # Wallets: a trading history, and funding behind it.
    for w in range(wallets):
        wallet = addr("LW", w)
        funder = addr("LF", w % 7)
        at = now - (58 - (w % 50)) * DAY
        # Through the REAL writer, so the row gets the observation stamp a
        # live edge gets. Inserted directly it has none, which is correct
        # for a pre-.212 row and makes the whole funding axis UNKNOWN --
        # honest, and useless for exercising the path.
        repo.record_funding(CHAIN, {"src": funder, "dst": wallet,
                                    "sig": f"lfund{w}", "ts": at,
                                    "usd": 1500.0, "asset": "SOL",
                                    "amount": 10.0})
        dbe.execute(
            "UPDATE funding_edges SET first_observed=?, last_observed=? "
            "WHERE chain=? AND tx_hash=?",
            (at + 60, at + 60, CHAIN, f"lfund{w}"), write=True)
        made["funding"] += 1
        for k in range(per_wallet):
            token = addr("LT", (w + k) % tokens)
            ts = at + (k + 1) * 6 * 3600
            if ts >= now:
                break
            _trade(wallet, token, ts, usd=300.0 + 40 * k,
                   side="buy" if k % 4 else "sell",
                   price=0.05 + 0.001 * ((w + k) % tokens), tag=f"{w}")
            made["trades"] += 1

    # A handful of relationships between wallets that share a funder, drawn
    # the real way and stamped as observed back then -- otherwise the
    # coordination axis has nothing it may look at.
    from intel import relations as _rel

    for f in range(7):
        kids = [addr("LW", w) for w in range(wallets) if w % 7 == f][:4]
        for i in range(len(kids)):
            for j in range(i + 1, len(kids)):
                _rel.record(CHAIN, kids[i], kids[j], kind="shared_funder",
                            score=0.7, confidence="medium",
                            evidence={"funder": addr("LF", f)})
    dbe.execute("UPDATE wallet_relationships SET first_observed=?",
                (now - 57 * DAY,), write=True)

    # Observations: one per wallet trade moment, which is what the engine
    # would have produced watching the same feed.
    order = sorted(launched, key=lambda t: launched[t])

    def _live_token(ts):
        """A token that had already launched by `ts`, or None."""
        ready = [t for t in order if launched[t] <= ts - DAY]
        return ready[ts % len(ready)] if ready else None

    seq = 0
    for w in range(wallets):
        wallet = addr("LW", w)
        at = now - (58 - (w % 50)) * DAY
        for k in range(per_wallet):
            ts = at + (k + 1) * 6 * 3600
            if ts >= now - 8 * DAY:      # leave the longest horizon room
                break
            pick = _live_token(ts)
            if pick is None:
                continue
            token = addr("LT", pick)
            seq += 1
            got = aev.record(aev.normalise(
                chain=CHAIN,
                event_type="WHALE_BUY" if k % 3 else "POOL_CREATED",
                event_key=f"lfix:{w}:{k}", ts=ts, observed_at=ts + 45,
                wallet=wallet, token=token, deployer=addr("LD", w % 6),
                usd_value=300.0 + 40 * k, liquidity_usd=40_000.0,
                price_usd=0.05 + 0.001 * ((w + k) % tokens),
                market_cap_usd=500_000.0, source="fixture",
                confidence="high", priority=2.0) or {})
            made["events"] += 1 if got.get("id") else 0
    return made
