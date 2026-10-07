// ONE one-second clock for every label that counts.
//
// `useAgeSeconds` (behind every panel's "live -- updated 12s ago") and
// `Countdown` (every watch card) each started their own `setInterval`, so a
// watchboard of forty cards with ten freshness strips ran fifty timers, each
// waking React separately inside the same second -- fifty renders where one
// would do. Every subscriber here re-renders on the SAME tick, which React
// batches into one pass.
//
// Nothing here fetches. It is a re-render signal, not a data clock: the
// shared store (`refresh.tsx`) owns every request, and `useLive` is still the
// only way a page polls.
//
// A hidden tab gets no ticks. The labels compute their age from `Date.now()`
// at render time, so the first tick after the tab comes back is correct; the
// renders skipped in between were renders nobody could see.

import { useSyncExternalStore } from "react";

const listeners = new Set<() => void>();
let ticks = 0;
let timer: number | null = null;

function beat() {
  if (typeof document !== "undefined" && document.hidden) return;
  ticks += 1;
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  if (timer === null) timer = window.setInterval(beat, 1000);
  return () => {
    listeners.delete(listener);
    // The last label gone takes the clock with it: a page with no age on it
    // has no reason to wake up once a second.
    if (listeners.size === 0 && timer !== null) {
      window.clearInterval(timer);
      timer = null;
    }
  };
}

const snapshot = () => ticks;

/** Re-render once a second, on the one shared tick. Returns the tick count. */
export function useSecondTick(): number {
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}

/** How many timers are running. One at most -- for tests and Health. */
export function tickerTimers(): number {
  return timer === null ? 0 : 1;
}
