"""Token metadata + price, via Helius DAS with a short-lived cache."""
import time, httpx
from config import HELIUS_KEY

_cache: dict[str, tuple[float, dict]] = {}
TTL = 120
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Content-Type": "application/json"}

async def sol_price(client: httpx.AsyncClient) -> float:
    hit = _cache.get("__sol__")
    if hit and time.time() - hit[0] < TTL:
        return hit[1]["p"]
    p = 0.0
    try:
        r = await client.post(f"https://mainnet.helius-rpc.com/?api-key={HELIUS_KEY}",
            json={"jsonrpc": "2.0", "id": "1", "method": "getAsset",
                  "params": {"id": "So11111111111111111111111111111111111111112"}},
            headers=UA, timeout=15)
        info = (r.json().get("result") or {}).get("token_info") or {}
        p = (info.get("price_info") or {}).get("price_per_token") or 0.0
    except Exception:
        pass
    _cache["__sol__"] = (time.time(), {"p": p})
    return p

async def token(client: httpx.AsyncClient, mint: str) -> dict:
    """symbol, name, price_usd, supply -> best effort; never raises."""
    hit = _cache.get(mint)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    out = {"mint": mint, "symbol": mint[:6], "name": "", "price_usd": 0.0, "mcap": 0.0}
    try:
        r = await client.post(f"https://mainnet.helius-rpc.com/?api-key={HELIUS_KEY}",
            json={"jsonrpc": "2.0", "id": "1", "method": "getAsset", "params": {"id": mint}},
            headers=UA, timeout=15)
        res = r.json().get("result") or {}
        ti = res.get("token_info") or {}
        meta = (res.get("content") or {}).get("metadata") or {}
        out["symbol"] = ti.get("symbol") or meta.get("symbol") or mint[:6]
        out["name"] = meta.get("name") or ""
        px = (ti.get("price_info") or {}).get("price_per_token") or 0.0
        out["price_usd"] = px
        supply, dec = ti.get("supply"), ti.get("decimals")
        if px and supply and dec is not None:
            out["mcap"] = px * (supply / (10 ** dec))
    except Exception:
        pass
    _cache[mint] = (time.time(), out)
    return out

def links(mint: str) -> list[list[dict]]:
    """Inline keyboard: one-tap to trade or chart. You approve every trade."""
    return [
        [{"text": "⚡ Jupiter", "url": f"https://jup.ag/swap/SOL-{mint}"},
         {"text": "🔫 Photon",  "url": f"https://photon-sol.tinyastro.io/en/lp/{mint}"}],
        [{"text": "🐂 BullX",   "url": f"https://bullx.io/terminal?chainId=1399811149&address={mint}"},
         {"text": "📈 Chart",   "url": f"https://dexscreener.com/solana/{mint}"}],
    ]
