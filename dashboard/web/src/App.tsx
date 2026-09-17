// The shell: navigation, the top bar, breadcrumbs and Back, and the token gate.
//
// The gate is a convenience, not the security boundary. The server refuses an
// unauthenticated request whatever this component does -- a browser check is
// a nicety for whoever is typing, and treating it as protection is how an
// admin surface ends up open to anyone who can open dev tools.
//
// One application rather than a row of pages: every route renders inside the
// same frame, with the same status, the same search (Ctrl/Cmd+K), the same
// breadcrumb trail and Back button, and an error boundary around the page
// alone -- so a panel that throws takes down its page, never the terminal.

import { useEffect, useRef, useState } from "react";
import { Link, Outlet, useLocation } from "react-router-dom";
import { getToken, setToken } from "./lib/api";
import { Icon, RayMark } from "./lib/icons";
import { isActive, linkOf, sidebarGroups } from "./lib/nav";
import { RefreshProvider } from "./lib/refresh";
import PageNav, { useNavMemory } from "./components/Breadcrumbs";
import CommandPalette from "./components/CommandPalette";
import QuickView from "./components/QuickView";
import ErrorBoundary from "./components/ErrorBoundary";
import EventCentre from "./components/EventCentre";
import SearchBox from "./components/SearchBox";
import StatusBar from "./components/StatusBar";

type Density = "compact" | "normal" | "dense";
const DENSITY_KEY = "raytrack.density";
const COLLAPSED_KEY = "raytrack.nav.collapsed";

function useStored<T extends string>(key: string, fallback: T,
                                     allowed: readonly T[]): [T, (v: T) => void] {
  const [v, set] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(key) as T | null;
      return raw && allowed.includes(raw) ? raw : fallback;
    } catch {
      return fallback;
    }
  });
  const update = (next: T) => {
    set(next);
    try {
      localStorage.setItem(key, next);
    } catch {
      /* not remembered; still applied */
    }
  };
  return [v, update];
}

/** Sign out and row density, behind one button rather than in the sidebar foot. */
function AdminMenu({ density, setDensity, onSignOut }: {
  density: Density; setDensity: (d: Density) => void; onSignOut: () => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", close);
    window.addEventListener("keydown", esc);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("keydown", esc);
    };
  }, [open]);
  return (
    <div className="admin-menu" ref={ref}>
      <button className="avatar" onClick={() => setOpen((o) => !o)}
              aria-haspopup="menu" aria-expanded={open} title="Admin">
        <span>A</span>
      </button>
      {open && (
        <div className="admin-drop" role="menu">
          <div className="admin-who">
            <b>Admin</b>
            <span className="muted small">token held for this tab only</span>
          </div>
          <label className="density" title="Row spacing across every table">
            <span>Row density</span>
            <select value={density}
                    onChange={(e) => setDensity(e.target.value as Density)}>
              <option value="compact">compact</option>
              <option value="normal">normal</option>
              <option value="dense">dense</option>
            </select>
          </label>
          <Link to="/admin/health" role="menuitem" onClick={() => setOpen(false)}>
            <Icon name="heart" size={14} /> System health
          </Link>
          <Link to="/admin/api" role="menuitem" onClick={() => setOpen(false)}>
            <Icon name="plug" size={14} /> API usage
          </Link>
          <button className="signout" role="menuitem" onClick={onSignOut}>
            <Icon name="logout" size={14} /> Sign out
          </button>
        </div>
      )}
    </div>
  );
}

function Shell({ onSignOut }: { onSignOut: () => void }) {
  const loc = useLocation();
  const [drawer, setDrawer] = useState(false);
  const [density, setDensity] = useStored<Density>(
    DENSITY_KEY, "normal", ["compact", "normal", "dense"]);
  const [collapsed, setCollapsed] = useStored<"0" | "1">(COLLAPSED_KEY, "0", ["0", "1"]);
  useNavMemory();

  // A drawer left open over the page it just navigated to is in the way.
  useEffect(() => setDrawer(false), [loc.pathname, loc.search]);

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

  const narrow = collapsed === "1";

  return (
    <div className={`shell density-${density} ${narrow ? "nav-collapsed" : ""} ${drawer ? "drawer-open" : ""}`}>
      <nav className="sidenav" aria-label="Main">
        <div className="brand-row">
          {/* Part 3: the mark is the way home, from anywhere, without a
              reload -- a router Link, not an <a href>. */}
          <Link to="/admin/" className="brand" aria-label="RayTrack Command Centre"
                title="RayTrack Command Centre">
            <RayMark />
            <span className="brand-text">
              RayTrack
              <em>intelligence terminal</em>
            </span>
          </Link>
          <button className="drawer-close icon-btn" onClick={() => setDrawer(false)}
                  aria-label="Close menu">
            <Icon name="close" />
          </button>
        </div>
        <div className="nav-scroll">
          {sidebarGroups().map((g) => (
            <div className="nav-group" key={g.title}>
              <div className="nav-title">{g.title}</div>
              {g.pages.map((p) => {
                const on = isActive(p, loc.pathname, loc.search);
                return (
                  <Link key={p.path} to={linkOf(p)} className={on ? "active" : ""}
                        aria-current={on ? "page" : undefined}
                        title={narrow ? p.title : undefined}>
                    <Icon name={p.icon} size={17} />
                    <span className="nav-label">{p.title}</span>
                  </Link>
                );
              })}
            </div>
          ))}
        </div>
        <div className="nav-foot">
          <button className="collapse-btn icon-btn"
                  onClick={() => setCollapsed(narrow ? "0" : "1")}
                  aria-label={narrow ? "Expand sidebar" : "Collapse sidebar"}
                  title={narrow ? "Expand sidebar" : "Collapse sidebar"}>
            <Icon name={narrow ? "expand" : "collapse"} />
            <span className="nav-label">Collapse</span>
          </button>
        </div>
      </nav>
      <div className="drawer-veil" onClick={() => setDrawer(false)} />

      <div className="frame">
        <header className="topbar">
          <button className="hamburger icon-btn" onClick={() => setDrawer(true)}
                  aria-label="Open menu">
            <Icon name="menu" />
          </button>
          <Link to="/admin/" className="topbar-brand" aria-label="RayTrack Command Centre">
            <RayMark size={24} />
          </Link>
          <SearchBox />
          <StatusBar />
          <EventCentre />
          <AdminMenu density={density} setDensity={setDensity} onSignOut={onSignOut} />
        </header>
        <main>
          <PageNav />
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
        <div className="gate-card">
          <div className="gate-brand">
            <RayMark size={40} />
            <div>
              <h1>RayTrack</h1>
              <span className="muted">Command Centre</span>
            </div>
          </div>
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
            <button type="submit" className="primary">Open</button>
          </form>
        </div>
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
