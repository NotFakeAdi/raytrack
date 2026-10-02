// Tradeability, risk and actionability, in one vocabulary everywhere.
//
// Moved out of Deployments.tsx when Tokens and the Command Centre started
// showing the same three verdicts. Three copies of "what colour is
// BUYABLE_ONLY" is how one page ends up styling an unverified state as a
// success while another does not.

import { Badge } from "./ui";

/** §19/§29. One vocabulary for tradeability, everywhere it is shown.
 *
 * NOT_CHECKED renders as its own state rather than as a blank cell: an empty
 * cell reads as a pass, and the whole point of this column is that unknown is
 * not pass. */
export const TRADEABLE_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  BUYABLE_SELLABLE_VERIFIED: "ok",
  BUYABLE_ONLY: "warn",
  SELLABILITY_UNKNOWN: "warn",
  BUYABILITY_UNKNOWN: "warn",
  NO_ACTIONABLE_ROUTE: "bad",
  NO_POOL: "bad",
  TOO_ILLIQUID: "bad",
  PROVIDER_UNAVAILABLE: "muted",
  UNSUPPORTED: "muted",
  NOT_CHECKED: "muted",
};

export const TRADEABLE_WORDS: Record<string, string> = {
  BUYABLE_SELLABLE_VERIFIED: "a route was quoted in both directions",
  BUYABLE_ONLY: "a buy routes; the sell leg was refused",
  SELLABILITY_UNKNOWN: "a buy routes; the sell could not be established",
  BUYABILITY_UNKNOWN: "the buy leg could not be established",
  NO_ACTIONABLE_ROUTE: "the venue reports this token cannot be traded",
  NO_POOL: "no pool yet, so there is nothing to route through",
  TOO_ILLIQUID: "the pool is too thin for a quote to mean anything",
  PROVIDER_UNAVAILABLE: "the quote provider could not be reached",
  UNSUPPORTED: "no quote path exists for this chain — not a fault",
  NOT_CHECKED: "not checked",
};

export function Tradeable({ state }: { state?: string | null }) {
  const k = state ?? "NOT_CHECKED";
  const label =
    k === "BUYABLE_SELLABLE_VERIFIED" ? "verified"
      : k === "BUYABLE_ONLY" ? "buy only"
      : k === "NO_ACTIONABLE_ROUTE" ? "no route"
      // UNSUPPORTED, the §18 word. "n/a here" was a sixth private
      // spelling of a state the vocabulary already names, and "n/a" is
      // the one abbreviation that reads as "not applicable" -- which is a
      // DIFFERENT state: the question does not apply, rather than this
      // chain can never answer it.
      : k === "UNSUPPORTED" ? "unsupported"
      : k === "NOT_CHECKED" ? "not checked"
      : k.toLowerCase().replace(/_/g, " ");
  return (
    <Badge tone={TRADEABLE_TONE[k] ?? "muted"} title={TRADEABLE_WORDS[k] ?? k}>
      {label}
    </Badge>
  );
}

export const RISK_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  LOW: "ok", MEDIUM: "warn", HIGH: "warn", CRITICAL: "bad",
  UNKNOWN: "muted", NOT_CHECKED: "muted",
};

export function RiskCell({ level, flags }: { level?: string | null; flags?: string[] | null }) {
  const k = level ?? "NOT_CHECKED";
  // "NOTHING FLAGGED" IS A CLAIM, and three callers were making it without
  // the flags. `flags` undefined means this surface did not fetch them; an
  // empty array means the validator really found none. Collapsing those two
  // with `?? []` told a reader "nothing flagged" about a row whose API
  // response listed three -- the §18 rule (a failed lookup is not a
  // finding) applied to a tooltip.
  const hint = flags?.length
    ? flags.join(", ")
    : k === "UNKNOWN"
      ? "checks could not be completed — this is a coverage gap, not a verdict"
      : flags === undefined
        ? "open the row for what was flagged"
        : "nothing flagged";
  return (
    <Badge tone={RISK_TONE[k] ?? "muted"} title={hint}>
      {k.toLowerCase()}
    </Badge>
  );
}


/** §5. What RayTrack is telling you to DO — not what it found. Deliberately
 *  no green tone for INTELLIGENCE_ONLY: §9 forbids success styling for
 *  anything unverified. */
export const ACT_TONE: Record<string, "ok" | "warn" | "bad" | "muted"> = {
  ACTIONABLE: "ok",
  INTELLIGENCE_ONLY: "muted",
  BLOCKED: "bad",
  NOT_CHECKED: "muted",
};
export const ACT_WORDS: Record<string, string> = {
  ACTIONABLE: "a route was verified and the risk policy passed",
  INTELLIGENCE_ONLY: "worth recording, not something to act on",
  BLOCKED: "a confirmed condition or your policy refused it",
  NOT_CHECKED: "not evaluated",
};

export function Actionable({ mode, why }: { mode?: string | null; why?: string | null }) {
  const k = mode ?? "NOT_CHECKED";
  return (
    <Badge tone={ACT_TONE[k] ?? "muted"} title={why || ACT_WORDS[k] || k}>
      {k === "INTELLIGENCE_ONLY" ? "intel only" : k.toLowerCase()}
    </Badge>
  );
}


