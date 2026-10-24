// Where am I, and how do I get back to where I was.
//
// The browser's back button was the only way out of a detail page, and it
// cannot be relied on: a link opened in a new tab has no history, and a detail
// reached from a search result goes "back" to whatever was open before search.
//
// Back here goes to the place the operator actually came from, WITH its
// filters: an in-app navigation stack for this browser tab, plus the last URL
// of every list page -- tab, chain, sort, page -- so "← Back to Wallets"
// reopens the filtered list rather than a fresh one.
//
// Part 5 made Back a real button above the page title rather than a link
// inside the breadcrumb strip, where it read as one more crumb. The trail
// (Part 6) is separate and starts at Home, so the two answer different
// questions: "take me back" and "where is this".
//
// The stack is computed by one pure function in both the render and the
// effect. Reading "the previous location" during render, before the effect has
// recorded the current one, is off by one; and a single "previous" slot
// ping-pongs between two detail pages (A → B, back to A, "back" to B again).

import { useEffect, useSyncExternalStore } from "react";
import { Link, useLocation } from "react-router-dom";
import { Icon } from "../lib/icons";
import { PAGES, describe, type Place } from "../lib/nav";

const LIST_KEY = "raytrack.nav.lists";
const STACK_KEY = "raytrack.nav.stack";
const STACK_MAX = 30;

function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = sessionStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

function writeJson(key: string, value: unknown) {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode: Back still works, it just forgets filters */
  }
}

const pathOf = (u: string | undefined) => (u ?? "").split("?")[0];

/**
 * Arriving at `here`: a repeat, a step back, or a step forward.
 *
 * Compared by PATH. A tab, a filter or a quick view changes only the query
 * string, and each of those used to push a step -- so Back on a token page
 * whose tabs had been clicked went to the same token on another tab, five
 * times, before it reached the list. A query change now replaces the top of
 * the stack, which also keeps the list's newest filters as the Back target.
 */
export function advance(stack: string[], here: string): string[] {
  const top = stack[stack.length - 1];
  if (top === here) return stack;
  if (pathOf(top) === pathOf(here)) return [...stack.slice(0, -1), here];
  if (pathOf(stack[stack.length - 2]) === pathOf(here)) {
    return [...stack.slice(0, -2), here];
  }
  return [...stack, here].slice(-STACK_MAX);
}

// A list is remembered per page AND per tab, so Back from a detail lands
// on the tab it was opened from, not on whichever tab was last visited.
const listKey = (path: string, tab?: string | null) => (tab ? `${path}?${tab}` : path);

/** Remember the navigation stack and every list page's last URL. */
export function useNavMemory() {
  const loc = useLocation();
  useEffect(() => {
    const here = loc.pathname + loc.search;
    writeJson(STACK_KEY, advance(readJson<string[]>(STACK_KEY, []), here));
    const place = describe(loc.pathname, loc.search);
    if (place.page && !place.detail) {
      const lists = readJson<Record<string, string>>(LIST_KEY, {});
      lists[place.page.path] = here;
      const tab = new URLSearchParams(loc.search).get("tab");
      if (tab) lists[listKey(place.page.path, tab)] = here;
      writeJson(LIST_KEY, lists);
    }
  }, [loc.pathname, loc.search]);
}

/**
 * The place the operator was before this one, if this tab knows.
 *
 * Exported for investigation context: a wallet opened from an alert page is
 * being asked a different question from the same wallet opened from the
 * dormant list, and the link is not always the one that says so — a command
 * palette result, a browser Back and a pasted URL all arrive without one.
 * Best effort by design: the answer is only ever used to LABEL a context that
 * the server then resolves against the record.
 */
export function previousPath(here: string): string | undefined {
  const stack = advance(readJson<string[]>(STACK_KEY, []), here);
  return stack.length >= 2 ? stack[stack.length - 2] : undefined;
}

export function listUrl(path: string, tab?: string | null): string {
  const lists = readJson<Record<string, string>>(LIST_KEY, {});
  if (tab) return lists[listKey(path, tab)] ?? `/admin/${path}?tab=${tab}`;
  return lists[path] ?? `/admin/${path}`;
}

// ---------------------------------------------------------- crumb names ----
//
// A detail page knows its own name (a ticker, a wallet's label) only
// after it has loaded. It publishes it here, keyed by path, so the trail
// reads "Token ZCAT" instead of an address, without the shell fetching the
// entity a second time.

const names = new Map<string, string>();
const listeners = new Set<() => void>();
let version = 0;

export function useCrumbName(path: string, name: string | null | undefined) {
  useEffect(() => {
    if (!name) return;
    if (names.get(path) === name) return;
    names.set(path, name);
    version += 1;
    listeners.forEach((l) => l());
  }, [path, name]);
}

function useNames(): number {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => version,
  );
}

function tabEntryTitle(place: Place): string | null {
  const tab = place.viaTab;
  if (!tab || !place.page) return null;
  return PAGES.find((p) => p.tabOf?.path === place.page!.path && p.tabOf.tab === tab)
    ?.title ?? place.page.tabs?.[tab] ?? null;
}

/** The label a Back button should carry for a remembered place. */
function backLabel(prev: Place): string {
  if (prev.detail) return prev.detail;
  if (!prev.page) return "previous page";
  if (prev.tab) {
    const entry = PAGES.find((p) => p.tabOf?.path === prev.page!.path &&
      prev.page!.tabs?.[p.tabOf.tab] === prev.tab);
    return entry ? entry.title : `${prev.page.title} · ${prev.tab}`;
  }
  return prev.page.title;
}

export default function PageNav() {
  const loc = useLocation();
  useNames();
  const here = loc.pathname + loc.search;
  const place = describe(loc.pathname, loc.search);
  if (!place.page) return null;
  // A trail is for a DETAIL page, where Back and the way up matter. On a
  // list page "Home / Wallets" repeated the sidebar's lit row, the
  // workspace tabs and the page's own title -- three names for one place
  // above the content (owner, 2026-10-24: "a clear visual hierarchy").
  if (!place.detail) return null;

  const parent = place.page;
  const stack = advance(readJson<string[]>(STACK_KEY, []), here);
  const prev = stack.length >= 2 ? stack[stack.length - 2] : null;

  let backTo: string | null = null;
  let label = "";
  if (place.detail) {
    const [p, q = ""] = (prev ?? "").split("?");
    const prevPlace = prev ? describe(p, q) : null;
    if (prevPlace?.page) {
      backTo = prev;
      // A detail the operator came from is named the way its own trail
      // named it ("Token ZCAT"), not by its key.
      label = prevPlace.detail && names.get(p)
        ? `${prevPlace.detailKind} ${names.get(p)}`
        : backLabel(prevPlace);
    } else if (place.viaTab) {
      backTo = listUrl(parent.path, place.viaTab);
      label = tabEntryTitle(place) ?? parent.title;
    } else {
      backTo = listUrl(parent.path);
      label = parent.title;
    }
  }

  const named = names.get(loc.pathname);
  const viaTitle = tabEntryTitle(place);

  return (
    <div className={`page-nav ${place.detail ? "is-detail" : ""}`}>
      <nav aria-label="Breadcrumb" className="trail">
        <Link to="/admin/" className="crumb-home">
          <Icon name="home" size={13} /> Home
        </Link>
        <span className="sep">/</span>
        {place.detail || place.tab ? (
          <Link to={place.detail ? listUrl(parent.path) : `/admin/${parent.path}`}>
            {parent.title}
          </Link>
        ) : (
          <span className="here">{parent.title}</span>
        )}
        {place.tab && (
          <>
            <span className="sep">/</span>
            <span className="here">{place.tab}</span>
          </>
        )}
        {place.detail && viaTitle && place.viaTab && (
          <>
            <span className="sep">/</span>
            <Link to={listUrl(parent.path, place.viaTab)}>{viaTitle}</Link>
          </>
        )}
        {place.detail && !place.viaTab && (
          <>
            <span className="sep">/</span>
            <span className="crumb-kind">{place.detailKind}</span>
          </>
        )}
        {place.detail && (
          <>
            <span className="sep">/</span>
            <span className="here mono" title={place.detailId ?? undefined}>
              {named ?? place.detailId}
            </span>
          </>
        )}
      </nav>
      {backTo && (
        <Link className="back-btn" to={backTo}>
          <Icon name="back" size={15} />
          <span>Back to {label}</span>
        </Link>
      )}
    </div>
  );
}
