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
  /** `kind` / `label`, when the derivation sends them, say what the funder
   *  IS (an exchange, a universal airdrop sender, a real wallet) -- drawn as
   *  a small tag on the wallet page, never inferred here. */
  funders?: { funder: string; fan_out: number | null; kind?: string | null;
              label?: string | null }[];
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
