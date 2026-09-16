// The shell: navigation, the top bar, breadcrumbs, and the token gate.
//
// The gate is a convenience, not the security boundary. The server refuses an
// unauthenticated request whatever this component does -- a browser check is
// a nicety for whoever is typing, and treating it as protection is how an
// admin surface ends up open to anyone who can open dev tools.
//
// One application rather than a row of pages: every route renders inside the
// same frame, with the same status, the same search (Ctrl/Cmd+K), the same
// breadcrumb trail and Back link, and an error boundary around the page alone
// -- so a panel that throws takes down its page, never the terminal.

import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { getToken, setToken } from "./lib/api";
import { sidebarGroups } from "./lib/nav";
import { RefreshProvider } from "./lib/refresh";
import Breadcrumbs, { useNavMemory } from "./components/Breadcrumbs";
import CommandPalette from "./components/CommandPalette";
import QuickView from "./components/QuickView";
import ErrorBoundary from "./components/ErrorBoundary";
import EventCentre from "./components/EventCentre";
import SearchBox from "./components/SearchBox";
import StatusBar from "./components/StatusBar";

type Density = "compact" | "normal" | "dense";
const DENSITY_KEY = "raytrack.density";

function useDensity(): [Density, (d: Density) => void] {
  const [d, set] = useState<Density>(() => {
    try {
      const v = localStorage.getItem(DENSITY_KEY);
      return v === "compact" || v === "dense" ? v : "normal";
    } catch {
      return "normal";
    }
  });
  const update = (v: Density) => {
    set(v);
    try {
      localStorage.setItem(DENSITY_KEY, v);
    } catch {
      /* not remembered; still applied */
    }
  };
  return [d, update];
}

function Shell({ onSignOut }: { onSignOut: () => void }) {
  const loc = useLocation();
  const [drawer, setDrawer] = useState(false);
  const [density, setDensity] = useDensity();
  useNavMemory();

  // A drawer left open over the page it just navigated to is in the way.
  useEffect(() => setDrawer(false), [loc.pathname]);

  // Escape closes it, like every other overlay here. On a phone the drawer
  // covers the page, and a keyboard user has no veil to click.
  useEffect(() => {
    if (!drawer) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDrawer(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer]);

  return (
    <div className={`shell density-${density} ${drawer ? "drawer-open" : ""}`}>
      <nav className="sidenav" aria-label="Main">
        <div className="brand">
          <span className="brand-mark">◤</span>
          <span>
            RayTrack
            <em>command</em>
          </span>
          <button
            className="drawer-close"
            onClick={() => setDrawer(false)}
            aria-label="Close menu"
          >
            ✕
          </button>
        </div>
        {sidebarGroups().map((g) => (
          <div className="nav-group" key={g.title}>
            <div className="nav-title">{g.title}</div>
            {g.pages.map((p) => (
              <NavLink
                key={p.path}
                to={`/admin/${p.path}`}
                end={p.path === ""}
                className={({ isActive }) => (isActive ? "active" : "")}
              >
                <i>{p.icon}</i>
                {p.title}
              </NavLink>
            ))}
          </div>
        ))}
        <div className="nav-foot">
          <label className="density" title="Row spacing across every table">
            <span>Density</span>
            <select
              value={density}
              onChange={(e) => setDensity(e.target.value as Density)}
            >
              <option value="compact">compact</option>
              <option value="normal">normal</option>
              <option value="dense">dense</option>
            </select>
          </label>
          <button className="signout" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </nav>
      <div className="drawer-veil" onClick={() => setDrawer(false)} />

      <div className="frame">
        <header className="topbar">
          <button
            className="hamburger"
            onClick={() => setDrawer(true)}
            aria-label="Open menu"
          >
            ☰
          </button>
          <SearchBox />
          <button
            className="palette-hint"
            onClick={() => window.dispatchEvent(new Event("raytrack:palette"))}
            title="Jump to a page or find anything (Ctrl/Cmd+K)"
          >
            <kbd>Ctrl</kbd>
            <kbd>K</kbd>
          </button>
          <StatusBar />
          <EventCentre />
        </header>
        <Breadcrumbs />
        <main>
          <ErrorBoundary resetKey={loc.pathname}>
            <Outlet />
          </ErrorBoundary>
        </main>
      </div>
      <CommandPalette />
      {/* One drawer for the whole app: any page opens any kind with
          `?peek=kind:chain:id`, and Back closes it. */}
      <QuickView />
    </div>
  );
}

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
      <Shell
        onSignOut={() => {
          setToken("");
          set("");
        }}
      />
    </RefreshProvider>
  );
}
