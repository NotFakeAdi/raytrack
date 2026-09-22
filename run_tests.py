"""Run the offline suites, in the order CLAUDE.md asks for them.

No key and no network: `tests.py` is the main suite (a script with its own
`check()`), `test_cards.py` and `test_commands.py` are the other two
script-shaped suites, and pytest holds the golden intelligence tests.
The tier-era live scripts (test_parse.py, test_e2e.py, test_policy.py) are
NOT run here: they need a provider key and predate personal tracking.
"""
import subprocess, sys, pathlib
from dotenv import load_dotenv
load_dotenv()

SUITES = [
    ("main",     "tests.py",         "one test per bug that actually shipped"),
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
    # The exit code, and only the exit code: every script suite here raises
    # SystemExit on failure (.claude/rules/tests.md), and grepping stdout for
    # "FAIL" counted PASSING checks whose own labels contain the word --
    # "the crash is recorded as FAILED with a retry" is a passing test.
    if r.returncode != 0:
        failed.append(name)
        if r.stderr:
            print(r.stderr[-600:])

print(f"\n{'=' * 62}\npytest  —  golden intelligence tests\n{'=' * 62}")
r = subprocess.run([sys.executable, "-m", "pytest", "-q"], capture_output=True,
                   text=True, encoding="utf-8", errors="replace", cwd=ROOT)
print("\n".join([l for l in (r.stdout or "").splitlines() if l.strip()][-4:]))
if r.returncode != 0:
    failed.append("pytest")

print(f"\n{'=' * 62}")
print(f"FAILED: {', '.join(failed)}" if failed else "ALL SUITES PASS")
sys.exit(1 if failed else 0)
