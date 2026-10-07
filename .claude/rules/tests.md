---
paths:
  - "tests.py"
  - "test_*.py"
  - "conftest.py"
  - "run_tests.py"
  - "selftest.py"
---

# Tests

The two suites, and the traps that cost debugging rounds.

**`git checkout <file>` during mutation testing destroys uncommitted work.**
Reverting a deliberate mutation with `git checkout audit/render.py` reverted
the file to HEAD, which threw away an hour of uncommitted card work in it — and
the same command on a NEW file fails silently, because an untracked path
matches no pathspec, so that mutation stayed in place and the "restored" run
was still testing broken code. Commit before mutating, or copy the file aside
and copy it back.

### Test traps

**There is no `api.ADMIN_TOKEN` any more (`.153`).** `_auth` used to prefer an
import-time copy over the environment, which was a test trap (assigning it
authenticated every later route test) AND a production bug: after the token
was rotated in Railway the process refused the new one until it restarted.
`_auth` reads `os.environ["ADMIN_API_TOKEN"]` on every request and nothing
else; set the environment in a test and restore it.
`test_the_auth_check_says_yes_only_to_the_live_token` fails if a module
copy comes back.

**A test that sets `ADMIN_API_TOKEN` must put it back.** `_admin_client`
(tests.py, `.149`) sets it; `@_restores_admin_env` restores it. Left set, it
broke `test_the_admin_api_fails_closed` several names later. The dashboard's
`_RESPONSE_CACHE` also outlives a store: clear it when a test swaps
databases, or `/command` answers from the previous test's rows.

**Every script-style suite exits non-zero on failure.** `test_commands.py`
and `test_cards.py` printed FAILURES and exited 0 until `.145`, so a runner
reading exit codes counted them green. Keep the `raise SystemExit(...)` at the
bottom of each.

**`audit/` reaches services through a hook, never an import.**
`/walletcheck` shows the stored RayTrack record via
`audit.command.stored_record`, which `commands.py` sets to
`services.wallet_intel.stored_record`. Unset (tests, a store that will not
open) the card has no RayTrack section -- never "not in RayTrack", which
would be a claim made from our own failure.

**Manual tracking is `personal.py`, not `store.py` (`.154`).** `store.py`
(`wallets.json`) is now only the system registry of records; the webhook set
and alert audience come from `personal`. A test that touches it uses
`_personal_sandbox()` so it never writes the real file. `wallet_status` has no
TRACKED status; Candidates' Tracked tab and its count come from `_tracked_rows`.

**An export takes the page's whole filter set, and the WHOLE matching set.**
The Wallets export dropped `order_dir`, so the file always came back sorted
descending whatever the page showed, and the Rankings export stopped at 200
rows without saying so. A new filter or sort on a list page goes to its
export too, and an export writes every matching row, not the visible page.

**A name a function was never handed fails only on the path that runs.**
`audit.command._run_inner` used `user_id`, `who` and `scan_began` without
receiving them; it imported fine, every test of `record_scan` passed, and
every Telegram /scan from `.165` to `.175` raised NameError after its card
and never reached the ledger. `test_no_core_module_uses_a_name_it_never_defined`
runs pyflakes' undefined-name pass over the core modules (skipped, and
said, without pyflakes). Test the CALL from the real path, not the helper.

**Inserting a function above a decorated one moves the decorator.** Anchoring
a new helper on `def target(` leaves `@safe(...)` above the NEW code; the file
then fails to import and every dashboard route test fails at once. Anchor on
the decorator line.

## Two test suites, and why `pytest` is safe now

    python tests.py      the main suite: one test per bug that actually shipped
    pytest               golden tests: conclusions that must not drift

`tests.py` is a SCRIPT with its own `check()` and its own runner. It is not a
pytest module and pytest does not collect it.

`pytest` used to be dangerous. Ten files here are named `test_*.py` (or close)
and are manual scripts that do their work at IMPORT time; three of them read
`../.helius_key` and make live calls. A bare `pytest` either crashed during
collection or spent credits, depending on whether the key file existed.

Three defences, in `conftest.py`:

* `collect_ignore` names the script-shaped files. A genuinely new `test_*.py`
  is still collected automatically -- the exclusion is a fact about those
  files, not a rule about the directory.
* The three scripts read the key inside `_helius_key()`, at run time.
* **A socket guard** fails any outbound connection to a non-loopback address.
  Patched on `socket.socket`, not on httpx, so it catches the call nobody
  remembered to mock -- including from a library this repo has never heard of.

A test that genuinely needs a provider: `@pytest.mark.live`, skipped unless
`--live`. Never on by default.
