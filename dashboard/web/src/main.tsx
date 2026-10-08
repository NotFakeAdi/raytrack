import React from "react";
import ReactDOM from "react-dom/client";
import { Link, RouterProvider, createBrowserRouter } from "react-router-dom";
import App from "./App";
import Overview from "./pages/Overview";
import Live from "./pages/Live";
import WalletAlphaWatches from "./pages/WalletAlphaWatches";
import Activity from "./pages/Activity";
import Users from "./pages/Users";
import UserDetail from "./pages/UserDetail";
import Watches from "./pages/Watches";
import Alerts from "./pages/Alerts";
import AlertDetail from "./pages/AlertDetail";
import Tokens from "./pages/Tokens";
import TokenDetail from "./pages/TokenDetail";
import Wallets from "./pages/Wallets";
import WalletDetail from "./pages/WalletDetail";
import Discovery from "./pages/Discovery";
import Scans from "./pages/Scans";
import ScanDetail from "./pages/ScanDetail";
import Performance from "./pages/Performance";
import Intelligence from "./pages/Intelligence";
import Candidates from "./pages/Candidates";
import TrackedWallets from "./pages/TrackedWallets";
import Watchers from "./pages/Watchers";
import Rankings from "./pages/Rankings";
import TopWallets from "./pages/TopWallets";
import TopTraders from "./pages/TopTraders";
import Operators from "./pages/Operators";
import WalletCleanup from "./pages/WalletCleanup";
import DiscoveryEffectiveness from "./pages/DiscoveryEffectiveness";
import Compare from "./pages/Compare";
import Alpha from "./pages/Alpha";
import Dormant from "./pages/Dormant";
import Freshies from "./pages/Freshies";
import Whales from "./pages/Whales";
import Coverage from "./pages/Coverage";
import ApiUsage from "./pages/ApiUsage";
import Health from "./pages/Health";
import Database from "./pages/Database";
import DataFoundation from "./pages/DataFoundation";
import Nansen from "./pages/Nansen";
import Ops from "./pages/Ops";
import OpsIncidents from "./pages/OpsIncidents";
import OpsQA from "./pages/OpsQA";
import Providers from "./pages/Providers";
import Settings from "./pages/Settings";
import Notifications from "./pages/Notifications";
import { RouteError } from "./components/ErrorBoundary";
import "./styles.css";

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

const router = createBrowserRouter([
  {
    path: "/admin",
    element: <App />,
    // A loader or routing failure renders a readable page, never React
    // Router's developer screen.
    errorElement: <RouteError />,
    children: [
      { index: true, element: <Overview /> },
      { path: "live", element: <Live /> },
      { path: "live-tokens", element: <WalletAlphaWatches /> },
      { path: "activity", element: <Activity /> },
      { path: "users", element: <Users /> },
      { path: "users/:id", element: <UserDetail /> },
      { path: "watches", element: <Watches /> },
      { path: "alerts", element: <Alerts /> },
      { path: "alerts/:id", element: <AlertDetail /> },
      { path: "tokens", element: <Tokens /> },
      { path: "tokens/:chain/:token", element: <TokenDetail /> },
      { path: "wallets", element: <Wallets /> },
      { path: "wallets/:chain/:address", element: <WalletDetail /> },
      { path: "discovery", element: <Discovery /> },
      { path: "scans", element: <Scans /> },
      { path: "scans/detail", element: <ScanDetail /> },
      { path: "performance", element: <Performance /> },
      { path: "intelligence", element: <Intelligence /> },
      { path: "candidates", element: <Candidates /> },
      { path: "tracked", element: <TrackedWallets /> },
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
