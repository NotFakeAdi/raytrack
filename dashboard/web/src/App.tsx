// The shell: grouped navigation, the status bar, search, and the token gate.
//
// The gate is a convenience, not the security boundary. The server refuses an
// unauthenticated request whatever this component does -- a browser check is
// a nicety for whoever is typing, and treating it as protection is how an
// admin surface ends up open to anyone who can open dev tools.
//
// The sidebar is grouped rather than flat because the pages answer different
// kinds of question: what is happening now, what do we know, what has it been
// worth, and is the machine healthy. A flat list of fourteen makes an operator
// read all fourteen every time.

import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { getToken, setToken } from "./lib/api";
import { RefreshProvider } from "./lib/refresh";
import SearchBox from "./components/SearchBox";
import StatusBar from "./components/StatusBar";

// §2. Grouped by the question a page answers rather than by which service
// wrote it. Two changes carry most of the benefit: "Market" split into
// TOKENS (the things) and left Alerts beside the deployment alerts it is
// constantly confused with, and Users moved out of Analytics, where it sat
// next to Performance and Behaviour and looked like a metric.
//
// Nothing is removed. Every page that existed is still reachable, at the
// same route, because a reorganisation that loses a page is a regression
// wearing a tidy hat.
const GROUPS: { title: string; pages: [string, string, string][] }[] = [
  {
    title: "Command",
    pages: [
      ["", "Command centre", "◎"],
      ["alpha", "Alpha feed", "✦"],
      ["activity", "Activity", "≡"],
    ],
  },
  {
    title: "Deployments",
    pages: [["deployments", "Deployment intel", "◆"]],
  },
  {
    title: "Tokens",
    pages: [
      ["live", "Watchboard", "◆"],
      ["tokens", "Tokens", "◇"],
      ["alerts", "Wallet alerts", "!"],
      ["scans", "Scans", "⌕"],
    ],
  },
  {
    title: "Wallets",
    pages: [
      ["discovery", "Discovery", "◎"],
      ["wallets", "Wallets", "◈"],
      ["dormant", "Dormant", "◐"],
      ["candidates", "Candidates", "△"],
      ["watchers", "Watchers", "◉"],
      ["rankings", "Rankings", "↑"],
      ["compare", "Compare", "║"],
    ],
  },
  {
    title: "Analytics",
    pages: [
      ["performance", "Performance", "▲"],
      ["intelligence", "Behaviour", "❉"],
    ],
  },
  {
    title: "System",
    pages: [
      ["health", "Health", "♥"],
      ["api", "API usage", "⇄"],
      ["coverage", "Coverage", "▩"],
      ["database", "Database", "▤"],
      ["users", "Users", "◍"],
    ],
  },
];

export default function App() {
  const [token, set] = useState(getToken());
  const [draft, setDraft] = useState("");

  if (!token) {
    return (
      <main className="gate">
        <h1>RayTrack Command</h1>
        <p>
          Paste the admin token. It is held for this tab only and is sent as a
          bearer header; the server checks it on every request.
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setToken(draft.trim());
            set(draft.trim());
          }}
        >
          <input
            type="password"
            value={draft}
            autoFocus
            placeholder="ADMIN_API_TOKEN"
            onChange={(e) => setDraft(e.target.value)}
          />
          <button type="submit">Open</button>
        </form>
      </main>
    );
  }

  return (
    <RefreshProvider>
      <div className="shell">
        <nav>
          <div className="brand">
            <span className="brand-mark">◤</span>
            <span>
              RayTrack
              <em>command</em>
            </span>
          </div>
          {GROUPS.map((g) => (
            <div className="nav-group" key={g.title}>
              <div className="nav-title">{g.title}</div>
              {g.pages.map(([path, label, icon]) => (
                <NavLink
                  key={path}
                  to={`/admin/${path}`}
                  end={path === ""}
                  className={({ isActive }) => (isActive ? "active" : "")}
                >
                  <i>{icon}</i>
                  {label}
                </NavLink>
              ))}
            </div>
          ))}
          <button
            className="signout"
            onClick={() => {
              setToken("");
              set("");
            }}
          >
            Sign out
          </button>
        </nav>

        <div className="frame">
          <header className="topbar">
            <SearchBox />
            <StatusBar />
          </header>
          <main>
            <Outlet />
          </main>
        </div>
      </div>
    </RefreshProvider>
  );
}
