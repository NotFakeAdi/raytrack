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

import { Link, useLocation } from "react-router-dom";
import {
  pageByPath, tabLabel, workspaceByKey, workspaceOf, workspaceTabs,
  type WorkspaceDef,
} from "../lib/nav";
import { useScrollFade } from "../lib/motion";

function Strip({ ws, current, label }: {
  ws: WorkspaceDef; current: string; label?: string;
}) {
  const tabs = workspaceTabs(ws);
  // The fade on the edge that has more is what says a strip scrolls; the
  // comment on `.ws-tabs` promised it and nothing drew it.
  const fade = useScrollFade<HTMLElement>();
  if (tabs.length < 2) return null;
  return (
    <nav className="ws-tabs" ref={fade} aria-label={label ?? `${ws.title} sections`}>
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
  return (
    <>
      {parent && <Strip ws={parent} current={rel} label={`${parent.title} sections`} />}
      <Strip ws={ws} current={rel} />
    </>
  );
}
