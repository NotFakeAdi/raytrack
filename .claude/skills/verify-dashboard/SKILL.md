---
name: verify-dashboard
description: Verify an admin dashboard (dashboard/web or dashboard/api.py) change in a real browser against a seeded local store, with every provider stubbed. Use after a UI or admin-API change, before claiming it works.
---

# Verify a dashboard change

A typecheck and a build are not verification. Seed a store, run the real app
against it, and drive the browser. Every UI bug in the v32 and v33 passes was
found that way, and none of them would have failed `tsc`.

1. **Build** if `src/` changed: `cd dashboard/web && npm run build`. The
   server serves `dist/`.
2. **Seed.** Write a small seed script in the scratchpad that inserts
   through the real write paths: `data.record.watch_alert`,
   `repo.ingest_trade`, `repo.record_performance` (which writes status
   `'ok'`), `deploy_store.record_*`. Never insert a value the writer doesn't
   produce: fixtures seeding `status='done'` hid a shipped bug.
3. **Serve** with every provider stubbed. Save the seed as
   `%TEMP%/raytrack-qa-seed.py` (Python's `tempfile.gettempdir()`), then
   `preview_start {name: "raytrack-qa"}`. That runs `serve_qa.py` on
   127.0.0.1:8105 with a throwaway store, a QA-only admin token
   (`qa-local-only`) and no provider keys; `--seed <path>` overrides the
   location. The `raytrack-admin` config runs the UNSTUBBED app on the
   local store, so never use it for QA.
4. **Drive** the browser pane at `http://127.0.0.1:8105/admin`. Paste the
   QA token into the login, never production's.
   - Use `read_page` / `get_page_text` for content and
     `read_network_requests` to count admin calls per page.
   - Check widths 375, 768 and 1280, looking for horizontal page scroll.
5. **Stop** the server afterwards, and leave `wallets.json` and
   `launch.json` untouched.

## Browser-pane traps

- **Viewport emulation:** the screenshot tool mis-captures scrolled pages
  and coordinate clicks land on the wrong element. Use a tall viewport for
  screenshots and a DOM `.click()` for interaction checks.
- **Timed-out scripts:** a `javascript_tool` script that times out keeps
  running in the page. A leftover navigation loop will keep changing the
  page under the next check.
- **macOS:** a server started from a repo under `~/Desktop` can hang in
  `os.listdir` behind an invisible privacy prompt. Serve an rsynced copy
  from the scratchpad instead.
- **Windows:** `pkill` doesn't exist. Find the PID with
  `netstat -ano | findstr :8105` and stop it with PowerShell `Stop-Process`.
