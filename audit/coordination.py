"""Bundle-like activity and funding clusters among a scan's holders.

EXPERIMENTAL / HEURISTIC, and every output says so. Pure: it reads the
holder rows a scan already built and fetches nothing.

What this will and will not claim:

* VERIFIED BUNDLE needs proof that transactions were submitted as one bundle
  (a block-engine bundle id). Nothing here reads such a source, so the
  verified count is always 0 with the reason attached -- never "no bundles".
* BUNDLE-LIKE: several wallets entered in the same slot window AND at least
  two of them share a funder that is not a known service. A strong on-chain
  pattern, not proof.
* COORDINATED ACTIVITY: several wallets in the same slot window with no
  shared funder. On a busy launch unrelated buyers collide in one slot, so
  this is the weakest statement and is labelled as such.
* A FUNDING CLUSTER is two or more holders funded by the same non-service
  address. One token is one observation, so a cluster found here is at most
  a POSSIBLE CLUSTER; repetition across launches is what would make it
  stronger, and that is not tracked from one scan.

A known service (audit/known_services.py) never forms a cluster or a shared
funder: thousands of unrelated people are "funded by Binance".
"""
from __future__ import annotations

from audit.classify import DEFAULTS
from audit.known_services import is_service

STATUS = "EXPERIMENTAL / HEURISTIC"
DISCLAIMER = ("Heuristic and under test. A same-slot entry with a shared funder "
              "is a pattern, not proof of a bundle, and nothing here says who "
              "controls a wallet.")
VERIFIED_WHY = ("no bundle-proof source (block-engine bundle ids) is read, so "
                "nothing is marked verified")


def _cost(h: dict):
    c = (h.get("pnl") or {}).get("costUsd")
    return float(c) if c else None


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def summarize(holders: list[dict], chain: str = "solana",
              params: dict | None = None, deployer: str | None = None) -> dict:
    """Groups and clusters, most significant first. See the module docstring."""
    if chain != "solana":
        return {"measured": False, "status": STATUS,
                "why": "slot-based checks need Solana slots; this chain has none"}
    p = {**DEFAULTS, **(params or {})}
    win = max(int(p["bundleSlotWindow"]), 1)
    min_group = int(p["bundleMinGroup"])

    buckets: dict[int, list[dict]] = {}
    for h in holders or []:
        if h.get("entrySlot"):
            buckets.setdefault(int(h["entrySlot"]) // win, []).append(h)

    groups = []
    for g in buckets.values():
        if len(g) < min_group:
            continue
        funders = [h["funder"] for h in g
                   if h.get("funder") and not is_service(chain, h["funder"])]
        shared = sorted({f for f in funders if funders.count(f) > 1})
        slots = sorted({int(h["entrySlot"]) for h in g})
        costs = [c for c in (_cost(h) for h in g) if c]
        held = [float(h["positionUsd"]) for h in g if h.get("positionUsd")]
        pcts = [p for p in (_num(h.get("pct")) for h in g) if p is not None]
        kind = "BUNDLE-LIKE" if shared else "COORDINATED ACTIVITY"
        evidence = [f"{len(g)} wallets entered within {win} slot"
                    f"{'' if win == 1 else 's'}"
                    + (" (the same slot)" if len(slots) == 1 else "")]
        if shared:
            evidence.append(f"{len(shared)} shared funder"
                            f"{'' if len(shared) == 1 else 's'} among them")
        else:
            evidence.append("no shared funder, so unrelated buyers colliding "
                            "in a busy slot is possible")
        groups.append({
            "kind": kind, "wallets": [h["owner"] for h in g], "slots": slots,
            "same_slot": len(slots) == 1,
            "entry_ts": min((h.get("entryTs") or 0) for h in g) or None,
            "capital_usd": round(sum(costs)) if costs else None,
            "capital_known": len(costs),
            "holding_usd": round(sum(held)) if held else None,
            "pct": round(sum(pcts), 3) if pcts else None,
            "pct_known": len(pcts),
            "members": [{"wallet": h["owner"], "pct": _num(h.get("pct")),
                         "usd": _num(h.get("positionUsd")),
                         "sol": _num(h.get("fundedSol")), "rank": h.get("rank")}
                        for h in g],
            "shared_funders": shared, "evidence": evidence,
        })
    groups.sort(key=lambda x: (x["kind"] != "BUNDLE-LIKE", -len(x["wallets"])))

    by_funder: dict[str, list[dict]] = {}
    excluded: set[str] = set()
    for h in holders or []:
        f = h.get("funder")
        if not f:
            continue
        if is_service(chain, f):
            excluded.add(f)
            continue
        by_funder.setdefault(f, []).append(h)
    in_group = {w for g in groups for w in g["wallets"]}
    by_owner = {h.get("owner"): h for h in holders or []}
    clusters = []
    for funder, members in by_funder.items():
        if len(members) < 2:
            continue
        wallets = [h["owner"] for h in members]
        synced = sum(1 for w in wallets if w in in_group)
        costs = [c for c in (_cost(h) for h in members) if c]
        # The cluster's share of the supply and the funding source's own
        # footprint (.184, asked for with a screenshot of the cluster card:
        # "add cluster percentage and common funding source"). Sums over what
        # each member's row KNOWS, with the count known beside it.
        pcts = [p for p in (_num(h.get("pct")) for h in members) if p is not None]
        held = [p for p in (_num(h.get("positionUsd")) for h in members) if p]
        sent = [p for p in (_num(h.get("fundedSol")) for h in members) if p]
        when = [int(h["fundedTs"]) for h in members if h.get("fundedTs")]
        own = by_owner.get(funder)
        is_deployer = bool(deployer and funder == deployer)
        evidence = [f"{len(wallets)} holders funded by the same address"]
        if synced >= 2:
            evidence.append(f"{synced} of them also entered in the same slot window")
        if is_deployer:
            evidence.append("the funder is the token's deployer")
        if own:
            evidence.append("the funder holds this token itself")
        clusters.append({
            "type": "HYBRID" if synced >= 2 else "FUNDING",
            "state": "POSSIBLE CLUSTER",
            "funder": funder, "wallets": wallets,
            "capital_usd": round(sum(costs)) if costs else None,
            "capital_known": len(costs),
            "pct": round(sum(pcts), 3) if pcts else None,
            "pct_known": len(pcts),
            "holding_usd": round(sum(held)) if held else None,
            "funded_sol": round(sum(sent), 3) if sent else None,
            "funded_known": len(sent),
            "funded_first_ts": min(when) if when else None,
            "funded_last_ts": max(when) if when else None,
            "funder_is_deployer": is_deployer,
            "funder_holder": ({"rank": own.get("rank"), "pct": _num(own.get("pct")),
                               "usd": _num(own.get("positionUsd"))} if own else None),
            "members": [{"wallet": h["owner"], "pct": _num(h.get("pct")),
                         "usd": _num(h.get("positionUsd")),
                         "sol": _num(h.get("fundedSol")), "rank": h.get("rank")}
                        for h in members],
            "evidence": evidence,
            "why_not_stronger": "one token is one observation; repetition "
                                "across launches is not tracked from a scan",
        })
    clusters.sort(key=lambda c: (c["type"] != "HYBRID", -len(c["wallets"]),
                                 -(c["pct"] or 0)))

    largest = groups[0] if groups else None
    return {
        "measured": True, "status": STATUS, "disclaimer": DISCLAIMER,
        "scanned": len(holders or []),
        "verified": 0, "verified_why": VERIFIED_WHY,
        "bundle_like": sum(1 for g in groups if g["kind"] == "BUNDLE-LIKE"),
        "coordinated": sum(1 for g in groups
                           if g["kind"] == "COORDINATED ACTIVITY"),
        "clusters": len(clusters),
        "cluster_pct": (round(sum(c["pct"] for c in clusters if c["pct"]), 3)
                        if any(c["pct"] for c in clusters) else None),
        "groups": groups, "cluster_rows": clusters,
        "largest": largest,
        "services_excluded": len(excluded),
    }
