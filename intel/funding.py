"""Who paid for whom, and what that is and is not evidence of.

A funding edge is a fact: this address sent that address its first money, in
this transaction, at this time. Recording it is easy and the graph is cheap.

What it MEANS is where this gets dangerous, and the danger has one shape:
**most funding runs through exchanges, and an exchange funds millions of
unrelated people.** Two wallets funded by Binance's hot wallet have precisely
nothing to do with each other, and a "shared funder" relationship between them
is not weak evidence — it is no evidence, and presenting it as a weak signal is
worse than not computing it, because a reader treats a low score as a small
amount of something rather than as nothing at all.

So exchange and bridge funders are marked, and `relations.py` refuses to build
a relationship from one. Everything here carries `confidence` for the same
reason: a direct native transfer is high, an inference from timing is low, and
the difference has to survive into storage or it will be lost by whoever reads
it next.
"""
from __future__ import annotations

import time

from data import engine
from data.models import norm_address

# Addresses that fund at scale and therefore prove nothing about a pair.
#
# Deliberately a small, curated list rather than a heuristic. The heuristic
# version -- "a funder with more than N children is an exchange" -- is
# tempting and wrong in the direction that matters: a bot fleet's deployer
# also has hundreds of children, and that IS the signal, so the heuristic
# would suppress exactly the relationships worth finding.
#
# Anything not listed is treated as an ordinary wallet, and `fan_out` is
# recorded so a reviewer can spot a funder that should be added here.
KNOWN_EXCHANGES = {
    "ethereum": {
        "0x28c6c06298d514db089934071355e5743bf21d60",   # Binance 14
        "0x21a31ee1afc51d94c2efccaa2092ad1028285549",   # Binance 15
        "0xdfd5293d8e347dfe59e90efd55b2956a1343963d",   # Binance 16
        "0x56eddb7aa87536c09ccc2793473599fd21a8b17f",   # Binance 17
        "0x9696f59e4d72e237be84ffd425dcad154bf96976",   # Binance 18
        "0x4976a4a02f38326660d17bf34b431dc6e2eb2327",   # Binance 20
        "0xd551234ae421e3bcba99a0da6d736074f22192ff",   # Binance 2
        "0x46340b20830761efd32832a74d7169b29feb9758",   # Crypto.com
        "0xa9d1e08c7793af67e9d92fe308d5697fb81d3e43",   # Coinbase 10
        "0x71660c4005ba85c37ccec55d0c4493e66fe775d3",   # Coinbase 1
        "0x503828976d22510aad0201ac7ec88293211d23da",   # Coinbase 2
    },
    "base": {
        "0x4200000000000000000000000000000000000010",   # Base bridge
    },
    "bnb": set(),
    "robinhood": set(),
    "solana": {
        "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9",  # Binance
        "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM",  # Coinbase
    },
}


def is_exchange(chain: str, address: str) -> bool:
    return (address or "").lower() in {a.lower()
                                       for a in KNOWN_EXCHANGES.get(chain, set())}


# Every address below goes through `norm_address`, which folds EVM and leaves
# Solana alone. This module used to lower-case unconditionally -- correct on
# four chains and corrupting on the fifth, since base58 is case-sensitive and
# `9WzDXwBb...` and `9wzdxwbb...` are different wallets. It had no caller, so
# nothing had been stored wrong yet; the webhook writer added in v33 is the
# first, and it stores the real spelling. A reader that folded it would have
# found nothing and reported "no funding recorded", which reads as a fact
# about the wallet rather than about the query.


def record_edge(chain: str, src: str, dst: str, *, asset: str | None = None,
                amount: float | None = None, usd: float | None = None,
                tx_hash: str | None = None, ts: int | None = None,
                confidence: str = "high") -> None:
    """One funding hop. Idempotent on (chain, src, dst, tx)."""
    src, dst = norm_address(chain, src), norm_address(chain, dst)
    if not src or not dst or src == dst:
        return
    engine.execute(
        "INSERT INTO funding_edges(chain,src,dst,asset,amount,usd,tx_hash,ts,"
        "confidence,is_exchange) VALUES(?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT (chain,src,dst,tx_hash) DO NOTHING",
        (chain, src, dst, asset, amount, usd,
         tx_hash or "", int(ts or time.time()), confidence,
         1 if is_exchange(chain, src) else 0), write=True)


def funders_of(chain: str, wallet: str, limit: int = 20) -> list[dict]:
    """Who paid this wallet, newest first."""
    return engine.query(
        "SELECT src, asset, amount, usd, tx_hash, ts, confidence, is_exchange "
        "FROM funding_edges WHERE chain=? AND dst=? ORDER BY ts DESC LIMIT ?",
        (chain, norm_address(chain, wallet), limit))


def funded_by(chain: str, wallet: str, limit: int = 200) -> list[dict]:
    """Who this wallet paid."""
    return engine.query(
        "SELECT dst, asset, amount, usd, tx_hash, ts, confidence "
        "FROM funding_edges WHERE chain=? AND src=? ORDER BY ts DESC LIMIT ?",
        (chain, norm_address(chain, wallet), limit))


def first_funder(chain: str, wallet: str) -> dict | None:
    """The earliest funder, which is the one that means something.

    A wallet's FIRST money is the interesting hop: it is who created the wallet
    in any practical sense. Later transfers in are ordinary trading.
    """
    return engine.one(
        "SELECT src, usd, ts, confidence, is_exchange FROM funding_edges "
        "WHERE chain=? AND dst=? ORDER BY ts ASC LIMIT 1",
        (chain, norm_address(chain, wallet)))


def fan_out(chain: str, funder: str) -> int:
    """How many distinct wallets this address has funded.

    Recorded on every relationship built from a shared funder, because it is
    the number that decides whether the relationship means anything: a funder
    with four children says a lot about those four, and one with four thousand
    says nothing about any of them.
    """
    return int(engine.scalar(
        "SELECT COUNT(DISTINCT dst) AS n FROM funding_edges WHERE chain=? "
        "AND src=?", (chain, norm_address(chain, funder)), default=0) or 0)


def chain_to_root(chain: str, wallet: str, max_hops: int = 4) -> list[dict]:
    """Follow the funding backwards to where the money came from.

    Bounded, and it stops at an exchange because that is the end of what chain
    data can tell you -- past a custodial wallet the trail continues off-chain
    and anything further would be invention.

    Cycles are possible (wallets fund each other) and are broken by tracking
    what has been visited, not by trusting the hop limit alone.
    """
    seen = {norm_address(chain, wallet)}
    out: list[dict] = []
    cur = norm_address(chain, wallet)
    for _ in range(max_hops):
        row = first_funder(chain, cur)
        if not row or not row.get("src"):
            break
        src = norm_address(chain, row["src"])
        out.append({"from": src, "to": cur, "usd": row.get("usd"),
                    "ts": row.get("ts"),
                    "is_exchange": bool(row.get("is_exchange")),
                    "confidence": row.get("confidence") or "high"})
        if row.get("is_exchange") or src in seen:
            break
        seen.add(src)
        cur = src
    return out


def common_funders(chain: str, wallets: list[str]) -> list[dict]:
    """Funders shared by two or more of these wallets, exchanges excluded.

    The exclusion happens in SQL rather than afterwards so a caller cannot
    forget it. An exchange in this result is not a weak signal to be scored
    down -- it is noise that would drown the real ones.
    """
    addrs = [norm_address(chain, w) for w in (wallets or []) if w]
    if len(addrs) < 2:
        return []
    marks = ",".join("?" * len(addrs))
    return engine.query(
        f"SELECT src, COUNT(DISTINCT dst) AS n FROM funding_edges "
        f"WHERE chain=? AND dst IN ({marks}) AND is_exchange=0 "
        f"GROUP BY src HAVING COUNT(DISTINCT dst) > 1 ORDER BY n DESC",
        (chain, *addrs))


def siblings(chain: str, wallet: str, limit: int = 50) -> list[dict]:
    """Other wallets funded by this wallet's first funder.

    The rawest relationship signal there is, and the one most in need of its
    caveat: it is only meaningful when the funder is small. `fan_out` comes
    back with it so the caller can decide, and relations.py does decide.
    """
    root = first_funder(chain, wallet)
    if not root or not root.get("src") or root.get("is_exchange"):
        return []
    src = root["src"]
    rows = engine.query(
        "SELECT DISTINCT dst FROM funding_edges WHERE chain=? AND src=? "
        "AND dst<>? LIMIT ?", (chain, src, norm_address(chain, wallet), limit))
    n = fan_out(chain, src)
    return [{"wallet": r["dst"], "funder": src, "funder_fan_out": n}
            for r in rows]
