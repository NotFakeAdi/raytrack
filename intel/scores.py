"""Judgements built from measurements, each carrying the arithmetic that made it.

Ten scores, computed independently. Independent is the requirement, not a
style: a wallet can be a bot AND profitable, a whale AND passive, a sniper AND
losing money. Collapsing them into one "quality" number is what produces the
two errors this file exists to avoid --

    high activity  =>  bad bot
    large balance  =>  whale

-- both of which are category mistakes rather than bad thresholds. Activity is
a measure of *how* a wallet operates; profitability is *how well*; size is *how
much*. They are three axes and a wallet has a position on each.

Every score returns a `Score` carrying:

    value       0-100, or None when there is not enough to judge
    confidence  low / medium / high, from SAMPLE SIZE, not from the value
    evidence    the specific measurements that moved it, so a reader can
                disagree with the reasoning rather than only with the number

**None is not zero.** A wallet with four trades has `smart_money = None`, not
0. One lucky trade must not produce a high score, and one unlucky trade must
not produce a damning one; `MIN_SAMPLES` is what enforces that, and it is
checked before any arithmetic rather than applied as a discount afterwards.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# The least evidence each judgement needs before it will produce a number at
# all. Below this the answer is None -- not a low score, which would read as a
# finding about the wallet rather than about our ignorance.
MIN_SAMPLES = {
    "bot": 30,            # transactions; rhythm needs a sample to be a rhythm
    "machine": 30,
    "smart_money": 8,     # CLOSED, PRICED positions
    "trader": 5,
    "whale": 1,           # a balance is one observation and needs no history
    "kol_like": 6,
    "sniper": 5,
    "arbitrage": 20,
    "market_maker": 40,
    "investor": 3,
}


@dataclass(slots=True)
class Score:
    name: str
    value: float | None = None
    confidence: str = "none"
    evidence: dict = field(default_factory=dict)
    reason: str = ""

    def as_dict(self) -> dict:
        return {"score": None if self.value is None else round(self.value, 1),
                "confidence": self.confidence, "reason": self.reason,
                "evidence": self.evidence}


def _confidence(n: int, need: int) -> str:
    if n < need:
        return "none"
    if n < need * 3:
        return "low"
    if n < need * 10:
        return "medium"
    return "high"


def _clamp(v: float) -> float:
    return max(0.0, min(100.0, v))


def _blank(name: str, have: int, need: int, what: str) -> Score:
    return Score(name=name, value=None, confidence="none",
                 reason=f"not enough evidence: {have} {what}, need {need}",
                 evidence={"have": have, "need": need})


# ------------------------------------------------------------------ bot ---

def bot(auto: dict) -> Score:
    """Is this executed by software?

    Built only from HOW it operates, never from how much. The four inputs are
    rhythm, repetition, same-block behaviour and whether it ever stops -- and
    a wallet scoring high on these is a program whether it makes four
    transactions a day or four hundred.

    Deliberately says nothing about whether that is good. Plenty of the most
    profitable wallets on any chain are bots.
    """
    n = auto.get("samples") or 0
    need = MIN_SAMPLES["bot"]
    if n < need:
        return _blank("bot", n, need, "transactions")

    ev, points = {}, 0.0
    reg = auto.get("regularity")
    if reg is not None:
        ev["regularity"] = round(reg, 3)
        points += 30 * reg
    rc = auto.get("repeat_contract_rate")
    if rc is not None:
        ev["repeat_contract_rate"] = round(rc, 1)
        points += 20 * min(1.0, rc / 90.0)
    sb = auto.get("same_block_rate")
    if sb is not None:
        ev["same_block_rate"] = round(sb, 1)
        points += 20 * min(1.0, sb / 30.0)
    cd = auto.get("calldata_similarity")
    if cd is not None:
        ev["calldata_similarity"] = round(cd, 1)
        points += 15 * min(1.0, cd / 90.0)
    if auto.get("round_the_clock"):
        ev["round_the_clock"] = True
        points += 15

    return Score("bot", _clamp(points), _confidence(n, need),
                 evidence=ev,
                 reason="rhythm, repetition and hours; not transaction volume")


def machine(auto: dict, tx_count: int | None, tx_count_exact: bool | None) -> Score:
    """Infrastructure rather than a participant: a bridge, a solver, a router.

    Distinct from `bot`. A bot is somebody's trading program and its trades are
    real positions; a machine is plumbing, and its "trades" are other people's.
    The tell is scale that no person or strategy accounts for -- the card that
    started this rule announced a bridge solver as a whale, and it had sent
    16.8 million transactions.

    Only claimed on an EXACT count. A saturated count is a floor, and a floor
    cannot support a claim about scale -- which is exactly why the Solana path
    cannot make this claim at all today.
    """
    if not tx_count_exact or tx_count is None:
        return Score("machine", None, "none",
                     reason="transaction count is a floor, not a total; "
                            "scale cannot be claimed from it",
                     evidence={"tx_count": tx_count, "exact": bool(tx_count_exact)})
    ev = {"tx_count": tx_count}
    points = 0.0
    if tx_count >= 1_000_000:
        points = 95
    elif tx_count >= 100_000:
        points = 80
    elif tx_count >= 50_000:
        points = 65
    elif tx_count >= 10_000:
        points = 35
    else:
        points = min(30.0, tx_count / 400.0)
    div = auto.get("contract_diversity")
    if div:
        ev["contract_diversity"] = div
        # Plumbing touches everything. A high-volume wallet that only ever
        # talks to one contract is more likely a single strategy than a router.
        if div > 50:
            points += 5
    return Score("machine", _clamp(points),
                 _confidence(int(tx_count), MIN_SAMPLES["machine"]),
                 evidence=ev, reason="scale of activity, on an exact count")


# ---------------------------------------------------------- performance ---

def smart_money(trade: dict, exit_q: dict, entry_q: dict) -> Score:
    """Does this wallet actually make money, repeatably?

    Sample size first and hardest. One lucky trade must not create a high
    score, so a wallet under MIN_SAMPLES closed-and-priced positions gets None
    -- and None means "we cannot say", not "no".

    Consistency is weighted alongside the raw return for the same reason: a
    single 40x among nineteen losses is not skill, and a mean would call it
    one.
    """
    graded = trade.get("graded_positions") or 0
    need = MIN_SAMPLES["smart_money"]
    if graded < need:
        return _blank("smart_money", graded, need, "closed priced positions")

    ev, points = {"graded_positions": graded}, 0.0

    wr = trade.get("win_rate")
    if wr is not None:
        ev["win_rate"] = round(wr, 1)
        # 50% is par, not good. Everything below it earns nothing.
        points += 35 * _clamp((wr - 50) * 2) / 100

    avg_win = exit_q.get("avg_return_pct")
    avg_loss = exit_q.get("avg_loss_pct")
    if avg_win is not None and avg_loss:
        # Risk-adjusted: winners against losers. A wallet that wins small and
        # loses big has a good win rate and a bad expectancy.
        ratio = avg_win / abs(avg_loss)
        ev["win_loss_ratio"] = round(ratio, 2)
        points += 25 * min(1.0, ratio / 3.0)
    elif avg_win is not None:
        ev["avg_return_pct"] = round(avg_win, 1)
        points += 15 * min(1.0, avg_win / 100.0)

    realised = trade.get("realised_usd")
    if realised is not None:
        ev["realised_usd"] = round(realised)
        if realised > 0:
            points += 20 * min(1.0, realised / 100_000.0)

    early = entry_q.get("first_10m_rate")
    if early is not None:
        ev["first_10m_rate"] = round(early, 1)
        points += 20 * min(1.0, early / 50.0)

    return Score("smart_money", _clamp(points), _confidence(graded, need),
                 evidence=ev,
                 reason="win rate, win/loss ratio, realised P&L and entry timing")


def trader(trade: dict, act: dict) -> Score:
    """Does this wallet trade actively and deliberately? Says nothing about
    whether it wins -- that is smart_money's job, and merging them would make a
    busy loser indistinguishable from a patient winner."""
    n = trade.get("trade_count") or 0
    need = MIN_SAMPLES["trader"]
    if n < need:
        return _blank("trader", n, need, "trades")
    ev = {"trades": n, "unique_tokens": trade.get("unique_tokens")}
    points = 30 * min(1.0, n / 50.0)
    points += 25 * min(1.0, (trade.get("unique_tokens") or 0) / 20.0)
    points += 20 * min(1.0, (trade.get("unique_venues") or 0) / 4.0)
    if act.get("active_days"):
        ev["active_days"] = act["active_days"]
        points += 25 * min(1.0, act["active_days"] / 60.0)
    return Score("trader", _clamp(points), _confidence(n, need),
                 evidence=ev, reason="volume, breadth and persistence")


def whale(worth_usd: float | None, worth_kind: str | None,
          whale_usd: float = 100_000) -> Score:
    """Size, and only size.

    A separate dimension from everything else in this file, and it is the
    second of the two category mistakes the brief names. A whale is not
    necessarily smart, not necessarily a bot, and not necessarily active.

    Scored only from money the data can stand behind. `worth_kind` of
    "unknown" gets None -- the badge rule this codebase already enforces, one
    layer down: if a claim is about money, the money must be showable.
    """
    if worth_usd is None or worth_kind in (None, "unknown"):
        return Score("whale", None, "none",
                     reason="worth could not be read; size is not claimed",
                     evidence={"worth_kind": worth_kind})
    ev = {"worth_usd": round(worth_usd), "basis": worth_kind}
    ratio = worth_usd / float(whale_usd)
    points = 100 * min(1.0, ratio / 5.0) if ratio >= 1 else 60 * ratio
    # A floor is a real basis for the judgement -- a wallet definitely holding
    # $250k is large whatever the index says about the rest -- but it is a
    # weaker reading than an exact one, and the confidence says so.
    conf = "high" if worth_kind == "exact" else "medium"
    return Score("whale", _clamp(points), conf, evidence=ev,
                 reason="holdings, independent of behaviour")


# -------------------------------------------------------------- styles ----

def sniper(entry_q: dict) -> Score:
    """Consistently in within minutes of a token's first trade."""
    n = entry_q.get("timed_samples") or 0
    need = MIN_SAMPLES["sniper"]
    if n < need:
        return _blank("sniper", n, need, "entries with a known launch time")
    rate = entry_q.get("first_10m_rate") or 0.0
    ev = {"first_10m_rate": round(rate, 1), "samples": n}
    return Score("sniper", _clamp(rate * 1.4), _confidence(n, need),
                 evidence=ev, reason="share of entries inside ten minutes")


def arbitrage(auto: dict, trade: dict) -> Score:
    """In and out fast, repeatedly, across venues."""
    n = auto.get("samples") or 0
    need = MIN_SAMPLES["arbitrage"]
    if n < need:
        return _blank("arbitrage", n, need, "transactions")
    ev, points = {}, 0.0
    sb = auto.get("same_block_rate")
    if sb is not None:
        ev["same_block_rate"] = round(sb, 1)
        points += 45 * min(1.0, sb / 40.0)
    hold = trade.get("median_hold_seconds")
    if hold is not None:
        ev["median_hold_seconds"] = hold
        if hold < 120:
            points += 35
        elif hold < 900:
            points += 20
    venues = trade.get("unique_venues") or 0
    if venues >= 2:
        ev["unique_venues"] = venues
        points += 20 * min(1.0, venues / 4.0)
    return Score("arbitrage", _clamp(points), _confidence(n, need),
                 evidence=ev, reason="same-block execution and very short holds")


def market_maker(trade: dict, auto: dict) -> Score:
    """Quoting both sides, continuously.

    Balance is the test, not volume. CLAUDE.md records the version of this that
    was wrong: a transaction count alone called an ordinary very active trader
    a market maker, because counting signatures cannot say which direction any
    of them went. So the score is built on the buy/sell RATIO first.
    """
    n = trade.get("trade_count") or 0
    need = MIN_SAMPLES["market_maker"]
    if n < need:
        return _blank("market_maker", n, need, "trades")
    buys, sells = trade.get("buys") or 0, trade.get("sells") or 0
    if not buys or not sells:
        return Score("market_maker", 0.0, "low",
                     reason="one-directional flow is not making a market",
                     evidence={"buys": buys, "sells": sells})
    balance = min(buys, sells) / max(buys, sells)
    ev = {"buys": buys, "sells": sells, "balance": round(balance, 2)}
    points = 60 * balance
    if auto.get("regularity") is not None:
        ev["regularity"] = round(auto["regularity"], 3)
        points += 20 * auto["regularity"]
    if (trade.get("unique_tokens") or 0) <= 5:
        ev["concentrated"] = True
        points += 20          # a desk quotes a few books, not forty
    return Score("market_maker", _clamp(points), _confidence(n, need),
                 evidence=ev, reason="two-sided balance, rhythm and concentration")


def investor(trade: dict, exit_q: dict) -> Score:
    """Buys and holds. The opposite end of the axis from arbitrage."""
    n = trade.get("trade_count") or 0
    need = MIN_SAMPLES["investor"]
    if n < need:
        return _blank("investor", n, need, "trades")
    ev, points = {}, 0.0
    hold = trade.get("median_hold_seconds")
    if hold is not None:
        ev["median_hold_days"] = round(hold / 86400, 1)
        points += 50 * min(1.0, hold / (30 * 86400))
    buys, sells = trade.get("buys") or 0, trade.get("sells") or 0
    if buys:
        ratio = 1.0 - min(1.0, sells / buys)
        ev["sell_pressure"] = round(1 - ratio, 2)
        points += 30 * ratio
    if (trade.get("unique_tokens") or 0) <= 10:
        points += 20
    return Score("investor", _clamp(points), _confidence(n, need),
                 evidence=ev, reason="holding time and low turnover")


def kol_like(entry_q: dict, trade: dict, exit_q: dict) -> Score:
    """Behaviour that LOOKS like a wallet others follow.

    Named `kol_like` and never `kol`, deliberately and permanently. Nothing in
    chain data identifies a person: a wallet that is early and right repeatedly
    may be an influential trader, a fund, an insider, or a bot with good
    information. Calling it a person's account would be an identification this
    evidence cannot support, and this bot does not make identifications.

    So the score measures the pattern -- repeatedly early, repeatedly right --
    and the name says that is all it measures.
    """
    n = entry_q.get("timed_samples") or 0
    need = MIN_SAMPLES["kol_like"]
    if n < need:
        return _blank("kol_like", n, need, "timed entries")
    ev, points = {"timed_entries": n}, 0.0
    early = entry_q.get("first_10m_rate")
    if early is not None:
        ev["first_10m_rate"] = round(early, 1)
        points += 40 * min(1.0, early / 40.0)
    wr = trade.get("win_rate")
    if wr is not None:
        ev["win_rate"] = round(wr, 1)
        points += 35 * _clamp((wr - 50) * 2) / 100
    ret = exit_q.get("median_return_pct")
    if ret is not None:
        ev["median_return_pct"] = round(ret, 1)
        points += 25 * min(1.0, max(0.0, ret) / 100.0)
    return Score("kol_like", _clamp(points), _confidence(n, need),
                 evidence=ev,
                 reason="repeatedly early and repeatedly right — a behaviour "
                        "pattern, not an identity")


def all_scores(*, activity_f: dict, trading_f: dict, entry_f: dict,
               exit_f: dict, automation_f: dict,
               worth_usd: float | None = None,
               worth_kind: str | None = None,
               tx_count: int | None = None,
               tx_count_exact: bool | None = None) -> dict:
    """Every score, independently. Order carries no meaning."""
    return {s.name: s.as_dict() for s in (
        bot(automation_f),
        machine(automation_f, tx_count, tx_count_exact),
        smart_money(trading_f, exit_f, entry_f),
        trader(trading_f, activity_f),
        whale(worth_usd, worth_kind),
        kol_like(entry_f, trading_f, exit_f),
        sniper(entry_f),
        arbitrage(automation_f, trading_f),
        market_maker(trading_f, automation_f),
        investor(trading_f, exit_f),
    )}
