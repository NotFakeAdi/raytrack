// Every page, once.
//
// The sidebar, the breadcrumbs, the Back button and the command palette all
// read this list. They used to be three separate ideas of what the app
// contains -- a GROUPS table in App.tsx and nothing at all for the other two --
// which is how a page ends up in the navigation but unreachable from search,
// or titled one thing in the sidebar and another in its own header.
//
// Grouped by the question an operator arrives with (Part 4): what launched,
// what the market is doing, which wallets matter, does any of it work, and is
// the system healthy. Activity moved to System: it is the operator stream, and
// Alpha -- the curated feed -- is what belongs next to the analytics.

import type { IconName } from "./icons";

export interface PageDef {
  /** Route under /admin; "" is the command centre. */
  path: string;
  title: string;
  icon: IconName;
  group: string;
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

// Part 84: monitoring what is happening, then the intelligence built from it,
// then the wallet tools, then launches, then the system -- which is last and
// collapsible, because it is where an operator goes when something is wrong,
// not where they start.
export const GROUP_ORDER = [
  "Home",
  "Monitoring",
  "Intelligence",
  "Wallets",
  "Deployments",
  // The autonomous subsystem is its OWN group, not scattered through the
  // ones above. It is a different thing from the rest of this dashboard --
  // everything else reports what the bot did because somebody asked, and
  // this reports what it decided on its own -- and the brief asked for it to
  // be visibly grouped rather than mixed in.
  "Autonomous",
  "System",
] as const;

export const PAGES: PageDef[] = [
  { path: "", title: "Command Centre", icon: "home", group: "Home",
    keywords: ["home", "overview", "dashboard", "command"] },

  { path: "deployments", title: "Deployment Intel", icon: "radar",
    group: "Deployments",
    keywords: ["deploy", "launch", "deployer", "unresolved", "detected"],
    tabs: { alerts: "Alerts", feed: "Detected", launchpads: "Launchpads",
            deployers: "Deployers", unresolved: "Unresolved" } },
  { path: "launchpads", title: "Launchpads", icon: "rocket", group: "Deployments",
    keywords: ["launchpad", "pump", "bonk", "stonk", "bags", "boop", "meteora",
               "jupiter studio"],
    tabOf: { path: "deployments", tab: "launchpads" } },

  { path: "tokens", title: "Tokens", icon: "coins", group: "Monitoring",
    keywords: ["token", "contract", "ca", "market cap"] },
  { path: "live", title: "Watchboard", icon: "eye", group: "Monitoring",
    keywords: ["watch", "watches", "market", "watchlist"] },
  { path: "alerts", title: "Wallet Alerts", icon: "bell", group: "Monitoring",
    keywords: ["alert", "buy", "dormant", "fresh", "whale"] },
  { path: "scans", title: "Scan History", icon: "scan", group: "Monitoring",
    keywords: ["scan", "holders", "history", "telegram", "who scanned"] },
  { path: "watches", title: "Watches", icon: "eye", group: "Monitoring",
    keywords: ["watch", "tracking", "subscriptions"] },

  { path: "discovery", title: "Discovery", icon: "compass", group: "Intelligence",
    keywords: ["find", "analyse", "holders", "run scan"] },
  { path: "wallets", title: "Wallets", icon: "wallet", group: "Wallets",
    keywords: ["wallet", "address"] },
  { path: "top-wallets", title: "Top Wallets", icon: "trophy", group: "Intelligence",
    keywords: ["best", "pnl", "profit", "performance", "30d", "60d", "winners"] },
  { path: "dormant", title: "Dormant", icon: "moon", group: "Intelligence",
    keywords: ["woke", "sleeper", "gap", "re-entry"] },
  { path: "candidates", title: "Candidates", icon: "usercheck", group: "Intelligence",
    keywords: ["suggested", "approve", "promote", "lifecycle"] },
  { path: "watchers", title: "Watchers", icon: "binoculars", group: "Wallets",
    keywords: ["monitoring", "approved"] },
  { path: "rankings", title: "Rankings", icon: "trophy", group: "Wallets",
    keywords: ["top", "best", "leaderboard"] },
  { path: "compare", title: "Compare", icon: "columns", group: "Wallets",
    keywords: ["versus", "side by side"] },

  { path: "alpha", title: "Alpha", icon: "sparkles", group: "Intelligence",
    keywords: ["alpha feed", "events", "interesting", "high value"] },
  { path: "performance", title: "Signal Outcomes", icon: "chart", group: "Intelligence",
    keywords: ["roi", "outcome", "signal", "horizon", "performance", "alpha decay",
               "shadow", "postmortem"] },
  { path: "intelligence", title: "Behaviour", icon: "cpu", group: "Intelligence",
    keywords: ["bot", "automation", "intelligence", "style"] },

  { path: "activity", title: "Activity", icon: "pulse", group: "System",
    keywords: ["log", "events", "stream", "operator"] },
  { path: "health", title: "Health", icon: "heart", group: "System",
    keywords: ["status", "pipeline", "degraded"] },
  { path: "api", title: "API Usage", icon: "plug", group: "System",
    keywords: ["provider", "calls", "cost", "429"] },
  { path: "coverage", title: "Coverage", icon: "layers", group: "System",
    keywords: ["chains", "capabilities", "support"] },
  { path: "autonomous", title: "Engine", icon: "cpu", group: "Autonomous",
    keywords: ["autonomous", "agent", "engine", "intelligence", "control room"] },
  { path: "autonomous/watchers", title: "Watchers", icon: "radar", group: "Autonomous",
    keywords: ["autonomous", "watcher", "pool", "system watcher"] },
  { path: "autonomous/events", title: "Events", icon: "pulse", group: "Autonomous",
    keywords: ["autonomous", "event", "stream", "canonical"] },
  { path: "autonomous/investigations", title: "Investigations", icon: "binoculars",
    group: "Autonomous",
    keywords: ["autonomous", "investigation", "evidence", "checkpoint"] },
  { path: "autonomous/signals", title: "Signals", icon: "bolt", group: "Autonomous",
    keywords: ["autonomous", "signal", "confirmed", "alert"] },
  { path: "autonomous/health", title: "Engine Health", icon: "heart", group: "Autonomous",
    keywords: ["autonomous", "health", "cost", "queue", "provider"] },
  { path: "patterns", title: "Patterns", icon: "sparkles", group: "Autonomous",
    keywords: ["pattern", "learning", "discovery", "lift", "baseline"] },
  { path: "patterns/all", title: "All Patterns", icon: "list", group: "Autonomous",
    keywords: ["pattern", "validated", "candidate", "lift", "sample"] },
  { path: "patterns/candidates", title: "Candidates", icon: "flask", group: "Autonomous",
    keywords: ["pattern", "candidate", "unvalidated", "shadow"] },
  { path: "patterns/archetypes", title: "Archetypes", icon: "users", group: "Autonomous",
    keywords: ["archetype", "trait", "behaviour", "wallet", "token", "deployer"] },
  { path: "patterns/anomalies", title: "Anomalies", icon: "alert", group: "Autonomous",
    keywords: ["anomaly", "unusual", "baseline", "deviation"] },
  { path: "patterns/foundation", title: "Data Foundation", icon: "database", group: "Autonomous",
    keywords: ["foundation", "graph", "relationship", "observation", "universe",
               "coverage", "timing", "trust", "integrity"] },
  { path: "learning", title: "Learning Data", icon: "flask", group: "Autonomous",
    keywords: ["learning", "dataset", "training", "example", "outcome",
               "maturity", "horizon", "feature"] },
  { path: "learning/quality", title: "Point-in-Time", icon: "clock", group: "Autonomous",
    keywords: ["leakage", "lookahead", "holdout", "split", "entity", "time",
               "validation", "point-in-time"] },
  { path: "learning/models", title: "Models", icon: "sparkles", group: "Autonomous",
    keywords: ["model", "baseline", "shadow", "logistic", "metric", "auc",
               "calibration", "refused"] },
  { path: "learning/predictions", title: "Shadow Predictions", icon: "list", group: "Autonomous",
    keywords: ["prediction", "shadow", "log", "measured", "pending"] },
  { path: "learning/scans", title: "Scan Intelligence", icon: "search", group: "Autonomous",
    keywords: ["scan", "assessment", "evidence", "coverage", "axis", "shadow",
               "history", "telegram", "dashboard"] },
  { path: "learning/cases", title: "Case Lab", icon: "flask", group: "Autonomous",
    keywords: ["case", "import", "annotation", "historical", "reconstruct",
               "library", "evidence"] },
  { path: "learning/outcomes", title: "Assessment Outcomes", icon: "chart", group: "Autonomous",
    keywords: ["outcome", "verdict", "distribution", "evaluation", "horizon",
               "denominator", "sample", "validation"] },
  { path: "learning/lab", title: "Model Lab", icon: "flask",
    group: "Autonomous",
    keywords: ["model", "lab", "lifecycle", "candidate", "promotion", "gate",
               "replay", "backtest", "drift", "holdout", "shadow"] },
  { path: "learning/lab/datasets", title: "Dataset Versions", icon: "database",
    group: "Autonomous",
    keywords: ["dataset", "version", "frozen", "immutable", "population",
               "split", "purge", "coverage", "reproducible", "hash"] },
  { path: "learning/lab/promotion", title: "Promotion", icon: "usercheck",
    group: "Autonomous",
    keywords: ["promotion", "approve", "reject", "retire", "rollback",
               "operator", "queue", "eligible", "active", "shadow"] },
  { path: "learning/axes", title: "Axis Validation", icon: "list", group: "Autonomous",
    keywords: ["axis", "coverage", "evidence", "unknown", "missing",
               "calibration", "threshold", "candidate"] },
  { path: "agent/investigations", title: "Investigations", icon: "binoculars",
    group: "Autonomous",
    keywords: ["agent", "investigation", "evidence", "decision", "triage",
               "tool", "coverage", "self-check", "candidate"] },
  { path: "nansen", title: "Nansen", icon: "database", group: "System",
    keywords: ["nansen", "provider", "enrichment", "credits", "labels",
               "smart money", "cost", "reconciliation"] },
  { path: "database", title: "Database", icon: "database", group: "System",
    keywords: ["store", "tables", "rows", "postgres", "sqlite"] },
  { path: "users", title: "Users", icon: "users", group: "System",
    keywords: ["telegram", "people", "chats"] },
];

/** Pages hidden from the sidebar but still real routes. */
const SIDEBAR_HIDDEN = new Set(["watches"]);

export function sidebarGroups(): { title: string; pages: PageDef[] }[] {
  return GROUP_ORDER.map((g) => ({
    title: g,
    pages: PAGES.filter((p) => p.group === g && !SIDEBAR_HIDDEN.has(p.path)),
  })).filter((g) => g.pages.length);
}

export const pageByPath = (path: string) => PAGES.find((p) => p.path === path);

/** Where a sidebar entry links: a tab entry links straight to its tab. */
export function linkOf(p: PageDef): string {
  return p.tabOf ? `/admin/${p.tabOf.path}?tab=${p.tabOf.tab}` : `/admin/${p.path}`;
}

/** Is this entry the one the operator is on? Tabs and details included. */
export function isActive(p: PageDef, pathname: string, search: string): boolean {
  const place = describe(pathname, search);
  if (!place.page) return false;
  const tab = new URLSearchParams(search).get("tab");
  if (p.tabOf) {
    return place.page.path === p.tabOf.path &&
      (tab === p.tabOf.tab || place.viaTab === p.tabOf.tab);
  }
  if (place.page.path !== p.path) return false;
  // The owning page stands down while one of its tab entries is lit.
  const claimed = PAGES.some((o) => o.tabOf?.path === p.path &&
    (o.tabOf.tab === tab || o.tabOf.tab === place.viaTab));
  return !claimed;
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
