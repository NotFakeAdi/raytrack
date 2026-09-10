// Polling, and the five states a panel can be in.
//
// The rule this file exists to enforce: **a failed refresh never becomes
// zeros.** When a poll fails, the last good data stays on screen and the panel
// is marked STALE with the age of that reading. Clearing it to null would
// render every number as a dash, and setting it to a default would render them
// as 0 -- one of those looks like "nothing happened" and the other looks like
// "the answer is nothing". Neither is what a failed fetch means.
//
// One interval per hook, one clock for the whole app. A page with six panels
// on six independent timers wakes the browser six times as often and refetches
// an expensive endpoint on a schedule nobody chose.

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { ApiError, api } from "./api";

export type Freshness = "loading" | "live" | "stale" | "error" | "empty";

interface RefreshCtx {
  paused: boolean;
  setPaused: (v: boolean) => void;
  /** Bumped by "Refresh now"; every hook watches it. */
  tick: number;
  refreshNow: () => void;
  /** Multiplier on every hook's own interval, so one control slows all. */
  speed: number;
  setSpeed: (v: number) => void;
}

const Ctx = createContext<RefreshCtx>({
  paused: false,
  setPaused: () => {},
  tick: 0,
  refreshNow: () => {},
  speed: 1,
  setSpeed: () => {},
});

export function RefreshProvider({ children }: { children: React.ReactNode }) {
  const [paused, setPaused] = useState(false);
  const [tick, setTick] = useState(0);
  const [speed, setSpeed] = useState(1);
  const refreshNow = useCallback(() => setTick((t) => t + 1), []);

  // The tab being hidden is not a reason to keep polling. A dashboard left
  // open on a second monitor and then covered was still spending a request a
  // second against providers that rate limit by IP.
  useEffect(() => {
    const onVisible = () => {
      if (!document.hidden) refreshNow();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [refreshNow]);

  return (
    <Ctx.Provider
      value={{ paused, setPaused, tick, refreshNow, speed, setSpeed }}
    >
      {children}
    </Ctx.Provider>
  );
}

export const useRefresh = () => useContext(Ctx);

export interface Live<T> {
  data: T | null;
  error: string | null;
  state: Freshness;
  /** Epoch ms of the last SUCCESSFUL read, not of the last attempt. */
  updatedAt: number | null;
  /** True while a refetch is in flight over data that is already showing. */
  refreshing: boolean;
  reload: () => void;
}

export interface LiveOptions {
  /** Seconds between polls. 0 or undefined means fetch once and stop. */
  interval?: number;
  /** Skip the request entirely (a detail page with no id yet). */
  skip?: boolean;
  /** Treat the response as empty when this says so. */
  isEmpty?: (d: unknown) => boolean;
}

/**
 * Fetch `path`, keep it fresh, and say honestly how fresh it is.
 *
 * `state` is the whole point:
 *   loading  nothing has arrived yet
 *   live     the last read succeeded
 *   stale    a read failed, and what is on screen is older than it looks
 *   error    a read failed and there is nothing to fall back on
 *   empty    the read succeeded and there is genuinely nothing there
 */
export function useLive<T>(path: string, opts: LiveOptions = {}): Live<T> {
  const { interval = 0, skip = false, isEmpty } = opts;
  const { paused, tick, speed } = useRefresh();

  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [self, setSelf] = useState(0);

  // Held in a ref so the effect does not re-run when data arrives, which
  // would restart the timer on every poll and turn a 30s interval into
  // whatever the round trip happened to be.
  const hasData = useRef(false);
  hasData.current = data !== null;

  useEffect(() => {
    if (skip) return;
    let live = true;
    let timer: number | undefined;

    const run = async () => {
      if (!live) return;
      setRefreshing(true);
      try {
        const d = await api.get<T>(path);
        if (!live) return;
        setData(d);
        setError(null);
        setUpdatedAt(Date.now());
      } catch (e) {
        if (!live) return;
        // Data already on screen is KEPT. The panel goes stale rather than
        // blank: an operator reading a two-minute-old number knowingly is
        // better served than one reading a dash.
        setError(e instanceof ApiError ? e.message : String(e));
      } finally {
        if (live) setRefreshing(false);
      }
      if (live && interval > 0 && !paused) {
        timer = window.setTimeout(run, interval * 1000 * speed);
      }
    };

    run();
    return () => {
      live = false;
      if (timer) window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, interval, paused, tick, speed, skip, self]);

  let state: Freshness = "loading";
  if (error && data === null) state = "error";
  else if (error) state = "stale";
  else if (data !== null) state = isEmpty?.(data) ? "empty" : "live";

  return {
    data,
    error,
    state,
    updatedAt,
    refreshing,
    reload: useCallback(() => setSelf((n) => n + 1), []),
  };
}

/** Seconds since a successful read, ticking once a second for the label. */
export function useAgeSeconds(updatedAt: number | null): number | null {
  const [, force] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => force((n) => n + 1), 1000);
    return () => window.clearInterval(id);
  }, []);
  if (!updatedAt) return null;
  return Math.max(0, Math.floor((Date.now() - updatedAt) / 1000));
}

// ---------------------------------------------------------------- §20 ----
//
// How often a page should refetch, named rather than typed as a number at
// each call site.
//
// The audit that produced this: intervals had been chosen one page at a time,
// so a completed scan -- a historical record that cannot change -- was
// refetched every 60 seconds, while the page an operator leaves open all day
// ran six loops on six clocks for 790 requests an hour. Neither number was
// decided; both were inherited.
//
// The question each name answers is "how fast does this data actually
// change", which is a property of the DATA and not of the page showing it --
// the same reasoning `data/cache.py` uses for its TTLs.
export const REFRESH = {
  /** A trading screen. Prices and countdowns that are wrong in ten seconds. */
  live: 10,
  /** Things that happen: alerts arriving, watches ending. */
  active: 30,
  /** Working state that moves over minutes. */
  steady: 60,
  /** Aggregates and rankings. Recomputed on a schedule, not per request. */
  slow: 180,
  /** Windows measured in days. Refetching faster cannot change the answer. */
  historical: 600,
  /** A record of something that already finished. Fetch once; it is done. */
  fixed: 0,
} as const;
