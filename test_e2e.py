"""End-to-end: feed real swaps through the webhook, watch alert decisions.

Telegram is intentionally unconfigured -- alerts print instead of sending.
"""
import json, os, copy, time, pathlib
os.environ["HELIUS_API_KEY"] = os.environ.get("HELIUS_API_KEY") or open("../.helius_key").read().strip()
os.environ["DB_PATH"] = "test_e2e.db"
# set empty (not pop): load_dotenv() would otherwise refill these from .env
for _k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_CHAT_IDS",
           "TELEGRAM_ADMIN_IDS", "WEBHOOK_AUTH", "TELEGRAM_WEBHOOK_SECRET"):
    os.environ[_k] = ""
try:
    pathlib.Path("test_e2e.db").unlink(missing_ok=True)
except PermissionError:
    pass

from fastapi.testclient import TestClient
import app as appmod
import store
WALLETS = store.all()

fx = json.load(open("fixture.json", encoding="utf8"))
A = [a for a, w in WALLETS.items() if w["tier"] == "A"]
B = [a for a, w in WALLETS.items() if w["tier"] == "B"]

print("=" * 70)
print("TEST 1  A-tier single buys (expect alerts for buys >= 1.0 SOL, no sells)")
print("=" * 70)
with TestClient(appmod.app) as c:
    r = c.post("/helius", json=fx)
    print("-> HTTP", r.status_code, r.json())

    print()
    print("=" * 70)
    print("TEST 2  conviction cluster (3 wallets buy one mint inside window)")
    print("=" * 70)
    buy = next(t for t in fx
               if any(l["side"] == "buy" for l in appmod.parse(t)))
    mint = next(l["mint"] for l in appmod.parse(buy) if l["side"] == "buy")
    orig = next(l["wallet"] for l in appmod.parse(buy) if l["side"] == "buy")

    cluster = []
    for i, w in enumerate([A[1], B[0], B[1]]):
        t = copy.deepcopy(buy)
        t["signature"] = f"clustertest{i}"
        t["timestamp"] = int(time.time()) - (60 * i)
        blob = json.dumps(t).replace(orig, w)
        cluster.append(json.loads(blob))
    for i, t in enumerate(cluster):
        tiers = WALLETS[[A[1], B[0], B[1]][i]]["tier"]
        print(f"\n  feeding wallet {i+1} (tier {tiers})…")
        c.post("/helius", json=[t])

    print()
    print("=" * 70)
    print("TEST 3  dedup — replay the same payload, expect zero new alerts")
    print("=" * 70)
    r = c.post("/helius", json=fx)
    print("-> replay accepted:", r.json(), "(no alert output above = dedup works)")

    print()
    print("stats:", c.get("/stats").json())
    print("health:", c.get("/health").json())
try:
    pathlib.Path("test_e2e.db").unlink(missing_ok=True)
except PermissionError:
    pass
