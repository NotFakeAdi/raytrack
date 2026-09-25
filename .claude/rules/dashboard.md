---
paths:
  - "dashboard/api.py"
  - "dashboard/web/src/**"
  - "dashboard/web/*.json"
  - "dashboard/web/*.ts"
  - "dashboard/web/index.html"
---

# The admin dashboard (`dashboard/`)

The API and the React SPA; `dist/` is committed.

### The dashboard (`dashboard/web`)

React + TypeScript + react-router, built with Vite. **The `dist/` build is
committed** — `app.py` serves it from disk and there is no build step on
Railway, so a source change nobody rebuilt is a source change nobody deployed.

```bash
cd dashboard/web && npm run build   # tsc -b && vite build
```

| File | What it owns |
|---|---|
| `src/lib/api.ts` | The only way the app reaches data. Bearer token in sessionStorage; `download()` for authenticated file downloads |
| `src/lib/refresh.tsx` | The ONE live-data store. `useLive(path)` readers of the same path share one request and one clock (fastest reader wins); failures back off; hidden tabs slow down; a failed refresh goes STALE, never to zeros. `liveStats`/`liveResources` feed Health's "This dashboard" panel |
| `src/lib/nav.ts` | The page registry. Sidebar, breadcrumbs, Back and the command palette all read `PAGES`; a page missing here is missing everywhere |
| `src/lib/urlstate.ts` | Tabs, filters, sort and page in the query string (`useUrlState`, `useUrlNumber`, `useUrlFilters`, `useActiveFilters`) |
| `src/components/Breadcrumbs.tsx` | The global Back: the previous in-app place, else the parent list with its remembered filters |
| `src/components/CommandPalette.tsx` | Ctrl/Cmd+K. Pages locally, entities from `/search`; routes hits with `hitHref` from `SearchBox.tsx` |
| `src/components/ErrorBoundary.tsx` | Route-level boundaries: one failed page shows "what failed / retry", the shell survives |
| `src/components/EventCentre.tsx` | The bell. Derived from `/health` (already polled by the status bar), read/clear kept in localStorage |
| `src/lib/launchpads.ts` | LIVE / PARTIAL / NOT DETECTED / UNVERIFIED / ERROR, shared by the Launchpads tab and the Command Centre |
| `src/lib/ui.tsx` | Shared pieces. `num`/`usd`/`pct` return a dash for null, and only for null |
| `src/lib/intel.ts` | Wallet-intelligence shapes, the status/window vocabulary, and the export helpers |
| `src/components/DataTable.tsx` | Sortable/paginated table + `ScoreChip` (a number with its reasoning on hover) |
| `src/components/WalletIntel.tsx` | Every section of the wallet terminal. Evidence first; a missing number renders as its REASON |
| `src/lib/walletintel.ts` | The wallet document's shapes, the horizons, and `from=` — the investigation context that travels in the URL |
| `src/components/WalletActions.tsx` | Every per-wallet control. §29: no decorative buttons |
| `src/components/WalletTrackPanel.tsx` | The wallet tracking form, built from `/intel/tracking/vocabulary` |
| `src/components/TokenWallets.tsx` | A token's observed wallets, twelve views over one batched fetch |
| `src/components/QuickView.tsx` | Slide-over quick views for token, wallet, alert, deployment and launchpad. Mounted ONCE in `App.tsx`; any page opens one with `usePeek()` → `?peek=kind:chain:id`. Stored reads only |
| `src/components/ChainTabs.tsx` | ALL · SOLANA · ETHEREUM · BASE · BNB · ROBINHOOD, from the backend's registry, bound to `chain` in the URL (or controlled) |
| `src/components/ClearFilters.tsx` | Active filters as removable chips plus Clear all; each removal also drops `offset`/`page` |
| `src/components/Pager.tsx` | "1–100 of 3,654" with first/previous/next/last, for endpoints that return `total` |
| `src/pages/DeploymentDetail.tsx` | `/admin/deployments/:chain/:token`: evidence, the pipeline trail with the FIRST stopping reason, per-chat verdicts, cards (`/deployments/detail`) |
| `src/pages/LaunchpadDetail.tsx` | `/admin/deployments/launchpads/:key`: state at 24h and 7d, how it is identified, recent launches |
| `src/lib/icons.tsx` | The stroke icon set and the RayTrack mark. Nav icons are named here, not typed as glyphs |
| `src/lib/verdicts.tsx` | `Tradeable` / `RiskCell` / `Actionable` and their tone tables. Every page showing a verdict imports these |
| `src/components/Kpi.tsx` | The Command Centre instrument: value, `TrendChip` against the previous window, `Spark`, age, link |
| `src/components/Segmented.tsx` | A labelled segmented filter; `UrlSegmented` binds one to a URL key. Options can be disabled with a reason |
| `src/components/WatchButton.tsx` | Start a watch from a token page, in a room from `/rooms` (never a typed chat id) |

The shell (`App.tsx`, 2026-09-17 redesign): the RayTrack mark is a router
`Link` home with `aria-label="RayTrack Command Centre"`; the sidebar is six
groups (Home, Deployments, Market, Wallets, Analytics, System) and collapses
to an icon rail; `PageNav` (in `Breadcrumbs.tsx`) renders the Home-first
trail and, on a detail page, a real **Back** button. A registry entry with
`tabOf` (Launchpads) is a tab of another page: its route redirects, and
`isActive` lights it instead of the owning page. A detail page names itself
in the trail with `useCrumbName`.

### Frontend traps

**Two same-tick URL updates both start from the stale URL.** A page calling
`setOffset(0)` then `setFilters(...)` loses the offset reset, because each
`setSearchParams` computes from the params of the last render. `useUrlFilters`
clears `offset`/`page` itself for exactly this reason — do not "tidy" that out.

**Two same-tick URL updates, again: use the key `useUrlState` already
clears.** The wallet page's trade filter wrote `side` and then reset its own
`toff` offset in the same tick, and the offset write -- computed from the
params of the last render -- put the stale URL back, so the filter never
appeared. There is no second write to add: `useUrlState` drops `offset` and
`page` for every key not in `KEEPS_PAGE`, so a pager that uses those key NAMES
gets the reset for free.

**A new poll on a page is a new clock.** The Command Centre is pinned by
`test_the_command_centre_is_one_request` to `/command` plus one list. A widget
that needs data gets a section on `/command`, not its own `useLive`. Two
readers of the SAME path cost one request, so a component and its page should
agree on the path and interval (see `Activity.tsx`).

**A component that polls is a poll on the page that mounts it.**
`ActivityFeed`, `TokenWallets` and `TrackingPanel` fetch for themselves, so
mounting one on the Command Centre added a clock the `useLive` regex in
`test_the_command_centre_is_one_request` could not see. The test now names
them; home-page data goes on `/command`.

**`isEmpty` on a live read replaces the page's own empty state.** `Body`
renders its generic "Nothing recorded yet." for `state === "empty"` before the
children run, so a page that explains its emptiness (Watchers: why 0, what to
do, three buttons) must not pass `isEmpty`.

**A text filter written to the URL per keystroke is a request per keystroke.**
Keep the typed value local and write it after a pause (`Tokens.tsx`).

**A class name nobody defined fails exactly like a field name nobody
returns.** `.kpis` was used by nine `<div>`s across six pages and matched no
rule in `styles.css`, so every `Stat` inside them stacked one per row:
ALERT DELIVERY was 499px tall to show four numbers, three of them `0`. No
error, no console line, just a page that looks wrong to whoever opens it.
When a panel is inexplicably tall or a grid is not gridding, grep the
stylesheet for the class before reading the component.

**The Command Centre's cards are packed by `lib/masonry.ts`, and everything
about it is a hidden-tab problem.** A short card used to reserve the height
of the tall one beside it -- 1,174px of the grid at 2000px. The packer
measures each card and places it in the column with the most room.
- **`requestAnimationFrame` does not fire in a hidden tab, and neither does
  a ResizeObserver** (it delivers at the end of a frame). With only those
  two, the first pass measured the loading skeleton and the cards
  OVERLAPPED until the tab was looked at again. **MutationObserver is
  delivered on the microtask queue** and runs regardless, which is what
  makes a background tab correct rather than merely unseen. `lib/perf.ts`
  paid for the same lesson one release earlier.
- It observes `childList`/`subtree`/`characterData` and **never
  `attributes`**: it writes `style` on those same children.
- It WRITES `grid-column`, so the two-column intent cannot be read back
  from it -- the second pass found its own answer and narrowed both wide
  tables to one column. `--span-cols` carries the intent; a rule that
  widens a card must set both, and a test checks it.
- Not `grid-auto-flow: dense`. Dense packs as tightly and reorders while it
  does it, which makes the Customize reorder meaningless.

**A panel with nothing to report is a line, not a box (`Panel`'s `quiet`).**
122px of header band, padding and gradient to hold one grey sentence, six
times over on a quiet day. The rule is an honesty rule in a layout's
clothes: **quiet is for "nothing happened", never for "we could not look".**
"No provider was called in the last hour" may go quiet; "Usage could not be
read" keeps its whole card, its age and its retry. Pass `quiet` only from
LANDED data, or a page that has not asked yet will announce that nothing
happened. `ops/summary.py` carries `read_failed` for the same reason: a
layer that could not be read was arriving as `enabled: false` and the page
called it switched off.

**A descendant selector will reach inside a component you did not mean.**
`.cand-scores span { display: flex }` also matched the hover card's own spans —
whose `display: none` it outranked — so every hover card rendered permanently,
floating over the layout with nobody hovering. Use `>` for layout rules that
target a container's own children. The symptom is visual and silent: nothing
errors, nothing logs, and it only shows up in a screenshot.

**A width rule on `input` hits checkboxes too.** `.track-col input { width:
100% }` made every checkbox fill its column and pushed the labels to the far
edge, so the tracking form read as two unrelated lists side by side. Use
`input:not([type="checkbox"])`.

**A field-name mismatch renders as missing data.** The token wallet panel read
`first_observed`/`last_observed`; the registry returns `first_seen`/`last_seen`.
Every row said "— ago", which is precisely what the dash convention means when
it is telling the truth — so the bug is invisible unless you know the data is
there. When a whole column is dashes, check the key before believing it.

**Two sources for one number will disagree.** The dossier read behaviour scores
from the profile document while the leaderboard read `wallet_scores`, so a
wallet showed 77 in the list and "not judged" on its own page. A detail page
that contradicts the list it was opened from is worse than one that omits the
number.

**A media-query override loses to a later base rule of equal specificity.**
The phone rules for `.hero` and `.quick` sat in the big `@media` block near
the top of `styles.css`, and the base `.hero` rule further down won, so the
phone layout silently kept one card per row. Put an override after the rule
it overrides.

**Size the Command Centre by the content, not the viewport.** `main` is a
container (`container: page / inline-size`) because the sidebar collapses; a
viewport query cannot know how much room it left. Containment makes `main` a
containing block for `position: fixed` children -- the column-chooser scrim
covers `main`, not the top bar, which is fine; a new full-screen overlay must
be mounted outside `main` (as QuickView and the palette are).

**A query-string change is not a Back step.** The in-app stack compares
PATHS (`advance` in `Breadcrumbs.tsx`): a tab, a filter or a quick view
replaces the top entry. Comparing full URLs made Back on a token page whose
tabs had been clicked walk through the same token five times.

**Only filters reset the page.** `useUrlState` drops `offset` and `page` for
every key except `KEEPS_PAGE` (peek, view, horizon). It used to drop only
`page`, so changing chain on row 101 asked the new chain for row 101; and a
quick view must not throw the list back to row 1.

**A plain `<a href>` cannot download from an authenticated route.** The admin
token lives in sessionStorage and is sent as a bearer header — there is no
cookie — so a link opens the URL with no credential and the server correctly
returns 401. `download()` in `lib/api.ts` fetches with the header and hands the
browser a blob, taking the filename from `Content-Disposition` so the name in
the downloads folder is the one the server chose.

**The gate checks the token with the server before mounting anything**
(`.153`). `checkToken` calls `/admin/api/auth/check` and needs a JSON
`{"ok": true}`, not just a 200: the app fallback used to answer unknown API
paths with index.html and a 200, and now returns a JSON 404. A 401 from any
call goes through `lib/api.ts :: unauthorised()`, which drops the token once
and sends the app back to the gate. Never mount the shell on an unchecked
token, and never let each panel surface its own 401.

To verify a UI change in a real browser, use the `verify-dashboard`
skill (seeded store, stubbed workers, QA-only token).

**The wallet page's layout is the owner's choice -- do not redesign it.**
Three redesigns in a row (`.177` compact strips and tables, `.179` shortened
cards) were each reverted on request; `.180` restored the `.176` page: the
full header, Found because / Most recently seen cards, the money cards with
their context lines, "Why these numbers differ" as a panel, eight-field
holding cards, the wins/losses tables. Improve it only by filling slots that
already exist with better data (`wallet_terminal.scan_entries`, named
tokens, costed share, ages in words), never by moving, merging, hiding or
restyling them. `test_the_wallet_page_keeps_the_layout_the_owner_chose`
pins it.

