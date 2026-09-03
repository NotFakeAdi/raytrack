"""Run every test suite. Needs HELIUS_API_KEY (from .env or environment)."""
import subprocess, sys, pathlib
from dotenv import load_dotenv
load_dotenv()

SUITES = [
    ("parser",   "test_parse.py",    "reads real Helius swap payloads"),
    ("policy",   "test_policy.py",   "cooldown, escalation, tier gating, dust"),
    ("commands", "test_commands.py", "commands, auth, persistence, mute"),
    ("cards",    "test_cards.py",    "buy/sell cards, P&L, follow-up lifecycle"),
]
ROOT = pathlib.Path(__file__).parent
failed = []
for name, script, what in SUITES:
    print(f"\n{'=' * 62}\n{name}  —  {what}\n{'=' * 62}")
    r = subprocess.run([sys.executable, str(ROOT / script)],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=ROOT)
    tail = [l for l in (r.stdout or "").splitlines() if l.strip()][-6:]
    print("\n".join(tail))
    if r.returncode != 0 or "FAIL" in (r.stdout or "") or "FAILED" in (r.stdout or ""):
        failed.append(name)
        if r.stderr:
            print(r.stderr[-600:])

print(f"\n{'=' * 62}")
print(f"FAILED: {', '.join(failed)}" if failed else "ALL SUITES PASS")
sys.exit(1 if failed else 0)
