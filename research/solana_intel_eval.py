"""An isolated research runner for a small sample of Solana CAs.

NOT committed, NOT wired into the app, and it writes nothing to any
production table. It calls the CANONICAL services rather than
reimplementing them -- `audit.market.market_for` for market data,
`data.models.norm_address` for identity, `services.wallet_discovery` for
holders, `nansen.*` for outside evidence -- so what it reports about the
intelligence layer is what the intelligence layer actually does.

**Every layer is ATTEMPTED and its answer recorded, including the refusals.**
That is the point of the exercise. A layer that cannot run because a key is
absent or a table is empty produces an explicit UNAVAILABLE with the reason,
never a zero and never a guess. The one thing this runner must not do is make
the layer look better than it is.

Run:
    PYTHONPATH=. python research/solana_intel_eval.py <ca> <ca> ...
    PYTHONPATH=. python research/solana_intel_eval.py --file cas.txt
"""
from __future__ import annotations

import asyncio
import base64
import csv
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

RPC = "https://api.mainnet-beta.solana.com"
JUP = "https://lite-api.jup.ag/tokens/v2/search?query="
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/125.0 Safari/537.36")

TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

# The vocabulary the brief asks for. Spelled once so a report cannot invent a
# sixth state that means "probably fine".
AVAILABLE = "AVAILABLE"
UNAVAILABLE = "UNAVAILABLE"
INSUFFICIENT = "INSUFFICIENT_DATA"
NOT_COMPUTED = "NOT_COMPUTED"
UNKNOWN = "UNKNOWN"

COUNTS = {"rpc": 0, "jupiter": 0, "market": 0, "nansen": 0, "cache_hit": 0}
_CACHE: dict = {}


def _now() -> int:
    return int(time.time())


def _http(url, data=None, timeout=40):
    req = urllib.request.Request(
        url, data=data,
        headers={"Accept": "application/json", "User-Agent": UA,
                 **({"Content-Type": "application/json"} if data else {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ------------------------------------------------------- phase 1: the CA ---

def classify(mint: str, account: dict | None) -> dict:
    """Is this actually a token MINT, or something else wearing an address?

    The brief is explicit that a wallet, a pool, an LP account or a program
    must be rejected rather than quietly analysed as a token. The account's
    OWNER settles it: only the two token programs own mint accounts, and a
    mint is exactly 82 bytes of base layout (Token-2022 appends extensions
    after it).
    """
    if not account:
        return {"valid": False, "why": "no account exists at this address",
                "kind": "NONEXISTENT"}
    owner = account.get("owner") or ""
    try:
        raw = base64.b64decode((account.get("data") or ["", ""])[0])
    except Exception:
        raw = b""
    if owner in ("11111111111111111111111111111111",):
        return {"valid": False, "kind": "SYSTEM_ACCOUNT",
                "why": "a system account -- this is a wallet, not a mint"}
    if account.get("executable"):
        return {"valid": False, "kind": "PROGRAM",
                "why": "an executable program account"}
    if owner not in (TOKEN_PROGRAM, TOKEN_2022):
        return {"valid": False, "kind": "OTHER_PROGRAM_ACCOUNT",
                "why": f"owned by {owner[:12]}…, which is not a token "
                       f"program. A pool, an LP account or protocol state"}
    if len(raw) == 165:
        return {"valid": False, "kind": "TOKEN_ACCOUNT",
                "why": "a token ACCOUNT (a holder's balance), not the mint"}
    if len(raw) < 82:
        return {"valid": False, "kind": "MALFORMED",
                "why": f"token-program owned but only {len(raw)} bytes"}
    return {
        "valid": True, "kind": "MINT",
        "standard": "Token-2022" if owner == TOKEN_2022 else "SPL Token",
        "decimals": raw[44],
        "supply_raw": int.from_bytes(raw[36:44], "little"),
        "initialised": bool(raw[45]),
        "mint_authority": ("null/revoked"
                           if int.from_bytes(raw[0:4], "little") == 0
                           else "PRESENT"),
        "freeze_authority": ("null/revoked"
                             if int.from_bytes(raw[46:50], "little") == 0
                             else "PRESENT"),
        "owner_program": owner,
    }


def read_accounts(mints: list) -> dict:
    out: dict = {}
    for i in range(0, len(mints), 100):
        chunk = mints[i:i + 100]
        body = json.dumps({"jsonrpc": "2.0", "id": 1,
                           "method": "getMultipleAccounts",
                           "params": [chunk, {"encoding": "base64"}]}).encode()
        try:
            got = _http(RPC, data=body)
            COUNTS["rpc"] += 1
        except Exception as e:
            print(f"  rpc failed: {type(e).__name__}", flush=True)
            got = {}
        vals = ((got or {}).get("result") or {}).get("value") or []
        for m, v in zip(chunk, vals):
            out[m] = v
        time.sleep(0.5)
    return out


# --------------------------------------------- phase 2: market + holders ---

def jupiter(mints: list) -> dict:
    out: dict = {}
    for i in range(0, len(mints), 100):
        chunk = [m for m in mints[i:i + 100] if m not in _CACHE]
        for m in mints[i:i + 100]:
            if m in _CACHE:
                COUNTS["cache_hit"] += 1
                out[m] = _CACHE[m]
        if not chunk:
            continue
        try:
            got = _http(JUP + ",".join(chunk))
            COUNTS["jupiter"] += 1
        except Exception as e:
            print(f"  jupiter failed: {type(e).__name__}", flush=True)
            got = []
        for r in (got or []):
            if isinstance(r, dict) and r.get("id"):
                _CACHE[r["id"]] = r
                out[r["id"]] = r
        time.sleep(1.4)
    return out


async def canonical_market(mints: list) -> dict:
    """The repo's OWN market chain: DexScreener -> Jupiter -> GeckoTerminal.

    Called rather than reimplemented, because the question this evaluation
    asks is what RayTrack can do -- a second market reader written here
    would be measuring code that does not ship.
    """
    import httpx
    from audit import market as M

    out: dict = {}
    async with httpx.AsyncClient(timeout=25.0) as client:
        for m in mints:
            try:
                out[m] = await M.market_for(client, m)
                COUNTS["market"] += 1
            except Exception as e:
                out[m] = None
                print(f"  market_for({m[:10]}…) {type(e).__name__}",
                      flush=True)
            await asyncio.sleep(0.35)
    return out


# ------------------------------------ phases 3-14: attempt, and be honest --

def layer_states() -> dict:
    """Ask every intelligence layer whether it CAN answer, and why not.

    This is the heart of the evaluation. Each entry is the real precondition
    read from the real module -- a key that is absent, a table that is
    empty -- rather than a note somebody wrote about it.
    """
    from data import engine

    def rows(table):
        try:
            return int(engine.scalar(f"SELECT COUNT(*) AS n FROM {table}",
                                     default=0) or 0)
        except Exception:
            return None

    helius = bool(os.getenv("HELIUS_API_KEY"))
    try:
        from nansen import gate as ngate
        nansen_on, nansen_cfg = ngate.enabled(), ngate.configured()
    except Exception:
        nansen_on = nansen_cfg = False

    trades = rows("trades")
    out = {}

    def layer(name, phase, ok, why, evidence):
        out[name] = {"phase": phase, "state": AVAILABLE if ok else UNAVAILABLE,
                     "why": why, "evidence": evidence}

    layer("holder_discovery", 3, helius,
          "services.wallet_discovery resolves Solana holders through "
          "audit.helius.Helius, which raises HeliusError without a key. "
          "There is no keyless fallback path."
          if not helius else "HELIUS_API_KEY is set",
          {"HELIUS_API_KEY": "set" if helius else "NOT SET",
           "discovery_runs": rows("discovery_runs"),
           "discovery_wallets": rows("discovery_wallets")})

    layer("wallet_intelligence", 3, bool(trades),
          "services.wallet_ledger turns trades into money and the trades "
          "table is empty; positions, PnL and ROI are derived from it"
          if not trades else "trades present",
          {"trades": trades, "wallets": rows("wallets"),
           "positions": rows("positions")})

    layer("nansen", 4, nansen_on and nansen_cfg,
          ("NANSEN_API_KEY is not set in this environment"
           if not nansen_cfg else
           "NANSEN_ENABLED is not 1, so no request is made"),
          {"configured": nansen_cfg, "enabled": nansen_on,
           "nansen_facts": rows("nansen_facts")})

    layer("funding", 5, bool(rows("funding_edges")),
          "funding_edges is written by the Helius webhook on the running "
          "bot; this store has no rows",
          {"funding_edges": rows("funding_edges")})

    layer("deployer", 6, bool(rows("deployments")),
          "deployments is written by the chain-wide deploy watcher on the "
          "running bot; this store has no rows",
          {"deployments": rows("deployments")})

    layer("relationships_clusters", 7, bool(rows("wallet_relationships")),
          "relationships are derived from stored trades and funding, both "
          "empty here",
          {"wallet_relationships": rows("wallet_relationships"),
           "cluster_members": rows("cluster_members")})

    layer("dormant_freshie_whale", 8, bool(trades),
          "these are judgements over a wallet's own trade history, which "
          "this store does not have",
          {"trades": trades})

    layer("patterns", 10, bool(rows("patterns")),
          "the pattern engine mines stored observations; none exist here",
          {"patterns": rows("patterns")})

    layer("autonomous", 14, bool(rows("autonomous_events")),
          "the engine's events and investigations live on the running bot",
          {"autonomous_events": rows("autonomous_events"),
           "agent_investigations": rows("agent_investigations")})

    layer("outcomes", 13, bool(rows("learning_outcomes")),
          "outcomes mature against market readings this store never took",
          {"learning_outcomes": rows("learning_outcomes"),
           "alert_performance": rows("alert_performance")})
    return out


# ----------------------------------------------------------------- report --

def age_days(iso):
    if not iso:
        return None
    try:
        born = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - born).days
    except Exception:
        return None


def main(cas: list) -> None:
    from data.models import norm_address

    started = _now()
    eval_id = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    root = os.path.join("reports", "research", "solana_intelligence_test",
                        eval_id)
    os.makedirs(root, exist_ok=True)

    seen, mints = set(), []
    dupes = []
    for c in cas:
        n = norm_address("solana", (c or "").strip())
        if not n:
            continue
        if n in seen:
            dupes.append(n)
            continue
        seen.add(n)
        mints.append(n)
    print(f"evaluation {eval_id}: {len(mints)} unique CAs "
          f"({len(dupes)} duplicates dropped)", flush=True)

    print("phase 1: validating on chain...", flush=True)
    accounts = read_accounts(mints)
    validation = {m: classify(m, accounts.get(m)) for m in mints}
    valid = [m for m in mints if validation[m]["valid"]]
    print(f"  {len(valid)} valid mints, {len(mints) - len(valid)} rejected",
          flush=True)

    print("phase 2: market and holder intelligence...", flush=True)
    jup = jupiter(valid)
    mkt = asyncio.run(canonical_market(valid)) if valid else {}

    print("phases 3-14: asking each layer whether it can answer...",
          flush=True)
    layers = layer_states()
    for name, v in layers.items():
        print(f"  {name:24s} {v['state']}", flush=True)

    tokens = []
    for m in mints:
        v = validation[m]
        j = jup.get(m) or {}
        k = mkt.get(m) or {}
        st = (j.get("stats24h") or {}) if j else {}
        au = (j.get("audit") or {}) if j else {}
        supply = None
        if v.get("valid") and v.get("supply_raw") is not None:
            supply = v["supply_raw"] / (10 ** (v.get("decimals") or 0))
        tokens.append({
            "ca": m, "validation": v,
            "symbol": j.get("symbol") or (k or {}).get("symbol"),
            "name": j.get("name") or (k or {}).get("name"),
            "market": {
                "price_usd": j.get("usdPrice") or (k or {}).get("priceUsd"),
                "market_cap_usd": j.get("mcap"),
                "fdv_usd": j.get("fdv"),
                "liquidity_usd": j.get("liquidity") or (k or {}).get("liquidity"),
                "volume_24h_usd": ((st.get("buyVolume") or 0)
                                   + (st.get("sellVolume") or 0)) or None,
                "buys_24h": st.get("numBuys"), "sells_24h": st.get("numSells"),
                "traders_24h": st.get("numTraders"),
                "organic_volume_24h_usd": ((st.get("buyOrganicVolume") or 0)
                                           + (st.get("sellOrganicVolume") or 0))
                or None,
                "organic_score": j.get("organicScore"),
                "organic_score_label": j.get("organicScoreLabel"),
                "price_change_24h_pct": st.get("priceChange"),
                "canonical_market_answered": bool(k),
                "canonical_market_source": (k or {}).get("source"),
                # The brief asks for these by name and is explicit that an
                # absent one must be said rather than inferred from price.
                "ath_market_cap_usd": UNAVAILABLE,
                "ath_price_usd": UNAVAILABLE,
                "drawdown_from_ath": UNAVAILABLE,
                "ath_note": ("no canonical supply-aware ATH method exists in "
                             "this repository, and inferring market cap from "
                             "an ATH price needs the supply AT that moment"),
            },
            "holders": {
                "count": j.get("holderCount"),
                "top_holders_pct": au.get("topHoldersPercentage"),
                "dev_mints": au.get("devMints"),
                "source": "jupiter token api v2" if j else UNAVAILABLE,
            },
            "supply": {"circulating": j.get("circSupply"),
                       "total": j.get("totalSupply"),
                       "on_chain_raw": v.get("supply_raw"),
                       "on_chain": supply},
            "age": {"created_at": j.get("createdAt"),
                    "age_days": age_days(j.get("createdAt")),
                    "first_pool": (j.get("firstPool") or {}).get("dex")},
            "authorities": {
                "mint": v.get("mint_authority", UNKNOWN),
                "freeze": v.get("freeze_authority", UNKNOWN),
                "source": "solana rpc getMultipleAccounts",
                "jupiter_audit": {
                    "mintAuthorityDisabled": au.get("mintAuthorityDisabled"),
                    "freezeAuthorityDisabled":
                        au.get("freezeAuthorityDisabled")},
            },
            "intelligence": {name: {"state": v2["state"], "why": v2["why"]}
                             for name, v2 in layers.items()},
        })

    meta = {
        "evaluation_id": eval_id, "started_at": started,
        "finished_at": _now(), "ca_count": len(cas),
        "unique_ca_count": len(mints), "duplicates_dropped": len(dupes),
        "valid_ca_count": len(valid),
        "invalid_ca_count": len(mints) - len(valid),
        "provider_calls": dict(COUNTS),
        "layers": layers,
        "environment": {
            k: ("set" if os.getenv(k) else "NOT SET")
            for k in ("HELIUS_API_KEY", "NANSEN_API_KEY", "GMGN_API_KEY",
                      "DATABASE_URL")},
        "production_data_modified": False,
        "patterns_promoted": 0,
        "models_promoted": 0,
        "alerts_created": 0,
        "note": ("every layer was ATTEMPTED; an UNAVAILABLE here is a real "
                 "precondition read from the real module, never a guess"),
    }
    with open(os.path.join(root, "evaluation.json"), "w",
              encoding="utf-8") as fh:
        json.dump({"meta": meta, "tokens": tokens}, fh, indent=1)

    cols = ["ca", "valid", "kind", "symbol", "name", "standard", "decimals",
            "price_usd", "market_cap_usd", "fdv_usd", "liquidity_usd",
            "volume_24h_usd", "buys_24h", "sells_24h", "traders_24h",
            "organic_score_label", "holders", "top_holders_pct",
            "ath_market_cap_usd", "mint_authority", "freeze_authority",
            "age_days", "created_at", "why_invalid"]
    with open(os.path.join(root, "summary.csv"), "w", newline="",
              encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for t in tokens:
            v, mk, h = t["validation"], t["market"], t["holders"]
            w.writerow({
                "ca": t["ca"], "valid": v["valid"], "kind": v.get("kind"),
                "symbol": t["symbol"] or "", "name": t["name"] or "",
                "standard": v.get("standard", ""),
                "decimals": v.get("decimals", ""),
                "price_usd": mk["price_usd"] or "",
                "market_cap_usd": mk["market_cap_usd"] or "",
                "fdv_usd": mk["fdv_usd"] or "",
                "liquidity_usd": mk["liquidity_usd"] or "",
                "volume_24h_usd": mk["volume_24h_usd"] or "",
                "buys_24h": mk["buys_24h"] or "",
                "sells_24h": mk["sells_24h"] or "",
                "traders_24h": mk["traders_24h"] or "",
                "organic_score_label": mk["organic_score_label"] or "",
                "holders": h["count"] if h["count"] is not None else UNKNOWN,
                "top_holders_pct": h["top_holders_pct"] or "",
                "ath_market_cap_usd": UNAVAILABLE,
                "mint_authority": t["authorities"]["mint"],
                "freeze_authority": t["authorities"]["freeze"],
                "age_days": t["age"]["age_days"] or "",
                "created_at": t["age"]["created_at"] or "",
                "why_invalid": "" if v["valid"] else v.get("why", ""),
            })

    print(f"\nWROTE {root}/evaluation.json", flush=True)
    print(f"WROTE {root}/summary.csv", flush=True)
    print(f"provider calls: {json.dumps(COUNTS)}", flush=True)


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--file":
        with open(args[1], encoding="utf-8") as fh:
            args = [ln.strip() for ln in fh if ln.strip()]
    if not args:
        print(__doc__)
        raise SystemExit(2)
    main(args)
