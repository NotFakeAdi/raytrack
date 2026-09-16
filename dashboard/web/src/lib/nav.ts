// Every page, once.
//
// The sidebar, the breadcrumbs, the Back link and the command palette all read
// this list. They used to be three separate ideas of what the app contains --
// a GROUPS table in App.tsx and nothing at all for the other two -- which is
// how a page ends up in the navigation but unreachable from search, or titled
// one thing in the sidebar and another in its own header.

export interface PageDef {
  /** Route under /admin; "" is the command centre. */
  path: string;
  title: string;
  icon: string;
  group: string;
  /** Extra words the palette should match on. */
  keywords?: string[];
  /** Tab keys this page reads from `?tab=`, with their labels. */
  tabs?: Record<string, string>;
}

export const GROUP_ORDER = [
  "Command",
  "Deployments",
  "Tokens",
  "Wallets",
  "Analytics",
  "System",
] as const;

export const PAGES: PageDef[] = [
  { path: "", title: "Command centre", icon: "◎", group: "Command",
    keywords: ["home", "overview", "dashboard"] },
  { path: "alpha", title: "Alpha feed", icon: "✦", group: "Command",
    keywords: ["events", "interesting"] },
  { path: "activity", title: "Activity", icon: "≡", group: "Command",
    keywords: ["log", "events", "stream"] },

  { path: "deployments", title: "Deployment intel", icon: "◆",
    group: "Deployments",
    keywords: ["deploy", "launch", "deployer", "launchpad"],
    tabs: { alerts: "Alerts", feed: "Detected", launchpads: "Launchpads",
            deployers: "Deployers", unresolved: "Unresolved" } },

  { path: "live", title: "Watchboard", icon: "◆", group: "Tokens",
    keywords: ["watch", "watches", "market"] },
  { path: "tokens", title: "Tokens", icon: "◇", group: "Tokens",
    keywords: ["token", "contract", "ca"] },
  { path: "alerts", title: "Wallet alerts", icon: "!", group: "Tokens",
    keywords: ["alert", "buy", "cluster"] },
  { path: "scans", title: "Scans", icon: "⌕", group: "Tokens",
    keywords: ["scan", "holders"] },
  { path: "watches", title: "Watches", icon: "◌", group: "Tokens",
    keywords: ["watch", "tracking", "subscriptions"] },

  { path: "discovery", title: "Discovery", icon: "◎", group: "Wallets",
    keywords: ["find", "analyse"] },
  { path: "wallets", title: "Wallets", icon: "◈", group: "Wallets",
    keywords: ["wallet", "address"] },
  { path: "dormant", title: "Dormant", icon: "◐", group: "Wallets",
    keywords: ["woke", "sleeper", "gap"] },
  { path: "candidates", title: "Candidates", icon: "△", group: "Wallets",
    keywords: ["suggested", "approve"] },
  { path: "watchers", title: "Watchers", icon: "◉", group: "Wallets",
    keywords: ["monitoring", "approved"] },
  { path: "rankings", title: "Rankings", icon: "↑", group: "Wallets",
    keywords: ["top", "best", "leaderboard"] },
  { path: "compare", title: "Compare", icon: "║", group: "Wallets",
    keywords: ["versus", "side by side"] },

  { path: "performance", title: "Performance", icon: "▲", group: "Analytics",
    keywords: ["roi", "outcome", "signal"] },
  { path: "intelligence", title: "Behaviour", icon: "❉", group: "Analytics",
    keywords: ["bot", "automation", "intelligence"] },

  { path: "health", title: "Health", icon: "♥", group: "System",
    keywords: ["status", "pipeline", "degraded"] },
  { path: "api", title: "API usage", icon: "⇄", group: "System",
    keywords: ["provider", "calls", "cost", "429"] },
  { path: "coverage", title: "Coverage", icon: "▩", group: "System",
    keywords: ["chains", "capabilities", "support"] },
  { path: "database", title: "Database", icon: "▤", group: "System",
    keywords: ["store", "tables", "rows"] },
  { path: "users", title: "Users", icon: "◍", group: "System",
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

// ------------------------------------------------------------- details ----

interface DetailDef {
  pattern: RegExp;
  parent: string;
  title: (m: RegExpMatchArray, search: URLSearchParams) => string;
}

const shortAddr = (a: string) =>
  a.length > 14 ? `${a.slice(0, 6)}…${a.slice(-4)}` : a;

const DETAILS: DetailDef[] = [
  { pattern: /^tokens\/([^/]+)\/([^/]+)$/, parent: "tokens",
    title: (m) => `Token ${shortAddr(decodeURIComponent(m[2]))}` },
  { pattern: /^wallets\/([^/]+)\/([^/]+)$/, parent: "wallets",
    title: (m) => `Wallet ${shortAddr(decodeURIComponent(m[2]))}` },
  // Launchpad before deployment: "launchpads/pump_fun" would otherwise match
  // the chain/token pattern and title itself "Deployment pump_fun".
  { pattern: /^deployments\/launchpads\/([^/]+)$/, parent: "deployments",
    title: (m) => `Launchpad ${decodeURIComponent(m[1])}` },
  { pattern: /^deployments\/([^/]+)\/([^/]+)$/, parent: "deployments",
    title: (m) => `Deployment ${shortAddr(decodeURIComponent(m[2]))}` },
  { pattern: /^alerts\/(\d+)$/, parent: "alerts",
    title: (m) => `Alert #${m[1]}` },
  { pattern: /^users\/(-?\d+)$/, parent: "users",
    title: (m) => `User ${m[1]}` },
  { pattern: /^scans\/detail$/, parent: "scans",
    title: (_m, s) => (s.get("token") ? `Scan ${shortAddr(s.get("token")!)}` : "Scan") },
];

export interface Place {
  page: PageDef | null;
  /** Set when this location is a detail view under `page`. */
  detail: string | null;
  tab: string | null;
}

/** What the location IS, in words: the page, its tab, its detail. */
export function describe(pathname: string, search = ""): Place {
  const rel = pathname.replace(/^\/admin\/?/, "").replace(/\/$/, "");
  const params = new URLSearchParams(search);
  const top = pageByPath(rel);
  if (top) {
    const t = params.get("tab");
    return { page: top, detail: null, tab: t && top.tabs?.[t] ? top.tabs[t] : null };
  }
  for (const d of DETAILS) {
    const m = rel.match(d.pattern);
    if (m) return { page: pageByPath(d.parent) ?? null, detail: d.title(m, params), tab: null };
  }
  return { page: null, detail: null, tab: null };
}

export const href = (p: PageDef) => `/admin/${p.path}`;
