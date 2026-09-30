# RayTrack 3 — the master brief, tracked against reality

The 12-phase product brief, with what is built, what is verified, what is
not, and what needs a person. Written to be the resume point: a later
session should read this before starting anything in it.

**Read first:** `RAYTRACK_OBJECTIVE.md` (what the product is for),
`RADAR_FIELDS.md` (what the radar can and cannot filter on).

---

## The three findings that reordered the work

**1. Alpha had never delivered anything, and two gates were shut.**
Production reported 33 producers LIVE and `emitted: 0` — which reads as a
contradiction and is not. LIVE means "a function exists that could emit
this". `OPS_ENABLED` stopped every producer before it dispatched, and past
that no room had a routing rule, so `decide()` returned `NOT_CONFIGURED`.
Switching ops on alone would still have delivered nothing.

**2. No alert has fired at all.** Two `/health` reads hours apart:

```
trades           141,015 -> 157,007   +15,992     ingest is healthy
alert_intel        1,383 ->   1,383        +0     nothing alerted
wallet_profiles    1,015 ->   1,015        +0
```

This is **upstream of everything above** and is still open — see BLOCKED.

**3. The shadow engines were eating the disk.** In the same window:

```
learning_outcomes        2,834,104 -> 3,101,336   +267,232
autonomous_checkpoints   2,051,835 -> 2,253,240   +201,405
learning_features          796,879 ->   873,753    +76,874
```

~550,000 rows in one afternoon, into the volume that hit 100% last week
and took every write down with it. All three defaulted to ON and nobody
had ever set them.

---

## DONE

| Phase | What | Evidence |
|---|---|---|
| 1 | **Home room routed by default.** Wallet, cluster, deployment, funding, market, intelligence → IMMEDIATE. Operational families → admin DM. Seeded ONCE by marker, so switching a family off is not undone by the next deploy. | `test_the_home_room_is_routed_by_default_and_no_other_room_is` |
| 1 | **Alpha pipeline diagnostics** on `/health`: detected / persisted / dispatched / delivered, each with a timestamp and a 24h count, plus a sentence naming the first stage that explains a gap. | same test; verified against a live-shaped store |
| 2 | **All three shadow engines default OFF** and still switch on. | `test_the_retired_subsystems_are_off_and_their_derived_data_goes` |
| 2 | **Their derived data is cleared** in bounded batches on the reclaim pass. Intelligence untouched. | same test: 6 derived tables emptied, 6 intelligence tables byte-identical |
| 4 | **Radar escalation.** The funnel had no middle — `escalate()` existed and nothing called it, so every candidate aged out. Now promotes on a tracked-wallet buy, several buys, liquidity growth, or a deliberate choice, recording which. | `test_a_candidate_is_escalated_only_on_evidence_and_the_reason_is_kept` |
| 6 | **`/dexradar`**, home rooms only, in `/help`. Card is pure — `audit/` still imports nothing from `services/`. | `test_dexradar_answers_in_the_home_room_and_nowhere_else` |
| 3 | **Watch stores joined, both directions.** `watch_service.start` already synced Telegram → `token_watches`; `/watchlist` now shows what the radar found, in its own section. | rendered both states; see LIMITATION |

Earlier in the same programme (shipped `.251`–`.252`): radar controls
(chains, presets, manual CAs, watchlist linking), nine presets, ranges,
`dev_sold` and holder bounds.

---

## LIMITATION — read before trusting the above

- **`/watchlist` shows a radar SECTION, it is not one merged list.** A
  token this room chose and a token the radar promoted are different
  claims, and the buttons under the list only act on the first. A single
  merged list would offer an Unwatch that does nothing to half of it. The
  underlying stores are still `watch_targets` and `token_watches`; what is
  unified is the *view* and the write path, not the tables.
- **Holders and `dev_sold` answer for a subset.** Both read this bot's own
  records, so a preset using them matches less than it looks like it
  should, and refuses the rest rather than guessing.
- **`retire_shadow_data` does not shrink the file.** SQLite frees pages for
  reuse; the volume figure will not drop until a VACUUM, which needs free
  space equal to the database size. Growth stops immediately; the number
  on `/health` will not.

---

## BLOCKED — needs a person

1. **`OPS_ENABLED=1` on Railway** — set by the owner 2026-09-30. Nothing
   dispatches without it, and no local test can prove delivery.
2. **Why no alert fires.** Ingest is healthy and nothing alerts. The new
   `/health` `alpha` block names the stage on the next deploy; until a
   production read is taken, the cause is **unknown and not guessed at**.
   Most likely candidates, in order: nothing watched is trading, the judge
   is refusing everything, or the webhook set is empty.
3. **Railway disk** cannot be measured from here beyond `/health`'s own
   report. A before/after needs a production read once `.253` has run a
   reclaim pass.

---

## NOT STARTED

| Phase | What | Size | Note |
|---|---|---|---|
| 5 | Radar as a scanner: grouped filter sections, token-universe table, qualification/rejection per token | L | §3A–3F. Needs the enrichment shape below |
| 7 | Wallet XLSX exports across every tab | M | **Needs `openpyxl` added to `requirements.txt`** — there is no XLSX capability today |
| 8 | Discovery redesign, ~20 rows a page | S | Self-contained |
| 9 | Dashboard UX pass | L | Last: it renders whatever the phases above produce |
| 2 | Deleting `autonomous/` and `learning/` outright | L | Deliberately NOT done — off and emptied is reversible, deletion is not, and the pages still exist |

**The shape §3C's filters must take.** Volume, buy/sell ratio, fresh-wallet
buys, sniper/bundle % and top-10 holder % each need a provider call per
token. The universe is a day of launches, so they cannot be bounds in the
cheap filter — they belong in a second stage that enriches the survivors:

    universe (free) -> cheap filter -> survivors -> [enrich] -> escalate

Putting them in the first stage turns opening the radar into a bill, which
is the one thing this funnel is built to prevent.

---

## Rules this phase paid for

- **A test that clears an env var is asserting a DEFAULT.** 17 tests popped
  `AUTONOMOUS_ENGINE` to prove the engine ran with nothing set. Flipping
  the default failed all of them correctly. A test about behaviour must ask
  for the behaviour; the default belongs in one test of its own.
- **Reloading a contract module does not reach its importers.**
  `autonomous/engine.py` does `from . import contract as c` and keeps the
  old object. The gates read `os.environ` at call time, so setting the
  variable is the whole fix and the reload was noise.
- **Do not edit source while the suite is running.** Tests that parse files
  read them live; four failures appeared that were artefacts of a mid-run
  edit, not of the code.
- **Heredocs eat backslashes** (twice this session). `ast.parse` before
  writing caught both; `chr(10)` is the way through.
