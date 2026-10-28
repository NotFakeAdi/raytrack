// Polling, and the five states a panel can be in.
//
// The rule this file exists to enforce: **a failed refresh never becomes
// zeros.** When a poll fails, the last good data stays on screen and the panel
// is marked STALE with the age of that reading. Clearing it to null would
// render every number as a dash, and setting it to a default would render them
// as 0 -- one of those looks like "nothing happened" and the other looks like
// "the answer is nothing". Neither is what a failed fetch means.
//
// ONE RESOURCE, ONE FETCH, MANY CONSUMERS.
//
// Every `useLive(path)` used to own its own state, its own request and its own
// timer. Two components reading `/health` -- the status bar and the Health page
// -- were two requests on two clocks for one answer. Resources now live in a
// module-level store keyed by path:
//
//   dedup          one entry per path, however many components read it
//   coalescing     a request already in flight is joined, never repeated
//   one clock      a resource polls at the fastest interval any reader asked
//                  for, and stops when the last reader unmounts
//   stale-while-   a remount shows the cached reading at once and revalidates
//   revalidate     behind it, rather than flashing "loading…"
//   backoff        consecutive failures double the wait (capped at 8x), so a
//                  backend that is struggling is not leaned on harder
//   hidden tab     polling slows to a fifth while the tab is hidden, and every
//                  resource that went stale refreshes the moment it returns
//
// The previous version's comment said hidden tabs stopped polling. They did
// not: it refreshed on RETURN but every timer kept running underneath. Now the
// code does what the comment says.

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { ApiError, api } from "./api";
import { useSecondTick } from "./ticker";

export type Freshness = "loading" | "live" | "stale" | "error" | "empty";

/**
 * WHY the last read failed, kept beside its text (the 2026-10-14 UX brief:
 * a failed read is said in plain words, the raw exception only behind
 * "Technical details"). The text alone could not be classified honestly:
 * a 500 whose detail mentions a provider's 429 is OUR server failing, not
 * the provider rate-limiting us, and only the status says which.
 *   number     the HTTP status our server answered with
 *   "timeout"  our own 45s backstop stopped the read
 *   "network"  no answer reached the browser at all
 *   "answer"   an answer arrived that was not the JSON the page reads
 *   null       the read succeeded, or failed in a way nobody classified
 */
export type FailureCause = number | "timeout" | "network" | "answer" | null;

/** Exported for a page's own hand-made reads (Discovery's ledger, its
 *  presses): one classifier, so a 503 there is the 503 it is here. */
export function causeOf(err: unknown): FailureCause {
  if (err instanceof ApiError) return err.status;
  // `fetch` rejects with a TypeError when nothing answered; `res.json()`
  // with a SyntaxError when what answered was not JSON (an HTML error page).
  if (err instanceof SyntaxError) return "answer";
  if (err instanceof TypeError) return "network";
  return null;
}

// ------------------------------------------------------------------ store --

interface Entry {
  data: unknown | null;
  error: string | null;
  /** Why `error` happened; null whenever `error` is. */
  cause: FailureCause;
  updatedAt: number | null;
  inflight: Promise<void> | null;
  /** The in-flight read's controller, so a read nobody waits for can stop. */
  abort?: AbortController | null;
  failures: number;
  /** Subscriber id -> requested interval in seconds (0 = fetch once). */
  subs: Map<number, number>;
  listeners: Set<() => void>;
  timer: number | null;
  version: number;
  /** When the entry last lost its final reader, for eviction. */
  idleSince: number | null;
}

const store = new Map<string, Entry>();

/** Read by the scheduler without going through React. */
const clock = { paused: false, speed: 1, hidden: false };

/** Request accounting, shown on the Health page. */
export const liveStats = {
  requests: 0,
  coalesced: 0,
  servedCached: 0,
  failures: 0,
  /** Reads stopped because nothing on screen waited for them any more. */
  cancelled: 0,
  startedAt: Date.now(),
};

const HIDDEN_SLOWDOWN = 5;
const MAX_BACKOFF = 8;
/** A resource nobody has read for this long is dropped from memory. */
const EVICT_AFTER_MS = 5 * 60 * 1000;
/**
 * How long a read may hang before it is called a failure.
 *
 * Deliberately generous rather than tight: a first open of a heavy wallet
 * on the production store is slow but real, and cutting it off at five
 * seconds would turn working pages into errors. This is the backstop for a
 * read that is never coming back, not a performance budget.
 */
const TIMEOUT_MS = 45 * 1000;
/** After a timeout, how soon to ask again, and for how many in a row. */
const TIMEOUT_RETRY_MS = 3 * 1000;
const TIMEOUT_RETRIES = 2;

let nextId = 1;

function entry(path: string): Entry {
  let e = store.get(path);
  if (!e) {
    e = {
      data: null,
      error: null,
      cause: null,
      updatedAt: null,
      inflight: null,
      failures: 0,
      subs: new Map(),
      listeners: new Set(),
      timer: null,
      version: 0,
      idleSince: null,
    };
    store.set(path, e);
  }
  return e;
}

function notify(e: Entry) {
  e.version += 1;
  e.listeners.forEach((l) => l());
}

function everyOf(e: Entry): number {
  let best = 0;
  e.subs.forEach((s) => {
    if (s > 0 && (best === 0 || s < best)) best = s;
  });
  return best;
}

function schedule(path: string) {
  const e = store.get(path);
  if (!e) return;
  if (e.timer !== null) {
    window.clearTimeout(e.timer);
    e.timer = null;
  }
  const every = everyOf(e);
  // A TIMEOUT is asked again SOON, not after the backoff (owner, 2026-10-28:
  // "anything I open I gotta refresh the browser 2 times"). The server keeps
  // building after the browser gives up and caches the answer, so the next
  // ask is usually instant -- the refresh the owner was doing by hand. Only
  // the first TIMEOUT_RETRIES timeouts in a row; past them, the backoff. A
  // one-shot read (no interval) is asked again too: it has no next tick.
  const soon = e.cause === "timeout" && e.failures <= TIMEOUT_RETRIES && !clock.hidden;
  if ((!every && !soon) || clock.paused || e.subs.size === 0) return;
  const backoff = Math.min(MAX_BACKOFF, 2 ** Math.min(e.failures, 3));
  const delay = soon ? TIMEOUT_RETRY_MS
    : every * 1000 * clock.speed * backoff * (clock.hidden ? HIDDEN_SLOWDOWN : 1);
  e.timer = window.setTimeout(() => {
    e.timer = null;
    void fetchPath(path);
  }, delay);
}

async function fetchPath(path: string): Promise<void> {
  const e = entry(path);
  if (e.inflight) {
    liveStats.coalesced += 1;
    return e.inflight;
  }
  const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
  e.abort = ctl;
  // A READ THAT NEVER ANSWERS MUST STILL END. There was no timeout anywhere
  // -- not here, not in `api.request` -- so a request the server did not
  // answer left `data` null AND `error` null indefinitely, which is exactly
  // the state `Body` renders as its loading skeleton. The panel could not
  // reach its own error branch, so the Retry button it has for every other
  // failure was unreachable for the one failure that needs it most.
  //
  // Reported as "It's not opening as I click on it": a wallet page showing
  // ten grey bars for ever, with no error and nothing to press.
  let timedOut = false;
  const bail = setTimeout(() => {
    timedOut = true;
    ctl?.abort();
  }, TIMEOUT_MS);
  const run = (async () => {
    liveStats.requests += 1;
    try {
      const d = await api.get<unknown>(path, ctl?.signal);
      e.data = d;
      e.error = null;
      e.cause = null;
      e.updatedAt = Date.now();
      e.failures = 0;
    } catch (err) {
      // TESTED BEFORE `aborted`, because a timeout aborts too -- and
      // falling into the branch below would file it as a cancellation,
      // which clears nothing and backs off nothing, leaving the panel
      // loading for ever one read later.
      if (timedOut) {
        liveStats.failures += 1;
        e.failures += 1;
        e.error = `the server did not answer in ${TIMEOUT_MS / 1000}s`;
        e.cause = "timeout";
        return;
      }
      // Cancelled because nothing on screen reads this path any more: not a
      // failure, so no backoff and no error state for the next reader.
      if (ctl?.signal.aborted) {
        liveStats.cancelled += 1;
        return;
      }
      // Data already on screen is KEPT. The panel goes stale rather than
      // blank: an operator reading a two-minute-old number knowingly is
      // better served than one reading a dash.
      liveStats.failures += 1;
      e.failures += 1;
      e.error = err instanceof ApiError ? err.message : String(err);
      e.cause = causeOf(err);
    } finally {
      clearTimeout(bail);
      e.inflight = null;
      e.abort = null;
      notify(e);
      schedule(path);
    }
  })();
  e.inflight = run;
  notify(e); // readers see `refreshing` while it is in flight
  return run;
}

function subscribe(path: string, id: number, every: number) {
  const e = entry(path);
  const first = e.subs.size === 0;
  e.subs.set(id, every);
  e.idleSince = null;
  if (e.data === null && !e.inflight) {
    void fetchPath(path);
    return;
  }
  if (first && e.data !== null && !e.inflight) {
    // Cached from an earlier reader: shown immediately, and revalidated only
    // when it is older than this reader's interval -- or, for a one-shot read,
    // older than a minute, since it could have changed while nobody looked.
    liveStats.servedCached += 1;
    const age = (Date.now() - (e.updatedAt ?? 0)) / 1000;
    if (every === 0 ? age > 60 : age >= every) {
      void fetchPath(path);
      return;
    }
  }
  schedule(path);
}

function unsubscribe(path: string, id: number) {
  const e = store.get(path);
  if (!e) return;
  e.subs.delete(id);
  if (e.subs.size === 0) {
    if (e.timer !== null) window.clearTimeout(e.timer);
    e.timer = null;
    e.idleSince = Date.now();
    // The last reader left while its read was in flight -- a filter changed
    // or the page was left. Stop it rather than finish a read nobody shows.
    if (e.inflight && e.abort) e.abort.abort();
  } else {
    schedule(path);
  }
}

function rescheduleAll() {
  store.forEach((_, path) => schedule(path));
}

function evictIdle() {
  const now = Date.now();
  store.forEach((e, path) => {
    if (e.subs.size === 0 && e.idleSince && now - e.idleSince > EVICT_AFTER_MS)
      store.delete(path);
  });
}

/** Force every resource somebody is reading. What "Refresh" means. */
function refreshAll() {
  store.forEach((e, path) => {
    if (e.subs.size > 0) void fetchPath(path);
  });
}

export interface LiveResource {
  path: string;
  readers: number;
  every: number;
  state: Freshness;
  age: number | null;
}

/** Resources currently being read, for the Health page's request panel. */
export function liveResources(): LiveResource[] {
  const out: LiveResource[] = [];
  store.forEach((e, path) => {
    if (e.subs.size === 0) return;
    out.push({
      path,
      readers: e.subs.size,
      every: everyOf(e),
      state:
        e.error && e.data === null
          ? "error"
          : e.error
            ? "stale"
            : e.data !== null
              ? "live"
              : "loading",
      age: e.updatedAt ? Math.round((Date.now() - e.updatedAt) / 1000) : null,
    });
  });
  return out.sort((x, y) => x.path.localeCompare(y.path));
}

// --------------------------------------------------------------- context --

interface RefreshCtx {
  paused: boolean;
  setPaused: (v: boolean) => void;
  /** Bumped by "Refresh now"; kept for callers that watch it. */
  tick: number;
  refreshNow: () => void;
  /** Multiplier on every resource's interval, so one control slows all. */
  speed: number;
  setSpeed: (v: number) => void;
  /** Epoch ms of the most recent successful read of anything. */
  lastRefresh: number | null;
}

const Ctx = createContext<RefreshCtx>({
  paused: false,
  setPaused: () => {},
  tick: 0,
  refreshNow: () => {},
  speed: 1,
  setSpeed: () => {},
  lastRefresh: null,
});

export function RefreshProvider({ children }: { children: React.ReactNode }) {
  const [paused, setPausedState] = useState(false);
  const [tick, setTick] = useState(0);
  const [speed, setSpeedState] = useState(1);
  const [lastRefresh, setLastRefresh] = useState<number | null>(null);

  const setPaused = useCallback((v: boolean) => {
    clock.paused = v;
    setPausedState(v);
    if (v) rescheduleAll();
    else refreshAll(); // resuming should not wait a full interval to be honest
  }, []);

  const setSpeed = useCallback((v: number) => {
    clock.speed = v;
    setSpeedState(v);
    rescheduleAll();
  }, []);

  const refreshNow = useCallback(() => {
    setTick((t) => t + 1);
    refreshAll();
  }, []);

  useEffect(() => {
    const onVisible = () => {
      const wasHidden = clock.hidden;
      clock.hidden = document.hidden;
      if (wasHidden && !document.hidden) {
        // Back in view: anything older than its own interval refreshes now,
        // and every clock returns to full speed.
        store.forEach((e, path) => {
          const every = everyOf(e);
          if (!every || e.subs.size === 0) return;
          const age = (Date.now() - (e.updatedAt ?? 0)) / 1000;
          if (age >= every) void fetchPath(path);
        });
      }
      rescheduleAll();
    };
    clock.hidden = document.hidden;
    document.addEventListener("visibilitychange", onVisible);
    const sweep = window.setInterval(() => {
      evictIdle();
      let newest = 0;
      store.forEach((e) => {
        if (e.updatedAt && e.updatedAt > newest) newest = e.updatedAt;
      });
      setLastRefresh(newest || null);
    }, 1000);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.clearInterval(sweep);
    };
  }, []);

  return (
    <Ctx.Provider
      value={{
        paused,
        setPaused,
        tick,
        refreshNow,
        speed,
        setSpeed,
        lastRefresh,
      }}
    >
      {children}
    </Ctx.Provider>
  );
}

export const useRefresh = () => useContext(Ctx);

// ------------------------------------------------------------------ hook --

export interface Live<T> {
  data: T | null;
  error: string | null;
  /** Why `error` happened, for the state block's plain sentence. */
  cause: FailureCause;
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

const NEVER = () => -1;
const NOOP_SUB = () => () => {};

/**
 * Fetch `path`, keep it fresh, and say honestly how fresh it is.
 *
 * `state` is the whole point:
 *   loading  nothing has arrived yet
 *   live     the last read succeeded
 *   stale    a read failed, and what is on screen is older than it looks
 *   error    a read failed and there is nothing to fall back on
 *   empty    the read succeeded and there is genuinely nothing there
 *
 * Any number of components may call this with the same path; they share one
 * request, one cached reading and one clock.
 */
export function useLive<T>(path: string, opts: LiveOptions = {}): Live<T> {
  const { interval: every = 0, skip = false, isEmpty } = opts;
  const id = useRef(0);
  if (id.current === 0) id.current = nextId++;

  useEffect(() => {
    if (skip) return;
    const mine = id.current;
    subscribe(path, mine, every);
    return () => unsubscribe(path, mine);
  }, [path, every, skip]);

  const sub = useCallback(
    (cb: () => void) => {
      const e = entry(path);
      e.listeners.add(cb);
      return () => {
        e.listeners.delete(cb);
      };
    },
    [path],
  );
  const snap = useCallback(() => entry(path).version, [path]);
  const version = useSyncExternalStore(
    skip ? NOOP_SUB : sub,
    skip ? NEVER : snap,
  );

  const reload = useCallback(() => {
    if (!skip) void fetchPath(path);
  }, [path, skip]);

  return useMemo(() => {
    const e = skip ? undefined : store.get(path);
    const data = (e?.data ?? null) as T | null;
    const error = e?.error ?? null;
    let state: Freshness = "loading";
    if (error && data === null) state = "error";
    else if (error) state = "stale";
    else if (data !== null) state = isEmpty?.(data) ? "empty" : "live";
    return {
      data,
      error,
      cause: error ? e?.cause ?? null : null,
      state,
      updatedAt: e?.updatedAt ?? null,
      refreshing: !!e?.inflight,
      reload,
    };
    // `version` is the change signal; the entry itself is mutable. `isEmpty`
    // is usually an inline arrow and would otherwise rebuild every render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version, path, skip, reload]);
}

/** Seconds since a successful read, ticking once a second for the label.
 *
 *  On the ONE shared tick (`ticker.ts`), not a timer per label: every
 *  panel's freshness strip and every Command Centre instrument had its own
 *  `setInterval`, each waking React on its own inside the same second. */
export function useAgeSeconds(updatedAt: number | null): number | null {
  useSecondTick();
  if (!updatedAt) return null;
  return Math.max(0, Math.floor((Date.now() - updatedAt) / 1000));
}

// ---------------------------------------------------------------- §20 ----
//
// How often a page should refetch, named rather than typed as a number at
// each call site.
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
