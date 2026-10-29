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

**The build says what it was built from (2026-10-24).** `vite.config.ts`
writes `dist/build.json` (entry chunk, release, a CONTENT hash of `src/` +
`build_info.SOURCE_FILES`, CRLF folded) and defines `__RAYTRACK_SRC_HASH__`;
`dashboard/build_info` hashes the deployed source the same way. The
Health page's Build card and /health `state.build` say verified / mismatch
/ unknown from that comparison, the host's commit (`RAILWAY_GIT_COMMIT_SHA`)
and the PROCESS start (Railway gives no deploy time); "This tab" flags a
tab running an older bundle. A stale dist/ fails the gate
(`test_the_committed_dashboard_build_is_built_from_the_committed_source`):
rebuild after ANY change under dashboard/web, the two hash functions are
one rule.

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
| `src/lib/ui.tsx` | Shared pieces. `num`/`usd`/`pct` return a dash for null, and only for null |
| `src/lib/intel.ts` | Wallet-intelligence shapes, the status/window vocabulary, and the export helpers |
| `src/components/DataTable.tsx` | Sortable/paginated table + `ScoreChip` (a number with its reasoning on hover) |
| `src/components/TableFrame.tsx` | The ONE frame both `DataTable` and `ui.Table` render through: scroll box with shadow edges (`data-fade`), visible scrollbar, keyboard focus once it overflows, the tools row (jumps, "N more columns", Columns), the foot cue, `BOX_ROWS`. Imports only react/motion/icons (ui.tsx renders it) |
| `src/components/WalletIntel.tsx` | Every section of the wallet terminal. Evidence first; on the concise page a figure the record cannot produce is LEFT OUT (never "not read"), and a value that is shown says its basis |
| `src/lib/walletintel.ts` | The wallet document's shapes, the horizons, and `from=` — the investigation context that travels in the URL |
| `src/components/WalletActions.tsx` | Every per-wallet control. §29: no decorative buttons |
| `src/components/WalletTrackPanel.tsx` | The wallet tracking form, built from `/intel/tracking/vocabulary` |
| `src/components/TokenWallets.tsx` | A token's observed wallets, twelve views over one batched fetch |
| `src/components/QuickView.tsx` | Slide-over quick views for token, wallet and alert. Mounted ONCE in `App.tsx`; any page opens one with `usePeek()` → `?peek=kind:chain:id`. Stored reads only |
| `src/components/ChainTabs.tsx` | ALL · SOLANA · ETHEREUM · BASE · BNB · ROBINHOOD, from the backend's registry, bound to `chain` in the URL (or controlled). `feature=` offers ONLY the chains whose feature is OK (UNKNOWN before the map answers) -- UNSUPPORTED and UNAVAILABLE are both hidden, no "not offered" chip, and no strip at all for one chain (owner, 2026-10-14: "add only chains which are valid and supported"); the map is `services/coverage.chain_features`, served on `/chains`. `useChainSupport(feature)` is the one reader (ChainOptions, Discovery, Top traders, Tracked, Run check now) |
| `src/components/ClearFilters.tsx` | Active filters as removable chips plus Clear all; each removal also drops `offset`/`page` |
| `src/components/Pager.tsx` | "1–100 of 3,654" with first/previous/next/last, for endpoints that return `total` |
| `src/lib/icons.tsx` | The stroke icon set and the RayTrack mark. Nav icons are named here, not typed as glyphs |
| `src/components/Kpi.tsx` | The Command Centre instrument: value, `TrendChip` against the previous window, `Spark`, age, link |
| `src/lib/providerhour.ts` | `hourWord`: a provider's last hour as ONE word (RATE LIMITED / FAILING / DEGRADED / OK) from calls already made (`/command` `providers` = `/health` `providers_1h`). The Command Centre's provider panel and the Providers verdict both read it. "Answering" is MEASURED -- called in the last hour, and it came back: the registry's keyless rows are always "ok", and Providers once said "All configured providers answering" over 5 of 5 calls refused (the adopt-system review). Not called is not judged, never answering |
| `src/components/PageHeader.tsx` | The ONE page header (the 2026-10-14 UX brief): `h1`, ONE purpose line defaulting to the page's `purpose` in `nav.ts` (every primary page has one; none on a detail URL), `note` as an (i), `meta` (`HeadCount` + ONE `Freshly`), `actions`, `primary` last (first under 640px). Pages with a hand-written `.page-head` adopt it |
| `src/components/StateBlock.tsx` | Every state a read can be in, one shape: Loading / Empty (what was checked) / Partial / Stale / ProviderFailure (a NAMED provider from a payload only; `action={null}` when its `reason` already says what to do) / Insufficient / ReadFailed (`title` when an ACTION of ours failed), raw text folded under Technical details; `NoticeBlock` is the same shape for a state its payload explains in its own words (Discovery's scan outcomes), the caller's tone, icon and words. `Body`, `Loading`, `StaleNote` and `Skeleton` render them; `describeFailure` classifies from `useLive`'s `cause` (status / timeout / network / answer), never from a server's detail text -- our 500 quoting a provider's 429 is OUR failure. Imports no `ui.tsx` |
| `src/components/SummaryTile.tsx` | `SummaryTile` (label, figure, ONE `basis` line, `DeltaChip` only for a known change, `term` tip, whole-tile link) in a `SummaryRow` that balances its columns from its own width: no holes. Not on the Command Centre |
| `src/components/ProgressBar.tsx` | The real fraction (`scaleX`, never `width`), no fill when unknown, floored percent, `role="progressbar"`; the `--sheen` sweeps inside the fill only while `running`, none under reduced motion |
| `src/components/Segmented.tsx` | A labelled segmented filter; `UrlSegmented` binds one to a URL key. Options can be disabled with a reason |
| `src/components/WatchButton.tsx` | Start a watch from a token page, in a room from `/rooms` (never a typed chat id) |
| `src/components/WalletQuality.tsx` | The quality engine's verdicts as separate chips, each with its WHY. Never one score |
| `src/lib/motion.ts` | `useReveal` (one IntersectionObserver, plus the on-screen safety net), `useScrollFade`, `useSwap` (a Tabs / Segmented / ChainTabs / workspace strip whose VALUE changed: the lit marker glides as a three-slice `.glide` ghost -- caps translate, the middle scales x, so no edge stretches -- and what the strip controls -- the content after it in its flow container, never past a `.panel` -- fades in by opacity once it has LANDED: a follower showing `.skel`/`.skel-row`/`.fresh.loading` is waited for, or the fade plays on the placeholder and the rows snap in; read from the DOM, so pages need no edit; a hand-written `.tabs` gets the same from ONE click listener, a hook's strip is `data-swap`), `usePresence` (an overlay stays mounted `EXIT_MS` with `data-closing` so it can leave: the quick view, palette, Columns -- whose page room `data-cols-open` follows `mounted`, focus handed back first -- search, admin, events, nickname, More, the `useAnchorPopover` row menus; one `pop-out` rule, no press while leaving), `useLeave` (the same for a modal its OPENER mounts: Track, the roster dialog -- both refuse a submit while leaving -- and Confirm's armed row), `motionMs`/`motionEase` (script motion reads the CSS tokens), and the reduced-motion switch. Charts (`lib/charts.tsx`) move on a DATA change only: bars by FLIP from the sizes they computed, a line by a faded redraw; never `Spark` |
| `src/lib/toast.tsx` | `toast.ok(msg)` / `toast.err(msg)`: ONE aria-live region (`<Toaster />`, mounted once in the shell outside `main`). The shared `Action` reports there too, because `onDone` often reloads away the row its inline "done" sat on |
| `src/components/Live.tsx` | The live kit's pieces: `Ticker` (a figure counts to its new value), `Flash` (one flash when a value MOVES, never on mount), `LiveDot` (the connection light). The motion is `motion.ts`'s `useTicker` / `useFlash` / `useArrivals` on `--dur-tick` / `--dur-flash`; reduced motion jumps, never flashes or slides |
| `src/components/WalletReplay.tsx` | The wallet page's trade replay + follow simulator card: one read of the replay route, its own SVG price chart (stored candles, trade markers) and equity curve; every caveat is the service's `lines` |
| `src/lib/pulse.ts` | The Pulse's stream: `fetch` + the Bearer header read as newline-delimited JSON, NEVER an EventSource (it cannot send a header, so it would need the token in the URL). Reconnects with `after=` the last id; three silent beats = dead. The chime and desktop notification are OFF until pressed, remembered in localStorage, top events published live only |

**The Pulse is the landing page after login (owner, 2026-10-21: "I dont
think the website will look lively").** `App.tsx :: landOnPulse` sends a
typed login at the index, and the FIRST open of a tab holding a token, to
`/admin/pulse`; a reload of the Command Centre stays on it (the flag is per
tab, `raytrack.landed`), and a deeper link is never moved. The Command
Centre is unchanged and one click away. The page is ONE feed (`pulse-feed`,
a time rail of event rows: hh:mm, a category glyph in an outline of its hue,
title + who + chain, the big money figure and the outcome chip), ONE
`Segmented` whose options and counts are the server's `CATS`, a slim live
strip, and two short side cards from the same read. One `useLive` at the
active tier plus the stream; rows that ARRIVED after the first answer slide
in (`useArrivals`), a filter change never replays them. An outcome is drawn
only when the payload's `outcome.x` is a number; otherwise its `why`, in
words. Backend: `services/pulse.py` (`services.md`).

**The wallet page's lead card is the TRADE REPLAY (owner, 2026-10-21:
"WALLET REPLAY ... + a FOLLOW SIMULATOR";
`components/WalletReplay.tsx`, `<section id="replay">` first in `.wd-main`).**
ONE read of the replay route (`services/wallet_replay.py`, see
`services.md`) through `useLive`, asked again only while the build says
`computing` (2s) or the chart's candles are on the want-list (`fetching` /
`queue_full`, never `partial`): 20s, slower per unchanged answer
(`POLL_BACKOFF_S`), stopped after `POLL_GIVE_UP` -- a refused fetch retries
for 30 min and every answer past `BASE_TTL` rebuilt the replay; a token
chip writes `rt` to the URL, the stake reaches the read after a pause, and
the last answer stays on screen (`data-switching`) until the next lands.
The chart is SVG we draw: stored candles merged to what the card's width
can show (highs and lows kept), buys green / sells red sized by
sqrt(USD), an unpriced trade on the dashed time rail (it has no price to
sit at), a transfer out as a whale-outlined diamond, avg entry / exit as
dashed levels whose label flips sides away from a marker, the newest
STORED price as the axis tag only when usable. A window not stored says
"being fetched" over the fills -- never a line between them; beside drawn
candles a state note sits UNDER the chart and says how much of the window
they cover (never "No candles" over candles), and a clipped read's
undrawn start is shaded and said. The money tiles say "at least" on a
floor (`sim.floor`); the drawdown tile is "at trades" with its basis. The
simulator's basis, history and every gap are the SERVICE's words
(`lines`), printed every time; a win rate is "N of M closed round trips"
or a dash. No trades: no card. `drop-shadow` is banned stylesheet-wide
(the RayMark rule): a marker's ring is a second circle (`.wr-halo`).

**The token page's centrepiece is the SMART-MONEY MAP (the same plan,
2026-10-21; `components/SmartMoneyMap.tsx`, `lib/bubblemap.ts`).** Straight
under the hero (after a liquidity-collapse notice, before the market tiles
and tabs): a figure strip (holding / exits not visible / out / their P&L,
`Ticker`s), then a BUBBLE MAP beside "Who is in". Its own `useLive` on the
smart-money route at `MAP_INTERVAL_S` (the server caches a build per token),
never the page's 30s detail read; its own `Freshly` in its head. The map is
SVG written here: a bubble per wallet sized by `size_usd` (sqrt; value now,
else cost, else the scan's -- the legend says which), category = the RING
hue (good `--smart`, tracked `--accent`, dormant `--dormant`; a second
category is an outer ring -- never a fill), state = the line (solid holding,
a GAP cut out for the share sold, dotted = exits not visible, dashed hollow
= out), a ripple for a first buy in the last day, a diamond + lines only for
a funder the server COUNTED (stored kind WALLET). The layout is seeded by the
address (`hash01`), never `Math.random`: the minute refresh must not
reshuffle it. Hover (or a row) lights the wallet, its funders and their
wallets and opens a card inside the figure (not a scroll box, so
`position: absolute` is safe); a touch shows the card first, a mouse click
opens the wallet. The trap the gate caught: `stroke-width` may not be
TRANSITIONED (a layout property to the motion test), and every class needs
a rule (`smm-links`, `solid`, `lg-size` had none).

**The Signal Scoreboard (`/admin/scoreboard`, owner 2026-10-21: "hit rates
of 2x/5x/10x by alert type, by wallet and by size over time").** A TAB of
the Alerts workspace after Outcomes (consolidated 2026-10-24; it was a
sidebar row in .499). ONE read (`/scoreboard`, every window in it, so the
ONE control -- the 7D / 30D / 90D `Segmented`, URL `window` -- costs no
request), then the board (signals + 2x / 5x / 10x shares on `Ticker`s +
the best call, `--fs-board`), the period chart (`charts.RateColumns`:
nested columns, 2x outermost, `--rung-2/5/10` in both themes, an empty
period a dashed gap with a dash), by alert type and by size (bars on ONE
scale, `niceTop`), and the best / weakest wallets (`tracked_performance.
verdict`, ranked from `VERDICT_MIN` measured). Backend `services/
scoreboard.py`: three bounded indexed reads (the newest `MAX_ALERTS`
alerts picked FIRST on `ix_alerts_ts`, then joined to `alert_performance`
through `repo.measured_sql()` -- a refused baseline never counts; the SAME
alerts' `alert_wallets`; `tracked_entry_outcomes` on `ix_entryout_ts` with
an EXISTS on a SENT entry card in `tracked_alerts`, `credible_entry`
applied) plus `pulse.good_set`. Rebuilt on the first read after 30 minutes
(a daemon thread behind that read; no clock rebuilds a table nobody reads);
the GET copies the table out (`asyncio.to_thread`), only a table-less
first read waits (`FIRST_WAIT_S`); a failed build keeps the old table and
waits `RETRY_S`. A peak is "≥" (sampled); rates are over MEASURED signals
and every unmeasured one is counted with its why (`scoreboard.WHY`), never
a miss; a group under `MEANINGFUL_SAMPLE` says "small sample". The
adversarial review's rules (each a `test_review_scoreboard_*`):
- A wallet's signals are EVERY alert that named it, never only the largest
  buyer; an alert is still ONE signal, sized by its largest buy.
- "Tracked buy" is a buy the bot SENT a card for (a closed entry's card up
  to its exit + `CARD_LAG`); a backfilled or under-the-bar buy is not an
  alert. An unsampled buy is "still measuring" only while
  `tracked_outcomes.still_followed` (held to `followed()`), else
  `never_sampled`.
- A measured reading with no multiple is `uncomparable`, never
  "unreadable". Best = STRONG / MIXED verdicts, Weakest = WEAK; never one
  ranking cut at #8. An unreadable roster (`good_known` false) is said once
  above the wallet lists.
- A row cap on any read is said (`read.caps`, `capped_from`) and every
  window counts only the signals from that edge on -- never a signal whose
  wallets went unread printed as "no priced size".
Class prefix `scb-` (`sb-` is StateBlock's).

**Every page but the Command Centre is its own chunk.** `main.tsx` declares
each as `const X = lazy(() => import("./pages/X"));` -- the SAME identifier
as the file, because `ops/qa.py` opens `pages/{element}.tsx` -- and `App.tsx`
holds one `<Suspense>` around the keyed `.route-view`.
`test_dashboard_pages_are_code_split` fails on an eager page import, so a
new page is added in that form. A chunk a deploy deleted reloads the tab
once (`reloadForNewBuild` in `ErrorBoundary.tsx`, plus `vite:preloadError`).

**THE COINQUANT PASS (owner, 2026-10-29; `test_owner_the_dashboard_follows_the_coinquant_reference`)
is the current look**, after the monid pass (.550): the reference's
violet-black tokens, DARK the default again (index.html and `theme.ts`
agree), Geist at regular weight (`--fw-display`) for text, titles and
figures, aqua mono eyebrows, pill buttons, `--glow` on `.shell main`, Pulse's
band a glowing card. Neutral headline figures are drawn in `--grad` with
`background-clip: text` (the `.shell :is(...)` rule in the block before the
reduced-motion guard; toned figures excluded by `:not`). TRAP: a clipped
gradient paints only inside the element's own box, so a figure that
OVERFLOWS its grid column vanishes past the edge instead of spilling --
Pulse's phone card drew "1" as two dots. Give a gradient figure its room.
CUBES.CAFE, KEPT TO ONE PART (owner, 2026-10-29, .569): .568 swapped the
whole look for cubes.cafe's and the owner rolled it back -- "I never said
completely look, only take some parts from cube web". The one part kept
(owner's pick): Pulse's band as a FRAME -- 28px corners, `--dots` over
`--glow` (three `background-size`s, so `--glow` stays two layers in both
themes) and `::before` corner marks. A reference means BORROW PARTS: ask
which parts before restyling anything wholesale. TRAP for the token tests:
they parse `--name: value;` out of `:root` naively, so a comment holding
`--other-token: words;` overwrites that token -- never write a token name
and a colon inside a comment.

**THE 2026-10-24 REDESIGN block (end of styles.css) SUPERSEDES the row-card
look** (references 218-221): `table.row-cards`, the wide Good list and the
feeds (`.ev-list`) are a grey header band over transparent hairline rows,
one OPAQUE hover fill (`--btn-hover`, sticky cells too); identity marks are
round; `a.entity` has no dotted rule; the live pill is "Live · Ns" with a
dot (stale / error stay loud); sidebar section labels are small capitals
and the active page is the accent. Edit an ORIGINAL rule rather than
redefining a bare class (`test_no_class_is_defined_twice_...`).

**A main page LEADS WITH A CHART (owner, 2026-10-24, references re-shared:
SIEM, Option Tracker, Mission Control, Definest, DataFlow).** Wallet
Alerts: Alerts over time (wide) beside By type, then the list beside
Signal performance. Tracked wallets: Realised P&L over time under the KPI
row -- summed per stored day over the wallets in view, each counted from
its OWN first day, a day it misses a gap, its join a marker (`PortfolioChart`).
Pulse (redesign part 3): a KPI row (`Strip` -> `.pulse-kpis`, four
cards, the server's day counts with the last 12 hours as `MiniBars`
counted from the events held), then a lead row of Activity by hour (wide)
beside Busiest tokens, then the feed beside Best since the alert. `LineChart`'s opt-in
`area` / `grid` / `xLabel` (fills per RUN, never across a gap; tick
values in HTML, not stretched SVG text) are on the wallet and token lines
too. Good wallets: Win rate by wallet (`WinRateChart`, the window's
MEASURED records only, `HBars max={100}`: a rate on a fixed scale, never
stretched to fill). Tokens: Biggest 24h moves (`TopMovers`, rows whose
reading carried a change only). Both drawn only with two or more. A new
chart is drawn from a read the page already makes.

**Status lives in a sidebar card on desktop (2026-10-24, part 2).**
`<StatusBar place="side" />` in `.nav-foot` draws the health pill, Live
and the Status menu as one quiet card; the top bar's `place="top"` copy
shows only at <= 900px (the drawer width), so ONE is visible at a time
(the icon rail keeps the health dot). The redesign block sits ABOVE the
reduced-motion guard, which must stay the stylesheet's last media block.
Before that: **The top bar is health, Live and ONE Status menu (2026-10-24).** The
alerting watches, the store and its latency, both clocks, the refresh
speed and refresh-now are rows of `StatusBar`'s `status-menu` popover
(`useAnchorPopover`), never items in the bar; only a WARNING (the Solana
feed down, an outdated tab) earns a pill there. The breadcrumb trail is
drawn on DETAIL pages only (`PageNav`): on a list page it repeated the
sidebar, the tabs and the title.

The shell (`App.tsx`): the RayTrack mark is a router `Link` home with
`aria-label="RayTrack Command Centre"`; the sidebar is four groups (Home,
Monitor, Intelligence, System) and collapses to an icon rail; `PageNav` (in `Breadcrumbs.tsx`) renders the Home-first
trail and, on a detail page, a real **Back** button. A registry entry with
`tabOf` is a tab of another page: its route redirects, and `isActive` lights
it instead of the owning page (no page declares one today; the machinery
stays for the next). A detail page names itself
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
do, three buttons) must not pass `isEmpty`. The other way round: without
`isEmpty`, `Body`'s `empty=` / `checked=` / `why=` never render (Alerts'
Signal performance drew Table's generic line under its own sentence).

**A live pill sits beside the read it describes.** The header's `Freshly`
is the page's only when the page is one list. Candidates printed its
lifecycle list's "no rows yet" in the header, over the inbox's two rows and
the inbox's own pill; Good wallets drew the roster's pill right over
WalletSetTable's. A page of two lists, or a WalletSetTable page, draws no
header pill (the adopt review, 2026-10-15;
`test_ux_the_wallet_and_alert_pages_adopt_...` counts `Freshly`, Panel
`live=` and WalletSetTable).

**A chain tab is a chain that works.** The owner (2026-10-14): "add only
chains which are valid and supported". `ChainTabs feature=` offers a chain
only when its feature is OK (UNKNOWN before the map answers): UNSUPPORTED
(no code path) and UNAVAILABLE (no key) are both hidden, with no chip, and
a single chain draws no strip. A LIST also needs rows there: `only=` (the
payload's `chains`, per-chain counts over the whole list --
`wallet_overview.members`, one GROUP BY) drops a working chain the list
holds nothing on (Good wallets offered five chains for an all-Solana
roster); no counts yet hides nothing. A chain the URL carries stays lit,
saying why. A budget (cooldowns, Zerion's day) is still not a capability, or tabs
would come and go. A new wallet page passes the feature it lists; a new feature gets
a cell in `chain_features` read from the operation's own predicate, never
a typed chain list in the page.

**A text filter written to the URL per keystroke is a request per keystroke.**
Keep the typed value local and write it after a pause (`Tokens.tsx`).

**A class name nobody defined fails exactly like a field name nobody
returns.** `.kpis` was used by nine `<div>`s across six pages and matched no
rule in `styles.css`, so every `Stat` inside them stacked one per row:
ALERT DELIVERY was 499px tall to show four numbers, three of them `0`. No
error, no console line, just a page that looks wrong to whoever opens it.
When a panel is inexplicably tall or a grid is not gridding, grep the
stylesheet for the class before reading the component.

**The Command Centre's cards are PACKED (`lib/masonry.ts` + `lib/place.ts`),
and that is the one change to this page that was asked for.** A grid row is
as tall as its tallest card and every shorter card in it leaves the
difference as page background: measured at 2000px, 314px under NEW
DEPLOYMENTS, 305px under ALPHA FEED, 294px under SYSTEM WARNINGS, and the
grid only 65% covered. The packer measures each card and places it, so a
short card sits under the one above it. Nothing moves, resizes or changes
what it shows.
- **A hidden tab has no frames.** rAF never fires in one and a
  ResizeObserver delivers at the end of one, so with only those the first
  pass measured the skeleton and the cards OVERLAPPED. The MutationObserver
  is what makes a background tab correct; `attributes` is never observed,
  because `layout` writes `style` on those same children.
- **The packer WRITES `grid-column`**, so the wide-table intent lives in
  `--span-cols`; reading it back from `grid-column` found its own answer on
  pass two and narrowed both tables to one column.
- **Shortest-column placement is not good enough.** It is what every
  masonry library does, it is optimal at each step, and it still finished
  with the tallest column at 1,180px against a perfect split of 935.
  `place.ts` searches the assignments instead (greedy-seeded, step-capped,
  so never worse and never slow) and gets 929 -- columns ending within 39px
  of each other rather than 430px. It chooses a COLUMN, never an order:
  `dense` would reorder, and the page has a Customize control.

**Everything else about the layout is the owner's, and it is the ORIGINAL
one.**
Four rounds of redesign were reverted on request in one session: four
operations panels above the fold, a one-line status strip, a `quiet`
one-line form on `Panel`, raised row counts and re-spanned tables. Each was
a reasonable answer to the previous complaint and each was wrong, because
the complaint was never "make it smaller" or "make it cleverer" -- it was
always the HOLES, and three of those four attempts answered it by removing
content. The page is `551c8be`'s otherwise: ten full panels, every one
showing what it always showed. Do not improve it. Fill a slot it already has with better data if asked;
never move, merge, hide, restyle or compress one. (The wallet page had the
same rule until the owner asked for its redesign on 2026-10-14 -- see "one
concise screen" below; a redesign happens when the owner asks, not before.)

**A descendant selector will reach inside a component you did not mean.**
`.cand-scores span { display: flex }` also matched the hover card's own spans —
whose `display: none` it outranked — so every hover card rendered permanently,
floating over the layout with nobody hovering. Use `>` for layout rules that
target a container's own children. The symptom is visual and silent: nothing
errors, nothing logs, and it only shows up in a screenshot.

**One visual system (the 2026-10-11 redesign; `test_the_dashboard_is_one_visual_system`).**
Colours, type, space, radii, shadows, motion and layers are tokens in
`styles.css :root`; use them, never a literal. ONE accent (`--accent`);
green/amber/red are status and money only; category hues (`--whale`,
`--dormant`, `--fresh`, `--smart`) are text + outline, never a fill. Surfaces
are SOLID (a pinned cell paints `--panel` and must match). The type roles,
the CARD/TILE surfaces and the form baseline are `:where()` groups with
zero specificity: a member's own rule keeps only its layout, and an own
`background`/`border`/`padding` silently beats the group. A `<button>` member
beats them too (the `button` rule has element specificity), so a button-card
sets its surface itself (`.quick-act`). Badge = status, tag = category,
toggle chip = control; workspace tabs are underline NAVIGATION, `.tabs` is a
filter. Anything that can open inside a scrolling table is FIXED (`Tip`,
`useAnchorPopover`, portalled), never `position: absolute`. A fixed `Tip` is NOT portalled: an ancestor with a transform (a hover lift) becomes its containing block and stacking context, and the next card paints over it -- `.sum-tile` is `contain: layout` (the same box hovered or not) and rises to `--z-popover` while it holds an open tip (the 2026-10-15 review, M1).

**Two themes, one token set (the 2026-10-14 brief, section 11;
`test_the_dashboard_has_two_themes_from_one_token_set`).** The dark `:root`
and `:root[data-theme="light"]` (written that way, never a second bare
`:root {` -- the tests read the first one) declare the same names; every
literal colour, gradient and shadow token is re-declared in light, `var()`
aliases are not. The attribute sits on `<html>`, set before first paint by
`index.html`'s inline script, so the `:root` aliases (`--up`, `--chart-*`)
re-resolve -- on a descendant they would stay dark. `--bg` is the canvas
ONLY: `--field` fills inputs, `--well` the segmented track, meter/hbar
tracks and code. Text on a solid fill is `--on-accent`/`--on-status`/
`--on-warn`, never `#fff` and never `var(--bg)`. No component gets a
`[data-theme] .x` override, no rule outside the token blocks writes a
colour (the `[data-fade]` alpha masks and the RayMark tile are the
exceptions), and a chart's strength is a token (`--chart-area-alpha`). The
choice is `raytrack.theme` (system|light|dark) in ONE store, `lib/theme.ts`
(`useSyncExternalStore`), read by the top-bar toggle, the admin menu and
Settings; it follows the OS live only while "system", and another tab's
change through `storage`. A switch sets `data-theme-switching` for two
frames so every 120ms colour transition does not play at once. Contrast
is measured FROM THE TOKENS, translucent fills composited
(`test_ux_light_theme_meets_aa_on_every_surface_it_draws`): every text
token AA on every surface it is drawn on, in both themes; light `--faint`
and the chain dots 3:1. A decoration drawn at a fraction of `--muted`'s
opacity is under 3:1 -- use `--faint` (the unsorted `.sort-mark` was 1.97:1).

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

**Scroll reveal hides content until it is shown -- so it must never be the
only way content becomes visible.** `data-reveal="wait"` is `opacity: 0`. In
a hidden browser pane no observer callback is delivered, and all 18 sections
of a wallet page stayed invisible with their text in the DOM. `motion.ts`
keeps a safety net: anything ON SCREEN in a VISIBLE document that is still
waiting after 900ms is revealed. When a sweep in a hidden pane reports
`opacity: 0`, check `document.visibilityState` before calling it a bug.

To verify a UI change in a real browser, use the `verify-dashboard`
skill (seeded store, stubbed workers, QA-only token).

**The wallet page is one concise screen (owner, 2026-10-14: "too
scattered ... if u cant fetch then simply eliminate it, we need
cumulative, not realtime ... you really think I am gonna read this long to
see a wallet? hell na").** This SUPERSEDES the `.180` rule ("the layout is
the owner's choice -- do not redesign it"); the owner asked for the
redesign. For EVERY wallet, in order (`test_the_wallet_page_is_one_concise_screen`).
**The composition (the visual redesign override, 2026-10-15: "make visible
structural changes"; `test_redesign_the_wallet_profile_is_a_hero_then_main_and_side`):**
a HERO card (`.card.wd-hero`), then a MAIN + SIDE grid (`.page-grid.with-side
.wd-layout`, stacked main-first under a 1040px content column; 640-1039px
pairs the side's short cards two by two) -- main = the EVIDENCE: Performance
(`WalletWindows`: the realised line over time, drawn only over a measured
lifetime row with two priced sells, then the measured windows as row cards;
Full analysis's `WalletCharts` no longer repeats the line), Open positions and
Wins & losses, both `variant="cards"` with the ROI / hold paired beneath
(`.pair`) in a `.wd-rows` wrapper (cells step in on a phone); side = the
DECISION: the Recent checkup card FIRST (beside the hero that asked), "Why it
qualified" (that title only for a member still meeting the rule, else
"Reasons and verdicts"; the verdicts as labelled rows), Found because
(`FoundBecause`, a card of labelled rows, each only when recorded), Linked
wallets + Shared funders (their cells step in and wrap at the side's width).
- ONE HERO / SUMMARY CARD (the UX pass, 2026-10-14, modelled on the owner's
  reference 164.png; it REPLACED the header card + figure strip,
  `test_ux_the_wallet_profile_is_one_summary_card_...`; since 2026-10-15
  the hero: an identity mark `.wd-avatar` -- initials, aria-hidden -- and the
  key figures as a ROW of KPI tiles, `data-n` columns, never a hole): overline, name
  (editable), chain · behaviour (`STYLE_WORDS`, UNKNOWN left out) · tracked
  / lifecycle as words, address + copy, seen/last trade; ONE verdict chip
  top right -- the GOOD-ROSTER label when on it (`quality.roster`, from
  `wallet_roster.membership`, the table the Good tab reads) with "under
  the rule now" beside it when lapsed, "removed by you", "do not follow"
  when the RECORD decided it (`refusesFollow`: never the thin-data "not
  yet"), else trader quality, never "not good" -- ONE decision, `chipOf`;
  the chip's verdict carries its reasons on hover and the Why block leaves
  it out (`Said.verdict`); Copy
  link, Explorer and ONE `•••` menu (`MoreMenu`, `useAnchorPopover`:
  lifecycle, monitor, export, compare, pin). A dormant wallet's
  `DormantLine` leads the figures inside it. Then `WalletKpis`: a 2x2 of
  KEY figures -- realised P&L, ONE win rate with its window (longest
  measured of 90D/60D/30D, the others beneath; none measured -> the
  LIFETIME record, labelled so), completed positions "N
  across M tokens" (M = `graded_tokens`, only when every closed position
  was graded), evidence quality -- and every other measured figure in ONE
  quiet line (portfolio + read age, total / "P&L if still held", PF,
  expectancy, best-trade share, median hold). MEASURED only: a figure the
  record cannot produce is LEFT OUT, never a "not read" tile; with no
  money figure one line says so. Win rates and PF / best-trade share are
  the Good list's own records (`performance.records` =
  `wallet_overview.records_from`, which `_build_records` calls too). One
  muted `ConfidenceLine` under them. Beside them (stacked under 880px):
  "Why it matters" = ONE sentence (`mattersOf`), conclusion first: removed
  by you; a lapse and its ONE reason (no promotion reasons -- they are the
  roster chip's hover, and `whyLines` drops them for a lapsed member);
  "Do not follow: <first reason>" for a refused follow; else the first
  `MATTERS_LINES` of `whyLines` ("notable: ..." -- a bare "N closed
  positions" is never a reason, `COUNT_LINE`). It returns what it SAID
  (`Said`: lines, concerns named) and the Why block starts after it: no
  reason, concern or verdict twice on one screen. Two EQUAL actions --
  Track wallet and Run recent checkup (`CheckupButton`; the press opens
  its ONE card at the top of the side column and scrolls it into view when
  it is below the fold or under the sticky bar, whose bottom edge is
  MEASURED at the press into `--stuck-top` -- never a copied 56px / 104px;
  `RecentCheckup.tsx`, see `services.md`), in the hero's last row beside
  "Why it matters" (`.wd-hero-foot`).
  Found because is ONE short side card (`FoundBecause`; it was the one
  line `FoundLine`); "last seen on" is a row only when the latest sighting
  differs.
- The Recent checkup panel leads with the CONCLUSION (`Conclusion`: "N new
  trades since the last checkup" in the server's period words, "at least"
  on a partial read, the position moves) -- after the not-read banner,
  never instead of it -- then the figures, form and verdict, ONE
  "Missing" line, and how the chain was read in a collapsed `.ck-tech`.
  The banner is ONE plain sentence (`plainWhy`, from the result's fields);
  the server's `why` (env-var names and all) leads Missing for a partial
  read and sits in `.ck-tech` for one that did not read. An unread
  checkup's figures are "on record", never "in period"; the realised
  CHANGE tile is drawn only when it differs from the period's realised.
- Why (`WalletWhy`: <= 4 reasons after the ones the card said; concerns; the
  follow / trader / lifetime chips, no chip for an unreached verdict) in the
  side column; Windows (`WalletWindows`: 7D/30D/90D/1Y/Lifetime, measured
  rows with a close only, under the realised line) in the main; open positions (`OpenPositions`: priced bags with a known
  cost in a table, every other bag -- unpriced, unknown cost, cash -- in ONE
  line, no refresh button); ONE wins & losses table (`WinsLosses`, 5 + 5;
  Entry timing / MFE 24h / Capture are never columns, only the token's
  hover when measured, and nothing reads "fetching"); Linked wallets in
  brief (direct links only, five strongest, a funder's `kind`/`label` from
  the payload as a tag -- the component infers nothing).
- Everything else in ONE collapsed `<details className="wd-full">` Full
  analysis, rendered only while open, each block LEFT OUT when it has no
  measured value (`WalletMetrics`, `WalletCharts`, `ForwardReturns`,
  `TradeQuality` return null; unknown figures are counted in one line,
  never a wall of UNKNOWN). The Details tabs and every export route stay.
- The review's rules (`test_the_concise_wallet_page_claims_only_what_it_measured`):
  an UNVERIFIED holding (`holding_verified` false: alerted buys, or a
  backfill with no balance read) makes the total "P&L if still held" and
  the positions column "If still held" with the caveat always said --
  never decided from `source === "ledger"`; "0 closed" only where exits
  are visible (`coverage_mode`); EVERY win rate / window profit factor on
  the page is a record (`records_from(hz, windows=PAGE_WINDOWS)`), so the
  Windows table and Full analysis's Every window (`WalletRecency`) cannot
  print "100% of 2" beside a strip that refused it; the balance read's age
  is IN the Portfolio tile; Wins & losses is always the P&L order (the
  document sends no `outcome_order`; By ROI / capital asks the outcomes
  route); an unreached, unexplained verdict row is left out (`Axis`); the
  provider's 30 days and unbacked proceeds are `OutsideLedger`.

**The Wallets workspace is THREE tabs (the master prompt, 2026-10-14,
section 6: "Do not make a separate Top Traders primary navigation
category").** All wallets (`wallets`) | Good wallets (`good-wallets`) |
Tracked. Top traders (`top-traders`) is `hidden` like Operators -- still
routed, in Ctrl+K and in `pages:` -- because a top trader is a SOURCE:
All wallets' Found as chips (holders / top traders / from watches, plus
the TRACKED role, `found_as=tracked`, its count `tracked_count`, an
unreadable tracking store said as an error, never "none") and Good
wallets' Top traders section, each row saying "top trader on $X (#3 of
30)" (`play` / `plays` from `found_groups`). The four-tab history
follows. More holds the RESEARCH views -- Dormant,
Freshies, Whales (with its Rich tab), Worth watching (`worth-watching`) --
then the P&L leaderboard (`top-wallets`, renamed so "top traders" means only
a play's top 30) and Candidates (the 2026-10-11 spec: "More: Dormant,
Freshies, Whales, Rich and other research views"). The 2026-10-09 brief cut
the strip to three and HID Top traders as "From Plays"; the owner then asked
"I can't even see top traders list? where is it" (2026-10-10) -- a page the
owner reads is never hidden to simplify. Operators, Cleanup and Sources
(`discovery-effectiveness`) stay `hidden: true` with Watchers, Compare,
Rankings and Behaviour -- off the strip AND the More menu (the spec: not
primary navigation), still in `WORKSPACES.wallets.pages` (ops/qa.py reads
it; the More menu is that order's `secondary` pages), still routed and in
Ctrl+K, because Compare `?w=`, `?run=` and the Operators links land there.
- **Good wallets membership is PERMANENT; only the owner removes** (master
  prompt 6.2, see `services.md`). A member whose record no longer meets
  the rule stays, its warning under the reason (`RosterWarnings` over the
  row's `good_warnings`, the wallet header's warn badge over
  `quality.roster.warnings`); the header counts `lapsed` apart. Remove is
  a row action (Track / Open / Remove, `goodActions`) AND in the wallet
  page's ••• menu (`MoreMenu`, `roster.good`); Add back is the wallet
  page's ••• menu for `roster.removed` and the folded "Removed by you"
  list (`removed_manually` on the roster read -- null said, never an empty
  list). Both are `RosterButton` -> `RosterDialog` (portalled `tw-modal`,
  focus trapped, Escape out), which NAMES the wallet, says what happens,
  takes an optional note and posts `rosterPath` (a test holds it to the
  API's routes); a 409 is shown in the dialog. The change log says
  "Removed by you" / "Added back" for kind `manual` and keeps old rows as
  they were. The routes EVICT every cached response naming the wallet
  (`_roster_answer`, case-folded) and All wallets' list: the wallet page's
  15s `wallet-intel` copy kept offering Remove after a Remove, and the
  second press was a 409 (the review). A member's warning is drawn on
  EVERY surface that calls it good, from the server's one reading
  (`RosterWarnings`): All wallets' Verdict (`verdict_warnings`), a play's
  good wallets (`warnings`), Top traders (`good_warnings`, and
  `good_under_rule` in the counts line) and the dormant split's wallet
  cell (`roster_warnings`).
- **The Good table is the master prompt's section 7 (SUPERSEDES the
  compact "every column visible, no selector" bullet below):** wallet +
  nickname, chain, why it's good (word + reason + provenance "top trader
  on $X (#3 of 30)" / "a notable holder a scan kept" + warning), win rate
  for the SELECTED window (the 30D / 60D / 90D `Segmented` in `controls`,
  URL `horizon` in KEEPS_PAGE: the column's header, value AND sort; the
  other two small beneath; a dash with its why, never 0%), realised P&L
  (lifetime, the window's beneath), trades · tokens, consistency,
  behaviour, characteristics, last activity, actions. Evidence, trader,
  confidence, follow, worth, good since, first tx and observations are
  `secondary` in Columns under `tableId="good-wallets-v2"`. No Order, no
  blurb, no note; sections stay.
- **Good wallets is FOUR FIGURES and ROW CARDS (the visual redesign
  override, 2026-10-15, redesign_brief.md; SUPERSEDES the table half of the
  bullet above; `test_redesign_good_wallets_is_four_figures_and_row_cards_that_fit`).**
  Header; `RosterFigures` (good, not tracked yet, under the rule, the
  SELECTED window's median win rate over the page's MEASURED records, "N of
  M", "on this page" when the roster runs past one -- none is a dash, never
  0%), drawn by WalletSetTable's `lead` from the list's own payload; the
  "Roster" card with labelled fields (window pills, Chain only while the
  strip is drawn -- `.gw-chain:has(.tabs)`, Sort, Columns) OUTSIDE the
  read's Body, so a window switch never takes the controls away; then
  Recent changes (a feed) beside Removed by you (`page-grid with-side`).
  The list is `GoodList`, not DataTable: identicon (`WalletAvatar`, accent
  hues only), figures aligned by ONE grid template (`goodGrid`, the same
  numbers `.gw-row`'s CSS mirrors), the win rate big, the reason as the
  row's own second line, Track the primary, Open, Remove, a chevron; every
  column not in the row is in the row's detail. `useListMode` MEASURES the
  list: one line only when the whole row fits (never a sideways scroll), a
  two-tier card below, a phone card (figures first) under 600px. A press
  inside a portalled dialog is not the row's (`currentTarget.contains`).
  The set layout (Freshies, Whales, Dormant, Worth watching) is untouched.
- **Good wallets is the roster and NOTHING else** (`members("GOOD")`, total
  = `wallet_roster.good_count()`, the only set announced; the 2026-10-11
  spec: "Do NOT mix unqualified candidates or merely promising wallets").
  The 2026-10-10 Show filter (All = `GOOD_OR_WATCH` / Good / Worth
  watching) is gone and `GOOD_OR_WATCH` is a 400; **Worth watching** is its
  own page (`WorthWatching.tsx`, `members("WATCH")`), linked from the
  header. Its rows still carry `tier`/`tier_why`, so the shared list draws
  the Tier cell there.
- **Good wallets is ONE list divided by how each wallet was found** (the
  2026-10-14 report: "top trader good wallets and notable wallets from a
  play in a single category along with other wallets, with a divider"):
  Top traders -> Notable holders -> Other, a `DataTable section=` header row
  per group counted from the payload's `groups` (the server's
  `found_groups`, the whole roster read in the same request, `truncated`
  said, never silent). A column sort orders INSIDE a section, never across.
  Found both ways = once, under Top traders, an "also a holder" chip.
  Display only: the rows are the roster whatever the group.
- **The Top traders page (hidden since 2026-10-14) is ONE table** (same report: "only show top trader
  good wallets, not to scan top traders ... why would I need 2 plays or 3
  plays? ... keep it very simple"): `/wallets/top-traders` =
  `members(GOOD, found="top_traders", order="pnl")` -- wallet, chain, found
  on (token, "#3 of 41", +N), P&L on token (`RankPnl`), P&L %, 30D win rate,
  lifetime realised, Track -- and ONE muted counts line (good / not good /
  still being checked / not read yet / could not be judged). One
  `useLive`, no toggles.
  The walk form, Repeat traders, Every play and Recent walks are gone (walk
  from Discovery's Find, walks are in Scan History; the `/plays*` and
  `/toptraders/runs*` routes stay for exports). `?run=<id>` redirects to
  `/admin/discovery?run=<id>` (a walk's run page); Scan History opens every
  run there.
- **Discovery is ONE workspace, in order (Track D, 2026-10-14):** header
  + purpose; Scan a contract (chain, contract, Find mode, the pool rule in
  a line); Scan progress only while something moves (ScanLine, the job as
  a Mission Control card in `ScanProgress.JobProgress`: bar over processed
  / total, start / % / server ETA, chips, four figures); the latest result
  (a press with no result opens the SAVED one -- `preserved_run_id` -- its
  try beside it from the contract's one-off read-back, never a poll);
  Needs attention (`JobFailures`: sentence, Rescan, Open saved result, the
  job's Retry N); Previously scanned. ONE `useLive` for the queue
  (`test_owner_discovery_is_one_workspace_in_the_order_a_person_works_it`).
  `ApiError.body` carries a refused press's outcome. The review's rules
  (`test_review_trackd_*`): EVERY press keeps its answer (`press`: outcome,
  `runId` -- null when refused before a run opened -- and `savedId`) and
  says it beside the saved result it opened unless the read-back shows
  that very try; `pressSeq` re-reads the open contract's row after every
  press. A plain visit opens the newest saved result (no URL write, no
  scroll; "Latest result"). Needs attention adds `never_read`, is ordered
  `bySeverity`, and leads with `AttentionSummary` (also the header's
  `meta` pill, which jumps there).
  The re-review's rules (`test_review2_trackd_*`): "Latest result" is the
  RUN's label (`autoId`, still `recent[0]` of the first page), and a ?run=
  removed under the mounted page reopens the latest; a press refused with
  nothing to open scrolls its notice (`.press-notice`, naming the contract)
  into view, and a Needs attention Rescan on a chain refused NOW
  (`JobFailures now=`) is greyed with the reason, never a press the server
  refuses unseen; any Open but the press's own (`openRun(id, true)`) drops
  `press`; "Blocked" is a PRESENT state -- each item's `severity` is
  `severityNow` against the contracts read's `blocked_now`, said once as a
  "Now" line; `never_read: null` is said, never zero rows; every jump is
  `jumpTo` (the sticky bar MEASURED into `--stuck-top`, never a copied px).
  The adoption (2026-10-15, `test_ux_discovery_adopts_...`,
  `test_review3_trackd_*`): `PageHeader` (the registry's purpose, the long
  words in `note`, Scan History an action, the attention pill in `meta`),
  the scan form right under it as the primary action area; every outcome,
  blocker and failure is a state block (`OutcomeNotice` = StateBlock's
  `NoticeBlock`, `BlockerBlock` = `ProviderFailureBlock` only on the
  payload's `helius` flag, `ReadFailedBlock` with `causeOf`, `EmptyBlock`,
  `PartialBlock`); both bars are `ProgressBar` (one scan is 0 of 1, never a
  sweep). A row (or an open result's notice) whose Rescan a refusal NOW
  greys says the outcome's `fact` (`with_sentence` / `_explain`: the
  sentence without its action) and then the refusal as TEXT (`RefusedNow`),
  never "Rescan it in a moment" beside a grey button; RayTrack's own error
  (high) stays RayTrack's under a refusal; the Blocked tile is "Blocked
  now" naming the refusal, else "refused the last try".
- **A Discovery run LEADS with "Good wallets from this play"**
  (`PlayGoodWallets`, from `run.wallet_check.good_wallets` -- `role`,
  `trader` figures, `position_usd`): the outcome line, then Top traders
  (P&L $ and %) and Notable holders (position), each wallet + figure + why
  + Track. Everything else for a run (counts, Wallet check, category
  tiles, holder tables, the walk's table) is inside ONE collapsed
  `<details className="run-more">` "Show every wallet from this scan" --
  kept, not deleted. Find defaults to both (the served `default`).
- **Discovery's STRUCTURE (the visual redesign override, 2026-10-15,
  `test_redesign_discovery_is_a_scanning_workspace_not_the_old_layout_restyled`):**
  the scan form is the hero (chain, contract, Scan as labelled fields on
  one row); the job is a Mission Control card (scan lines are LINES of it,
  never boxes) with `JobFigures` as a KPI row under it; the result is a
  side column (`TokenCard`: figures on the card, no box per figure;
  `FoundCard`: a `found-list` of counts -- a notable-only run or a walk
  still queued is a dash with its why, never the check's 0) beside
  `PlayGoodWallets`' tiles. "Previously scanned" is a COMPACT TABLE
  (`.ps-list`: token, when, holders / traders / good, status, Open /
  Rescan) whose counts are the row's `found` -- its run's own wallet
  check, batched (`_attach_found_counts`); an unknown count is a dash
  with a state word, never 0. Under a 940px page the SAME rows restack in
  CSS (grid areas on `td:nth-child`), so Open / Rescan never hide behind
  a sideways scroll; where the table barely fits it fits by WRAPPING (who
  asked, a newer try's pill), never by overflowing.
- **HISTORY, superseded by the section-7 table above (owner, earlier on
  2026-10-14: "minimize everything ... everything has to be visible when
  I open the actual wallet category"):** the Good table was ONE compact set, every column visible, no chooser (no
  `tableId`), no secondary columns, no Order, no blurb, no note: wallet
  (chain dot, "also a holder"), why it's good, win rate 30D · 60D · 90D
  (each row's OWN three windows, `records` from `_attach_records`, a dash
  with its why when not measured), realised (lifetime, 30D under it),
  trades (closed, tokens), consistency (PF, best-trade share), last trade
  (+ characteristics), Track. The page has no window selector, no Tracked
  filter, no "how wallets get checked" panel and no Run check (All wallets
  keeps it); recent changes are the five newest. The bullets below are
  the 2026-10-11 history.
- **The Good table was the owner's twelve columns** (`WalletSetTable`
  `layout="good"`): wallet, chain, quality (`good_label` + `good_why`), win
  rate for the window, completed · tokens, realised, consistency,
  behaviour, characteristics, confidence, recent activity, Track. Every
  other column is `secondary` (DataTable: hidden by default, in COLUMNS;
  the chooser's baseline is `!c.secondary`). It passes `box` so the
  scrollbar and the jump arrows show on a short roster, and its own
  `tableId` (`good-wallets`) so an old saved choice cannot hide a new
  column. A reason cell clamps (`.set-why`).
- **The 30D / 60D / 90D win-rate selector** is URL state `horizon` (in
  KEEPS_PAGE), offered from the payload's `horizons` (the TSX fallback is
  held to `wallet_overview.WIN_HORIZONS` by a test), sent to the list AND
  the export through WalletSetTable's `scope`. The server recalculates
  (`window_records`, see `services.md`); a record that is not measured
  draws its DataState and why (`NoRecord`) -- never a 0%, never `?? 0`.
  The controls count from the LIST's own payload (`not_tracked`,
  `horizons`, via the `controls` render prop).
- **ONE roster clock.** The header, "recent changes" and "How wallets get
  checked" (`WalletCheck.tsx`) all draw `/wallets/roster`, which carries
  `check` = `wallet_check.status()`. A panel that wants data rides that read.
  Its text names only the server's constants (`rules`), never a typed 150
  or 40 -- a test greps for bare numbers.
- **Run check now** (`CheckNowButton`, Good wallets AND All wallets) POSTs
  the check route, toasts the result and calls `useRefresh().refreshNow()`
  so every list re-reads. A pass still running says so, never "0 assessed";
  a press in the 10-minute cooldown is a 429 whose detail says when.
- **"Not tracked yet" is a filter, not a list** (`tracked=no`, page and
  export). An unreadable tracking store is an error there, never "nobody
  tracks anything" -- that would list tracked wallets under the filter.
- **All wallets' Verdict and Type filter on the server** and reach the
  export (`/discovery/wallets(/export)?verdict=&group=`); only a SET filter
  is sent. Found as has a "from watches" chip (`found_as=watch`, the
  wallets a /watch alert named); its counts are `found_counts` (inclusive
  per way), never the exact-combo `counts`, and a row's ways are
  `found_as.split("+")` -- never compare it to one literal. A row with no `verdict_state` is unknown, never "not good", and
  "not judged yet" always says why. The scan page's Wallet check panel is
  drawn only when `run.wallet_check` is there; waiting is never "not good".
- **All wallets is six columns (the 2026-10-14 UX brief;
  `test_ux_all_wallets_is_six_columns_one_filter_row_and_blank_cells_say_why`):**
  wallet (chain dot), Found as (+ the TRACKED role), Verdict (why on
  hover), Recent activity (trade, else sighting or found time),
  Performance (realised + the LEDGER's win rate, `win_records`: 90D else
  Lifetime, the Good list's record; "buys only" when `sells` is 0), Track /
  Open (right-aligned, so Open lines up on a tracked row); the rest
  `secondary` under `discovered-wallets-v2`. A cell the record cannot fill
  is `<Blank why=...>`, never "not read" -- and a FINDING ("not a top
  wallet", "buys only") is never a blank. ONE filter row: the Verdict strip
  (its counts are the summary; two by two on a phone, `.dw-verdicts`) then
  Found as and Type as selects. `verdict_counts` is keyed GOOD / NOT_GOOD /
  NOT_JUDGED (the page read `vc.good` and never drew a count); null =
  unknown (no counts drawn), absent = an older server. The table note names
  the current sort (`ORDER_WORDS`). All observed folds its advanced filters
  into `details.more-filters`: open at first when one is set, opened by
  code only on 0 -> N, never closed by code (`open={count > 0}` snapped
  shut mid-edit; the `test_review_all_wallets_*` tests).
  THE REDESIGN (owner's override, 2026-10-15;
  `test_redesign_all_wallets_is_verdict_tiles_over_one_workspace_card`)
  SUPERSEDES the filter row above: the header carries `HeadCount` (the
  verdict counts' sum, handed up by `onCount`; the list's total only with
  no verdict set), the Found by scans / All observed pair in `actions` and
  Run check now; the Verdict strip is a KPI row of `VerdictTile` buttons
  (`aria-pressed`, pressed again = every verdict, a dash for an unknown
  count, Removed by you only while it lists something) in a `SummaryRow
  min={150}` (two by two at 375, four across at 1024+); then ONE `.card`:
  title = the verdict it lists, Export + Pager in its head, `.lfields`
  (the page's ChainTabs as `chainField`, Found as, Type, Sort = `dorder`),
  the table `variant="cards"` led by `WalletMark` (a pattern from the
  address, decoration only). A card under `COMPACT_W` folds Found as,
  Verdict and Activity into the wallet cell (`FOLDED`, still `secondary`
  in Columns) so Track / Open never sit behind a sideways scroll; the
  measure HOLDS while the Columns panel is docked (`data-cols-open`), so
  the columns being chosen never refold. A phone stacks each row as a card
  (CSS only, `.dw-table`); the sticky column's phone `max-width: 46vw`
  must be undone there or the identity takes half the card.
- **A run page reads `run.kind` first (the 2026-10-10 "empty" report).** A
  `top_traders_walk` is headed as the walk OF its scan (`asked_by_run`, a
  link back), its tiles are `walk_counts` (traders seen / with a P&L /
  ranked / not ranked -- its `analysed` is TRADERS, never "holders read"),
  and it draws no holder section and fetches no `/wallets` or `/records`;
  its rows come from `run.top_traders` (`is_walk`). "Previously scanned"
  lists holder scans (`recent_contracts`); a `walk_only` row says "no
  holder scan", never "not ranked". A trader's P&L shows realised,
  unrealised and the rank's total as separate cells (`RankPnl`).
- **A quoted `/intel/...` path in a comment is read as a call** by
  `test_the_dashboard_reaches_every_new_feature`. Describe a route in words.

**Tracked Alerts (`pages/TrackedAlerts.tsx`, `services/tracked_feed.py`)
is where a tracked wallet's cards are.** Reported holding a tracked BUY card:
"I wanna see this tracking alert on dashboard in the respective category and
it didnt show, or if it did I couldn't navigate." Every alert page read the
judges' `alerts` table; the tracked cards live in `tracked_alerts` (one row
per card per room, sent or not and why), and only `/tracked-alerts` reads
them. It is a tab of the Alerts workspace right after Wallet -- no sidebar
slot.
- **The chips are the service's** (`tracked_feed.CHIPS`, a `kind` the feed
  accepts each); the page's copy only draws the row before the first answer
  and a test pins it to the server's. The counts come from the same
  `counts()` read as the list, with the same wallet AND token: chips counting
  every token beside a list of one promise rows the list cannot show.
- **Two filters that cannot both hold list nothing.** `kind=notsent&state=SENT`
  intersects to an empty state list, and the reader takes an empty list as
  "no filter" -- so the service answers it without reading.
- **Performance over time rides the existing reads.** Each Tracked Wallets
  card's `series_30d` and `entries` summary come from one batched read per
  chain inside the 45s-cached build (`tracked_feed.attach_history`), so the
  page keeps its one clock. The wallet panel on Tracked Alerts reads
  `/tracked-wallets/{chain}/{address}/history` at the `historical` tier: a
  daily row cannot change faster.
- **A day is a gap, never a zero.** `Lines` (lib/charts) and the card's
  `Spark` walk the days from the first stored row to the last; a missing
  day or an unpriced total breaks the line. Fewer than two days draws
  nothing: not tracked long enough is not flat.
- **Tracked Wallets is a portfolio workspace (the redesign, 2026-10-15;
  `test_redesign_tracked_wallets_is_kpi_cards_then_large_wallet_cards_...`):**
  Whose / Chain as `.lfield`s with the build time and export; KPI cards
  where Unrealised is DRAWN only when reliable (its why on Open value's
  basis, said once -- not again under an unread note); then `page-grid
  with-side`: one large card per wallet, ALWAYS open (no accordion: it hid
  every other wallet's positions), four `--panel-2` figure tiles, its
  `POSITIONS_ON_CARD` largest positions as a compact LIST (`.tw-pos`, no
  `Table`: its scroll track drew under rows that never scroll) beside its
  `ACTIVITY_SHOWN` newest moves (`.tw-timeline`), the rest one exact link
  away (both caps <= the service's `POSITIONS_SHOWN` / `RECENT_SHOWN`);
  since-when is a tag, Edit tracking is in the head, the foot only for
  entries, an unread card ONE line in the server's words (no per-card
  block or Retry). The review (M1/M2/L3): the side column is EVERY wallet
  as one row (`WalletIndex`: realised over open value, last trade, a press
  jumps to the card), FIRST in the DOM and when stacked; beside the cards
  it is sticky under the top bar's MEASURED height (`StuckTop` ->
  `--stuck-top`, re-measured by a ResizeObserver) and capped at the window
  with the list scrolling inside -- a sticky column taller than the window
  never shows its bottom. Latest moves / largest positions are gone: cards
  are newest-trade first, so they repeated the first card beside it. The
  one-wallet view (and a view of one) drops the side column.
- **Every way in links here:** a Tracked Wallets card's "Alerts →"
  (`trackedAlertsHref`), Wallet Alerts' "Buy · Sell · DCA → Tracked" (it
  used to grey those out as "not written" and claim it listed tracked
  buys), the Live Tokens row's triggering wallet, and the wallet page's
  existing Alerts slot (`wallet_terminal.alerts()["tracked"]`; no section
  added). `?wallet=` on Tracked Wallets opens that one card.
- **A bar-free follow-up has no dollar box** in the Track modal: an alert
  kind whose `usd_key` is null (price multiples, tokens moved out) fires on
  what happened, not on a size.
- **Received (airdrop / mint) has its own chip** (`tracked_feed` group
  `received`). A moved-out or received row's Size cell is
  `detail.value_usd` as "≈$X value" (a stored price, not proceeds) or a
  dash -- never "unpriced", a word about a trade.
- **Naming a wallet in the Track modal re-reads the nickname map**
  (`loadNicknames(true)`): the service writes the canonical nickname, and
  every WalletLink reads the one session map, fetched once -- without the
  re-read every row kept the old name until the next session.

