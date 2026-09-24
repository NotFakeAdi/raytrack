// Shared vocabulary for the operations pages.
//
// One mapping from a state word to a colour, because three pages showing
// DEGRADED in three different colours is worse than showing it in none. The
// words come from `ops/contract.py` and are rendered, never invented here --
// a page that turned UNKNOWN into "ok" would be undoing the whole point of
// §37, which is that a thing nobody measured must not look measured.

import { Badge } from "../lib/ui";

export const API = "/ops";

export type Tone = "ok" | "warn" | "bad" | "info" | "muted";

/** §37's vocabulary. Anything not here is muted, never green. */
export const TONE: Record<string, Tone> = {
  HEALTHY: "ok",
  ACTIVE: "ok",
  PASS: "ok",
  VERIFIED: "ok",
  REPAIRED: "ok",
  RESOLVED: "ok",
  IMMEDIATE: "ok",
  DEGRADED: "warn",
  STALE: "warn",
  WARN: "warn",
  PENDING: "warn",
  DIGEST: "warn",
  REPAIRING: "warn",
  DETECTED: "warn",
  ACKNOWLEDGED: "info",
  BLOCKED: "bad",
  FAIL: "bad",
  FAILED: "bad",
  QUARANTINED: "bad",
  OFF: "muted",
  NOT_CONFIGURED: "muted",
  UNSUPPORTED: "muted",
  UNKNOWN: "muted",
  BROWSER_QA_UNAVAILABLE: "muted",
  SUPPRESSED: "muted",
  COALESCED: "info",
  DEFERRED: "warn",
  SENT: "ok",
  P0: "bad",
  P1: "bad",
  P2: "warn",
  P3: "muted",
};

export function State({ value, title }: {
  value: string | null | undefined; title?: string;
}) {
  const v = value ?? "UNKNOWN";
  return <Badge tone={TONE[v] ?? "muted"} title={title}>{words(v)}</Badge>;
}

/** UPPER_SNAKE as a phrase, so a card reads as English and not as an enum. */
export function words(v: string | null | undefined): string {
  if (!v) return "unknown";
  return v.replace(/_/g, " ").toLowerCase();
}

export function Row({ label, children }: {
  label: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <div className="ops-row">
      <b>{label}</b>
      <span className="spacer" />
      {children}
    </div>
  );
}
