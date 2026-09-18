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

# Listed so the gap is visible, not integrated (see module docstring).
OPTIONAL = {
    "solanafm": {"env": ["SOLANAFM_API_KEY"],
                 "would_add": "a third Solana history index"},
    "goplus": {"env": ["GOPLUS_APP_KEY", "GOPLUS_APP_SECRET"],
               "would_add": "token security flags (honeypot, taxes, owner)"},
}


def helius_configured() -> bool:
    return bool((os.environ.get("HELIUS_API_KEY") or "").strip())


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
            why = ("HELIUS_API_KEY is not set" if name == "helius"
                   else f"{' or '.join(p.env)} is not set")
        elif name == "etherscan" and not etherscan.supports(chain):
            usable, why = False, "the free Etherscan plan does not serve this chain"
        elif name == "zerion" and not zerion.supports(chain):
            usable, why = False, "Zerion does not cover this chain"
        elif name == "solscan" and p.is_unsupported(solscan.PLAN_SCOPE):
            usable, why = False, ("this Solscan key's plan does not include "
                                  "the account endpoints")
        out.append({"provider": name, "rank": rank, "usable": usable,
                    "why": why})
    return out


def status() -> dict:
    """Provider state for /health and the coverage page. Env NAMES only."""
    rows = [{"provider": "helius", "configured": helius_configured(),
             "env": ["HELIUS_API_KEY"], "state": "ok" if helius_configured()
             else "unavailable"}]
    rows += [p.status() for p in PROVIDERS.values()]
    rows += [{"provider": k, "configured": False, "env": v["env"],
              "state": "unavailable", "integrated": False,
              "would_add": v["would_add"]} for k, v in OPTIONAL.items()]
    return {"providers": rows,
            "plan": {f"{c}:{k}": [f"{r}:{n}" for n, r in v]
                     for (c, k), v in PLAN.items()}}
