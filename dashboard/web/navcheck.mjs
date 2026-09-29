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

import { PAGES, isActive, sidebarGroups } from "./src/lib/nav.ts";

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
for (const [path, search] of PLACES) {
  out[path + search] = rows
    .filter((p) => isActive(p, path, search))
    .map((p) => p.title);
}
out["_sidebar"] = sidebarGroups().map(
  (g) => [g.title, g.pages.map((p) => p.title)]);
out["_pages"] = PAGES.length;
console.log(JSON.stringify(out, null, 1));
