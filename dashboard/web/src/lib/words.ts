// UPPER_SNAKE as a sentence, for any server word a page has no table for.
//
// It lived in `pages/AutonomousCommon.tsx` and three surviving pages
// imported it from there; that file went with the autonomous engine, so the
// one helper they shared moved here. A status the server sends that nothing
// here knows still RENDERS -- as the raw word, lower-cased -- because a row
// must never vanish for want of a translation.
export const words = (v: string | null | undefined, fallback = "—"): string =>
  v === null || v === undefined || v === ""
    ? fallback
    : String(v).replace(/_/g, " ").toLowerCase();

/** The quality engine's vocabulary, as it appears inside the server's
 *  sentences ("trader quality PROMISING — CONSISTENT or better is the line
 *  for FOLLOW", "not yet: data confidence PARTIAL", "evidence
 *  EARLY_EVIDENCE"). Named, so a token symbol, USD, MC or 90D is never
 *  lower-cased by accident. */
const VERDICT_VOCAB = new Set([
  "NEW", "INSUFFICIENT", "INSUFFICIENT_DATA", "INSUFFICIENT_EVIDENCE",
  "EARLY_EVIDENCE", "MEASURED", "CONSISTENT", "PROVEN", "NOTABLE",
  "EXCEPTIONAL", "UNPROVEN", "PROMISING", "POOR", "INCONSISTENT",
  "DETERIORATING", "ONE_HIT", "FOLLOW", "WATCH", "DO_NOT_FOLLOW", "PARTIAL",
  "VERIFIED", "STRONG", "GOOD", "FLAT", "WEAK", "QUIET", "DORMANT", "ACTIVE",
  "RECENT", "UNKNOWN", "USEFUL", "HIGH_VALUE", "LIFETIME", "SWING",
  "MOMENTUM", "POSITION", "SCALPER", "SNIPER", "ACCUMULATOR", "DISTRIBUTOR",
  "MIXED", "NOT_A_TRADER",
]);

/**
 * A server sentence about a verdict, in plain words: the engine's
 * UPPER_SNAKE words lower-cased ("PROMISING" -> "promising",
 * "EARLY_EVIDENCE" -> "early evidence") and its whole-phrase labels too
 * ("REMOVED BY YOU", "NOT A TRADER", "NOT YET"). The wallet-pages QA
 * (2026-10-15, M10): raw backend values were the explanation on All
 * wallets' verdict hover, the lapse lines and Good wallets' rows.
 */
export function verdictWords(s: string | null | undefined): string {
  if (!s) return "";
  return String(s)
    .replace(/\b(REMOVED BY YOU|NOT A TRADER|NOT YET)\b/g, (m) => m.toLowerCase())
    .replace(/\b[A-Z][A-Z_]{2,}\b/g,
             (m) => (VERDICT_VOCAB.has(m) ? m.replace(/_/g, " ").toLowerCase() : m));
}

/**
 * The evidence rung as an AMOUNT of record. The engine's names for its upper
 * rungs ("CONSISTENT", "PROVEN") are also its trader-quality words, and one
 * wallet page printed "good · consistent", Evidence "Consistent", Trader
 * "consistent" and Lifetime "consistent" -- four meanings of one word (the
 * wallet-pages QA, 2026-10-15, M4). The summary card's tile and Full
 * analysis's Evidence axis both read this, so they cannot drift apart; the
 * rung's own name stays on hover.
 */
const EVIDENCE_WORDS: Record<string, string> = {
  NEW: "none yet", INSUFFICIENT: "too little", EARLY_EVIDENCE: "early",
  MEASURED: "measured", CONSISTENT: "sustained", PROVEN: "extensive",
  NOTABLE: "extensive", EXCEPTIONAL: "extensive",
};

export const evidenceWords = (state: string | null | undefined): string =>
  (state && EVIDENCE_WORDS[state]) || words(state);
// THE JUDGES' VOCABULARY, IN A READER'S WORDS (the 2026-10-15 visual QA,
// D4). An alert's type (`data.record.alert_type`) and a wallet's labels
// (the judges' `labels`) are backend identifiers: Wallet Alerts' Signal
// performance listed "dormant_fresh" and "smart_money", the alert page's
// Labels column "dormant_10d", the Command Centre's type columns the same,
// and a KOL alert was a grey "kol" chip beside "Whale bought". ONE table,
// read by `Signal` (every type and label chip) and the event feeds'
// "what happened" word, so two pages cannot name one type two ways.
const SIGNAL_WORDS: Record<string, string> = {
  whale: "Whale", dormant: "Dormant", fresh: "Fresh",
  dormant_whale: "Dormant whale", dormant_fresh: "Dormant fresh",
  smart_money: "Smart money", kol: "KOL", bot: "Bot", arb: "Arbitrage",
  mm: "Market maker", other: "Other",
  dormant_10d: "Asleep 10+ days", dormant_7d: "Asleep 7+ days",
  exchange: "Exchange", rich: "Rich", new_holder: "New holder",
  tracked_buy: "Tracked buy",
};

/** A type or label as a word ("smart_money" -> "Smart money"). One the
 *  table does not know still renders, sentence-cased without underscores:
 *  a row never vanishes for want of a translation. */
export function signalWord(v: string | null | undefined): string {
  if (!v) return "—";
  const k = String(v).toLowerCase();
  if (SIGNAL_WORDS[k]) return SIGNAL_WORDS[k];
  const s = k.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** WHAT HAPPENED, for an alert of this type: "Whale bought". */
const ALERT_EVENT: Record<string, string> = {
  whale: "Whale bought", dormant: "Dormant wallet woke", fresh: "Fresh wallet bought",
  dormant_whale: "Dormant whale woke", dormant_fresh: "Dormant fresh wallet",
  smart_money: "Smart money bought", kol: "KOL bought", bot: "Bot bought",
  arb: "Arbitrage wallet bought", mm: "Market maker bought", other: "Wallet bought",
};

export function alertEventWord(type: string | null | undefined): string {
  const k = String(type ?? "").toLowerCase();
  return ALERT_EVENT[k] ?? `${signalWord(type)} alert`;
}
