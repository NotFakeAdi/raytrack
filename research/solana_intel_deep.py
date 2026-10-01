"""Deep stage: real holders, real deployers, and what recurs across the sample.

Stage one (`solana_intel_eval.py`) validated the mints and read the market
without spending a provider credit. This stage spends them, deliberately and
countably, through the CANONICAL paths:

  audit.quote._largest       the twenty largest token accounts, their owners,
                             and whether those owners are programs -- which is
                             the part that matters, because on most tokens the
                             biggest account by a distance is the liquidity
                             pool and counting it describes the DEX rather
                             than anybody holding the token.
  services.wallet_discovery  the canonical discovery pipeline: start_run,
                             analyse, finish_run. Not a second implementation.
  intel.deployer.resolve     the canonical deployer resolver, which returns a
                             reason rather than raising when it cannot say.

Three Helius calls per token for holders plus the deployer walk. Every call
is counted and reported; nothing is retried blindly.

The cross-token section is the reason this stage exists. Whether the same
owners hold several of the supplied tokens is answerable from holder lists
alone, needs no production store, and is exactly the "story a price chart
does not show" the brief is asking for. It is reported as OVERLAP and never
as common ownership -- two addresses holding one token is a fact; what it
means about who controls them is not in this data.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone

CALLS = {"helius": 0, "deployer": 0, "errors": 0}


def _now() -> int:
    return int(time.time())


async def holders_for(h, mint: str, supply: float | None) -> dict:
    """The canonical holder read, with pools removed. Never raises."""
    from audit import quote as Q

    try:
        got = await Q._largest(h, mint)
        CALLS["helius"] += 3
    except Exception as e:                                   # noqa: BLE001
        CALLS["errors"] += 1
        return {"state": "UNAVAILABLE", "why": f"{type(e).__name__}",
                "holders": []}
    if not got:
        return {"state": "UNAVAILABLE",
                "why": "the provider returned no largest-account list",
                "holders": []}
    largest, owners, owner_infos = got

    rows, pooled = [], 0.0
    for a in largest:
        addr = a.get("address")
        owner = owners.get(addr)
        amount = (a.get("uiAmount") if a.get("uiAmount") is not None
                  else float(a.get("amount") or 0))
        pct = (100.0 * float(amount) / supply) if supply else None
        info = (owner_infos.get(owner) or {}) if owner else {}
        # An owner that is itself a program is a pool, a vault or a
        # protocol account. It is recorded and excluded from the holder
        # count rather than dropped, because "34% is in the pool" and "34%
        # is held by one wallet" are different sentences.
        is_program = bool(info.get("executable")) or (
            (info.get("owner") or "") not in
            ("11111111111111111111111111111111", ""))
        if is_program:
            pooled += pct or 0.0
        rows.append({
            "token_account": addr, "address": owner, "qty": amount,
            "pct": round(pct, 4) if pct is not None else None,
            "is_program_owned": is_program,
            "rank": len(rows) + 1,
        })
    wallets = [r for r in rows if r["address"] and not r["is_program_owned"]]
    return {
        "state": "AVAILABLE", "holders": wallets, "all_accounts": rows,
        "pooled_or_program_pct": round(pooled, 3),
        "wallet_top20_pct": round(sum(r["pct"] or 0 for r in wallets), 3),
        "note": ("the top twenty TOKEN ACCOUNTS, resolved to owners, with "
                 "program-owned accounts separated out. It is a top-20, not "
                 "a holder census -- getTokenLargestAccounts caps there"),
    }


async def deployer_for(client, mint: str) -> dict:
    from intel import deployer as D

    try:
        res = await D.resolve(client, "solana", mint)
        CALLS["deployer"] += 1
    except Exception as e:                                   # noqa: BLE001
        CALLS["errors"] += 1
        return {"state": "UNAVAILABLE", "why": type(e).__name__}
    # `Resolution` IS a dict (it subclasses one so it stores and
    # serialises), so `vars()` on it returns an empty instance dict and the
    # whole reason for the verdict vanished -- every token reported a bare
    # UNKNOWN with nothing behind it, which is the shape of a claim the
    # data does not support.
    d = dict(res)
    return {"state": "AVAILABLE" if d.get("deployer") else "UNKNOWN",
            **{k: v for k, v in d.items()
               if k in ("deployer", "resolution", "reason", "quality",
                        "tx", "deployed_at", "via", "calls", "creator",
                        "creator_source", "role")}}


def record(mint: str, holders: dict, symbol: str | None) -> int | None:
    """Put the read through the canonical discovery pipeline.

    `analyse` fetches nothing -- it is pure over the holder list -- so this
    spends no further credit. What it buys is that the sample lands in the
    same ledger every other scan lands in, with the same ranking and the
    same exclusion rules, rather than in a research-only shape nothing else
    can read.
    """
    from services import wallet_discovery as WD

    if holders.get("state") != "AVAILABLE":
        return None
    run_id = WD.start_run("solana", mint, symbol=symbol, source="DASHBOARD")
    if not run_id:
        return None
    try:
        WD.analyse("solana", mint, holders["holders"], run_id=run_id,
                   symbol=symbol, queue_history=False)
        WD.finish_run(run_id, counts={"analysed": len(holders["holders"])},
                      provider_calls=3)
    except Exception as e:                                   # noqa: BLE001
        CALLS["errors"] += 1
        print(f"    analyse failed: {type(e).__name__}: {e}", flush=True)
    return run_id


async def main(path: str) -> None:
    import httpx
    from audit.helius import Helius

    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    tokens = [t for t in doc["tokens"] if t["validation"]["valid"]]
    print(f"deep stage over {len(tokens)} valid mints", flush=True)

    key = os.getenv("HELIUS_API_KEY") or ""
    if not key:
        print("HELIUS_API_KEY is not set: the holder and deployer stages "
              "cannot run and nothing will be invented for them", flush=True)
        return

    out = {}
    async with httpx.AsyncClient(timeout=30.0) as client:
        async with Helius(key) as h:
            for t in tokens:
                mint = t["ca"]
                sym = t.get("symbol") or mint[:6]
                supply = (t.get("supply") or {}).get("on_chain")
                print(f"  {sym:12s} {mint[:14]}…", flush=True)
                hold = await holders_for(h, mint, supply)
                dep = await deployer_for(client, mint)
                run_id = record(mint, hold, t.get("symbol"))
                out[mint] = {"holders": hold, "deployer": dep,
                             "run_id": run_id, "symbol": t.get("symbol")}
                print(f"    holders {hold['state']}"
                      f"{' · ' + str(len(hold.get('holders') or [])) + ' wallets' if hold.get('holders') else ''}"
                      f" · deployer {dep['state']}"
                      f" · run {run_id}", flush=True)
                await asyncio.sleep(0.4)

    # ------------------------------------------------- cross-token (§11) --
    where: dict = {}
    for mint, v in out.items():
        for row in (v["holders"].get("holders") or []):
            where.setdefault(row["address"], []).append(
                {"token": mint, "pct": row["pct"], "rank": row["rank"]})
    shared = {w: hits for w, hits in where.items() if len(hits) > 1}

    deployers: dict = {}
    for mint, v in out.items():
        d = (v["deployer"] or {}).get("deployer")
        if d:
            deployers.setdefault(d, []).append(mint)
    shared_deployers = {d: ms for d, ms in deployers.items() if len(ms) > 1}

    cross = {
        "wallets_holding_more_than_one": len(shared),
        "wallets_seen": len(where),
        "overlap": sorted(
            ({"wallet": w, "tokens": len(hits), "detail": hits}
             for w, hits in shared.items()),
            key=lambda r: -r["tokens"])[:60],
        "deployers_resolved": len(deployers),
        "deployers_on_more_than_one": shared_deployers,
        "relationship_word": "OVERLAP",
        "why_not_stronger": (
            "two addresses appearing on two holder lists is COMMON ACTIVITY. "
            "Calling it shared ownership, a cluster or coordination needs "
            "funding edges, timing or co-trading, and none of those tables "
            "has a row in this store"),
    }

    doc["deep"] = {
        "ran_at": _now(), "tokens": out, "cross_token": cross,
        "provider_calls": dict(CALLS),
        "nansen": {"state": "UNAVAILABLE",
                   "why": "NANSEN_API_KEY is not present in this "
                          "environment; it is set only on Railway. "
                          "NANSEN_ENABLED is also unset, so the layer would "
                          "refuse even with a key",
                   "calls": 0},
    }
    root = os.path.dirname(path)
    with open(os.path.join(root, "evaluation.json"), "w",
              encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
    print(f"\nprovider calls: {json.dumps(CALLS)}", flush=True)
    print(f"wallets seen {len(where)} · holding >1 of the sample "
          f"{len(shared)} · deployers resolved {len(deployers)} "
          f"· shared deployers {len(shared_deployers)}", flush=True)
    print(f"WROTE {root}/evaluation.json", flush=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    asyncio.run(main(sys.argv[1]))
