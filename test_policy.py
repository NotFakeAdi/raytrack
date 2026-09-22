"""Policy tests with delivery mocked True, so cooldown/escalation actually engage."""
# LEGACY (.191): this script tests the pre-.150 policy, where the 84-wallet
# registry and its A/B tiers decided what alerted. Manual tracking
# (personal.py) decides that now, so what passes here is not what the bot
# does. Kept for the fixture and the cooldown/escalation shapes; pytest
# ignores it (conftest.py) and `run_tests.py` no longer runs it.

import os, json, copy, time, pathlib, asyncio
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
os.environ["DB_PATH"] = "test_policy.db"
# set empty (not pop): load_dotenv() would otherwise refill these from .env
for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "TELEGRAM_CHAT_IDS",
          "TELEGRAM_ADMIN_IDS", "WEBHOOK_AUTH", "TELEGRAM_WEBHOOK_SECRET"):
    os.environ[k] = ""
pathlib.Path("test_policy.db").unlink(missing_ok=True)

from fastapi.testclient import TestClient
import app as appmod, alerts, db
import store
WALLETS = store.all()

sent = []
async def fake_send(client, text, mint):
    sent.append({"mint": mint, "kind": "cluster" if "CONVICTION" in text else "single",
                 "n": text.count("· <b>") })
    return True                     # pretend Telegram accepted it
appmod.alerts.send = fake_send

fx = json.load(open("fixture.json", encoding="utf8"))
A = [a for a, w in WALLETS.items() if w["tier"] == "A"]
B = [a for a, w in WALLETS.items() if w["tier"] == "B"]
buy = next(t for t in fx if any(l["side"] == "buy" for l in appmod.parse(t)))
legs = appmod.parse(buy)
mint = next(l["mint"] for l in legs if l["side"] == "buy")
orig = next(l["wallet"] for l in legs if l["side"] == "buy")

def as_wallet(w, i):
    t = copy.deepcopy(buy)
    t["signature"] = f"sig{i}"
    t["timestamp"] = int(time.time())
    return json.loads(json.dumps(t).replace(orig, w))

fails = []
with TestClient(appmod.app) as c:
    # 1. B-tier alone must stay silent
    sent.clear(); c.post("/helius", json=[as_wallet(B[0], 100)])
    print(f"1. B-tier alone            -> {len(sent)} alerts (want 0)")
    if sent: fails.append("B-tier alerted alone")

    # 2. second B-tier forms a cluster
    sent.clear(); c.post("/helius", json=[as_wallet(B[1], 101)])
    print(f"2. 2nd B-tier -> cluster   -> {len(sent)} alerts (want 1)")
    if len(sent) != 1: fails.append("cluster did not fire at 2 wallets")

    # 3. 3rd wallet must be muted by cooldown (escalation is at 4)
    sent.clear(); c.post("/helius", json=[as_wallet(B[2], 102)])
    print(f"3. 3rd wallet in cooldown  -> {len(sent)} alerts (want 0)")
    if sent: fails.append("cooldown did not suppress 3rd wallet")

    # 4. 4th wallet hits CLUSTER_ESCALATE_AT and breaks through
    sent.clear(); c.post("/helius", json=[as_wallet(B[3], 103)])
    print(f"4. 4th wallet escalates    -> {len(sent)} alerts (want 1)")
    if len(sent) != 1: fails.append("escalation did not fire at 4 wallets")

    # 5. small A-tier buy below MIN_BUY_SOL stays silent
    small = copy.deepcopy(buy); small["signature"] = "sigsmall"
    for a in small.get("accountData", []):
        if a.get("account") == orig: a["nativeBalanceChange"] = -10_000_000  # 0.01 SOL
    small = json.loads(json.dumps(small).replace(orig, A[5]))
    sent.clear(); c.post("/helius", json=[small])
    print(f"5. A-tier 0.01 SOL buy     -> {len(sent)} alerts (want 0)")
    if sent: fails.append("dust buy alerted")

print()
print("FAILED:", fails) if fails else print("ALL POLICY TESTS PASS")
try: pathlib.Path("test_policy.db").unlink(missing_ok=True)
except PermissionError: pass
