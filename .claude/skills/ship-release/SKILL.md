---
name: ship-release
description: Test, commit, push and confirm a RayTrack deploy on Railway, then report it with honest verification labels. Use when a change is finished and the task says to commit/push/deploy, or asks for a final delivery report.
---

# Ship a RayTrack release

1. **Tests.** Before committing, `PYTHONIOENCODING=utf-8 python tests.py`
   must end with `ALL PASS`; paste the real tail if it doesn't. Also run
   `pytest -q` (golden tests; a socket guard makes it safe). If you touched
   commands, cards or Discord, run `python test_commands.py`,
   `python test_cards.py` and `python test_discord.py`. While iterating,
   run only the test you're working on:
   `python -c "import tests,sys; tests.test_NAME(); sys.exit(bool(tests.FAILED))"`.
2. **Dashboard.** If anything under `dashboard/web/src` changed, run
   `cd dashboard/web && npm run build` (`npm ci` first only if
   `node_modules` is missing). Commit `dist/`: Railway has no Node step,
   so unbuilt source is undeployed source. Never read `dist/`.
3. **Changelog.** For a user-visible change, add a new top entry to
   `changelog.py` with the next `version` (`YYYY.MM.DD.N`). Use only the keys
   `card()` renders: `headline`, `added`, `changed`, `fixed`, `removed`,
   `notes`, `known`. The entry is posted to the home group. Internal or
   tooling-only changes get no entry.
4. **Docs.** When the change teaches a trap, add it to the matching
   `.claude/rules/*.md` file. Update `SOURCE_OF_TRUTH.md` only if a metric's
   provenance changed. `PRODUCTION_REPORT.md` gets a section only when the
   brief asks for one. Keep root `CLAUDE.md` at 200 lines or fewer.
5. **Commit and push.** Commit on `main` (this repo ships from `main`)
   with a message that says why, then `git push origin main`. If another
   session left uncommitted work, inspect `git diff` first and never reset
   or overwrite it.
6. **Confirm the deploy.** Poll
   `https://web-production-ce923.up.railway.app/health` until `release`
   equals the new version, using Monitor with an until-loop rather than
   foreground sleeps. Never assume it landed.

   **`release` is at `state.release`, not the top level.** A poll reading
   `.get("release")` off the root prints an empty string for ever and
   looks exactly like a deploy that never landed -- eight minutes were
   spent watching a release that was already live. The payload is
   `{"ok":..., "state":{"release":...}}`:

   ```
   python -c "import sys,json; print(json.load(sys.stdin)['state']['release'])"
   ```

## Reporting

Label every claim with one of these:

- **IMPLEMENTED**: in the code.
- **VERIFIED**: tests, or a local run on a seeded store.
- **LIVE VERIFIED**: seen on production (`/health`, a live route).
- **LIMITATION** or **BLOCKED**.

Seeded data is never production verification. Never ask for, paste or echo
`ADMIN_API_TOKEN` (it is weak and unrotated), and add no paid provider or
Anthropic key.
