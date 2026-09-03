"""Token metadata, price, holdings and trade links, via Helius."""
import time, httpx
from config import HELIUS_KEY

_cache: dict[str, tuple[float, dict]] = {}
TTL = 120
RPC = "https://mainnet.helius-rpc.com/?api-key={}"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Content-Type": "application/json"}

# Helius `source` values -> how a human would say it.
VENUES = {
    "PUMP_FUN": "Pump.fun", "PUMP_AMM": "PumpSwap", "JUPITER": "Jupiter",
    "RAYDIUM": "Raydium", "ORCA": "Orca", "METEORA": "Meteora",
    "PHOENIX": "Phoenix", "LIFINITY": "Lifinity", "OKX_DEX_ROUTER": "OKX",
    "DFLOW": "DFlow", "OPENBOOK": "OpenBook", "FLUXBEAM": "FluxBeam",
    "MOONSHOT": "Moonshot", "VIRTUALS": "Virtuals", "BONKSWAP": "BonkSwap",
    "RAYDIUM_CLMM": "Raydium CLMM", "UNKNOWN": "",
}


def venue(source: str | None) -> str:
    if not source:
        return ""
    return VENUES.get(source, source.replace("_", " ").title())


async def _rpc(client: httpx.AsyncClient, method: str, params):
    r = await client.post(RPC.format(HELIUS_KEY), headers=UA, timeout=20,
                          json={"jsonrpc": "2.0", "id": "1",
                                "method": method, "params": params})
    return r.json()


async def sol_price(client: httpx.AsyncClient) -> float:
    hit = _cache.get("__sol__")
    if hit and time.time() - hit[0] < TTL:
        return hit[1]["p"]
    p = 0.0
    try:
        j = await _rpc(client, "getAsset",
                       {"id": "So11111111111111111111111111111111111111112"})
        info = (j.get("result") or {}).get("token_info") or {}
        p = (info.get("price_info") or {}).get("price_per_token") or 0.0
    except Exception:
        pass
    _cache["__sol__"] = (time.time(), {"p": p})
    return p


async def token(client: httpx.AsyncClient, mint: str, fresh: bool = False) -> dict:
    """symbol, name, price_usd, mcap, supply -- best effort, never raises."""
    hit = _cache.get(mint)
    if hit and not fresh and time.time() - hit[0] < TTL:
        return hit[1]
    out = {"mint": mint, "symbol": mint[:6], "name": "", "price_usd": 0.0,
           "mcap": 0.0, "supply": 0.0, "decimals": None}
    try:
        j = await _rpc(client, "getAsset", {"id": mint})
        res = j.get("result") or {}
        ti = res.get("token_info") or {}
        meta = (res.get("content") or {}).get("metadata") or {}
        out["symbol"] = ti.get("symbol") or meta.get("symbol") or mint[:6]
        out["name"] = meta.get("name") or ""
        out["price_usd"] = (ti.get("price_info") or {}).get("price_per_token") or 0.0
        supply, dec = ti.get("supply"), ti.get("decimals")
        if supply is not None and dec is not None:
            out["decimals"] = dec
            out["supply"] = supply / (10 ** dec)
            if out["price_usd"]:
                out["mcap"] = out["price_usd"] * out["supply"]
    except Exception:
        pass
    _cache[mint] = (time.time(), out)
    return out


async def holdings(client: httpx.AsyncClient, wallet: str, mint: str) -> float:
    """Actual on-chain balance of `mint` held by `wallet`. 0.0 if unknown."""
    try:
        j = await _rpc(client, "getTokenAccountsByOwner",
                       [wallet, {"mint": mint}, {"encoding": "jsonParsed"}])
        total = 0.0
        for acc in (j.get("result") or {}).get("value") or []:
            amt = acc["account"]["data"]["parsed"]["info"]["tokenAmount"]
            total += float(amt.get("uiAmount") or 0)
        return total
    except Exception:
        return 0.0


def links(mint: str) -> list[list[dict]]:
    """Inline keyboard: one-tap to trade or chart. You approve every trade."""
    return [
        [{"text": "⚡ Jupiter", "url": f"https://jup.ag/swap/SOL-{mint}"},
         {"text": "🔫 Photon", "url": f"https://photon-sol.tinyastro.io/en/lp/{mint}"}],
        [{"text": "🐂 BullX", "url": f"https://bullx.io/terminal?chainId=1399811149&address={mint}"},
         {"text": "📈 Chart", "url": f"https://dexscreener.com/solana/{mint}"}],
    ]
