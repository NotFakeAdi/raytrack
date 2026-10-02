// Launchpad status, in one place.
//
// Deployment Intel's Launchpads tab and the Command Centre's launchpad widget
// both show a status per platform. Two copies of the mapping is how one page
// says LIVE while the other says PARTIAL for the same row.

/** One supported launchpad, as the detector recorded it. */
export interface LaunchpadRow {
  key: string;
  name: string;
  state: string;
  detected: number;
  alerts: number;
  /** The best attribution tier seen in the window, or null if none. */
  confidence: string | null;
  /** A front end that issues through another platform's program. */
  issues_through: string | null;
  /** Seconds since the last attributed launch, or null. */
  last_seen_age: number | null;
  attribution: string;
  why: string;
  /** Launches per attribution tier: verified / provider / weak. */
  by_confidence?: Record<string, number>;
}

export interface Launchpads {
  now: number;
  protocols: LaunchpadRow[];
  unmatched_labels: Record<string, number>;
  labels_read: number;
}

export type Tone = "ok" | "warn" | "bad" | "muted";

/** Launches PROVEN to be this platform: by creation program or provider label. */
export function strong(p: LaunchpadRow): number {
  const c = p.by_confidence ?? {};
  return (c.verified ?? 0) + (c.provider ?? 0);
}

/**
 * The status vocabulary the operator reads. LIVE only when the detector has
 * actually attributed launches to this platform at a proven tier -- never
 * because it is in the supported list.
 */
/** The two fields the verdict is made of. Widened from `LaunchpadRow`
 *  because the launchpad DETAIL page and the quick view hold a window
 *  row, not a tab row, and so could not call this -- which is how both
 *  of them ended up printing the raw state through a second tone table
 *  while the tab printed this function's word for the same launchpad.
 *  "Two copies of the mapping is how one page says LIVE while the other
 *  says PARTIAL" is this module's own first paragraph. */
export interface LaunchpadVerdictInput {
  state: string;
  detected: number;
}

export function lpStatus(
  p: LaunchpadVerdictInput,
  failed = false,
): { word: string; tone: Tone } {
  if (failed) return { word: "ERROR", tone: "bad" };
  switch (p.state) {
    case "VERIFIED":
    case "PROVIDER_CONFIRMED":
      return p.detected > 0
        ? { word: "LIVE", tone: "ok" }
        : { word: "NOT DETECTED", tone: "warn" };
    case "PARTIAL":
      return { word: "PARTIAL", tone: "warn" };
    case "NOT_DETECTED":
      return { word: "NOT DETECTED", tone: "warn" };
    case "UNVERIFIED":
      return { word: "UNVERIFIED", tone: "muted" };
    // The feed that would have seen it was not answering: silence proves
    // nothing, and it must not read like a quiet launchpad.
    case "ERROR":
      return { word: "ERROR", tone: "bad" };
    default:
      return { word: p.state.replace(/_/g, " "), tone: "muted" };
  }
}
