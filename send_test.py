"""Send one real single-buy alert and one conviction alert to Telegram.

Uses the live formatting path, so what lands in your chat is exactly what the
bot will send in production.
"""
import asyncio, json, os, time, httpx
from dotenv import load_dotenv
load_dotenv()
import alerts, enrich, store
from config import HELIUS_KEY

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"}


async def main():
    A = [a for a, w in store.all().items() if w["tier"] == "A"]
    B = [a for a, w in store.all().items() if w["tier"] == "B"]
    async with httpx.AsyncClient() as c:
        # find a real recent buy from an A-tier wallet
        mint = sol = wallet = None
        for a in A[:8]:
            r = await c.get(f"https://api.helius.xyz/v0/addresses/{a}/transactions"
                            f"?api-key={HELIUS_KEY}&limit=100", headers=UA, timeout=60)
            for t in r.json():
                if t.get("type") != "SWAP" or t.get("transactionError"):
                    continue
                nbc = sum((x.get("nativeBalanceChange") or 0)
                          for x in (t.get("accountData") or []) if x.get("account") == a) / 1e9
                got = [x for x in (t.get("tokenTransfers") or [])
                       if x.get("toUserAccount") == a and x.get("mint")
                       and x["mint"] not in __import__("config").QUOTE_MINTS]
                if nbc < -0.5 and got:
                    wallet, mint, sol = a, got[0]["mint"], -nbc
                    break
            if mint:
                break
        if not mint:
            print("no recent buy found to model the test on")
            return

        tok = await enrich.token(c, mint)
        px = await enrich.sol_price(c)
        print(f"modelling on real buy: {wallet[:10]}… {sol:.2f} SOL of ${tok['symbol']}")

        ok1 = await alerts.send(c, alerts.single_buy(wallet, tok, sol, sol * px), mint)
        print("single-buy alert sent:", ok1)
        await asyncio.sleep(1)

        now = int(time.time())
        members = [{"wallet": wallet, "sol": sol, "ts": now - 60},
                   {"wallet": A[1], "sol": sol * 1.7, "ts": now - 420},
                   {"wallet": B[0], "sol": sol * 0.8, "ts": now - 900}]
        ok2 = await alerts.send(c, alerts.cluster(members, tok, px), mint)
        print("conviction alert sent:", ok2)

asyncio.run(main())
