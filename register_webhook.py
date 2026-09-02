"""Create or update the Helius webhook that feeds this bot.

Run after deploying, whenever PUBLIC_URL or wallets.json changes:
    python register_webhook.py
"""
import json, sys, httpx
import store
from config import HELIUS_KEY, PUBLIC_URL, WEBHOOK_SECRET

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
      "Content-Type": "application/json"}
BASE = "https://api.helius.xyz/v0/webhooks"


def main() -> int:
    if not HELIUS_KEY:
        sys.exit("HELIUS_API_KEY missing")
    if not PUBLIC_URL:
        sys.exit("PUBLIC_URL missing (e.g. https://raytrack.up.railway.app)")

    url = f"{PUBLIC_URL}/helius"
    addrs = sorted(store.all())
    payload = {
        "webhookURL": url,
        "transactionTypes": ["SWAP"],
        "accountAddresses": addrs,
        "webhookType": "enhanced",
    }
    if WEBHOOK_SECRET:
        payload["authHeader"] = WEBHOOK_SECRET

    with httpx.Client(timeout=60, headers=UA) as c:
        existing = c.get(f"{BASE}?api-key={HELIUS_KEY}").json()
        mine = next((w for w in existing if w.get("webhookURL") == url), None)
        if mine:
            r = c.put(f"{BASE}/{mine['webhookID']}?api-key={HELIUS_KEY}", json=payload)
            action = "updated"
        else:
            r = c.post(f"{BASE}?api-key={HELIUS_KEY}", json=payload)
            action = "created"
        if r.status_code >= 300:
            print(f"[!] {r.status_code}: {r.text[:400]}")
            if "limit" in r.text.lower() or r.status_code == 400:
                print("\nIf this is an address-count limit, shard the list across "
                      "multiple webhooks or trim to A-tier only (28 addresses).")
            return 1
        w = r.json()
        print(f"webhook {action}: {w.get('webhookID')}")
        print(f"  url       {url}")
        print(f"  addresses {len(addrs)}  (A+B tier)")
        print(f"  auth      {'set' if WEBHOOK_SECRET else 'NONE — set WEBHOOK_AUTH'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
