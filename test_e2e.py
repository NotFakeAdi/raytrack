"""End-to-end: feed real swaps through the webhook, watch alert decisions.

Telegram is intentionally unconfigured -- alerts print instead of sending.
"""
# LEGACY (.191): this script tests the pre-.150 policy, where the 84-wallet
# registry and its A/B tiers decided what alerted. Manual tracking
# (personal.py) decides that now, so what passes here is not what the bot
# does. Kept for the fixture and the cooldown/escalation shapes; pytest
# ignores it (conftest.py) and `run_tests.py` no longer runs it.

import json, os, copy, time, pathlib
def _helius_key() -> str:
    """The key, read only when this script is actually RUN.

    It used to be read at import, which meant `pytest` collecting this
    file opened `../.helius_key` -- crashing where the file is absent and
    configuring a real credential where it is not. This is a manual
    script; it should cost nothing until somebody runs it deliberately.
    """
    import os as _os
    import pathlib as _pathlib
    key = _os.environ.get("HELIUS_API_KEY")
    if key:
        return key
    for candidate in (_pathlib.Path("../.helius_key"),
                      _pathlib.Path(".helius_key")):
        if candidate.exists():
            return candidate.read_text().strip()
    raise SystemExit(
        "This script needs a real Helius key and makes live calls. "
        "Set HELIUS_API_KEY, or put one in ../.helius_key, then run it "
        "directly with python.")


os.environ["HELIUS_API_KEY"] = _helius_key()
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
if os.environ.get("RAYTRACK_RUN_LIVE_SCRIPTS") != "1":
    raise SystemExit(
        "test_e2e.py feeds swaps through the real webhook path, which can send "
        "Telegram alerts to the configured chats. Set RAYTRACK_RUN_LIVE_SCRIPTS=1 "
        "to run it deliberately.")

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
