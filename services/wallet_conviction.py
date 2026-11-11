"""THE BALANCE READS BEHIND THE GOOD-WALLET FILTERS (owner, 2026-11-12).

    "I want you look their unrealised positions also, if they are in big
    losses ... secondly I want you to check the current balance of the
    wallet ... if there is no balance in the wallet, there is no conviction
    attached"

Two of the four filters (`wallet_quality.filter_concerns`) judge what a
wallet holds NOW: OPEN_LOSSES (its held bags against its realised profit)
and EMPTY_WALLET (its worth). The verdict reads only STORED facts, so this
pass keeps those facts fresh for the wallets they decide: every Solana Good
member, then every wallet good on its record but for a filter, whose stored
balance read is older than `REFRESH_S` -- members first, oldest read first,
`PER_PASS` a pass on the wallet-alpha clock.

ONE READ PER WALLET, the backfill's own (`wallet_backfill.snapshot_holdings`,
Helius DAS on the history ring, ~10 credits), with every token it left
unpriced asked of Jupiter (`fill_prices`, free) so a rugged bag is valued
near nothing instead of not at all. Stored where every reader reads it (the
portfolio entry, the `prices` rows the ledger values bags with, the wallet's
worth). Then the verdict is made due (`wallet_verdicts.expire`) and
re-judged at once, which runs the roster's `observe`: a member a filter now
holds is removed by `BY_FILTER_RULE`.

A FAILED READ DECIDES NOTHING. The verdict is not touched, so no wallet is
ever judged empty or underwater on a read that did not happen. Zerion is
never asked (its 300 calls a day are for investigations).
"""
from __future__ import annotations

import asyncio
import time

from data import engine
from data.models import norm_address

#: A balance read older than this is renewed: inside the ledger's own day
#: (`wallet_ledger.PRICE_USABLE`), so a member's held bags stay valued and
#: reconciled between reads.
REFRESH_S = 12 * 3600
#: Wallets read per pass (the wallet-alpha clock, ~10 minutes).
PER_PASS = 15
#: Reads that fail in a row before a pass stops (a key used up, a provider
#: down): the rest wait for the next pass rather than fail one by one.
STOP_AFTER_FAILS = 3
#: Never asked by this pass.
SKIP_PROVIDERS = ("zerion",)
#: The filters a balance read decides (the other two read the trades).
BALANCE_CONCERNS = ("OPEN_LOSSES", "EMPTY_WALLET")
#: Qualities that can be good on the record, before the vetoes.
_GOOD_RUNGS = ("CONSISTENT", "PROVEN", "EXCEPTIONAL")

_LAST: dict = {}


def _now() -> int:
    return int(time.time())


def _read_ages(chain: str, wallets: list) -> dict | None:
    """{wallet: age of its stored balance read in seconds, None = none};
    None when the cache would not answer."""
    from data import cache as _cache
    from data.models import key as cache_key
    keys = {w: cache_key(chain, w) for w in wallets}
    try:
        got = _cache.get_entries(chain, "backfill", "portfolio",
                                 list(keys.values()))
    except Exception as e:                                   # noqa: BLE001
        print("[conviction] read ages", type(e).__name__, str(e)[:90])
        return None
    return {w: (got.get(k) or {}).get("age") for w, k in keys.items()}


def would_be_good(v: dict) -> bool:
    """Good on its record if the filters' concerns were not there: the
    verdict a fresh balance read could change."""
    from services import wallet_roster as R
    keep = [c for c in R._list(v.get("concerns")) if c not in BALANCE_CONCERNS]
    return R.judge({**v, "concerns": keep})["state"] == R.GOOD


def due(limit: int = PER_PASS, now: int | None = None) -> dict:
    """{"wallets": [(chain, wallet), ...] to read now, "waiting": how many
    were due in all, "members": members among them}. Solana only."""
    from services import wallet_roster as R
    chain = "solana"
    members = [r["wallet"] for r in engine.query(
        "SELECT wallet FROM wallet_roster WHERE chain=?", (chain,)) or []]
    marks = ",".join("?" for _ in _GOOD_RUNGS)
    rows = engine.query(
        f"SELECT {R._VERDICT_COLS} FROM wallet_verdicts v WHERE v.chain=? "
        f"AND (v.trader_quality IN ({marks}) OR v.lifetime_quality IN "
        f"({marks})) AND NOT {R.ON_ROSTER_SQL} AND NOT {R.REMOVED_SQL}",
        (chain, *_GOOD_RUNGS, *_GOOD_RUNGS)) or []
    others = [r["wallet"] for r in rows if would_be_good(r)]
    pool = list(dict.fromkeys(members + others))
    ages = _read_ages(chain, pool)
    if ages is None:
        return {"wallets": [], "waiting": None, "members": None,
                "why": "the stored balance reads could not be read"}
    stale = [w for w in pool
             if ages.get(w) is None or ages[w] >= REFRESH_S]
    member_set = set(members)
    # Members first, then the oldest read (never read = oldest of all).
    stale.sort(key=lambda w: (w not in member_set,
                              -(ages.get(w) if ages.get(w) is not None
                                else 1 << 40)))
    return {"wallets": [(chain, w) for w in stale[:max(0, int(limit))]],
            "waiting": len(stale),
            "members": sum(1 for w in stale if w in member_set)}


def _rejudge(chain: str, wallet: str) -> dict:
    """The verdict made due and re-judged now (the roster's `observe` runs:
    a member a filter holds is removed by its rule)."""
    from data import wallet_verdicts as V
    from services import wallet_evaluator as WE
    V.expire(chain, [wallet])
    return WE.refresh_verdicts([(chain, wallet)], limit=1)


async def check(chain: str, wallet: str) -> dict:
    """One wallet: read what it holds now, then re-judge it. {"state": ok |
    unread, "why", "roster": {...}}. Never raises."""
    from services import wallet_backfill as WB
    addr = norm_address(chain, wallet)
    try:
        got = await WB.snapshot_holdings(chain, addr, priority=2,
                                         skip=SKIP_PROVIDERS,
                                         fill_prices=True)
    except Exception as e:                                   # noqa: BLE001
        return {"state": "unread", "why": f"{type(e).__name__}"}
    if got.get("state") != "ok":
        tried = [f"{t.get('provider')}: {t.get('state')}"
                 for t in got.get("tried") or []]
        return {"state": "unread",
                "why": "; ".join(tried) or "no provider answered"}
    try:
        out = await asyncio.to_thread(_rejudge, chain, addr)
    except Exception as e:                                   # noqa: BLE001
        return {"state": "read", "why": f"re-judge failed: "
                f"{type(e).__name__}", "worth_usd": got.get("worth_usd")}
    return {"state": "ok", "worth_usd": got.get("worth_usd"),
            "worth_kind": got.get("worth_kind"),
            "prices_filled": got.get("prices_filled"),
            "roster": (out or {}).get("roster") or {}}


async def pass_(limit: int = PER_PASS, now: int | None = None) -> dict:
    """Read the most overdue wallets, `limit` at most, one at a time;
    stop after `STOP_AFTER_FAILS` failed reads in a row."""
    t = int(now or _now())
    picked = await asyncio.to_thread(due, limit, t)
    out = {"at": t, "due": picked.get("waiting"),
           "members_due": picked.get("members"), "read": 0, "failed": 0,
           "removed": 0, "stopped": None, "last_why": picked.get("why")}
    fails = 0
    for chain, wallet in picked.get("wallets") or []:
        got = await check(chain, wallet)
        if got.get("state") == "ok":
            fails = 0
            out["read"] += 1
            out["removed"] += int((got.get("roster") or {}).get("REMOVED")
                                  or 0)
        else:
            fails += 1
            out["failed"] += 1
            out["last_why"] = got.get("why")
            if fails >= STOP_AFTER_FAILS:
                out["stopped"] = (f"{fails} reads failed in a row; the rest "
                                  "wait for the next pass")
                break
    _LAST.clear()
    _LAST.update(out)
    return out


def status() -> dict:
    """The last pass, for /health: counts and the last failure's words."""
    if not _LAST:
        return {"ran": False, "why": "not run yet in this process",
                "refresh_s": REFRESH_S, "per_pass": PER_PASS}
    return {"ran": True, **_LAST, "refresh_s": REFRESH_S,
            "per_pass": PER_PASS}
