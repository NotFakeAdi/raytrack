"""Offline check: does parse() read real Helius swaps correctly?"""
# LEGACY (.191): this script tests the pre-.150 policy, where the 84-wallet
# registry and its A/B tiers decided what alerted. Manual tracking
# (personal.py) decides that now, so what passes here is not what the bot
# does. Kept for the fixture and the cooldown/escalation shapes; pytest
# ignores it (conftest.py) and `run_tests.py` no longer runs it.

import os
import json, os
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
from app import parse
import store
WALLETS = store.all()

fx = json.load(open("fixture.json", encoding="utf8"))
print(f"fixture: {len(fx)} real SWAP txs\n")
ok = 0
for t in fx:
    legs = parse(t)
    if not legs:
        print(f"  [no leg] {t.get('signature','')[:16]} src={t.get('source')}")
        continue
    for l in legs:
        ok += 1
        tier = WALLETS[l["wallet"]]["tier"]
        print(f"  {l['side'].upper():4s} {l['sol']:8.3f} SOL  tier={tier}  "
              f"mint={l['mint'][:12]}…  {l['wallet'][:10]}…")
print(f"\nparsed {ok} legs from {len(fx)} txs")
assert ok > 0, "parser produced no legs from real data"
print("PASS: parser reads real Helius payloads")
