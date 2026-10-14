// Shared vocabulary for the operations pages.
//
// One mapping from a state word to a colour, because three pages showing
// DEGRADED in three different colours is worse than showing it in none. The
// words come from `ops/contract.py` and are rendered, never invented here --
// a page that turned UNKNOWN into "ok" would be undoing the whole point of
// §37, which is that a thing nobody measured must not look measured.

import { Badge, num } from "../lib/ui";
import { Icon, type IconName } from "../lib/icons";
import { ProviderFailureBlock } from "../components/StateBlock";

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

/**
 * A §37 state as a summary tile's FIGURE: the word at the figure's size, in
 * the state's tone (the same `TONE` table, so a tile and a badge cannot
 * disagree). A badge in the figure's slot read as a small chip floating in
 * an empty tile -- "off" in 11px where every other tile had a number (seen
 * in the 2026-10-14 UX brief's QA). Spread it: `<SummaryTile {...stateValue(s)} />`.
 */
export function stateValue(value: string | null | undefined): {
  value: string; tone?: "ok" | "warn" | "bad" | "muted";
} {
  const v = value ?? "UNKNOWN";
  const t = TONE[v] ?? "muted";
  return { value: words(v), tone: t === "info" ? undefined : t };
}

/** UPPER_SNAKE as a phrase, so a card reads as English and not as an enum. */
export function words(v: string | null | undefined): string {
  if (!v) return "unknown";
  return v.replace(/_/g, " ").toLowerCase();
}

/**
 * The conclusion a System page leads with (the 2026-10-14 UX brief: "the
 * conclusion first, the evidence available on demand"). Health and
 * Providers opened on a grid of equal cards and a table of raw counters,
 * so "is anything wrong?" took reading every one. This is ONE sentence in
 * the page's tone and one line of detail, in the state blocks' shape so it
 * reads as the same family; the evidence stays below it. It concludes
 * only what its caller counted from the payload -- never a probe.
 */
export function Verdict({ tone, icon, title, children }: {
  tone: "ok" | "warn" | "bad" | "muted";
  icon: IconName;
  title: React.ReactNode;
  children?: React.ReactNode;
}) {
  return (
    <div className={`state-block verdict sb-${tone}`} data-state="verdict" role="status">
      <span className="sb-icon" aria-hidden="true"><Icon name={icon} size={16} /></span>
      <div className="sb-body">
        <p className="sb-title">{title}</p>
        {children}
      </div>
    </div>
  );
}

/** The server's phrase as a sentence: a capital first, ended once. */
export const sentence = (s: string) => {
  const t = s.trim();
  const c = t.charAt(0).toUpperCase() + t.slice(1);
  return /[.!?]$/.test(c) ? c : `${c}.`;
};

/**
 * The operations layer is OFF (`why_off` on every /ops read; production's
 * default). Every figure on an ops page is then whatever was recorded
 * before it was switched off, so the page says so FIRST, as the verdict
 * block -- not as a paragraph under the tiles (Operations), and not by
 * saying nothing beside green zeros (Incidents; the 2026-10-14 UX brief's
 * review, L5 and L7).
 */
export function LayerOff({ why }: { why?: string | null }) {
  return (
    <Verdict tone="muted" icon="pause" title="The operations layer is off">
      <p className="sb-line">{sentence(why || "OPS_ENABLED is not 1")}</p>
    </Verdict>
  );
}

/** /health providers.helius_quota: a Helius key's allowance, apart from an
 *  ordinary 429 burst. `env` is the variable's NAME, never its value. */
export interface HeliusQuota {
  state: "OK" | "EXHAUSTED" | "UNKNOWN";
  since?: number | null;
  next_probe_at?: number | null;
  key?: "alert" | "backfill";
  env?: string;
  calls_skipped?: number;
  why?: string | null;
  probing?: boolean;
  keys?: Record<string, HeliusQuota>;
}

/** The Helius keys whose allowance is used up, from the ONE reading
 *  (`audit/helius_quota`, on /health). Health and Providers both conclude
 *  from it, so the two pages cannot disagree about Helius. */
export function heliusExhausted(q?: HeliusQuota | null): HeliusQuota[] {
  return Object.values(q?.keys ?? {}).filter((k) => k.state === "EXHAUSTED");
}

export const heliusKeyName = (k: HeliusQuota) =>
  `Helius ${k.key === "backfill" ? "history" : "alert"} key`;

function clockOf(ts?: number | null): string | null {
  return ts ? new Date(ts * 1000).toLocaleTimeString([], {
    hour: "2-digit", minute: "2-digit" }) : null;
}

/**
 * The Helius allowance, used up. Production, 2026-10-14: the account
 * answered "max usage reached" to 2,748 calls in forty minutes and nothing
 * on Health said why wallets had stopped being judged. Drawn only while a
 * key is EXHAUSTED, as the shared provider block (the 2026-10-14 UX brief):
 * the plain sentence, the env var by NAME (never a value), Helius's own
 * words folded under Technical details. The next probe is a CHECK, not a
 * promise that calls resume, so it is said as one.
 */
export function HeliusQuotaBlocks({ q }: { q?: HeliusQuota | null }) {
  const out = heliusExhausted(q);
  if (!out.length) return null;
  return (
    <div className="verdict-stack">
      {out.map((k) => (
        <ProviderFailureBlock
          key={k.key}
          provider={heliusKeyName(k)}
          state="exhausted"
          env={k.env ?? "HELIUS_API_KEY"}
          reason={[
            "Its credit allowance is used up"
              + (clockOf(k.since) ? ` since ${clockOf(k.since)}` : "")
              + ", so calls on this key are skipped, not retried, until one cheap probe call answers.",
            k.probing ? "Probing now."
              : clockOf(k.next_probe_at) ? `Next check at ${clockOf(k.next_probe_at)}.` : null,
            `${num(k.calls_skipped ?? 0)} calls skipped.`,
          ].filter(Boolean).join(" ")}
          details={k.why ? `Helius said: ${k.why}` : null}
        />
      ))}
    </div>
  );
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
