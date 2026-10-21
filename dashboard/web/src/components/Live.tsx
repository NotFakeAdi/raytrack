// The live kit's components (the next-level brief, 2026-10-21: "it should
// feel like a trading terminal"), for every page that shows something
// moving. The motion itself is `lib/motion.ts` (useTicker / useFlash /
// useArrivals) and the CSS tokens `--dur-tick` / `--dur-flash`; every piece
// here obeys the reduced-motion switch.
//
//   <Ticker value format>   a figure that counts to its new value
//   <Flash value>           a wrapper that flashes once when `value` changes
//   <LiveDot state label>   the connection light: a ring ripples while live
//
// A figure nobody could read is a dash, never 0 (`format` is not called).

import type { ReactNode } from "react";
import { useFlash, useTicker } from "../lib/motion";

export function Ticker({ value, format, ms, className }: {
  value: number | null | undefined;
  format: (n: number) => string;
  ms?: number;
  className?: string;
}) {
  const shown = useTicker(value, ms);
  return (
    <span className={`ticker ${className ?? ""}`}>
      {shown === null ? "—" : format(shown)}
    </span>
  );
}

export function Flash({ value, children, className }: {
  value: unknown;
  children: ReactNode;
  className?: string;
}) {
  const on = useFlash(value);
  return (
    <span className={`flash ${className ?? ""}`} data-flash={on || undefined}>
      {children}
    </span>
  );
}

export type LiveState = "connecting" | "live" | "retrying" | "busy" | "closed";

const TONE: Record<LiveState, "ok" | "warn" | "off"> = {
  live: "ok", connecting: "warn", retrying: "warn", busy: "off", closed: "off",
};

export function LiveDot({ state, label }: { state: LiveState; label?: ReactNode }) {
  return (
    <span className="live-dot" data-state={state} role="status">
      <span className={`dot ${TONE[state]}`} aria-hidden="true" />
      {label && <span className="live-word">{label}</span>}
    </span>
  );
}

export default Ticker;
