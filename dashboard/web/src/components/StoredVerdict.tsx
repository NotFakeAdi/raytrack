// IS IT GOOD: a wallet's STORED quality verdict (`data/wallet_verdicts`, the
// quality engine's own), as chips -- shown BESIDE why RayTrack found the
// wallet, never folded into it. Discovery and Top Traders from Plays read it
// from the same batched lookup the server attaches to each row.
//
// `null` means nobody has assessed the wallet yet: said as "not assessed
// yet", never as NEW and never as a blank that reads like a finding.

import { Badge } from "../lib/ui";
import { QUALITY_TONES, VerdictChip } from "./WalletQuality";

/** One `wallet_verdicts` row as the API sends it. The follow / form /
 *  activity states arrive once the verdict row carries them. */
export interface StoredVerdict {
  evidence_state: string | null;
  trader_quality: string | null;
  signal_quality?: string | null;
  data_confidence?: string | null;
  concerns?: string[];
  characteristics?: string[];
  why?: string | null;
  realised_usd?: number | null;
  history_complete?: boolean;
  assessed_at?: number | null;
  follow_state?: string | null;
  recent_form?: string | null;
  activity_state?: string | null;
}

const FOLLOW_TONE: Record<string, "ok" | "info" | "bad" | "muted"> = {
  FOLLOW: "ok", WATCH: "info", DO_NOT_FOLLOW: "bad", UNPROVEN: "muted",
};

const word = (s: string | null | undefined) => (s ?? "").replace(/_/g, " ").toLowerCase();

export function StoredVerdictChips({ v }: { v: StoredVerdict | null | undefined }) {
  if (!v) {
    return (
      <span className="muted small" title="No stored verdict: its history has not been read and judged yet. Unknown, not poor.">
        not assessed yet
      </span>
    );
  }
  const poor = v.concerns?.includes("POOR");
  // Two axes that land on the SAME word are one chip (the qa-discovery
  // audit, M8: "unproven / insufficient / unproven" stacked in one cell);
  // its title names both.
  const same = !!v.follow_state && !!v.trader_quality
    && word(v.follow_state) === word(v.trader_quality);
  return (
    <span className="qchips">
      {v.follow_state && (
        <Badge tone={FOLLOW_TONE[v.follow_state] ?? "muted"}
               title={same ? "Follow verdict and trader quality" : "Follow verdict"}>
          {word(v.follow_state)}
        </Badge>
      )}
      <VerdictChip label="Evidence" state={v.evidence_state}
                   tone={QUALITY_TONES.evidence[v.evidence_state ?? ""]}
                   why={v.why ? [v.why] : undefined} />
      {v.trader_quality && !same && (
        <VerdictChip label="Trader quality" state={v.trader_quality}
                     tone={QUALITY_TONES.quality[v.trader_quality]} />
      )}
      {poor && <Badge tone="bad" title="Its own record is poor">poor record</Badge>}
    </span>
  );
}
