// What the operator keeps: saved views, pinned entities, recently visited.
//
// §29, §30. All three are the same shape underneath — a short list, in the
// browser, that survives a reload — so they share one store rather than three
// that drift. The difference is only what a row points at.
//
// Why localStorage and not the server: none of this is intelligence. A saved
// filter set is a preference about a screen, and putting it in the database
// would mean a migration, an endpoint, an auth story and a sync bug, to
// remember that somebody likes looking at Solana deployments. The brief allows
// local persistence and that is the honest cost/benefit.
//
// Every accessor is wrapped. A private window, cleared site data, or a browser
// configured to block storage THROWS on access rather than returning empty —
// and a thrown preference must never take a page down with it.

import { useCallback, useEffect, useState } from "react";

const KEY = "raytrack.workspace.v1";
const MAX_RECENT = 12;
const MAX_PINNED = 40;
const MAX_VIEWS = 40;

export type EntityKind = "token" | "wallet" | "deployment" | "alert" | "launchpad";

export interface Entity {
  kind: EntityKind;
  /** Stable identity: the route this opens. */
  href: string;
  /** What to show in a list. */
  label: string;
  sub?: string;
  chain?: string;
  at: number;
}

export interface SavedView {
  id: string;
  name: string;
  /** The page this belongs to, so a view never offers itself on the wrong one. */
  page: string;
  /** Everything after the "?" — filters, tab, sort, columns, page. */
  search: string;
  at: number;
}

interface Store {
  recent: Entity[];
  pinned: Entity[];
  views: SavedView[];
}

const EMPTY: Store = { recent: [], pinned: [], views: [] };

function read(): Store {
  try {
    const raw = localStorage.getItem(KEY);
    const got = raw ? JSON.parse(raw) : null;
    if (!got || typeof got !== "object") return EMPTY;
    // Each list is validated on its own. A corrupt `views` must not cost the
    // operator their pins.
    return {
      recent: Array.isArray(got.recent) ? got.recent.slice(0, MAX_RECENT) : [],
      pinned: Array.isArray(got.pinned) ? got.pinned.slice(0, MAX_PINNED) : [],
      views: Array.isArray(got.views) ? got.views.slice(0, MAX_VIEWS) : [],
    };
  } catch {
    return EMPTY;
  }
}

function write(s: Store) {
  try {
    localStorage.setItem(KEY, JSON.stringify(s));
  } catch {
    /* still true for this session, just not the next one */
  }
}

// One in-memory copy, so two mounted components cannot hold different answers
// about the same list — the storage event only fires in OTHER tabs.
let current: Store = read();
const listeners = new Set<() => void>();

function commit(next: Store) {
  current = next;
  write(next);
  listeners.forEach((fn) => fn());
}

export function useWorkspace() {
  const [, bump] = useState(0);
  useEffect(() => {
    const fn = () => bump((n) => n + 1);
    listeners.add(fn);
    return () => {
      listeners.delete(fn);
    };
  }, []);

  const pinned = current.pinned;
  const recent = current.recent;
  const views = current.views;

  const isPinned = useCallback(
    (href: string) => current.pinned.some((p) => p.href === href),
    [],
  );

  const pin = useCallback((e: Omit<Entity, "at">) => {
    const next = current.pinned.filter((p) => p.href !== e.href);
    commit({
      ...current,
      pinned: [{ ...e, at: Date.now() }, ...next].slice(0, MAX_PINNED),
    });
  }, []);

  const unpin = useCallback((href: string) => {
    commit({ ...current, pinned: current.pinned.filter((p) => p.href !== href) });
  }, []);

  const togglePin = useCallback(
    (e: Omit<Entity, "at">) => (isPinned(e.href) ? unpin(e.href) : pin(e)),
    [isPinned, pin, unpin],
  );

  /** Called by a detail page when it knows what it is looking at. */
  const visit = useCallback((e: Omit<Entity, "at">) => {
    const head = current.recent[0];
    if (head && head.href === e.href) {
      // Same page, so it must not be pushed twice -- a page that re-renders on
      // every poll would otherwise fill the whole list with itself.
      //
      // But it IS updated in place, because the first call happens before the
      // payload lands: a token page knows its address immediately and its
      // ticker a moment later, and skipping outright left "SjR4Ah…df75" in the
      // list for a token the very next line of the page called TK0. The row is
      // rewritten only when something actually changed, so the common case
      // still commits nothing.
      if (head.label === e.label && head.sub === e.sub) return;
      const rest = current.recent.slice(1);
      commit({ ...current, recent: [{ ...e, at: head.at }, ...rest] });
      return;
    }
    const rest = current.recent.filter((r) => r.href !== e.href);
    commit({
      ...current,
      recent: [{ ...e, at: Date.now() }, ...rest].slice(0, MAX_RECENT),
    });
  }, []);

  const saveView = useCallback((name: string, page: string, search: string) => {
    const clean = name.trim().slice(0, 48);
    if (!clean) return;
    // Same name on the same page replaces, rather than growing a list of
    // near-identical entries nobody can tell apart.
    const rest = current.views.filter(
      (v) => !(v.page === page && v.name.toLowerCase() === clean.toLowerCase()),
    );
    commit({
      ...current,
      views: [
        { id: `${page}:${clean}:${Date.now()}`, name: clean, page, search,
          at: Date.now() },
        ...rest,
      ].slice(0, MAX_VIEWS),
    });
  }, []);

  const deleteView = useCallback((id: string) => {
    commit({ ...current, views: current.views.filter((v) => v.id !== id) });
  }, []);

  const viewsFor = useCallback(
    (page: string) => current.views.filter((v) => v.page === page),
    [],
  );

  const clearRecent = useCallback(() => {
    commit({ ...current, recent: [] });
  }, []);

  return {
    pinned, recent, views,
    isPinned, pin, unpin, togglePin, visit,
    saveView, deleteView, viewsFor, clearRecent,
  };
}

/**
 * Record that this page is looking at something.
 *
 * Takes the pieces rather than an object so a caller cannot accidentally pass
 * a new object literal every render and defeat the identity check inside.
 */
export function useVisit(
  kind: EntityKind,
  href: string | null,
  label: string | null,
  sub?: string,
  chain?: string,
) {
  const { visit } = useWorkspace();
  useEffect(() => {
    if (!href || !label) return;
    visit({ kind, href, label, sub, chain });
  }, [kind, href, label, sub, chain, visit]);
}
