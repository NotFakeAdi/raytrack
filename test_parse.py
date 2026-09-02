"""Offline check: does parse() read real Helius swaps correctly?"""
import os
import json, os
os.environ.setdefault("HELIUS_API_KEY", os.environ.get("HELIUS_API_KEY") or open("../.helius_key").read().strip())
from app import parse
from config import WALLETS, A_TIER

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
