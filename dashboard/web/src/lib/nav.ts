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
  icon: IconName;
  group: string;
  /** In the sidebar. Everything else is reachable as a tab or by search. */
  primary?: boolean;
  /**
   * Deliberately absent from the sidebar AND from every tab strip,
   * while staying routed. Not the same as "not primary": a tab is
   * one click away and meant to be found, this is meant not to be.
   *
   * The autonomous engine and the learning layer are hidden rather
   * than deleted, on request -- they are switched off, they cost
   * nothing while nobody opens them, and a page that polls is load on
   * the web. Reachable by URL and by the command palette for whoever
   * switches them back on.
   */
  hidden?: boolean;
  /** The workspace this page is a tab of, by key. */
  workspace?: string;
  /** Its label in the tab strip, when the page title is too long for one. */
  tabLabel?: string;
  /** Extra words the palette should match on. */
  keywords?: string[];
  /** Tab keys this page reads from `?tab=`, with their labels. */
  tabs?: Record<string, string>;
  /**
   * An entry that is really a tab of another page (Launchpads is the
   * Deployment Intel page on `?tab=launchpads`). Its own route redirects
   * there; the sidebar marks it active from the tab, and marks the owning
   * page inactive, so two entries are never lit at once.
   */
  tabOf?: { path: string; tab: string };
}

// Five groups, and the order is the order of the questions an operator
// arrives with: what is happening, what did we conclude from it, what is the
// system doing by itself, and -- last, because it is where you go when
// something is wrong rather than where you start -- is it healthy.
// "Autonomous" was a group of its own until 2026-09-30, holding Engine
// and Learning. It was removed ON REQUEST and its place given to the
// radar: a shadow subsystem that cannot send anything was taking two of
// the sidebar's scarcest rows while the product's own discovery path
// had none. Engine and Learning did not go anywhere -- they moved under
// Intelligence, which is what they are.
export const GROUP_ORDER = [
  "Home",
  "Monitor",
  "Radar",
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
  /** A workspace nested inside another (Patterns inside the Engine). */
  parent?: string;
}

// The tab strips. One entry per primary page that has more than one screen
// behind it, plus Patterns, which is a workspace inside the Engine workspace
// because it is six screens of its own and flattening it would have put
// eleven tabs on one strip.
export const WORKSPACES: WorkspaceDef[] = [
  { key: "tokens", home: "tokens", title: "Tokens",
    pages: ["tokens", "live-tokens", "live", "watches"] },
  { key: "radar", home: "radar", title: "Radar",
    pages: ["radar", "radar/settings"] },
  { key: "wallets", home: "wallets", title: "Wallets",
    pages: ["wallets", "top-wallets", "dormant", "watchers", "rankings",
            "compare", "intelligence", "candidates"] },
  { key: "scans", home: "scans", title: "Scans",
    pages: ["scans", "learning/scans"] },
  { key: "alerts", home: "alerts", title: "Alerts",
    pages: ["alerts", "performance", "activity"] },
  { key: "engine", home: "autonomous", title: "Engine",
    pages: ["autonomous", "autonomous/investigations",
            "autonomous/watchers", "autonomous/events",
            "autonomous/signals", "autonomous/health", "patterns"] },
  { key: "patterns", home: "patterns", title: "Patterns", parent: "engine",
    pages: ["patterns", "patterns/all", "patterns/candidates",
            "patterns/archetypes", "patterns/anomalies",
            "patterns/foundation"] },
  { key: "learning", home: "learning", title: "Learning",
    pages: ["learning", "learning/cases", "learning/quality",
            "learning/outcomes",
            "learning/models", "learning/predictions", "learning/lab",
            "learning/lab/datasets", "learning/lab/promotion",
            "learning/axes"] },
  { key: "health", home: "health", title: "Health",
    pages: ["health", "ops", "ops/incidents", "ops/qa"] },
  { key: "providers", home: "providers", title: "Providers",
    pages: ["providers", "api", "nansen", "coverage"] },
  { key: "settings", home: "settings", title: "Settings",
    pages: ["settings", "settings/notifications", "database", "users"] },
];

export const PAGES: PageDef[] = [
  { path: "", title: "Command Centre", icon: "home", group: "Home",
    primary: true,
    keywords: ["home", "overview", "dashboard", "command", "needs you"] },

  // ------------------------------------------------------------ Monitor --
  // NOT primary since the wallet-first engine landed, and demoted rather
  // than kept alongside: "Tokens" is the generic browser and "Live Tokens"
  // is the watchlist, and two near-identical names one above the other is a
  // sidebar that makes you read twice to pick. It stays the HOME of the
  // workspace, so the tab strip and every `tokens/:chain/:token` detail
  // route are untouched -- it moved one click, it did not go anywhere.
  { path: "tokens", title: "Tokens", icon: "coins", group: "Monitor",
    workspace: "tokens",
    keywords: ["token", "contract", "ca", "market cap"] },
  { path: "live", title: "Watchboard", icon: "eye", group: "Monitor",
    workspace: "tokens",
    keywords: ["watch", "watches", "market", "watchlist"] },
  // RayTrack 2.0. Under Monitor with the other token surfaces rather than
  // in a workspace of their own: a token watched because a tracked wallet
  // bought it is the same KIND of thing as one somebody typed in, and
  // splitting them by origin would make the operator look in two places
  // for one answer.
  //
  // BOTH ARE PRIMARY. Reported: "I cant see the radar" -- and that was
  // true, because these two shipped as tabs behind Tokens while the
  // Autonomous group kept two permanent rows for a subsystem that cannot
  // send anything. A feature nobody can find is a feature that did not
  // ship, whatever the release notes say. They are what the objective
  // calls the product, so they are what the sidebar says first.
  { path: "live-tokens", title: "Live Tokens", icon: "eye",
    group: "Monitor", primary: true, workspace: "tokens",
    tabLabel: "Live Tokens",
    keywords: ["watch", "watchlist", "token", "tracked wallet", "milestone",
               "winner", "multiple", "wallet alpha", "live"] },
  { path: "radar", title: "DEX Radar", icon: "radar", group: "Radar",
    primary: true, workspace: "radar", tabLabel: "Scanner",
    keywords: ["radar", "dex", "preset", "candidate", "discovery", "new",
               "launch", "filter", "filters", "conditions", "scanner",
               "microcap", "momentum"] },
  // The CONDITIONS moved onto the scanner, behind Filters, beside the
  // tokens they judge. What is left here is the sweep itself.
  { path: "radar/settings", title: "Radar Setup", icon: "sliders",
    group: "Radar", primary: true, workspace: "radar",
    tabLabel: "Setup",
    keywords: ["radar", "preset", "filter", "edit", "chain", "enable",
               "disable", "add", "contract", "ca", "watchlist",
               "link", "settings", "controls", "bounds"] },

  { path: "watches", title: "Watches", icon: "eye", group: "Monitor",
    workspace: "tokens",
    keywords: ["watch", "tracking", "subscriptions"] },

  { path: "wallets", title: "Wallets", icon: "wallet", group: "Monitor",
    primary: true, workspace: "wallets", tabLabel: "Overview",
    keywords: ["wallet", "address"] },
  { path: "top-wallets", title: "Top Wallets", icon: "trophy",
    group: "Monitor", workspace: "wallets",
    keywords: ["best", "pnl", "profit", "performance", "30d", "60d",
               "winners"] },
  { path: "dormant", title: "Dormant", icon: "moon", group: "Monitor",
    workspace: "wallets",
    keywords: ["woke", "sleeper", "gap", "re-entry"] },
  // "Watchers" was two different pages in two different groups, which Part 4
  // names explicitly. This one is the wallets we monitor; the engine's is
  // now "Pool Watchers", after what it actually watches.
  { path: "watchers", title: "Wallet Watchers", icon: "binoculars",
    group: "Monitor", workspace: "wallets", tabLabel: "Watchers",
    keywords: ["monitoring", "approved", "watchers"] },
  { path: "rankings", title: "Rankings", icon: "trophy", group: "Monitor",
    workspace: "wallets",
    keywords: ["top", "best", "leaderboard"] },
  { path: "compare", title: "Compare", icon: "columns", group: "Monitor",
    workspace: "wallets",
    keywords: ["versus", "side by side"] },
  { path: "intelligence", title: "Behaviour", icon: "cpu", group: "Monitor",
    workspace: "wallets",
    keywords: ["bot", "automation", "intelligence", "style", "dna"] },
  // The other half of the duplicate pair: wallet candidates for promotion,
  // not pattern candidates awaiting validation.
  { path: "candidates", title: "Wallet Candidates", icon: "usercheck",
    group: "Monitor", workspace: "wallets", tabLabel: "Candidates",
    keywords: ["suggested", "approve", "promote", "lifecycle",
               "candidates"] },

  { path: "scans", title: "Scan History", icon: "scan", group: "Monitor",
    primary: true, workspace: "scans", tabLabel: "History",
    keywords: ["scan", "holders", "history", "telegram", "who scanned"] },
  { path: "learning/scans", title: "Scan Intelligence", icon: "search",
    group: "Monitor", workspace: "scans", tabLabel: "Intelligence",
    keywords: ["scan", "assessment", "evidence", "coverage", "axis",
               "shadow", "history", "telegram", "dashboard"] },

  { path: "alerts", title: "Wallet Alerts", icon: "bell", group: "Monitor",
    primary: true, workspace: "alerts", tabLabel: "Wallet",
    keywords: ["alert", "buy", "dormant", "fresh", "whale"] },
  { path: "performance", title: "Signal Outcomes", icon: "chart",
    group: "Monitor", workspace: "alerts", tabLabel: "Outcomes",
    keywords: ["roi", "outcome", "signal", "horizon", "performance",
               "alpha decay", "shadow", "postmortem"] },
  { path: "activity", title: "Activity", icon: "pulse", group: "Monitor",
    workspace: "alerts",
    keywords: ["log", "events", "stream", "operator"] },

  // ------------------------------------------------------- Intelligence --
  { path: "discovery", title: "Discovery", icon: "compass",
    group: "Intelligence", primary: true,
    keywords: ["find", "analyse", "holders", "run scan"] },
  { path: "alpha", title: "Alpha", icon: "sparkles", group: "Intelligence",
    primary: true,
    keywords: ["alpha feed", "events", "interesting", "high value"] },
  { path: "deployments", title: "Deployments", icon: "radar",
    group: "Intelligence", primary: true,
    keywords: ["deploy", "launch", "deployer", "unresolved", "detected"],
    tabs: { alerts: "Alerts", feed: "Detected", launchpads: "Launchpads",
            deployers: "Deployers", unresolved: "Unresolved" } },
  { path: "launchpads", title: "Launchpads", icon: "rocket",
    group: "Intelligence",
    keywords: ["launchpad", "pump", "bonk", "stonk", "bags", "boop",
               "meteora", "jupiter studio"],
    tabOf: { path: "deployments", tab: "launchpads" } },

  // The investigation AGENT headed this workspace and was deleted whole.
  // The engine's own investigations take the row rather than the row
  // going too: they are the same question ("what did this system
  // conclude, and on what"), and they are still written.
  { path: "autonomous/investigations", title: "Investigate",
    icon: "binoculars", group: "Intelligence", workspace: "engine",
    tabLabel: "Investigations",
    keywords: ["autonomous", "investigation", "evidence", "checkpoint",
               "engine", "decision", "triage", "coverage"] },
  { path: "learning/cases", title: "Case Lab", icon: "flask",
    group: "Intelligence", workspace: "learning", tabLabel: "Cases",
    keywords: ["case", "import", "annotation", "historical", "reconstruct",
               "library", "evidence"] },

  // --------------------------------------------------------- Autonomous --
  { path: "autonomous", title: "Engine", icon: "cpu", group: "Intelligence",
    hidden: true, workspace: "engine", tabLabel: "Control Room",
    keywords: ["autonomous", "engine", "intelligence",
               "control room"] },
  { path: "autonomous/watchers", title: "Pool Watchers", icon: "radar",
    group: "Intelligence", workspace: "engine", tabLabel: "Watchers",
    keywords: ["autonomous", "watcher", "pool", "system watcher"] },
  { path: "autonomous/events", title: "Events", icon: "pulse",
    group: "Intelligence", workspace: "engine",
    keywords: ["autonomous", "event", "stream", "canonical"] },
  { path: "autonomous/signals", title: "Signals", icon: "bolt",
    group: "Intelligence", workspace: "engine",
    keywords: ["autonomous", "signal", "confirmed", "alert"] },
  { path: "autonomous/health", title: "Engine Health", icon: "heart",
    group: "Intelligence", workspace: "engine", tabLabel: "Health",
    keywords: ["autonomous", "health", "cost", "queue", "provider"] },
  { path: "patterns", title: "Patterns", icon: "sparkles",
    group: "Intelligence", workspace: "patterns", tabLabel: "Overview",
    keywords: ["pattern", "learning", "discovery", "lift", "baseline"] },
  { path: "patterns/all", title: "All Patterns", icon: "list",
    group: "Intelligence", workspace: "patterns", tabLabel: "All",
    keywords: ["pattern", "validated", "candidate", "lift", "sample"] },
  { path: "patterns/candidates", title: "Pattern Candidates", icon: "flask",
    group: "Intelligence", workspace: "patterns", tabLabel: "Candidates",
    keywords: ["pattern", "candidate", "unvalidated", "shadow"] },
  { path: "patterns/archetypes", title: "Archetypes", icon: "users",
    group: "Intelligence", workspace: "patterns",
    keywords: ["archetype", "trait", "behaviour", "wallet", "token",
               "deployer"] },
  { path: "patterns/anomalies", title: "Anomalies", icon: "alert",
    group: "Intelligence", workspace: "patterns",
    keywords: ["anomaly", "unusual", "baseline", "deviation"] },
  { path: "patterns/foundation", title: "Data Foundation", icon: "database",
    group: "Intelligence", workspace: "patterns", tabLabel: "Foundation",
    keywords: ["foundation", "graph", "relationship", "observation",
               "universe", "coverage", "timing", "trust", "integrity"] },

  { path: "learning", title: "Learning", icon: "flask", group: "Intelligence",
    hidden: true, workspace: "learning", tabLabel: "Data",
    keywords: ["learning", "dataset", "training", "example", "outcome",
               "maturity", "horizon", "feature"] },
  { path: "learning/quality", title: "Point-in-Time", icon: "clock",
    group: "Intelligence", workspace: "learning",
    keywords: ["leakage", "lookahead", "holdout", "split", "entity", "time",
               "validation", "point-in-time"] },
  { path: "learning/outcomes", title: "Assessment Outcomes", icon: "chart",
    group: "Intelligence", workspace: "learning", tabLabel: "Outcomes",
    keywords: ["outcome", "verdict", "distribution", "evaluation",
               "horizon", "denominator", "sample", "validation"] },
  { path: "learning/models", title: "Models", icon: "sparkles",
    group: "Intelligence", workspace: "learning",
    keywords: ["model", "baseline", "shadow", "logistic", "metric", "auc",
               "calibration", "refused"] },
  { path: "learning/predictions", title: "Shadow Predictions", icon: "list",
    group: "Intelligence", workspace: "learning", tabLabel: "Predictions",
    keywords: ["prediction", "shadow", "log", "measured", "pending",
               "out of sample", "oos"] },
  { path: "learning/lab", title: "Model Lab", icon: "flask",
    group: "Intelligence", workspace: "learning", tabLabel: "Lab",
    keywords: ["model", "lab", "lifecycle", "candidate", "promotion",
               "gate", "replay", "backtest", "drift", "holdout", "shadow"] },
  { path: "learning/lab/datasets", title: "Dataset Versions",
    icon: "database", group: "Intelligence", workspace: "learning",
    tabLabel: "Datasets",
    keywords: ["dataset", "version", "frozen", "immutable", "population",
               "split", "purge", "coverage", "reproducible", "hash"] },
  { path: "learning/lab/promotion", title: "Promotion", icon: "usercheck",
    group: "Intelligence", workspace: "learning",
    keywords: ["promotion", "approve", "reject", "retire", "rollback",
               "operator", "queue", "eligible", "active", "shadow"] },
  { path: "learning/axes", title: "Axis Validation", icon: "list",
    group: "Intelligence", workspace: "learning", tabLabel: "Axes",
    keywords: ["axis", "coverage", "evidence", "unknown", "missing",
               "calibration", "threshold", "candidate"] },

  // ------------------------------------------------------------- System --
  { path: "health", title: "Health", icon: "heart", group: "System",
    primary: true, workspace: "health", tabLabel: "Pipeline",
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

  { path: "settings", title: "Settings", icon: "sliders", group: "System",
    primary: true, workspace: "settings", tabLabel: "Overview",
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
  return ws.pages
    .map((p) => pageByPath(p))
    .filter((p): p is PageDef => Boolean(p) && !p!.hidden);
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
    // never primary, so `sidebarGroups()` never listed one, so Deployments
    // stood down on `?tab=launchpads` for a row that is not there and the
    // sidebar lit nothing at all. A claim from outside the sidebar is not a
    // claim.
    const claimed = PAGES.some((o) => o.tabOf?.path === p.path && o.primary &&
      (o.tabOf.tab === tab || o.tabOf.tab === place.viaTab));
    return !claimed;
  }
  // A page with its own sidebar entry lights THAT entry and no other. Two
  // primary pages now share the Tokens workspace, and without this the
  // stand-in below lights Live Tokens while you are standing on DEX Radar.
  // Two lit rows is a sidebar that cannot say where you are.
  if (place.page.primary && !place.page.tabOf) return false;
  if (!p.primary) return false;
  const ws = workspaceOf(place.page.path);
  if (!ws) return false;
  // A nested workspace lights its parent's entry too: Patterns is inside the
  // Engine, and the sidebar has no entry of its own for it.
  const parent = ws.parent ? workspaceByKey(ws.parent) : null;
  if (ws.home === p.path || parent?.home === p.path) return true;
  // THE HOME OF A WORKSPACE NEED NOT BE IN THE SIDEBAR. Since Live Tokens
  // and DEX Radar took the rows, the Tokens workspace is entered at one of
  // them and its home ("Tokens", the generic browser) is a tab like any
  // other -- so standing on Tokens, Watchboard or Watches lit nothing at
  // all, and a sidebar with no lit row is as useless as one with two. The
  // first sidebar entry in the workspace stands in for a home that has none.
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
  /** The kind of thing, as a crumb: "Wallet", "Launchpad". */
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
  // Launchpad before deployment: "launchpads/pump_fun" would otherwise match
  // the chain/token pattern and title itself "Deployment pump_fun".
  { pattern: /^deployments\/launchpads\/([^/]+)$/, parent: "deployments",
    viaTab: "launchpads", kind: "Launchpad",
    title: (m) => decodeURIComponent(m[1]) },
  { pattern: /^deployments\/([^/]+)\/([^/]+)$/, parent: "deployments",
    kind: "Deployment", title: (m) => shortAddr(decodeURIComponent(m[2])) },
  { pattern: /^alerts\/(\d+)$/, parent: "alerts", kind: "Alert",
    title: (m) => `#${m[1]}` },
  { pattern: /^users\/(-?\d+)$/, parent: "users", kind: "User",
    title: (m) => m[1] },
  { pattern: /^scans\/detail$/, parent: "scans", kind: "Scan",
    title: (_m, s) => (s.get("token") ? shortAddr(s.get("token")!) : "detail") },
  { pattern: /^autonomous\/investigations\/(\d+)$/,
    parent: "autonomous/investigations", kind: "Investigation",
    title: (m) => `#${m[1]}` },
  { pattern: /^learning\/scan$/, parent: "learning/scans", kind: "Scan",
    title: (_m, s) => (s.get("id") ? `#${s.get("id")}` : "detail") },
  { pattern: /^learning\/lab\/model$/, parent: "learning/lab", kind: "Model",
    title: (_m, s) => s.get("key") ?? "detail" },
  { pattern: /^patterns\/detail$/, parent: "patterns/all", kind: "Pattern",
    title: (_m, s) => s.get("key") ?? "detail" },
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
  /** The parent tab a detail sits under (launchpads for a launchpad). */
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
