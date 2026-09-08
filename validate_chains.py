"""Probe every supported chain and report what it can ACTUALLY do, today.

Run it before a release, or when a chain starts behaving oddly:

    PYTHONPATH=. python validate_chains.py

The point is to catch the gap between what `audit/chains.py` CLAIMS a chain can
do and what its providers will answer right now. Those diverge for reasons
nobody controls: Base's Blockscout went down as a whole host for over an hour
on 2026-09-08, and Robinhood's sits behind a Cloudflare rule that answers curl
and refuses httpx. A capability table that is only ever edited by hand drifts
away from reality quietly, and the first symptom is a card claiming something
it could not check.

Every probe is small, bounded and read-only. It makes roughly a dozen calls per
chain and no scan -- a full holder read on a large token takes minutes and is
not what this is for.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time

import httpx

from audit import chains

TIMEOUT = 20.0

# A known-good contract per EVM chain, used to ask "can you describe a token".
# Deliberately boring, long-lived tokens: a probe that fails because its
# fixture rugged tells you nothing about the chain.
PROBE_TOKEN = {
    "ethereum": "0xdAC17F958D2ee523a2206206994597C13D831ec7",   # USDT
    "base": "0x4ed4E862860beD51a9570b96d89aF5E1B0Efefed",       # DEGEN
    "bnb": "0x0E09FaBB73Bd3Ade0a17ECC321fD13a19e81cE82",        # CAKE
    "robinhood": "0x79Fe86b963255Ce884bdcaC6388C50a599Ba277f",  # ROBINHOOD
}

OK, NO, SKIP = "yes", "NO", "n/a"


async def _rpc(client, chain, method, params):
    r = await client.post(chain.rpc, timeout=TIMEOUT,
                          json={"jsonrpc": "2.0", "id": 1, "method": method,
                                "params": params})
    data = r.json()
    if data.get("error"):
        raise RuntimeError(str(data["error"])[:80])
    return data.get("result")


async def probe_evm(client, chain) -> dict:
    out: dict[str, str] = {}
    token = PROBE_TOKEN.get(chain.key)

    # --- RPC: the floor every EVM chain has to clear -----------------------
    try:
        head = await _rpc(client, chain, "eth_blockNumber", [])
        out["rpc_head"] = f"{int(head, 16):,}"
    except Exception as e:
        out["rpc_head"] = f"{NO} ({type(e).__name__})"
        return out                      # nothing else is meaningful without it

    try:
        frm = hex(int(head, 16) - 120)
        logs = await _rpc(client, chain, "eth_getLogs",
                          [{"fromBlock": frm, "toBlock": head, "topics": [[
                              "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657f"
                              "b8d5e3d130840159d822"]]}])
        out["logs"] = f"{OK} ({len(logs or [])} swaps in 120 blocks)"
    except Exception as e:
        out["logs"] = f"{NO} ({str(e)[:40]})"

    if token:
        try:
            # decimals(); the cheapest proof that eth_call works.
            got = await _rpc(client, chain, "eth_call",
                             [{"to": token, "data": "0x313ce567"}, "latest"])
            out["eth_call"] = f"{OK} (decimals={int(got, 16)})" if got and got != "0x" else NO
        except Exception as e:
            out["eth_call"] = f"{NO} ({type(e).__name__})"

    try:
        bal = await _rpc(client, chain, "eth_getBalance",
                         ["0x0000000000000000000000000000000000000001", "latest"])
        out["balance"] = OK if bal is not None else NO
    except Exception as e:
        out["balance"] = f"{NO} ({type(e).__name__})"

    # Archive access decides whether dormancy could ever be derived without an
    # explorer. Recorded because it is the one thing that would change BNB's
    # and Robinhood's capability set.
    try:
        await _rpc(client, chain, "eth_getTransactionCount",
                   ["0x0000000000000000000000000000000000000001", "0x1000"])
        out["archive"] = OK
    except Exception as e:
        out["archive"] = f"{NO} ({str(e)[:44]})"

    # --- Explorer ----------------------------------------------------------
    if not chain.scan:
        out["explorer"] = f"{SKIP} (none configured — capability not claimed)"
    else:
        for name, path in (("token_meta", f"/tokens/{token}"),
                           ("holders", f"/tokens/{token}/holders"),
                           ("wallet_history",
                            "/addresses/0x0000000000000000000000000000000000000001"
                            "/transactions")):
            try:
                r = await client.get(f"{chain.scan}{path}", timeout=TIMEOUT)
                out[name] = OK if r.status_code == 200 else f"{NO} (HTTP {r.status_code})"
            except Exception as e:
                out[name] = f"{NO} ({type(e).__name__})"

    # --- Price indexes -----------------------------------------------------
    if token:
        try:
            r = await client.get(
                f"https://api.dexscreener.com/latest/dex/tokens/{token}",
                timeout=TIMEOUT)
            pairs = [p for p in ((r.json() or {}).get("pairs") or [])
                     if p.get("chainId") == chain.dexscreener]
            out["dexscreener"] = f"{OK} ({len(pairs)} pairs)" if pairs else NO
        except Exception as e:
            out["dexscreener"] = f"{NO} ({type(e).__name__})"
        try:
            r = await client.get(
                f"https://api.geckoterminal.com/api/v2/networks/{chain.gecko}"
                f"/tokens/{token}", timeout=TIMEOUT)
            out["geckoterminal"] = OK if r.status_code == 200 else f"{NO} (HTTP {r.status_code})"
        except Exception as e:
            out["geckoterminal"] = f"{NO} ({type(e).__name__})"
    return out


async def probe_solana(client) -> dict:
    out = {}
    key = os.getenv("HELIUS_API_KEY", "")
    out["helius_key"] = OK if key else f"{NO} (not configured)"
    if key:
        try:
            r = await client.post(
                f"https://mainnet.helius-rpc.com/?api-key={key}",
                json={"jsonrpc": "2.0", "id": 1, "method": "getSlot",
                      "params": []}, timeout=TIMEOUT)
            out["helius_rpc"] = OK if (r.json() or {}).get("result") else NO
        except Exception as e:
            out["helius_rpc"] = f"{NO} ({type(e).__name__})"
    try:
        r = await client.get("https://lite-api.jup.ag/price/v3?ids=So111111111"
                             "11111111111111111111111111111111112", timeout=TIMEOUT)
        out["jupiter"] = OK if r.status_code == 200 else f"{NO} (HTTP {r.status_code})"
    except Exception as e:
        out["jupiter"] = f"{NO} ({type(e).__name__})"
    try:
        r = await client.get("https://api.dexscreener.com/latest/dex/tokens/"
                             "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
                             timeout=TIMEOUT)
        out["dexscreener"] = OK if (r.json() or {}).get("pairs") else NO
    except Exception as e:
        out["dexscreener"] = f"{NO} ({type(e).__name__})"
    out["gmgn_key"] = OK if os.getenv("GMGN_API_KEY") else f"{NO} (not configured)"
    return out


async def main() -> int:
    print(f"RayTrack chain validation — {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}\n")
    failures = 0
    async with httpx.AsyncClient(follow_redirects=True) as client:
        for chain in chains.ALL:
            caps = sorted(chain.capabilities)
            print(f"=== {chain.name} ({chain.key}) ===")
            print(f"    claims: {', '.join(caps)}")
            missing = chain.missing_signals()
            if missing:
                print(f"    cannot look for: {', '.join(missing)}")
            got = (await probe_solana(client) if chain.family == "solana"
                   else await probe_evm(client, chain))
            for k, v in got.items():
                mark = " " if v.startswith(OK) or v.startswith(SKIP) else "!"
                print(f"   {mark} {k:16s} {v}")
                if mark == "!":
                    failures += 1

            # The check that matters: a claim with nothing behind it.
            if chain.can(chains.HOLDERS) and got.get("holders", "").startswith(NO):
                print("   !! CLAIMS holders and the explorer refused — the "
                      "capability table may be wrong, or the host is down")
            if chain.can(chains.WALLET_HISTORY) and not chain.scan:
                print("   !! CLAIMS wallet history with no explorer configured")
            print()

    print(f"{failures} probe(s) did not answer. That is not automatically a "
          f"fault:\na provider having a bad minute looks the same as one that "
          f"never works,\nwhich is why this prints what it saw rather than a "
          f"verdict.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
