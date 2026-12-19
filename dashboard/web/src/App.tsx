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

import { Suspense, useEffect, useRef, useState } from "react";
import { Link, Outlet, useLocation, useNavigate } from "react-router-dom";
import { api, checkToken, getToken, onUnauthorised, setToken,
         type TokenCheck } from "./lib/api";
import { Loading, setExplorers } from "./lib/ui";
import { Toaster } from "./lib/toast";

/** One row of `/chains`: what the bot links to for this chain. */
interface ExplorerRow {
  key: string; address_url?: string; tx_url?: string; token_url?: string;
}
import { Icon, RayMark } from "./lib/icons";
import { describe, isActive, linkOf, sidebarGroups } from "./lib/nav";
import { RefreshProvider } from "./lib/refresh";
import { usePresence } from "./lib/motion";
import PageNav, { useNavMemory } from "./components/Breadcrumbs";
import CommandPalette from "./components/CommandPalette";
import QuickView from "./components/QuickView";
import ErrorBoundary from "./components/ErrorBoundary";
import EventCentre from "./components/EventCentre";
import SearchBox from "./components/SearchBox";
import StatusBar from "./components/StatusBar";
import ThemeToggle from "./components/ThemeToggle";
import WorkspaceTabs from "./components/WorkspaceTabs";
import { beginNav } from "./lib/perf";
import { useTheme, type ThemePref } from "./lib/theme";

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

/** Sign out, row density and theme, behind one button rather than in the sidebar foot. */
function AdminMenu({ density, setDensity, onSignOut }: {
  density: Density; setDensity: (d: Density) => void; onSignOut: () => void;
}) {
  const [open, setOpen] = useState(false);
  // It leaves the way it came (the review, 2026-10-15, L4).
  const drop = usePresence(open);
  const { pref, setPref } = useTheme();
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
      {drop.mounted && (
        <div className="admin-drop" role="menu" data-closing={drop.closing || undefined}>
          <div className="admin-who">
            <b>Admin</b>
            <span className="muted small">token held for this tab only</span>
          </div>
          <label className="density" title="Row spacing across every table">
            <span>Row density</span>
            <select value={density}
                    onChange={(e) => setDensity(e.target.value as Density)}>
              {/* Loosest first. The stored values are unchanged; the old
                  labels listed "compact, normal, dense" though normal is
                  the loosest, and shared their words with the Wallets
                  page's column view. */}
              <option value="normal">Comfortable</option>
              <option value="compact">Compact</option>
              <option value="dense">Dense</option>
            </select>
          </label>
          {/* The only way back to "follow the system" from the top bar
              (the toggle flips light and dark). */}
          <label className="density" title="Light, dark, or whatever this device uses">
            <span>Theme</span>
            <select value={pref} aria-label="Theme"
                    onChange={(e) => setPref(e.target.value as ThemePref)}>
              <option value="system">System</option>
              <option value="light">Light</option>
              <option value="dark">Dark</option>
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

  // §46: what the click actually cost.
  //
  // Opened during RENDER, not in an effect. React runs a child's effects
  // BEFORE its parent's, so a `useEffect` here fired after the page's own
  // `useLive` calls had already subscribed and dispatched -- the request
  // counters were read too late and every navigation was attributed zero
  // requests while the tab was plainly making them. The shell renders
  // before any of its children, so this is the last moment that is still
  // "before the click did anything".
  const navRef = useRef<{ path: string; painted: () => void } | null>(null);
  if (navRef.current?.path !== loc.pathname) {
    navRef.current = { path: loc.pathname, painted: beginNav(loc.pathname) };
  }
  useEffect(() => {
    const done = navRef.current?.painted;
    if (!done) return;
    const raf = requestAnimationFrame(() => requestAnimationFrame(done));
    return () => cancelAnimationFrame(raf);
  }, [loc.pathname]);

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
              <em>Intelligence terminal</em>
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
                    <Icon name={p.icon} size={18} />
                    <span className="nav-label">{p.title}</span>
                  </Link>
                );
              })}
            </div>
          ))}
        </div>
        <div className="nav-foot">
          <StatusBar place="side" />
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
          <button className="hamburger icon-btn round" onClick={() => setDrawer(true)}
                  aria-label="Open menu">
            <Icon name="menu" />
          </button>
          <Link to="/admin/" className="topbar-brand" aria-label="RayTrack Command Centre">
            <RayMark size={24} />
          </Link>
          <TopPlace />
          <SearchBox />
          <StatusBar />
          <EventCentre />
          <ThemeToggle />
          <AdminMenu density={density} setDensity={setDensity} onSignOut={onSignOut} />
        </header>
        <main>
          <PageNav />
          {/* Part 3: the tab strip for whichever workspace this page is in,
              rendered HERE so that no page component has to know it is in
              one. Nothing when the page stands alone. */}
          {!/^\/admin\/(tokens|health)\/?$/.test(loc.pathname) && <WorkspaceTabs />}
          <ErrorBoundary resetKey={loc.pathname}>
            {/* §55: every page but the Command Centre is its own chunk
                (React.lazy in main.tsx), so the first paint stops paying
                for forty pages. While one arrives the shaped skeleton
                stands in; the boundary sits OUTSIDE the keyed wrapper so
                the entrance below plays once, on the page itself, not on
                the placeholder. */}
            <Suspense fallback={<Loading rows={6} />}>
            {/* §37: ONE page transition, keyed by the PATH. A new page
                fades up over ~180ms (opacity and transform only, so it is
                composited and costs no layout). The search string is not
                in the key: a tab, a filter or a quick view is the same
                page changing its content, and replaying the entrance for
                every chip pressed would read as the page reloading. The
                keyframes declare no fill, so once they finish nothing is
                left transformed -- a transform would make this wrapper the
                containing block for every `position: fixed` inside it. */}
            <div className="route-view" key={loc.pathname}>
              <Outlet />
            </div>
            </Suspense>
          </ErrorBoundary>
        </main>
      </div>
      <CommandPalette />
      {/* One drawer for the whole app: any page opens any kind with
          `?peek=kind:chain:id`, and Back closes it. */}
      <QuickView />
      {/* One live region for every action's result (lib/toast.tsx). */}
      <Toaster />
    </div>
  );
}

// What the gate says for each answer from /auth/check. `invalid` reads
// differently for a token just typed and one this tab already held: the first
// is a typo, the second is a token the server no longer accepts.
const TYPED: Record<Exclude<TokenCheck, "ok">, string> = {
  invalid: "Invalid admin token.",
  unconfigured: "The dashboard is not configured on the server: " +
    "ADMIN_API_TOKEN is not set on the web service.",
  unreachable: "Could not reach the server to check the token. Try again.",
};
const STORED: Record<Exclude<TokenCheck, "ok">, string> = {
  ...TYPED,
  invalid: "Session expired or invalid admin token.",
};

type Gate =
  | { state: "checking" }
  | { state: "out"; message?: string }
  | { state: "in" };

// THE LANDING PAGE (owner, 2026-10-21: "I dont think the website will look
// lively"): a login at the index lands on the Pulse, the live feed; so does
// the FIRST open of a tab that already holds a token. A reload of the
// Command Centre stays on it (the flag is per tab), and any deeper link --
// a path, a quick view -- is left exactly where it pointed. The Command
// Centre itself is unchanged and one click away (the mark, the sidebar).
const LANDED_KEY = "raytrack.landed";
const PULSE = "/admin/pulse";

function landOnPulse(pathname: string, search: string, typed: boolean): boolean {
  if (!/^\/admin\/?$/.test(pathname) || search) return false;
  try {
    const before = sessionStorage.getItem(LANDED_KEY) === "1";
    sessionStorage.setItem(LANDED_KEY, "1");
    return typed || !before;
  } catch {
    return typed;
  }
}

export default function App() {
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const typedIn = useRef(false);
  // The dashboard mounts ONLY after the server has said yes (`in`). It used
  // to mount on whatever was typed and let every panel fail with 401 on its
  // own; a wrong or rotated token now stops at the gate with one message.
  const [gate, setGate] = useState<Gate>(() =>
    getToken() ? { state: "checking" } : { state: "out" });
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);

  // A token this tab already holds (a reload, a server restart, a token
  // rotated in Railway since) is checked before anything mounts.
  useEffect(() => {
    if (gate.state !== "checking") return;
    let live = true;
    checkToken(getToken()).then((r) => {
      if (!live) return;
      if (r === "ok") {
        setGate({ state: "in" });
        // THE EXPLORER LINKS, from the registry the bot itself uses.
        // `lib/ui.tsx` kept its own table and it disagreed with
        // `audit/chains.py` on three chains and had no Robinhood row at
        // all. Fetched once, here, because `explorer()` is called from
        // render paths that cannot await; until it lands the old table is
        // the fallback, so no link ever vanishes.
        void api.get<{ chains: ExplorerRow[] }>("/chains")
          .then((d) => setExplorers(d.chains))
          .catch(() => undefined);
        return;
      }
      if (r === "invalid") setToken("");
      setGate({ state: "out", message: STORED[r] });
    });
    return () => { live = false; };
  }, [gate.state]);

  // Any 401 later -- the token rotated mid-session -- unmounts the dashboard
  // and returns here once, instead of leaving it half-mounted with a 401 in
  // every panel. `lib/api.ts` has already dropped the token.
  useEffect(() => onUnauthorised(() => setGate({
    state: "out", message: STORED.invalid,
  })), []);

  // Once the gate opens: the landing page (`landOnPulse` above). Read at
  // the moment it opens, never again -- a later visit to the index is the
  // Command Centre, as asked.
  useEffect(() => {
    if (gate.state !== "in") return;
    const typed = typedIn.current;
    typedIn.current = false;
    if (landOnPulse(pathname, search, typed)) navigate(PULSE, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [gate.state]);

  if (gate.state !== "in") {
    const stored = !!getToken();
    return (
      <main className="gate">
        {/* The reference's hero (the monid pass, 2026-10-28): what the
            product is for, in the objective's words, above the token. */}
        <div className="gate-hero">
          <span className="ph-over">RayTrack · Admin</span>
          <p className="gate-title">Follow the <em>wallets</em><br />that keep winning.</p>
        </div>
        <div className="gate-card">
          <div className="gate-brand">
            <RayMark size={40} />
            <div>
              <h1>RayTrack</h1>
              <span className="muted">Command Centre</span>
            </div>
          </div>
          {gate.state === "checking" ? (
            <p className="muted" role="status">Checking the admin token…</p>
          ) : (
            <>
              <p>
                Paste the admin token. It is checked with the server before the
                dashboard opens, held for this tab only, and sent as a bearer
                header on every request.
              </p>
              {gate.message && (
                <p className="bad" role="alert">{gate.message}</p>
              )}
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  const candidate = draft.trim();
                  if (!candidate || busy) return;
                  setBusy(true);
                  const r = await checkToken(candidate);
                  setBusy(false);
                  if (r === "ok") {
                    setToken(candidate);
                    setDraft("");
                    typedIn.current = true;
                    setGate({ state: "in" });
                  } else {
                    setGate({ state: "out", message: TYPED[r] });
                  }
                }}
              >
                <input
                  type="password"
                  value={draft}
                  autoFocus
                  placeholder="ADMIN_API_TOKEN"
                  onChange={(e) => setDraft(e.target.value)}
                />
                <button type="submit" className="primary" disabled={busy}>
                  {busy ? "Checking…" : "Open"}
                </button>
              </form>
              {stored && (
                <button className="ghost small"
                        onClick={() => setGate({ state: "checking" })}>
                  Retry the stored token
                </button>
              )}
            </>
          )}
        </div>
      </main>
    );
  }

  return (
    <RefreshProvider>
      <Shell
        onSignOut={() => {
          setToken("");
          setGate({ state: "out" });
        }}
      />
    </RefreshProvider>
  );
}

/** WHERE YOU ARE, in the top bar (owner, 2026-10-25: "no good orientation
 *  of pages"): the sidebar section over the page's name, or the kind of
 *  detail open ("Wallet", "Token"). Keyed by the path, so a new page's name
 *  slides in; decoration for sight (the page's own h1 is the heading). */
function TopPlace() {
  const { pathname, search } = useLocation();
  const place = describe(pathname, search);
  if (!place.page) return null;
  const name = place.detail ? place.detailKind ?? place.page.title : place.page.title;
  return (
    <div className="tb-place" aria-hidden="true">
      <span>{place.detail ? place.page.title : place.page.group}</span>
      <b key={pathname}>{name}</b>
    </div>
  );
}
