// Operator groups (`services/operators`): wallets that are PROBABLY one
// operator, from observable evidence. The words on screen are the server's
// strengths -- POSSIBLE, LIKELY -- and nothing stronger: never "verified",
// never "same owner", never an accusation. Shared by the Operators page and
// the wallet page's Linked wallets panel so both say it the same way.

export interface OperatorEvidence {
  members?: string[];
  size?: number;
  strength?: string;
  families?: string[];
  kinds?: Record<string, number>;
  /** Each shared funder with its fan-out and KIND (`intel/funder_kind`):
   *  always "WALLET" in a group -- no other kind links wallets. `label`,
   *  when sent, is drawn as a small tag on the wallet page. */
  funders?: { funder: string; fan_out: number | null;
              kind?: FunderKind | string | null; label?: string | null }[];
  coordinated_tokens?: number | null;
  summary?: string;
  note?: string;
}

export interface OperatorGroup {
  operator_id: string;
  chain: string;
  strength: string;
  size: number;
  computed_at: number | null;
  wallets: string[];
  evidence: OperatorEvidence;
  summary: string | null;
  note: string;
  /** Only on a single-group read: each member's own links, with the kinds. */
  links?: Record<string, { wallet: string; kinds: string[]; strength: string }[]>;
  /** Only on a single-group read: what each member looks like where the
   *  evidence permits (a member absent here is simply not described, never
   *  "ordinary"). null = the read failed (`member_tags_error` says why). */
  member_tags?: Record<string, MemberTag> | null;
  member_tags_error?: string;
}

/** What kind of address a shared funder is. Only WALLET links wallets; the
 *  others are shown with their kind and never counted. CROWD = more stored
 *  wallets than one group holds, nothing else known; UNREAD = its
 *  recipients could not all be read. */
export type FunderKind =
  | "WALLET" | "DISTRIBUTOR" | "EXCHANGE" | "PROGRAM" | "CROWD" | "UNREAD";

/** A member tag: RECIPIENT_FARM (no trade under full coverage, only ever
 *  receives) or a member that is itself a DISTRIBUTOR / EXCHANGE / PROGRAM. */
export interface MemberTag {
  tag: "RECIPIENT_FARM" | FunderKind | string;
  word: string;
  why: string | null;
}

/** One shared funder of a wallet (it funded 2+ stored wallets), whether or
 *  not it was counted -- `quality.shared_funders` on the wallet document. */
export interface SharedFunder {
  funder: string;
  /** null = not classified under the current rule yet (never counted). */
  kind: FunderKind | null;
  /** The kind in words: "a likely airdrop / mass distributor". */
  word: string | null;
  /** From stored funding only, so a floor of the real fan-out. */
  fan_out: number;
  /** True when this funder links wallets (a WALLET within the fan-out cap). */
  counted: boolean;
  rule: string | null;
  /** "linked through a likely airdrop / mass distributor -- not counted: ..." */
  why: string;
}

/** `quality.shared_funders`. No `rows` = the read failed; `rows: []` = no
 *  shared funder recorded. */
export interface SharedFunders {
  rows?: SharedFunder[];
  counted?: number;
  not_counted?: number;
  kinds?: FunderKind[];
  rule_version?: number;
  note?: string;
}

/** Each evidence kind in plain words. A kind the server adds and this map
 *  lacks still shows, with its underscores turned to spaces. */
export const KIND_WORDS: Record<string, string> = {
  shared_funder: "shared non-exchange funder",
  recurring_funding: "recurring funding path",
  funding_cluster: "same funding cluster",
  same_deployer: "same deployer",
  co_trading: "co-trading recorded",
  coordinated_buys: "bought together within seconds",
};

export const kindWord = (k: string) => KIND_WORDS[k] ?? k.replace(/_/g, " ");

export const STRENGTH_TONE: Record<string, "info" | "warn" | "muted"> = {
  LIKELY: "warn",
  POSSIBLE: "info",
};

/** The one sentence every operator surface carries. The server's NOTE when
 *  it sent one; this when it did not. */
export const OPERATOR_NOTE =
  "Probably one operator, from observable evidence. Not proof of common ownership, and never verified.";
