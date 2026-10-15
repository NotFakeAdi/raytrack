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

/** The shortest a press's place is held: the write, its render and the
 *  effects after it (the focus that caused owner report B ran one frame
 *  after the write), and the read those effects start. */
export const HOLD_MS = 800;
/** The longest a hold waits for the read a press started (`busy`). The
 *  hold lets go as soon as that read has landed and drawn (`SETTLE_MS`);
 *  this only bounds a read that never answers. A fixed 800ms let go
 *  BEFORE a slow read landed (the review, SJ-2: with 1.5s of latency,
 *  Excluded -> Notable drew Top candidates back above the pressed Notable
 *  and threw it 639px down, off the screen; production's /health alone
 *  answers in 0.5-0.86s, and the wallets read is heavier). Bounded, because
 *  not every browser is known to send an event for a drag on the page's
 *  own scrollbar (Chrome sends a pointerdown, measured), and only a read
 *  still in flight is held past the floor. */
export const HOLD_CAP_MS = 8000;
// The frames a landed read's render takes before the hold lets go.
const SETTLE_MS = 250;
// Any of these is the person moving the page: the hold lets go at once.
const USER_MOVES = ["wheel", "touchstart", "keydown", "pointerdown"] as const;
let releaseHold: (() => void) | null = null;

/**
 * Keep `anchor` where it is ON SCREEN through a URL write and whatever
 * follows it, for `ms`: a filter, a tab or a sort changes what a list
 * shows, never where the page is.
 *
 * The owner, 2026-10-15, on Discovery: "whenever I click on any category it
 * auto scrolls me to the top position where I have to put ca to scan. I
 * have to scroll down every time". The cause was one effect keyed on the
 * whole query string (it focused the contract box on every write); this is
 * the guard behind that fix, so the NEXT effect, remount or collapse a URL
 * write sets off cannot throw the person to the top either. Each frame,
 * if the anchor drifted, the window scrolls by the drift -- so content
 * above it changing height keeps the pressed control under the pointer --
 * and the person's own wheel, touch, key or click ends it. A detached
 * anchor ends it too: the control is gone, there is nothing to hold.
 *
 * `busy`: whether a read the press set off is still in flight. The hold
 * lasts `HOLD_MS` at least, then until `busy()` has been false for
 * `SETTLE_MS` -- the rows that land re-draw what sits above the pressed
 * control -- and never past `HOLD_CAP_MS`.
 */
export function holdScroll(anchor: Element | null | undefined, busy?: () => boolean): void {
  releaseHold?.();
  if (!anchor || typeof window === "undefined") return;
  const top0 = anchor.getBoundingClientRect().top;
  const t0 = performance.now();
  let quietSince = t0;
  let raf = 0;
  const stop = () => {
    cancelAnimationFrame(raf);
    window.clearTimeout(cap);
    for (const ev of USER_MOVES) window.removeEventListener(ev, stop, true);
    if (releaseHold === stop) releaseHold = null;
  };
  const step = () => {
    if (!anchor.isConnected) return stop();
    const drift = anchor.getBoundingClientRect().top - top0;
    // "instant": a smooth scroll-behavior would glide, and the next frame
    // would add the same drift again on top of a glide still under way.
    if (Math.abs(drift) > 1) window.scrollBy({ top: drift, behavior: "instant" as ScrollBehavior });
    const now = performance.now();
    if (busy?.()) quietSince = now;
    if (now - t0 >= HOLD_MS && now - quietSince >= SETTLE_MS) return stop();
    raf = requestAnimationFrame(step);
  };
  for (const ev of USER_MOVES) window.addEventListener(ev, stop, { capture: true, passive: true });
  // A hidden tab draws no frames: the clock still lets go.
  const cap = window.setTimeout(stop, HOLD_CAP_MS);
  raf = requestAnimationFrame(step);
  releaseHold = stop;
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
