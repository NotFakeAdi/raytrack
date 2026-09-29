import React from "react";
import ReactDOM from "react-dom/client";
import { Link, Navigate, RouterProvider, createBrowserRouter } from "react-router-dom";
import App from "./App";
import Overview from "./pages/Overview";
import Live from "./pages/Live";
import WalletAlphaWatches from "./pages/WalletAlphaWatches";
import Radar from "./pages/Radar";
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
import Deployments from "./pages/Deployments";
import DeploymentDetail from "./pages/DeploymentDetail";
import LaunchpadDetail from "./pages/LaunchpadDetail";
import Discovery from "./pages/Discovery";
import Scans from "./pages/Scans";
import ScanDetail from "./pages/ScanDetail";
import Performance from "./pages/Performance";
import Intelligence from "./pages/Intelligence";
import Candidates from "./pages/Candidates";
import Watchers from "./pages/Watchers";
import Rankings from "./pages/Rankings";
import TopWallets from "./pages/TopWallets";
import Compare from "./pages/Compare";
import Alpha from "./pages/Alpha";
import Dormant from "./pages/Dormant";
import Coverage from "./pages/Coverage";
import ApiUsage from "./pages/ApiUsage";
import Health from "./pages/Health";
import Database from "./pages/Database";
import AutonomousEngine from "./pages/AutonomousEngine";
import AutonomousWatchers from "./pages/AutonomousWatchers";
import AutonomousEvents from "./pages/AutonomousEvents";
import AutonomousInvestigations from "./pages/AutonomousInvestigations";
import AutonomousInvestigation from "./pages/AutonomousInvestigation";
import AutonomousSignals from "./pages/AutonomousSignals";
import AutonomousHealth from "./pages/AutonomousHealth";
import Patterns from "./pages/Patterns";
import PatternList from "./pages/PatternList";
import PatternDetail from "./pages/PatternDetail";
import PatternCandidates from "./pages/PatternCandidates";
import PatternArchetypes from "./pages/PatternArchetypes";
import PatternAnomalies from "./pages/PatternAnomalies";
import PatternFoundation from "./pages/PatternFoundation";
import Learning from "./pages/Learning";
import LearningQuality from "./pages/LearningQuality";
import LearningModels from "./pages/LearningModels";
import ModelDatasets from "./pages/ModelDatasets";
import ModelDetail from "./pages/ModelDetail";
import ModelLab from "./pages/ModelLab";
import ModelPromotion from "./pages/ModelPromotion";
import LearningPredictions from "./pages/LearningPredictions";
import ScanIntelligence from "./pages/ScanIntelligence";
import LearningScanDetail from "./pages/LearningScanDetail";
import CaseLab from "./pages/CaseLab";
import AssessmentOutcomes from "./pages/AssessmentOutcomes";
import AxisCoverage from "./pages/AxisCoverage";
import Nansen from "./pages/Nansen";
import AgentInvestigations from "./pages/AgentInvestigations";
import AgentWorkspace from "./pages/AgentWorkspace";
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
      { path: "radar", element: <Radar /> },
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
      { path: "deployments", element: <Deployments /> },
      // Launchpads is a tab of Deployment Intel with its own sidebar entry.
      // The route exists so /admin/launchpads is a real, shareable address.
      { path: "launchpads", element: <Navigate to="/admin/deployments?tab=launchpads" replace /> },
      { path: "deployments/launchpads/:key", element: <LaunchpadDetail /> },
      { path: "deployments/:chain/:token", element: <DeploymentDetail /> },
      { path: "scans", element: <Scans /> },
      { path: "scans/detail", element: <ScanDetail /> },
      { path: "performance", element: <Performance /> },
      { path: "intelligence", element: <Intelligence /> },
      { path: "candidates", element: <Candidates /> },
      { path: "watchers", element: <Watchers /> },
      { path: "rankings", element: <Rankings /> },
      { path: "top-wallets", element: <TopWallets /> },
      { path: "compare", element: <Compare /> },
      { path: "alpha", element: <Alpha /> },
      { path: "dormant", element: <Dormant /> },
      { path: "coverage", element: <Coverage /> },
      { path: "api", element: <ApiUsage /> },
      { path: "health", element: <Health /> },
      { path: "database", element: <Database /> },
      // Autonomous intelligence. Its own branch of the route table, as
      // it is its own subsystem: nothing above depends on it and the
      // pages below reach only /admin/api/autonomous.
      { path: "autonomous", element: <AutonomousEngine /> },
      { path: "autonomous/watchers", element: <AutonomousWatchers /> },
      { path: "autonomous/events", element: <AutonomousEvents /> },
      { path: "autonomous/investigations", element: <AutonomousInvestigations /> },
      { path: "autonomous/investigations/:id", element: <AutonomousInvestigation /> },
      { path: "autonomous/signals", element: <AutonomousSignals /> },
      { path: "autonomous/health", element: <AutonomousHealth /> },
      // Pattern intelligence. Inside the Autonomous category because
      // it is the same subsystem asking a different question: the
      // engine reports what it decided, these report what it has
      // learned from its own record of having decided.
      { path: "patterns", element: <Patterns /> },
      { path: "patterns/all", element: <PatternList /> },
      { path: "patterns/detail", element: <PatternDetail /> },
      { path: "patterns/candidates", element: <PatternCandidates /> },
      { path: "patterns/archetypes", element: <PatternArchetypes /> },
      { path: "patterns/anomalies", element: <PatternAnomalies /> },
      { path: "patterns/foundation", element: <PatternFoundation /> },
      // The learning layer. A sibling of the pattern pages rather than a
      // child: patterns ask what recurs in the record, this asks whether the
      // record can support a model at all.
      { path: "learning", element: <Learning /> },
      { path: "learning/quality", element: <LearningQuality /> },
      { path: "learning/models", element: <LearningModels /> },
      { path: "learning/predictions", element: <LearningPredictions /> },
      { path: "learning/scans", element: <ScanIntelligence /> },
      { path: "learning/scan", element: <LearningScanDetail /> },
      { path: "learning/cases", element: <CaseLab /> },
      { path: "learning/outcomes", element: <AssessmentOutcomes /> },
      { path: "learning/axes", element: <AxisCoverage /> },
      // The Model Lab. Under learning/ rather than beside it, because the
      // lifecycle is about the same examples one layer up -- and because
      // `test_the_learning_layer_is_additive_and_the_alert_path_cannot_
      // reach_it` exempts paths containing "learning" and nothing else.
      { path: "learning/lab", element: <ModelLab /> },
      { path: "learning/lab/datasets", element: <ModelDatasets /> },
      { path: "learning/lab/model", element: <ModelDetail /> },
      { path: "learning/lab/promotion", element: <ModelPromotion /> },
      // Its own top-level page rather than a learning child: Nansen is a
      // provider, and grouping it under learning would suggest it feeds
      // only the model layer when it feeds scans and wallets too.
      { path: "nansen", element: <Nansen /> },
      // Under Autonomous: the agent reads what the engine recorded and
      // concludes about it, which is the same subsystem seen one layer up.
      { path: "agent/investigations", element: <AgentInvestigations /> },
      { path: "agent/investigation", element: <AgentWorkspace /> },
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
