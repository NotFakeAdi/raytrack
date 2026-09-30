// Drive the REAL `isActive` over a table of locations and print the verdict.
//
// The sidebar's "which row is lit" rule is the one piece of navigation logic
// that is neither a constant nor a route, and it had two holes at once:
// standing on DEX Radar lit Live Tokens as well (two rows), and standing on
// Tokens lit nothing at all (no rows), because the Tokens workspace's home
// stopped being a sidebar entry. Both are properties of a function, and a
// Python test reading nav.ts as TEXT could assert neither.
//
// So this imports `nav.ts` itself -- Node strips the types, no build step,
// no bundler -- and `tests.py` reads the JSON. If it drifts from the shipped
// file it is because the shipped file changed, which is the point.

import { PAGES, isActive, sidebarGroups, describe, workspaceOf,
         workspaceByKey, pageByPath } from "./src/lib/nav.ts";

// Every location worth pinning: a primary page, a tab inside a workspace
// whose home IS in the sidebar, a tab inside one whose home is NOT, a
// nested workspace, a detail view, and a `tabOf` entry.
const PLACES = [
  ["/admin", ""],
  ["/admin/radar", ""],
  ["/admin/radar/settings", ""],
  ["/admin/live-tokens", ""],
  ["/admin/tokens", ""],
  ["/admin/live", ""],
  ["/admin/watches", ""],
  ["/admin/tokens/solana/So11111111111111111111111111111111111111112", ""],
  ["/admin/wallets", ""],
  ["/admin/compare", ""],
  ["/admin/autonomous", ""],
  ["/admin/patterns/all", ""],
  ["/admin/learning/lab", ""],
  ["/admin/scans", ""],
  ["/admin/ops/qa", ""],
  ["/admin/deployments", "?tab=launchpads"],
  ["/admin/deployments", ""],
];

const rows = sidebarGroups().flatMap((g) => g.pages);
const out = {};
// A HIDDEN page lights nothing, on purpose. Engine and Learning were
// hidden rather than deleted -- switched off, costing nothing while
// nobody opens them, still reachable by URL for whoever turns them
// back on. So "exactly one row" is the rule for pages that HAVE a
// sidebar home, and "no row" is the rule for the ones that do not.
const hiddenPlace = (path, search) => {
  const place = describe(path, search);
  if (!place.page) return false;
  if (place.page.hidden) return true;
  const ws = workspaceOf(place.page.path);
  const home = ws ? pageByPath(ws.home) : null;
  // `ws.parent` is a workspace KEY, not a path -- Patterns sits
  // inside the Engine workspace, so a page there is hidden because
  // the grandparent is.
  const parent = ws && ws.parent ? workspaceByKey(ws.parent) : null;
  const parentHome = parent ? pageByPath(parent.home) : null;
  return Boolean(home && home.hidden) || Boolean(parentHome
    && parentHome.hidden);
};
const hidden = [];
for (const [path, search] of PLACES) {
  const lit = rows.filter((p) => isActive(p, path, search))
                  .map((p) => p.title);
  out[path + search] = lit;
  if (hiddenPlace(path, search)) hidden.push(path + search);
}
out["_hidden"] = hidden;
out["_sidebar"] = sidebarGroups().map(
  (g) => [g.title, g.pages.map((p) => p.title)]);
out["_pages"] = PAGES.length;
console.log(JSON.stringify(out, null, 1));
