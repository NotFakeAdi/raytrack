// The strip that replaced thirty sidebar entries.
//
// Part 3. A workspace is a primary page plus the pages that belong with it,
// and this renders their tabs above whatever the router put in the outlet.
// It is rendered by the SHELL, not by a page: no page component knows it is
// in a workspace, no page had to be edited to join one, and a page that
// leaves a workspace does so by editing `nav.ts` and nothing else.
//
// Each tab is a real Link to a real route. This is deliberately NOT a
// `?tab=` control: those exist too, but they are
// one page switching its own content, and collapsing forty separate pages
// into query parameters would have meant rewriting all forty. A tab here
// navigates; a `?tab=` filters. Both end up in the URL, both are
// shareable, and the difference is visible in the address bar, which is
// where an operator checks what they are looking at.
//
// A nested workspace shows its parent's strip as a breadcrumb row above its
// own: Patterns lives inside the Engine, and without the parent row there
// was no way back to Signals from Archetypes except the browser's Back.

import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import {
  pageByPath, tabLabel, workspaceByKey, workspaceMore, workspaceOf,
  workspaceTabs, type WorkspaceDef,
} from "../lib/nav";
import { usePresence, useScrollFade, useSwap } from "../lib/motion";

function Strip({ ws, current, label }: {
  ws: WorkspaceDef; current: string; label?: string;
}) {
  const tabs = workspaceTabs(ws);
  // The fade on the edge that has more is what says a strip scrolls; the
  // comment on `.ws-tabs` promised it and nothing drew it.
  const fade = useScrollFade<HTMLElement>();
  // The underline glides to the tab just opened (the 2026-10-14 UX brief's
  // motion pass). No content fade here: a tab is a ROUTE, and the keyed
  // `.route-view` already brings the page in.
  const swap = useSwap<HTMLElement>(current, { fade: false });
  const ref = useCallback((el: HTMLElement | null) => {
    fade(el);
    swap(el);
  }, [fade, swap]);
  if (tabs.length < 2) return null;
  return (
    <nav className="ws-tabs" ref={ref} aria-label={label ?? `${ws.title} sections`}>
      {tabs.map((p) => {
        // A nested workspace's HOME page appears in the parent strip too
        // (Patterns is a tab of the Engine and the home of its own
        // workspace). It stays lit while the operator is anywhere inside
        // it, so the parent row keeps saying which branch they are on.
        const nested = workspaceOf(p.path);
        const inside = nested && nested.key !== ws.key &&
          nested.pages.includes(current);
        const on = p.path === current || Boolean(inside);
        return (
          <Link
            key={p.path}
            to={`/admin/${p.path}`}
            className={on ? "active" : ""}
            aria-current={on ? "page" : undefined}
          >
            {tabLabel(p)}
          </Link>
        );
      })}
    </nav>
  );
}

/**
 * The tabs for wherever the operator is, or nothing.
 *
 * `pathname` alone, never the search: a workspace is a set of routes, and a
 * filter in the query string must not change which strip is shown.
 */
export default function WorkspaceTabs() {
  const loc = useLocation();
  const rel = loc.pathname.replace(/^\/admin\/?/, "").replace(/\/$/, "");
  // Only an exact page gets a strip. A detail view (`wallets/sol/7xKX…`)
  // has breadcrumbs of its own and a Back button; stacking a tab row on top
  // of those was three navigations for one screen.
  if (!pageByPath(rel)) return null;
  const ws = workspaceOf(rel);
  if (!ws) return null;
  const parent = ws.parent ? workspaceByKey(ws.parent) : null;
  const more = workspaceMore(ws);
  return (
    <>
      {parent && <Strip ws={parent} current={rel} label={`${parent.title} sections`} />}
      {more.length ? (
        // THE MORE MENU IS A SIBLING OF THE STRIP, never inside it: the strip
        // scrolls (`overflow-x: auto`), and a menu opened inside a scrolling
        // box is clipped at its edge -- half a list, at 375 none of it.
        <div className="ws-bar">
          <Strip ws={ws} current={rel} />
          <More ws={ws} current={rel} />
        </div>
      ) : (
        <Strip ws={ws} current={rel} />
      )}
    </>
  );
}

/**
 * Section 35: the pages a workspace keeps one click further in.
 *
 * The Wallets strip is three tabs (the 2026-10-09 brief); the P&L
 * leaderboard and Candidates are real pages a person still needs, just
 * not the first thing to read. (A `hidden` page is in neither the strip
 * nor this menu -- only its route and the palette.) A native `<details>`, so it
 * opens from the keyboard with no focus trap to get wrong. It closes when
 * a page is chosen and whenever the route changes, and while one of its
 * pages is open it says which ("More · Operators") and is lit like a tab.
 *
 * It LEAVES the way it came (the review, 2026-10-15, L4): a native
 * `<details>` hides its menu the instant it closes, so the summary's press
 * is ours (`preventDefault`) and `open` stays set while `usePresence` plays
 * the exit (`data-closing`). The keyboard still opens it: Enter and Space
 * on a summary are a click.
 */
function More({ ws, current }: { ws: WorkspaceDef; current: string }) {
  const pages = workspaceMore(ws);
  const [open, setOpen] = useState(false);
  const menu = usePresence(open);
  const box = useRef<HTMLDetailsElement | null>(null);
  useEffect(() => setOpen(false), [current]);
  // A menu left open over the page after a click elsewhere, or that Escape
  // cannot close, is a menu that hides the table under it.
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  const lit = pages.find((p) => p.path === current);
  return (
    <details ref={box} className={lit ? "ws-more active" : "ws-more"} open={menu.mounted}
             onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}>
      <summary onClick={(e) => {
        e.preventDefault();
        setOpen((o) => !o);
      }}>More{lit ? ` · ${tabLabel(lit)}` : ""}</summary>
      <nav className="ws-more-menu" aria-label={`More ${ws.title} sections`}
           data-closing={menu.closing || undefined}>
        {pages.map((p) => (
          <Link key={p.path} to={`/admin/${p.path}`}
                className={p.path === current ? "active" : ""}
                aria-current={p.path === current ? "page" : undefined}
                onClick={() => setOpen(false)}>
            {tabLabel(p)}
          </Link>
        ))}
      </nav>
    </details>
  );
}
