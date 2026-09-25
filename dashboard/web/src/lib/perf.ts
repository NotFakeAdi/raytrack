// What a click actually costs, split into the parts that can be fixed
// separately.
//
// §46 and §47. "The dashboard feels slow" is not a diagnosis, and the three
// candidates need completely different work:
//
//   RENDER   this browser building the page. Fixed by code splitting, fewer
//            re-renders, lighter components.
//   API      the round trip. Fixed by fewer requests, parallel requests, or
//            a faster server -- and NOT by anything in the front end.
//   DB       the server's own query time, which the backend already records
//            per route and serves on /health as `api_latency`.
//
// Measured here rather than guessed at because the answer differs per
// person: the round trip from one country to Railway's region is not the
// round trip from another, and a change that helps one may do nothing for
// the other.
//
// Bounded and local. A ring of the last few navigations in memory, never
// persisted and never sent anywhere -- §45's "do not send telemetry to
// external services", and the same rule the rest of this dashboard follows
// about not inventing a second place data lives.

import { liveStats, liveResources } from "./refresh";

/** One navigation, as three numbers a person can act on. */
export interface NavSample {
  route: string;
  at: number;
  /** Location change to the new route's first paint. */
  render_ms: number | null;
  /**
   * Location change to nothing on the page still loading. Null when the
   * page was still waiting when we stopped watching -- an honest null,
   * never the timeout written down as if it were the measurement.
   */
  data_ms: number | null;
  /** Requests this navigation actually made. */
  requests: number;
  /** Reads answered from the shared store without a request. */
  cached: number;
  /** Requests folded into one already in flight. */
  coalesced: number;
  failures: number;
  /** The slowest single admin API call in the window, from the browser. */
  slowest_api_ms: number | null;
  slowest_api: string | null;
  /** Every admin API call the navigation made, for the waterfall check. */
  api_ms_total: number;
}

const RING = 25;
/** Long enough for a slow page, short enough not to hold a sample for ever. */
const SETTLE_TIMEOUT_MS = 12000;
const SETTLE_POLL_MS = 60;
/**
 * The earliest a navigation may be called finished.
 *
 * `useLive` subscribes in an effect, so for the first frames after a route
 * change the store still describes the PREVIOUS page. Without this floor
 * every route settled against the page the operator had just left.
 */
const SETTLE_FLOOR_MS = 250;

const samples: NavSample[] = [];
let watching: symbol | null = null;

function snapshot() {
  return {
    requests: liveStats.requests,
    cached: liveStats.servedCached,
    coalesced: liveStats.coalesced,
    failures: liveStats.failures,
  };
}

/** Admin API calls the browser made since a mark, from the timeline. */
function apiSince(t0: number): {
  total: number; slowest: PerformanceResourceTiming | null;
  lastEnd: number | null; count: number;
} {
  let total = 0, count = 0, lastEnd: number | null = null;
  let slowest: PerformanceResourceTiming | null = null;
  try {
    for (const r of performance.getEntriesByType("resource")) {
      const e = r as PerformanceResourceTiming;
      if (e.startTime < t0 || !e.name.includes("/admin/api/")) continue;
      count += 1;
      total += e.duration;
      if (lastEnd === null || e.responseEnd > lastEnd) lastEnd = e.responseEnd;
      if (!slowest || e.duration > slowest.duration) slowest = e;
    }
  } catch {
    /* the timeline is a nicety; a browser that will not give it still
       gets the render timing and the request counts */
  }
  return { total, slowest, lastEnd, count };
}

/**
 * Start watching one navigation. Returns a function to call once the new
 * route has painted.
 *
 * Only one navigation is watched at a time: clicking through three pages
 * quickly should record the one the operator landed on, not three
 * overlapping measurements of each other.
 */
export function beginNav(route: string) {
  const token = Symbol(route);
  watching = token;
  const t0 = performance.now();
  const before = snapshot();

  // Pushed NOW, not at first paint.
  //
  // The paint callback is a `requestAnimationFrame`, and rAF does not fire
  // at all while the tab is hidden -- so hanging the whole sample off it
  // meant a navigation made in a background tab was never recorded, and
  // the panel said "nothing measured yet" while the operator had clicked
  // through eight pages. The sample exists from the start; `render_ms`
  // fills in if and when the browser actually paints, and stays null when
  // it never does. Null there means "not measured because nothing was
  // on screen", which is the honest reading -- time-to-paint for a page
  // nobody is looking at is not a number worth having.
  const sample: NavSample = {
    route, at: Date.now(), render_ms: null,
    data_ms: null, requests: 0, cached: 0, coalesced: 0, failures: 0,
    slowest_api_ms: null, slowest_api: null, api_ms_total: 0,
  };
  samples.unshift(sample);
  samples.length = Math.min(samples.length, RING);

  {
    // The settle is measured from the browser's own resource timeline, not
    // by polling `liveResources()` for a loading flag.
    //
    // Polling that flag measured the WRONG NAVIGATION. `useLive` subscribes
    // inside an effect, so 60ms after a route change the store still holds
    // only the previous page's resources -- all of them settled -- and the
    // poll concluded "nothing is loading" before the new page had asked for
    // anything. Every route came back at an identical ~72ms with zero
    // requests attributed, while the tab was plainly making them: a
    // plausible number, measured against the page the operator had just
    // left.
    //
    // `responseEnd` of the last admin call that started after t0 is the
    // real answer, it needs no heuristic, and a page that made no calls
    // gets a null rather than a fabricated duration.
    //
    // `setInterval` also DOES run in a hidden tab (throttled, but it runs),
    // so this half survives what the paint measurement cannot.
    const started = performance.now();
    let quiet = 0;
    let lastSeen = 0;
    const tick = window.setInterval(() => {
      if (watching !== token) {
        window.clearInterval(tick);
        return;
      }
      const waited = performance.now() - started;
      const now = snapshot();
      const made = now.requests - before.requests;
      const inflight = liveResources().some((r) => r.state === "loading");

      // Quiet means: nothing in flight AND no new request since the last
      // poll. Two consecutive quiet polls after the settle floor, so a gap
      // between two requests of one page is not read as the end of it.
      quiet = (!inflight && made === lastSeen) ? quiet + 1 : 0;
      lastSeen = made;
      if (waited < SETTLE_FLOOR_MS || (quiet < 2 && waited < SETTLE_TIMEOUT_MS)) {
        return;
      }
      window.clearInterval(tick);
      sample.requests = made;
      sample.cached = now.cached - before.cached;
      sample.coalesced = now.coalesced - before.coalesced;
      sample.failures = now.failures - before.failures;

      const api = apiSince(t0);
      sample.api_ms_total = Math.round(api.total);
      // Null when the page asked for nothing: there was no data to wait
      // for, and reporting the poll's own floor as the page's speed would
      // be measuring this function.
      sample.data_ms = api.lastEnd === null
        ? null : Math.round(api.lastEnd - t0);
      if (api.slowest) {
        sample.slowest_api_ms = Math.round(api.slowest.duration);
        try {
          sample.slowest_api = new URL(api.slowest.name).pathname
            .replace("/admin/api", "");
        } catch {
          sample.slowest_api = null;
        }
      }
    }, SETTLE_POLL_MS);
  }

  return function painted() {
    if (watching !== token || sample.render_ms !== null) return;
    sample.render_ms = Math.round(performance.now() - t0);
  };
}

export function navSamples(): NavSample[] {
  return samples.slice();
}

/**
 * The summary, and the line that answers "where is the time going".
 *
 * `render_share` is the fraction of the settle time this browser spent
 * building the page. A low number means the front end is not the problem,
 * whatever the page feels like -- which is the whole reason to measure it
 * rather than rewrite it.
 */
export function navSummary() {
  const done = samples.filter((s) => s.data_ms !== null);
  if (!done.length) {
    return { samples: samples.length, settled: 0, render_p50: null,
             data_p50: null, data_p95: null, api_p50: null,
             render_share: null, requests_avg: null, cache_rate: null,
             verdict: "No navigation has settled yet." };
  }
  const pick = (xs: number[], q: number) =>
    xs.length ? Math.round(xs.slice().sort((a, b) => a - b)[
      Math.min(xs.length - 1, Math.floor(xs.length * q))]) : null;

  // Only samples that actually painted. Treating a null as 0 would report
  // an instant render for a navigation nobody saw, and drag the median to
  // exactly the wrong conclusion.
  const render = done.map((s) => s.render_ms).filter((n): n is number => n !== null);
  const data = done.map((s) => s.data_ms ?? 0);
  const api = done.map((s) => s.slowest_api_ms ?? 0).filter((n) => n > 0);
  const reqs = done.map((s) => s.requests);
  const hits = done.reduce((n, s) => n + s.cached + s.coalesced, 0);
  const tries = done.reduce((n, s) => n + s.requests + s.cached + s.coalesced, 0);

  const rp50 = pick(render, 0.5);
  const dp50 = pick(data, 0.5) ?? 0;
  const share = (rp50 !== null && dp50 > 0) ? rp50 / dp50 : null;

  return {
    samples: samples.length,
    settled: done.length,
    render_p50: rp50,
    painted: render.length,
    data_p50: dp50,
    data_p95: pick(data, 0.95),
    api_p50: pick(api, 0.5),
    render_share: share === null ? null : Math.round(share * 100) / 100,
    requests_avg: reqs.length
      ? Math.round((reqs.reduce((a, b) => a + b, 0) / reqs.length) * 10) / 10
      : null,
    cache_rate: tries ? Math.round((hits / tries) * 100) / 100 : null,
    // Said in words, because the number on its own gets read as a score.
    verdict: share === null
      ? (render.length === 0
         ? "Nothing painted while this tab was visible, so the render half "
           + "is not measured. The server timings below still stand."
         : "Not enough measured yet.")
      : share >= 0.5
        ? "Most of the wait is this browser building the page. Front-end " +
          "work would help."
        : "Most of the wait is the server answering. Front-end work would " +
          "not change it; look at the API and DB columns below.",
  };
}

export function resetNavSamples() {
  samples.length = 0;
  watching = null;
}
