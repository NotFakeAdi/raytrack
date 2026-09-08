import React from "react";
import ReactDOM from "react-dom/client";
import { RouterProvider, createBrowserRouter } from "react-router-dom";
import App from "./App";
import Overview from "./pages/Overview";
import Users from "./pages/Users";
import Watches from "./pages/Watches";
import Alerts from "./pages/Alerts";
import Tokens from "./pages/Tokens";
import Wallets from "./pages/Wallets";
import Scans from "./pages/Scans";
import ApiUsage from "./pages/ApiUsage";
import Health from "./pages/Health";
import Database from "./pages/Database";
import "./styles.css";

const router = createBrowserRouter([
  {
    path: "/admin",
    element: <App />,
    children: [
      { index: true, element: <Overview /> },
      { path: "users", element: <Users /> },
      { path: "watches", element: <Watches /> },
      { path: "alerts", element: <Alerts /> },
      { path: "tokens", element: <Tokens /> },
      { path: "wallets", element: <Wallets /> },
      { path: "scans", element: <Scans /> },
      { path: "api", element: <ApiUsage /> },
      { path: "health", element: <Health /> },
      { path: "database", element: <Database /> },
    ],
  },
]);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <RouterProvider router={router} />
  </React.StrictMode>,
);
