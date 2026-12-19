import React, { lazy } from "react";
import ReactDOM from "react-dom/client";
import { Link, RouterProvider, createBrowserRouter, redirect } from "react-router-dom";
import App from "./App";
// §55: CODE SPLITTING. Every page shipped in one 729 KB chunk, so the first
// paint paid for forty pages to show one. The Command Centre (the index,
// what nearly every visit opens) stays in the main bundle; every other page
// is its own chunk, loaded when first visited, under the Suspense boundary
// around the outlet in App.tsx. The identifiers stay the page file names:
// ops/qa.py opens pages/{element}.tsx and ops/routes.py parses the route
// lines below, so a renamed binding would be a page QA cannot find.
import Overview from "./pages/Overview";
const Pulse = lazy(() => import("./pages/Pulse"));
const Scoreboard = lazy(() => import("./pages/Scoreboard"));
const Live = lazy(() => import("./pages/Live"));
const Activity = lazy(() => import("./pages/Activity"));
const Users = lazy(() => import("./pages/Users"));
const UserDetail = lazy(() => import("./pages/UserDetail"));
const Watches = lazy(() => import("./pages/Watches"));
const Alerts = lazy(() => import("./pages/Alerts"));
const AlertDetail = lazy(() => import("./pages/AlertDetail"));
const TrackedAlerts = lazy(() => import("./pages/TrackedAlerts"));
const Tokens = lazy(() => import("./pages/Tokens"));
const TokenDetail = lazy(() => import("./pages/TokenDetail"));
const Wallets = lazy(() => import("./pages/Wallets"));
const GoodWallets = lazy(() => import("./pages/GoodWallets"));
const WalletDetail = lazy(() => import("./pages/WalletDetail"));
const Discovery = lazy(() => import("./pages/Discovery"));
const Scans = lazy(() => import("./pages/Scans"));
const ScanDetail = lazy(() => import("./pages/ScanDetail"));
const Performance = lazy(() => import("./pages/Performance"));
const Intelligence = lazy(() => import("./pages/Intelligence"));
const Candidates = lazy(() => import("./pages/Candidates"));
const TrackedWallets = lazy(() => import("./pages/TrackedWallets"));
const TrackedPerformance = lazy(() => import("./pages/TrackedPerformance"));
const Watchers = lazy(() => import("./pages/Watchers"));
const Rankings = lazy(() => import("./pages/Rankings"));
const TopWallets = lazy(() => import("./pages/TopWallets"));
const TopTraders = lazy(() => import("./pages/TopTraders"));
const Operators = lazy(() => import("./pages/Operators"));
const WalletCleanup = lazy(() => import("./pages/WalletCleanup"));
const DiscoveryEffectiveness = lazy(() => import("./pages/DiscoveryEffectiveness"));
const Compare = lazy(() => import("./pages/Compare"));
const Alpha = lazy(() => import("./pages/Alpha"));
const Dormant = lazy(() => import("./pages/Dormant"));
const Freshies = lazy(() => import("./pages/Freshies"));
const Whales = lazy(() => import("./pages/Whales"));
const WorthWatching = lazy(() => import("./pages/WorthWatching"));
const Coverage = lazy(() => import("./pages/Coverage"));
const ApiUsage = lazy(() => import("./pages/ApiUsage"));
const Health = lazy(() => import("./pages/Health"));
const Database = lazy(() => import("./pages/Database"));
const DataFoundation = lazy(() => import("./pages/DataFoundation"));
const Nansen = lazy(() => import("./pages/Nansen"));
const Ops = lazy(() => import("./pages/Ops"));
const OpsIncidents = lazy(() => import("./pages/OpsIncidents"));
const OpsQA = lazy(() => import("./pages/OpsQA"));
const Providers = lazy(() => import("./pages/Providers"));
const Settings = lazy(() => import("./pages/Settings"));
const Notifications = lazy(() => import("./pages/Notifications"));
import { RouteError, reloadForNewBuild } from "./components/ErrorBoundary";
// THE TYPEFACE (v3, 2026-10-25): Inter, bundled -- the stack named it but
// nothing loaded it, so every Windows screen drew Segoe UI. Only the
// subsets a page's text needs are fetched (unicode-range).
import "@fontsource-variable/inter";
// THE COINQUANT PASS (owner, 2026-10-29: "https://www.coinquant.ai/ ...
// this site looks good"): Geist sets the text, titles and figures -- the
// free neo-grotesk nearest the reference's PP Neue Montreal -- and JetBrains
// Mono the overlines and codes (kept from the monid pass, which brought
// Outfit; nothing names Outfit now, so it is no longer loaded).
import "@fontsource-variable/geist";
import "@fontsource-variable/jetbrains-mono";
import "./styles.css";
import "./uniformity.css";

// Real paths, not hashes: the server returns index.html for anything under
// /admin that is not a file, so a deep link and a refresh both work. The
// catch-all in app.py is what makes that true -- see admin_spa there.
// Anything under /admin that is not a page. Without this an old or mistyped
// link fell through to React Router's developer screen -- "Unexpected
// Application Error! 404 Not Found" -- with no way back. Seen in the RC audit.
function NotFound() {
  return (
    <div className="page">
      <header className="page-head">
        <h1>No page here</h1>
        <p className="sub">
          Nothing lives at this address.{" "}
          <Link to="/admin/">Back to the Command Centre</Link>
        </p>
      </header>
    </div>
  );
}

// A DEPLOY DELETES THE OLD CHUNKS. A tab opened before it still holds the
// old main chunk, which names page chunks this server no longer has, so
// the next page visited fails to load. Vite reports it here; one reload
// picks up the new build (guarded, so a chunk that is truly missing shows
// its error instead of looping).
window.addEventListener("vite:preloadError", (e) => {
  if (reloadForNewBuild()) e.preventDefault();
});

const router = createBrowserRouter([
  {
    path: "/admin",
    element: <App />,
    // A loader or routing failure renders a readable page, never React
    // Router's developer screen.
    errorElement: <RouteError />,
    children: [
      { index: true, element: <Overview /> },
      // The landing page after login (App.tsx sends the first visit of a
      // tab here); the Command Centre stays the index, one click away.
      { path: "pulse", element: <Pulse /> },
      { path: "scoreboard", element: <Scoreboard /> },
      { path: "live", element: <Live /> },
      // Live Tokens was retired with the radar (2026-10-11); its tokens are
      // on the Watchboard. A loader redirect, not an element, so an old
      // bookmark lands somewhere useful and ops/routes.py sees no page.
      { path: "live-tokens", loader: () => redirect("/admin/live") },
      { path: "activity", element: <Activity /> },
      { path: "users", element: <Users /> },
      { path: "users/:id", element: <UserDetail /> },
      { path: "watches", element: <Watches /> },
      { path: "alerts", element: <Alerts /> },
      { path: "alerts/:id", element: <AlertDetail /> },
      { path: "tracked-alerts", element: <TrackedAlerts /> },
      { path: "tokens", element: <Tokens /> },
      { path: "tokens/:chain/:token", element: <TokenDetail /> },
      { path: "wallets", element: <Wallets /> },
      { path: "good-wallets", element: <GoodWallets /> },
      { path: "wallets/:chain/:address", element: <WalletDetail /> },
      { path: "discovery", element: <Discovery /> },
      { path: "scans", element: <Scans /> },
      { path: "scans/detail", element: <ScanDetail /> },
      { path: "performance", element: <Performance /> },
      { path: "intelligence", element: <Intelligence /> },
      { path: "candidates", element: <Candidates /> },
      { path: "tracked", element: <TrackedWallets /> },
      { path: "tracked-performance", element: <TrackedPerformance /> },
      { path: "watchers", element: <Watchers /> },
      { path: "rankings", element: <Rankings /> },
      { path: "top-wallets", element: <TopWallets /> },
      { path: "compare", element: <Compare /> },
      { path: "alpha", element: <Alpha /> },
      { path: "top-traders", element: <TopTraders /> },
      { path: "operators", element: <Operators /> },
      { path: "wallet-cleanup", element: <WalletCleanup /> },
      { path: "discovery-effectiveness", element: <DiscoveryEffectiveness /> },
      { path: "dormant", element: <Dormant /> },
      { path: "freshies", element: <Freshies /> },
      { path: "whales", element: <Whales /> },
      { path: "worth-watching", element: <WorthWatching /> },
      { path: "coverage", element: <Coverage /> },
      { path: "api", element: <ApiUsage /> },
      { path: "health", element: <Health /> },
      { path: "database", element: <Database /> },
      // The autonomous engine (autonomous/*), the pattern layer
      // (patterns/*) and the learning layer (learning/*) had routes here
      // and were retired whole; an old link to one falls through to
      // NotFound. See docs/ARCHIVE_AUTONOMOUS_AND_LEARNING.md. The Data
      // Foundation page outlived them: it was patterns/foundation.
      { path: "foundation", element: <DataFoundation /> },
      // Its own top-level page: Nansen is a provider, and it feeds scans
      // and wallets.
      { path: "nansen", element: <Nansen /> },
      // Operations. Its own branch, like every optional layer: nothing
      // above depends on it, and these pages reach only /admin/api/ops.
      { path: "ops", element: <Ops /> },
      { path: "ops/incidents", element: <OpsIncidents /> },
      { path: "ops/qa", element: <OpsQA /> },
      { path: "providers", element: <Providers /> },
      { path: "settings", element: <Settings /> },
      { path: "settings/notifications", element: <Notifications /> },
      { path: "*", element: <NotFound /> },
    ],
  },
]);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <RouterProvider router={router} />
  </React.StrictMode>,
);
