// Page state that belongs in the address bar.
//
// A tab, a chain filter, a sort, a page number: if refreshing the browser loses
// it, the operator has to rebuild their view, and a link pasted to someone else
// opens a different screen from the one being described. Held in the query
// string instead, it survives refresh, copies with the URL, and moves with the
// browser's back and forward buttons.
//
// Written with `replace`, not `push`: flicking between three tabs should not
// leave three entries for the browser's back button to walk through.

import { useCallback } from "react";
import { useSearchParams } from "react-router-dom";

// Keys that change what is SHOWN about the same rows, not which rows. Opening
// a quick view (`peek`) on row 140 must not throw the list back to row 1.
const KEEPS_PAGE = new Set(["page", "offset", "peek", "view", "horizon"]);

export function useUrlState<T extends string>(
  key: string,
  fallback: T,
  allowed?: readonly T[],
  /** Extra keys this write also clears -- a pager that is NOT spelled
   *  `offset` or `page`.
   *
   *  Several lists share one URL, so their pagers need distinct keys
   *  (`doff`, `coff`, `toff`), and the automatic clearing below only knows
   *  the two canonical spellings. The components worked around that with
   *  `set: (by) => { setOffset(0); setOrder(by); }` -- TWO same-tick writes,
   *  and the second computes from the params of the last render, so the
   *  offset reset was dropped every time. Changing the sort left you on
   *  page 4 of a different ordering.
   *
   *  One write, naming what it invalidates, is the fix the project already
   *  reached for twice; this is the version that works for a pager with its
   *  own key. */
  clears?: readonly string[],
): [T, (v: T) => void] {
  const [params, setParams] = useSearchParams();
  const raw = params.get(key);
  const value =
    raw !== null && (!allowed || (allowed as readonly string[]).includes(raw))
      ? (raw as T)
      : fallback;

  const set = useCallback(
    (v: T) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (v === fallback || v === "") next.delete(key);
          else next.set(key, v);
          // A new filter invalidates the page number that was valid for the
          // old one; carrying it would open on an empty page 4. Both
          // spellings: the lists with a server total page by `offset`, and
          // this deleted only `page` -- so switching SOLANA → BNB on row 101
          // asked BNB for row 101 and showed an empty table.
          if (!KEEPS_PAGE.has(key)) {
            next.delete("page");
            next.delete("offset");
            for (const k of clears ?? []) next.delete(k);
          }
          return next;
        },
        { replace: true },
      );
    },
    // `clears` is spread so a fresh array literal at the call site does not
    // rebuild the callback on every render.
    [key, fallback, setParams, ...(clears ?? [])],
  );

  return [value, set];
}

/** Numeric variant, for page numbers and limits. */
export function useUrlNumber(
  key: string,
  fallback: number,
): [number, (v: number) => void] {
  const [params, setParams] = useSearchParams();
  const n = Number(params.get(key));
  const value = Number.isFinite(n) && params.get(key) !== null ? n : fallback;
  const set = useCallback(
    (v: number) => {
      setParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (v === fallback) next.delete(key);
          else next.set(key, String(v));
          return next;
        },
        { replace: true },
      );
    },
    [key, fallback, setParams],
  );
  return [value, set];
}

/** Every active filter on the page, and a way to clear them all. */
export function useActiveFilters(keys: readonly string[]): {
  active: [string, string][];
  clearAll: () => void;
} {
  const [params, setParams] = useSearchParams();
  const active = keys
    .map((k) => [k, params.get(k)] as [string, string | null])
    .filter((kv): kv is [string, string] => !!kv[1]);
  const clearAll = useCallback(() => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        keys.forEach((k) => next.delete(k));
        next.delete("page");
        next.delete("offset");
        return next;
      },
      { replace: true },
    );
  }, [keys, setParams]);
  return { active, clearAll };
}

/**
 * An object of filters, each field mirrored in the query string when it
 * differs from its default. Booleans are stored as "1" / "0".
 *
 * Changing any filter also drops `offset` and `page`. That is deliberate AND
 * load-bearing: pages call `setOffset(0)` and then `setFilters(...)` in the
 * same tick, and two search-param updates in one tick both compute from the
 * same stale URL -- so the offset reset would be overwritten by the filter
 * update. Clearing it here makes the order irrelevant.
 */
export function useUrlFilters<T extends Record<string, string | boolean>>(
  defaults: T,
): [T, (next: T | ((old: T) => T)) => void] {
  const [params, setParams] = useSearchParams();
  const value = { ...defaults };
  for (const k of Object.keys(defaults) as (keyof T)[]) {
    const raw = params.get(String(k));
    if (raw === null) continue;
    const d = defaults[k];
    (value as Record<string, string | boolean>)[String(k)] =
      typeof d === "boolean" ? raw === "1" : raw;
  }
  const set = useCallback(
    (next: T | ((old: T) => T)) => {
      setParams(
        (prev) => {
          const cur = { ...defaults };
          for (const k of Object.keys(defaults)) {
            const raw = prev.get(k);
            if (raw === null) continue;
            (cur as Record<string, string | boolean>)[k] =
              typeof defaults[k] === "boolean" ? raw === "1" : raw;
          }
          const resolved =
            typeof next === "function" ? (next as (o: T) => T)(cur) : next;
          const out = new URLSearchParams(prev);
          for (const k of Object.keys(defaults)) {
            const v = resolved[k];
            if (v === defaults[k] || v === "") out.delete(k);
            else out.set(k, typeof v === "boolean" ? (v ? "1" : "0") : String(v));
          }
          out.delete("offset");
          out.delete("page");
          return out;
        },
        { replace: true },
      );
    },
    // `defaults` is a module constant at every call site.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [setParams],
  );
  return [value, set];
}
