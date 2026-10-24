// Every page, once.
//
// The sidebar, the workspace tabs, the breadcrumbs, the Back button and the
// command palette all read this list. They used to be three separate ideas of
// what the app contains -- a GROUPS table in App.tsx and nothing at all for the
// other two -- which is how a page ends up in the navigation but unreachable
// from search, or titled one thing in the sidebar and another in its own header.
//
// PRIMARY vs WORKSPACE is the change the consolidation phase made, and it is
// the only structural idea in this file. The sidebar had grown to fifty
// entries across seven groups: everything the system could do was a permanent
// destination, so nothing was. Now a small number of pages are `primary` and
// appear in the sidebar, and every other page is a TAB of one of them.
//
// A tab is still a real route. It has its own URL, it is deep-linkable, the
// palette finds it, and refreshing it works -- the only thing that changed is
// that it stopped occupying sidebar space. Nothing was deleted and no page
// component was rewritten: App.tsx renders the strip above the outlet from
// what it reads here, so a page does not know it is in a workspace.

import type { IconName } from "./icons";

export interface PageDef {
  /** Route under /admin; "" is the command centre. */
  path: string;
  title: string;
  /**
   * ONE line, under the title: what the page is for (the 2026-10-14 UX
   * brief: "Page title and concise purpose (one line)"). `PageHeader`
   * draws it unless the page passes its own; every primary page has one
   * (a test holds it to a line). The longer explanation is the header's
   * `note`, one hover away -- never a second sentence here.
   */
  purpose?: string;
  icon: IconName;
  group: string;
  /** In the sidebar. Everything else is reachable as a tab or by search. */
  primary?: boolean;
  /**
   * Deliberately absent from the sidebar AND from every tab strip and
   * More menu, while staying routed. Not the same as "not primary": a tab
   * is one click away and meant to be found, this is meant not to be.
   *
   * The 2026-10-09 brief ("dont make the system look too complex") hid
   * the Wallets workspace's other pages this way: their routes, Ctrl+K
   * entries and every inbound link (Compare `?w=`, From Plays `?run=`,
   * Operators) keep working, and they stay in `WORKSPACES.wallets.pages`
   * because ops/qa.py reads it. Hidden first; deleted only once the owner
   * has not missed them.
   */
  hidden?: boolean;
  /**
   * A tab that lives behind the strip's "More" menu instead of on it.
   * The Wallets More menu holds the P&L leaderboard and Candidates (the
   * 2026-10-09 brief) -- routed, searchable, listed in the workspace (QA
   * reads `pages:`), just not on the four-tab strip.
   */
  secondary?: boolean;
  /** The workspace this page is a tab of, by key. */
  workspace?: string;
  /** Its label in the tab strip, when the page title is too long for one. */
  tabLabel?: string;
  /** Extra words the palette should match on. */
  keywords?: string[];
  /** Tab keys this page reads from `?tab=`, with their labels. */
  tabs?: Record<string, string>;
  /**
   * An entry that is really a tab of another page. Its own route redirects
   * there; the sidebar marks it active from the tab, and marks the owning
   * page inactive, so two entries are never lit at once. No page uses this
   * today -- the pair that did (Launchpads under Deployments) went with the
   * deployment subsystem -- but `isActive` and `Breadcrumbs` still honour it.
   */
  tabOf?: { path: string; tab: string };
}

// Four groups, and the order is the order of the questions an operator
// arrives with: what is happening, what did we conclude from it, what is the
// system doing by itself, and -- last, because it is where you go when
// something is wrong rather than where you start -- is it healthy.
// "Autonomous" was a group of its own until 2026-09-30, holding Engine
// and Learning; both subsystems were later retired whole, with Patterns.
// "Radar" held the DEX Radar and its setup page; the whole scanning
// subsystem was removed from the backend, so the group went with it.
export const GROUP_ORDER = [
  "Home",
  "Monitor",
  "Intelligence",
  "System",
] as const;

export interface WorkspaceDef {
  key: string;
  /** The primary page this workspace belongs to. */
  home: string;
  title: string;
  /** Page paths, in tab order. The first is normally `home`. */
  pages: string[];
  /** A workspace nested inside another. None today: Patterns, inside the
   *  Engine, was the only one, and both were retired. */
  parent?: string;
}

// The tab strips. One entry per primary page that has more than one screen
// behind it. (Engine, Patterns and Learning were workspaces too, until the
// subsystems behind them were retired.)
export const WORKSPACES: WorkspaceDef[] = [
  { key: "tokens", home: "tokens", title: "Tokens",
    pages: ["tokens", "live", "watches"] },
  // Three tabs -- All wallets, Good wallets, Tracked -- and a More menu of
  // the RESEARCH views: Dormant, Freshies, Whales (with Rich), Worth
  // watching, the P&L leaderboard and Candidates (the 2026-10-11 spec:
  // "More: Dormant, Freshies, Whales, Rich and other research views").
  // Top traders LEFT the strip (master prompt, 2026-10-14, section 6: "Do
  // not make a separate Top Traders primary navigation category"): a top
  // trader is a SOURCE, so All wallets filters by it (Found as: top
  // traders) and Good wallets lists the good ones in its Top traders
  // section, each row saying "top trader on $X (#3 of 30)". The page stays
  // routed and in Ctrl+K, `hidden` like Operators, Cleanup and Sources, so
  // an old link still opens. Every page stays in this list: ops/qa.py
  // reads `pages:` to find a page's workspace. The More menu is this
  // order's `secondary` pages.
  { key: "wallets", home: "wallets", title: "Wallets",
    pages: ["wallets", "good-wallets", "top-traders",
            "dormant", "freshies", "whales", "worth-watching", "top-wallets",
            "watchers", "compare", "tracked", "tracked-performance", "candidates",
            "rankings", "intelligence", "operators", "wallet-cleanup",
            "discovery-effectiveness"] },
  { key: "scans", home: "scans", title: "Scans",
    pages: ["scans"] },
  { key: "alerts", home: "alerts", title: "Alerts",
    pages: ["alerts", "tracked-alerts", "performance", "scoreboard", "activity"] },
  { key: "health", home: "health", title: "Health",
    pages: ["health", "ops", "ops/incidents", "ops/qa"] },
  { key: "providers", home: "providers", title: "Providers",
    pages: ["providers", "api", "nansen", "coverage", "foundation"] },
  { key: "settings", home: "settings", title: "Settings",
    pages: ["settings", "settings/notifications", "database", "users"] },
];

export const PAGES: PageDef[] = [
  // THE PULSE (owner, 2026-10-21: "I dont think the website will look
  // lively"): the landing page after login -- a live terminal feed of what
  // the bot just did, each card with what the token did since. The Command
  // Centre stays one click away, its original layout untouched.
  { path: "pulse", title: "Pulse", icon: "pulse", group: "Home",
    primary: true,
    purpose: "What the bot just saw, live: dormant wakes, good-wallet buys, confluence and wins.",
    keywords: ["pulse", "live", "feed", "stream", "terminal", "now", "dormant wake",
               "good wallet buy", "confluence", "wins", "2x", "5x"] },
  { path: "", title: "Command Centre", icon: "home", group: "Home",
    primary: true,
    purpose: "What happened, what to look at, and whether anything is wrong.",
    keywords: ["home", "overview", "dashboard", "command", "needs you"] },

  // ------------------------------------------------------------ Monitor --
  // Tokens is the sidebar row again. "Live Tokens" took it while it stood
  // beside the DEX Radar; the owner asked for it gone once the radar and
  // deployment tracking were retired (2026-10-11), and every token it
  // listed -- typed watches and the ones a tracked wallet's buy opened --
  // is on the Watchboard, which reads both watch stores. Its old address
  // redirects there (main.tsx).
  { path: "tokens", title: "Tokens", icon: "coins", group: "Monitor",
    primary: true, workspace: "tokens",
    purpose: "Every token the bot has alerted on: market, holders and watch state, from stored readings.",
    keywords: ["token", "contract", "ca", "market cap"] },
  { path: "live", title: "Watchboard", icon: "eye", group: "Monitor",
    workspace: "tokens",
    keywords: ["watch", "watches", "market", "watchlist", "live tokens",
               "tracked wallet", "wallet alpha", "live"] },

  { path: "watches", title: "Watches", icon: "eye", group: "Monitor",
    workspace: "tokens",
    keywords: ["watch", "tracking", "subscriptions"] },

  // ALL WALLETS: every wallet a scan found -- its top holders worth keeping
  // and its top 30 traders -- each with its verdict (the 2026-10-09 brief).
  { path: "wallets", title: "Wallets", icon: "wallet", group: "Monitor",
    primary: true, workspace: "wallets", tabLabel: "All wallets",
    purpose: "Every wallet RayTrack has found, how it found it, and whether it is good.",
    keywords: ["wallet", "address", "all wallets", "discovered", "holders",
               "traders", "verdict", "not judged"] },
  // GOOD WALLETS: the good-wallet roster, the ONE meaning of good -- a
  // consistent or proven trader not marked poor, do-not-follow or not a
  // trader -- and nothing else (the 2026-10-11 spec), with a 30/60/90D win
  // rate, Track on every row and "not tracked yet" as the shortlist.
  { path: "good-wallets", title: "Good Wallets", icon: "trophy",
    group: "Monitor", workspace: "wallets", tabLabel: "Good wallets",
    keywords: ["good", "good wallets", "roster", "shortlist", "not tracked",
               "to track", "best wallets", "consistent", "proven",
               "recent changes"] },
  // Was "Top Traders" (section 35). Renamed so "top traders" means only a
  // play's top 30; the old words stay search words so they still find it.
  // The only per-period P&L view, so it stays one click away, in More.
  { path: "top-wallets", title: "P&L Leaderboard", icon: "trophy",
    group: "Monitor", workspace: "wallets", tabLabel: "P&L leaderboard",
    secondary: true,
    keywords: ["top traders", "top wallets", "best", "pnl", "profit",
               "performance", "30d", "60d", "winners", "behaviour",
               "rankings", "proven", "notable", "consistent", "leaderboard"] },
  // TOP TRADERS: the GOOD wallets found among a scanned token's top traders,
  // best P&L on that token first -- one table. HIDDEN since the master
  // prompt of 2026-10-14 (section 6: "Do not make a separate Top Traders
  // primary navigation category"): off the strip and the More menu, still
  // routed (an old link, an old `?run=` -- which opens that walk's run
  // page) and in Ctrl+K. Every top trader is on All wallets (Found as: top
  // traders); the good ones are Good wallets' Top traders section.
  { path: "top-traders", title: "Top Traders", icon: "trophy",
    group: "Monitor", workspace: "wallets", tabLabel: "Top traders",
    hidden: true,
    keywords: ["toptraders", "top traders", "best traders", "historical",
               "pnl", "token", "sold", "early buyers", "winners", "plays",
               "from plays", "top 30"] },
  // RESEARCH VIEWS, in More (the 2026-10-11 spec). Hidden by .406; a list
  // the owner reads is never hidden to simplify.
  { path: "dormant", title: "Dormant", icon: "moon", group: "Monitor",
    workspace: "wallets", secondary: true,
    keywords: ["woke", "sleeper", "gap", "re-entry"] },
  // Section 69: each a real list of the stored verdicts carrying the label.
  // All wallets' Type filter now answers the same question for scan finds.
  { path: "freshies", title: "Freshies", icon: "sparkles", group: "Monitor",
    workspace: "wallets", secondary: true,
    keywords: ["fresh", "freshie", "new wallet", "first transaction",
               "young"] },
  { path: "whales", title: "Whales", icon: "wallet", group: "Monitor",
    workspace: "wallets", secondary: true,
    keywords: ["whale", "rich", "big", "worth", "100k", "20k", "size"],
    tabs: { whale: "Whales", rich: "Rich" } },
  // WORTH WATCHING: measured, profitable, not vetoed, not good yet
  // (`wallet_roster.watch_sql`). Off Good wallets since the 2026-10-11
  // spec ("Do NOT mix ... merely promising wallets ... into the Good
  // Wallets roster view"); a research list, never announced.
  { path: "worth-watching", title: "Worth Watching", icon: "eye",
    group: "Monitor", workspace: "wallets", tabLabel: "Worth watching",
    secondary: true,
    keywords: ["worth watching", "measured", "profitable", "research",
               "promising", "watch tier", "not good yet"] },
  // "Watchers" was two different pages in two different groups, which Part 4
  // names explicitly. This one is the wallets we monitor; the engine's is
  // now "Pool Watchers", after what it actually watches.
  { path: "watchers", title: "Wallet Watchers", icon: "binoculars",
    group: "Monitor", workspace: "wallets", tabLabel: "Watchers",
    hidden: true,
    keywords: ["monitoring", "approved", "watchers"] },
  { path: "rankings", title: "Rankings", icon: "trophy", group: "Monitor",
    workspace: "wallets", hidden: true,
    keywords: ["top", "best", "leaderboard"] },
  // Hidden, never gone: six pages open it with `?w=`.
  { path: "compare", title: "Compare", icon: "columns", group: "Monitor",
    workspace: "wallets", hidden: true,
    keywords: ["versus", "side by side"] },
  { path: "intelligence", title: "Behaviour", icon: "cpu", group: "Monitor",
    workspace: "wallets", hidden: true,
    keywords: ["bot", "automation", "intelligence", "style", "dna"] },
  // The other half of the duplicate pair: wallet candidates for promotion,
  // not pattern candidates awaiting validation. In More: the Command
  // Centre links here.
  { path: "candidates", title: "Wallet Candidates", icon: "usercheck",
    group: "Monitor", workspace: "wallets", tabLabel: "Candidates",
    secondary: true,
    keywords: ["suggested", "approve", "promote", "lifecycle",
               "candidates", "inbox"] },
  // Owner section 43: every tracked wallet with positions, recent trades,
  // DCA and realised/unrealised P&L from the one ledger.
  { path: "tracked", title: "Tracked Wallets", icon: "binoculars", group: "Monitor", workspace: "wallets", tabLabel: "Tracked", keywords: ["tracked", "track", "pnl", "positions", "dca", "my wallets", "performance", "nickname"] },
  // Owner, 2026-10-16: "add a category of tracked performance and put all
  // the alerts in there with their performance, keep updating it every 4
  // hours, and add refresh button" -- a tab beside Tracked.
  { path: "tracked-performance", title: "Tracked Performance", icon: "binoculars", group: "Monitor",
    workspace: "wallets", tabLabel: "Tracked performance",
    purpose: "Every tracked wallet's buy, and what its token did since.",
    keywords: ["tracked performance", "alerts performance", "multiple", "peak", "2x", "since buy", "results"] },
  // .389: the wallet-intelligence backends on screen (sections 26, 27, 33).
  // Hidden; LinkedWallets and Wallet Cleanup still link to Operators.
  { path: "operators", title: "Operators", icon: "users", group: "Monitor",
    workspace: "wallets", hidden: true,
    keywords: ["linked", "operator", "group", "same funder", "sybil",
               "coordinated", "cluster"] },
  { path: "wallet-cleanup", title: "Wallet Cleanup", icon: "filter",
    group: "Monitor", workspace: "wallets", tabLabel: "Cleanup",
    hidden: true,
    keywords: ["cleanup", "classify", "exclude", "population", "filter",
               "infrastructure", "poor"] },
  { path: "discovery-effectiveness", title: "Discovery Effectiveness",
    icon: "target", group: "Monitor", workspace: "wallets",
    tabLabel: "Sources", hidden: true,
    keywords: ["source", "effectiveness", "scan", "toptraders", "yield",
               "which source"] },

  { path: "scans", title: "Scan History", icon: "scan", group: "Monitor",
    primary: true, workspace: "scans", tabLabel: "History",
    purpose: "Every holder scan, from Telegram or here: who asked, and what it found.",
    keywords: ["scan", "holders", "history", "telegram", "who scanned"] },

  { path: "alerts", title: "Wallet Alerts", icon: "bell", group: "Monitor",
    primary: true, workspace: "alerts", tabLabel: "Wallet",
    purpose: "Every wallet alert that fired, newest first.",
    keywords: ["alert", "buy", "dormant", "fresh", "whale"] },
  // Reported with a tracked wallet's BUY card in a group: "I wanna see this
  // tracking alert on dashboard in the respective category and it didnt
  // show, or if it did I couldn't navigate". A tab beside Wallet, not a
  // sidebar entry: Monitor keeps its free slot, and Alerts is where the
  // owner looks for an alert by category.
  { path: "tracked-alerts", title: "Tracked Alerts", icon: "bell",
    group: "Monitor", workspace: "alerts", tabLabel: "Tracked",
    keywords: ["tracked", "tracked wallet", "buy", "sell", "take profit",
               "exit", "transfer", "moved out", "multiple", "2x", "milestone",
               "confluence", "not sent", "suppressed", "position",
               "performance over time"] },
  { path: "performance", title: "Signal Outcomes", icon: "chart",
    group: "Monitor", workspace: "alerts", tabLabel: "Outcomes",
    keywords: ["roi", "outcome", "signal", "horizon", "performance",
               "alpha decay", "shadow", "postmortem"] },
  { path: "activity", title: "Activity", icon: "pulse", group: "Monitor",
    workspace: "alerts",
    keywords: ["log", "events", "stream", "operator"] },

  // ------------------------------------------------------- Intelligence --
  // THE SIGNAL SCOREBOARD (owner, 2026-10-21, the next-level plan: "hit
  // rates of 2x/5x/10x by alert type, by wallet and by size over time"):
  // how often our alerts and tracked buys ran, from stored outcomes only.
  // A TAB of the Alerts workspace beside Outcomes (owner, 2026-10-24: "should
  // it become a section of an existing page instead of another primary
  // navigation item?"): it answers "are the alerts any good?", which is the
  // question the Alerts workspace is opened with. It was a sidebar row of
  // its own in .499. Still in Ctrl+K and routed at the same address.
  { path: "scoreboard", title: "Signal Scoreboard", icon: "target",
    group: "Monitor", workspace: "alerts", tabLabel: "Scoreboard",
    purpose: "How good our alerts are: how often each kind, size and wallet reached 2x, 5x and 10x.",
    keywords: ["scoreboard", "hit rate", "win rate", "2x", "5x", "10x", "signal", "alerts",
               "performance", "best wallets", "worst wallets", "size", "weekly", "how good"] },
  { path: "discovery", title: "Discovery", icon: "compass",
    group: "Intelligence", primary: true,
    purpose: "Scan a token's holders and top traders, and see which wallets are worth keeping.",
    keywords: ["find", "analyse", "holders", "run scan"] },
  { path: "alpha", title: "Alpha", icon: "sparkles", group: "Intelligence",
    primary: true,
    purpose: "The few events worth interrupting for; everything quieter is on Activity.",
    keywords: ["alpha feed", "events", "interesting", "high value"] },

  // ------------------------------------------------------------- System --
  { path: "health", title: "Health", icon: "heart", group: "System",
    primary: true, workspace: "health", tabLabel: "Pipeline",
    purpose: "Whether each part of the system is working, counted from calls already made, never probed.",
    keywords: ["status", "pipeline", "degraded"] },
  { path: "ops", title: "Operations", icon: "cpu", group: "System",
    workspace: "health", tabLabel: "Operations",
    keywords: ["ops", "supervisor", "worker", "repair", "self-heal",
               "restart", "playbook"] },
  { path: "ops/incidents", title: "Incidents", icon: "alert",
    group: "System", workspace: "health", tabLabel: "Incidents",
    keywords: ["incident", "needs you", "escalated", "repair packet",
               "acknowledge"] },
  { path: "ops/qa", title: "Dashboard QA", icon: "scan", group: "System",
    workspace: "health", tabLabel: "QA",
    keywords: ["qa", "audit", "browser", "overflow", "viewport", "375",
               "768", "1280", "playwright", "semantic"] },

  { path: "providers", title: "Providers", icon: "plug", group: "System",
    primary: true, workspace: "providers", tabLabel: "Overview",
    purpose: "Each data provider: configured, cooling down, refused by its plan, or answering.",
    keywords: ["provider", "helius", "dexscreener", "gecko", "zerion",
               "alchemy", "cooldown", "429", "fallback"] },
  { path: "api", title: "API Usage", icon: "plug", group: "System",
    workspace: "providers", tabLabel: "Usage",
    keywords: ["provider", "calls", "cost", "429"] },
  { path: "nansen", title: "Nansen", icon: "database", group: "System",
    workspace: "providers",
    keywords: ["nansen", "provider", "enrichment", "credits", "labels",
               "smart money", "cost", "reconciliation"] },
  { path: "coverage", title: "Coverage", icon: "layers", group: "System",
    workspace: "providers",
    keywords: ["chains", "capabilities", "support"] },
  // Was `patterns/foundation`, a tab of the retired Patterns workspace.
  // The graph and the trade timing it reports belong to wallet
  // intelligence, so it moved beside Coverage rather than going too.
  { path: "foundation", title: "Data Foundation", icon: "database",
    group: "System", workspace: "providers", tabLabel: "Foundation",
    keywords: ["foundation", "graph", "relationship", "funding", "cluster",
               "timing", "observed", "outcome", "trust", "integrity"] },

  { path: "settings", title: "Settings", icon: "sliders", group: "System",
    primary: true, workspace: "settings", tabLabel: "Overview",
    purpose: "This browser's display, then what is switched on for the host.",
    keywords: ["settings", "configuration", "switches", "env", "modes"] },
  { path: "settings/notifications", title: "Notifications", icon: "bell",
    group: "System", workspace: "settings", tabLabel: "Notifications",
    keywords: ["notification", "alerts", "destination", "route", "digest",
               "category", "preset", "where do alerts go", "telegram",
               "discord", "delivery", "cooldown", "mute"] },
  { path: "database", title: "Database", icon: "database", group: "System",
    workspace: "settings",
    keywords: ["store", "tables", "rows", "postgres", "sqlite"] },
  { path: "users", title: "Users", icon: "users", group: "System",
    workspace: "settings",
    keywords: ["telegram", "people", "chats"] },
];

/**
 * The sidebar: primary pages only.
 *
 * Everything else is one tab click away and findable in the palette. A
 * `tabOf` entry is never primary -- it exists so its URL is real, not so it
 * takes a second line in the navigation.
 */
export function sidebarGroups(): { title: string; pages: PageDef[] }[] {
  return GROUP_ORDER.map((g) => ({
    title: g,
    pages: PAGES.filter((p) => p.group === g && p.primary && !p.tabOf),
  })).filter((g) => g.pages.length);
}

export const pageByPath = (path: string) => PAGES.find((p) => p.path === path);

export const workspaceByKey = (key: string) =>
  WORKSPACES.find((w) => w.key === key);

/** The workspace a page belongs to, or null if it stands alone. */
export function workspaceOf(path: string): WorkspaceDef | null {
  const page = pageByPath(path);
  if (!page?.workspace) return null;
  return workspaceByKey(page.workspace) ?? null;
}

/** The tabs of a workspace, as pages, in the declared order. */
export function workspaceTabs(ws: WorkspaceDef): PageDef[] {
  // A hidden page is out of the TAB STRIP as well as the sidebar.
  // Leaving it as a tab would be hiding it from the one place
  // nobody looks and showing it in the one place they do.
  // A `secondary` page is out of the STRIP and in its More menu
  // (`workspaceMore`), still in the workspace and still routed.
  return ws.pages
    .map((p) => pageByPath(p))
    .filter((p): p is PageDef => Boolean(p) && !p!.hidden && !p!.secondary);
}

/** The pages a workspace keeps behind its strip's "More" menu, in order. */
export function workspaceMore(ws: WorkspaceDef): PageDef[] {
  return ws.pages
    .map((p) => pageByPath(p))
    .filter((p): p is PageDef => Boolean(p) && !p!.hidden && !!p!.secondary);
}

export const tabLabel = (p: PageDef) => p.tabLabel ?? p.title;

/** Where a sidebar entry links: a tab entry links straight to its tab. */
export function linkOf(p: PageDef): string {
  return p.tabOf ? `/admin/${p.tabOf.path}?tab=${p.tabOf.tab}` : `/admin/${p.path}`;
}

/**
 * Is this sidebar entry the one the operator is on?
 *
 * A primary entry now also lights for every page in its workspace, because
 * that is what the operator sees: they are inside Wallets when they are on
 * Compare, and a sidebar that went dark there would be telling them they had
 * left the section they can see the tabs of.
 */
export function isActive(p: PageDef, pathname: string, search: string): boolean {
  const place = describe(pathname, search);
  if (!place.page) return false;
  const tab = new URLSearchParams(search).get("tab");
  if (p.tabOf) {
    return place.page.path === p.tabOf.path &&
      (tab === p.tabOf.tab || place.viaTab === p.tabOf.tab);
  }
  if (place.page.path === p.path) {
    // The owning page stands down while one of its tab entries is lit --
    // but ONLY for a claimant the sidebar actually shows. A `tabOf` entry is
    // never primary, so `sidebarGroups()` never listed one, and the owning
    // page stood down on that tab for a row that is not there -- the sidebar
    // lit nothing at all. A claim from outside the sidebar is not a claim.
    const claimed = PAGES.some((o) => o.tabOf?.path === p.path && o.primary &&
      (o.tabOf.tab === tab || o.tabOf.tab === place.viaTab));
    return !claimed;
  }
  // A page with its own sidebar entry lights THAT entry and no other. When
  // two primary pages share one workspace, without this the stand-in below
  // lights the first of them while you are standing on the second. Two lit
  // rows is a sidebar that cannot say where you are.
  if (place.page.primary && !place.page.tabOf) return false;
  if (!p.primary) return false;
  const ws = workspaceOf(place.page.path);
  if (!ws) return false;
  // A nested workspace lights its parent's entry too, because the sidebar
  // has no entry of its own for it. (Patterns, inside the Engine, was the
  // only one; both were retired.)
  const parent = ws.parent ? workspaceByKey(ws.parent) : null;
  if (ws.home === p.path || parent?.home === p.path) return true;
  // THE HOME OF A WORKSPACE NEED NOT BE IN THE SIDEBAR. When a workspace
  // is entered from another of its pages, standing on its home lit nothing
  // at all, and a sidebar with no lit row is as useless as one with two.
  // The first sidebar entry in the workspace stands in for a home that has
  // none.
  const inSidebar = (w: WorkspaceDef) => Boolean(pageByPath(w.home)?.primary);
  if (inSidebar(ws) || (parent && inSidebar(parent))) return false;
  return ws.pages.find((q) => pageByPath(q)?.primary) === p.path;
}

// ------------------------------------------------------------- details ----

interface DetailDef {
  pattern: RegExp;
  parent: string;
  /** The parent's tab this detail belongs under, for the trail. */
  viaTab?: string;
  /** The kind of thing, as a crumb: "Wallet", "Token". */
  kind: string;
  title: (m: RegExpMatchArray, search: URLSearchParams) => string;
}

const shortAddr = (a: string) =>
  a.length > 14 ? `${a.slice(0, 6)}…${a.slice(-4)}` : a;

const DETAILS: DetailDef[] = [
  { pattern: /^tokens\/([^/]+)\/([^/]+)$/, parent: "tokens", kind: "Token",
    title: (m) => shortAddr(decodeURIComponent(m[2])) },
  { pattern: /^wallets\/([^/]+)\/([^/]+)$/, parent: "wallets", kind: "Wallet",
    title: (m) => shortAddr(decodeURIComponent(m[2])) },
  { pattern: /^alerts\/(\d+)$/, parent: "alerts", kind: "Alert",
    title: (m) => `#${m[1]}` },
  { pattern: /^users\/(-?\d+)$/, parent: "users", kind: "User",
    title: (m) => m[1] },
  { pattern: /^scans\/detail$/, parent: "scans", kind: "Scan",
    title: (_m, s) => (s.get("token") ? shortAddr(s.get("token")!) : "detail") },
];

export interface Place {
  page: PageDef | null;
  /** Set when this location is a detail view under `page`: "Wallet 7xKX…". */
  detail: string | null;
  /** The detail's kind and id separately, for the trail. */
  detailKind: string | null;
  detailId: string | null;
  /** The label of the `?tab=` in force, if the page names it. */
  tab: string | null;
  /** The parent tab a detail sits under, when its list is a tab. */
  viaTab: string | null;
}

const NOWHERE: Place = { page: null, detail: null, detailKind: null,
                         detailId: null, tab: null, viaTab: null };

/** What the location IS, in words: the page, its tab, its detail. */
export function describe(pathname: string, search = ""): Place {
  const rel = pathname.replace(/^\/admin\/?/, "").replace(/\/$/, "");
  const params = new URLSearchParams(search);
  const top = pageByPath(rel);
  if (top) {
    const t = params.get("tab");
    return { ...NOWHERE, page: top,
             tab: t && top.tabs?.[t] ? top.tabs[t] : null };
  }
  for (const d of DETAILS) {
    const m = rel.match(d.pattern);
    if (m) {
      const id = d.title(m, params);
      return { ...NOWHERE, page: pageByPath(d.parent) ?? null,
               detail: `${d.kind} ${id}`, detailKind: d.kind, detailId: id,
               viaTab: d.viaTab ?? null };
    }
  }
  return NOWHERE;
}

export const href = (p: PageDef) => `/admin/${p.path}`;
