"""Who answers what, on which chain: PRIMARY, then SECONDARY, then FALLBACK.

The order is by cost first and quality second, because the free tiers are
quotas and the cheapest adequate answer is the one that leaves room for the
next investigation:

* Solana history is Helius (the key the webhook already runs on, and the
  parser `flows.read` already trusts), valued with the hourly SOL price.
  Solscan is the second index -- when its key's plan includes the account
  endpoints, which the v35 key's does not -- and Zerion the third: priced
  and classified, but 300 calls a day.
* Ethereum and Robinhood history is Etherscan V2 (free on both, 100k/day),
  paired into trades by `evm_pairing` and valued the same way. Zerion second.
* Base and BNB are the chains the free Etherscan plan refuses, so Zerion is
  their primary and Alchemy's transfers their fallback -- which answer only
  once the network is enabled on the Alchemy app.
* Holdings: Helius on Solana (priced DAS, one call), Alchemy on EVM (one
  call, priced), Zerion behind both.

SolanaFM and GoPlus are listed and not integrated: no key was available in
v35, and a client nobody can run is a client nobody has tested. They report
UNAVAILABLE with the env var that would change that.
"""
from __future__ import annotations

import os

from . import alchemy, coingecko, etherscan, solscan, zerion

PRIMARY, SECONDARY, FALLBACK = "PRIMARY", "SECONDARY", "FALLBACK"
EVM = ("ethereum", "base", "bnb", "robinhood")

PLAN: dict[tuple[str, str], list[tuple[str, str]]] = {
    ("solana", "history"): [("helius", PRIMARY), ("solscan", SECONDARY),
                             ("zerion", FALLBACK)],
    ("ethereum", "history"): [("etherscan", PRIMARY), ("zerion", SECONDARY),
                              ("alchemy", FALLBACK)],
    ("robinhood", "history"): [("etherscan", PRIMARY), ("zerion", SECONDARY)],
    ("base", "history"): [("zerion", PRIMARY), ("alchemy", FALLBACK)],
    ("bnb", "history"): [("zerion", PRIMARY), ("alchemy", FALLBACK)],
    ("solana", "holdings"): [("helius", PRIMARY), ("solscan", SECONDARY),
                             ("alchemy", FALLBACK), ("zerion", FALLBACK)],
    **{(c, "holdings"): [("alchemy", PRIMARY), ("zerion", SECONDARY)]
       for c in EVM},
    **{(c, "price_history"): [("alchemy", PRIMARY), ("coingecko", FALLBACK)]
       for c in ("solana",) + EVM},
    ("ethereum", "deployer"): [("etherscan", SECONDARY)],
    ("robinhood", "deployer"): [("etherscan", SECONDARY)],
}

PROVIDERS = {"zerion": zerion.PROVIDER, "alchemy": alchemy.PROVIDER,
             "coingecko": coingecko.PROVIDER, "etherscan": etherscan.PROVIDER,
             "solscan": solscan.PROVIDER}

# THE ONES THAT NEED NO KEY, and which this bot spends most of its calls on.
#
# `PROVIDERS` above holds the keyed clients, and the Providers page listed
# only those -- so the page an operator opens to ask "what is this bot
# asking for, and what is refusing it" showed eight entries, five of them
# with no traffic at all, and omitted every index actually being hit.
# Measured against `api_usage` on a live store: the recorded sources were
# dexscreener, geckoterminal, jupiter, blockscout, helius and telegram, and
# four of those six were not on the page.
#
# They have no quota object and no key, so they are reported with what IS
# known about them -- their own cooldown state where they keep one, and
# their usage row -- rather than left out because they do not fit the
# shape. A provider the page cannot show is a provider nobody can see
# failing.
KEYLESS = {
    "dexscreener": {"what": "markets, pools and pair creation times",
                    "health": "audit.market:dex_health"},
    "jupiter": {"what": "Solana prices, holder counts and launchpad data"},
    "geckoterminal": {"what": "markets on every chain, behind DexScreener"},
    "blockscout": {"what": "Base contract and creation lookups"},
    "telegram": {"what": "sending every card"},
}

# Listed so the gap is visible, not integrated (see module docstring).
OPTIONAL = {
    "solanafm": {"env": ["SOLANAFM_API_KEY"],
                 "would_add": "a third Solana history index"},
    "goplus": {"env": ["GOPLUS_APP_KEY", "GOPLUS_APP_SECRET"],
               "would_add": "token security flags (honeypot, taxes, owner)"},
}


def helius_configured() -> bool:
    """Can a Solana history read run? Either key will do: history reads
    prefer HELIUS_BACKFILL_API_KEY and fall back to the webhook's key."""
    return bool((os.environ.get("HELIUS_API_KEY") or "").strip()
                or (os.environ.get("HELIUS_BACKFILL_API_KEY") or "").strip())


def configured(name: str) -> bool:
    if name == "helius":
        return helius_configured()
    p = PROVIDERS.get(name)
    return bool(p and p.configured)


def plan(chain: str, kind: str) -> list[dict]:
    """The providers that could answer, in order, with whether each can now."""
    out = []
    for name, rank in PLAN.get((chain, kind), []):
        p = PROVIDERS.get(name)
        usable = configured(name)
        why = None
        if not usable:
            why = ("neither HELIUS_BACKFILL_API_KEY nor HELIUS_API_KEY is set"
                   if name == "helius"
                   else f"{' or '.join(p.env)} is not set")
        elif name == "etherscan" and not etherscan.supports(chain):
            usable, why = False, "the free Etherscan plan does not serve this chain"
        elif name == "zerion" and not zerion.supports(chain):
            usable, why = False, "Zerion does not cover this chain"
        elif name == "solscan" and p.is_unsupported(solscan.PLAN_SCOPE):
            usable, why = False, ("this Solscan key's plan does not include "
                                  "the account endpoints")
        # THE SIBLING THE THREE ABOVE HAD. Alchemy's history is the RPC's
        # asset transfers, which answer only on a network ticked in the
        # Alchemy app (eth-mainnet alone when measured); `alchemy.transfers`
        # caches that refusal as `rpc:{net}` for a day. Unread here, the plan
        # called Alchemy usable for Base and BNB history, the backfill spent
        # a call to relearn the refusal, and the chain capability map read
        # "configured" off a provider that cannot answer. Holdings and prices
        # are other Alchemy APIs and are not gated by the RPC network.
        elif (name == "alchemy" and kind == "history"
              and p.is_unsupported(f"rpc:{alchemy.NETWORKS.get(chain)}")):
            usable, why = False, (f"{alchemy.NETWORKS.get(chain)} is not "
                                  f"enabled for this Alchemy app")
        out.append({"provider": name, "rank": rank, "usable": usable,
                    "why": why})
    return out


def status() -> dict:
    """Provider state for /health and the coverage page. Env NAMES only."""
    # HELIUS REPORTS WHAT IT HAS SPENT, like every other row here.
    #
    # It is not a `core.Provider` -- it predates that class and has its own
    # client -- so its row was three static keys and no numbers at all, on
    # the page whose columns are calls, quota and remaining. The one
    # provider this bot genuinely meters was the one with nothing in those
    # columns, while `usage.py` has been counting its credits all along.
    dedicated = bool((os.environ.get("HELIUS_BACKFILL_API_KEY") or "").strip())
    # The pool is named like every other provider's (`Provider.status`):
    # the owner set HELIUS_API_KEYS and the Providers page still listed the
    # two single keys only. A NAME and a COUNT, never a value.
    try:
        from audit import helius_quota as _hq
        pool = len(_hq.pool_values())
        pool_env = _hq.POOL_ENV
    except Exception:                                        # noqa: BLE001
        pool, pool_env = 0, "HELIUS_API_KEYS"
    named = sum(1 for n in ("HELIUS_API_KEY", "HELIUS_BACKFILL_API_KEY")
                if (os.environ.get(n) or "").strip())
    helius = {"provider": "helius", "configured": helius_configured(),
              "env": ["HELIUS_API_KEY", "HELIUS_BACKFILL_API_KEY"]
              + ([pool_env] if pool else []),
              "keys": named + pool,
              # Which key history reads spend -- a NAME, never a value. The
              # numbers below are the webhook key's month only; history calls
              # on their own key are metered as `helius_backfill`.
              "history_key": ("HELIUS_BACKFILL_API_KEY" if dedicated
                              else "HELIUS_API_KEY (shared with the webhook)"),
              "state": "ok" if helius_configured() else "unavailable"}
    try:
        import usage as _usage
        m = _usage.month()
        helius.update({
            "calls": m.get("calls"),
            "credits": m.get("credits"),
            "day_budget": _usage.PLAN or None,
            # The SAME word the quota'd providers use, so the column means
            # one thing down the page.
            "remaining": (max(0, _usage.PLAN - int(m.get("credits") or 0))
                          if _usage.PLAN else None),
            "share_pct": round(_usage.share(), 1) if _usage.PLAN else None,
            # And what the number IS. It is a tally this process kept, not
            # a reading from Helius's dashboard, and the two are known to
            # differ -- `usage.calibration()` exists because of it.
            "counted_by": "this bot's own tally, not Helius's dashboard",
        })
    except Exception:                                        # noqa: BLE001
        pass
    rows = [helius]
    rows += [p.status() for p in PROVIDERS.values()]
    # The keyless indexes, which are most of what this bot actually asks
    # for. No key means no quota object, so there is nothing to report but
    # what is true: they are configured because they need nothing, and
    # their traffic is in the usage table like everything else.
    for name, meta in KEYLESS.items():
        row = {"provider": name, "configured": True, "env": [],
               "state": "ok", "keyless": True, "what": meta["what"]}
        if name == "dexscreener":
            try:
                from audit import market as _market
                h = _market.dex_health()
                if h.get("cooling_for"):
                    row["state"] = "cooling"
                    row["cooling_for"] = h["cooling_for"]
                row["cooldowns_entered"] = h.get("cooldowns_entered")
            except Exception:                                # noqa: BLE001
                pass
        rows.append(row)
    rows += [{"provider": k, "configured": False, "env": v["env"],
              "state": "unavailable", "integrated": False,
              "would_add": v["would_add"]} for k, v in OPTIONAL.items()]
    return {"providers": rows,
            # The page renders this under the table and it was never sent,
            # so the footnote on the one panel that needs a caveat --
            # quotas counted in this process, not read back from the
            # provider -- rendered empty.
            "note": ("Configured and quota are read in THIS process: the "
                     "counts are what this bot has spent since it started, "
                     "not a reading from each provider's own dashboard. "
                     "Nothing here calls a provider."),
            "plan": {f"{c}:{k}": [f"{r}:{n}" for n, r in v]
                     for (c, k), v in PLAN.items()}}
