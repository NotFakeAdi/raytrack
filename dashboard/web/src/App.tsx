// The shell: navigation, and the token gate.
//
// The gate is a convenience, not the security boundary. The server refuses an
// unauthenticated request whatever this component does -- a browser check is
// a nicety for whoever is typing, and treating it as protection is how an
// admin surface ends up open to anyone who can open dev tools.

import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { getToken, setToken } from "./lib/api";

const PAGES: [string, string][] = [
  ["", "Overview"],
  ["users", "Users"],
  ["watches", "Watches"],
  ["alerts", "Alerts"],
  ["tokens", "Tokens"],
  ["wallets", "Wallets"],
  ["scans", "Scans"],
  ["api", "API usage"],
  ["health", "Health"],
  ["database", "Database"],
];

export default function App() {
  const [token, set] = useState(getToken());
  const [draft, setDraft] = useState("");

  if (!token) {
    return (
      <main className="gate">
        <h1>RayTrack Admin</h1>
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
    <div className="shell">
      <nav>
        <div className="brand">RayTrack</div>
        {PAGES.map(([path, label]) => (
          <NavLink
            key={path}
            to={`/admin/${path}`}
            end={path === ""}
            className={({ isActive }) => (isActive ? "active" : "")}
          >
            {label}
          </NavLink>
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
      <main>
        <Outlet />
      </main>
    </div>
  );
}
