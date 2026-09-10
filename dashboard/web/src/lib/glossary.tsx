// One place that says what RayTrack's words mean (§26).
//
// The complaint this exists for: "even someone who knows exactly what
// RayTrack does has to decode too many internal terms". The terms are fine —
// they are precise, and several of them exist because a vaguer word was
// wrong. What was missing is that nothing ever said so on the page.
//
// One or two sentences each, deliberately. A paragraph in a tooltip is a
// paragraph nobody reads, and the long version belongs in the docs.
//
// Scores get a second line saying what a HIGH value means, because that is
// the actual question — "Trust 72" is meaningless until you know whether 72
// is good and good at what.

export interface Term {
  what: string;
  /** What a high value means. Scores only. */
  high?: string;
  /** The honest caveat, where one exists. */
  caveat?: string;
}

export const GLOSSARY: Record<string, Term> = {
  // ---- wallet scores ----
  "Wallet Quality": {
    what: "How good this wallet has been at trading, from the positions we could actually measure.",
    high: "Consistently profitable across enough closed positions to mean something.",
    caveat: "Needs closed positions. A wallet still holding everything cannot be graded.",
  },
  "Alpha Quality": {
    what: "Whether this wallet finds good plays early AND makes money on them — both, not either.",
    high: "Early entries that went on to work, repeatedly.",
    caveat: "Early and unprofitable is not alpha; profitable and late is not either.",
  },
  "Discovery Value": {
    what: "How much this wallet has been worth to US — what our own alerts about it went on to do.",
    high: "Alerts triggered by this wallet tended to be worth acting on.",
  },
  Trust: {
    what: "How much of the evidence needed to judge this wallet we actually have.",
    high: "Most of what a verdict needs is present, so the other scores mean what they say.",
    caveat: "This is about our coverage of the wallet, not about the wallet being trustworthy.",
  },
  "Early Entry": {
    what: "How early this wallet tends to buy, measured against the market cap and the age of each token when it entered.",
    high: "Habitually in before the crowd.",
  },
  "Bot Risk": {
    what: "How much this wallet behaves like software: rhythm, repetition, and the hours it keeps.",
    high: "Looks automated.",
    caveat: "Being busy is not being a bot. A very active human scores low here.",
  },
  "Signal Score": {
    what: "The headline number on an alert. Combines how good the wallet looks with how significant the buy was.",
    caveat: "Two 60s can mean different things — a good wallet making a small buy, or an unknown wallet making a large one.",
  },
  "Buy Significance": {
    what: "How big this particular buy was against the token's market cap, its liquidity, and the wallet's own size.",
  },
  "Dormancy Confidence": {
    what: "How strongly this wallet's own history supports calling it dormant.",
    high: "It broke a rhythm it had kept for a long time.",
    caveat: "One previous deployment is a low number however long the gap looks.",
  },

  // ---- deployment intel ----
  "Token Creation": {
    what: "We established that a specific transaction created this token.",
  },
  "First Mint Observed": {
    what: "We saw the token mint from the zero address. That is what a launch looks like — and also what an established token does every time it mints.",
    caveat: "Evidence, not a verdict. Most of these turn out to be existing tokens.",
  },
  "Pool Discovery": {
    what: "A pool appeared for this token. It says the token is now tradeable; it says nothing about when the token was made.",
  },
  "Provider Rate Limited": {
    what: "A data provider refused us for asking too often. Nothing was concluded about the deployment.",
    caveat: "Not a rejection — the candidate comes back.",
  },
  "History Too Deep": {
    what: "The chain will not serve history that far back any more, so the creation can no longer be reached.",
    caveat: "Permanent for this deployment. Ethereum serves about thirteen minutes of it.",
  },

  // ---- lifecycle ----
  Watching: {
    what: "Tell me when a wallet trips a signal on this token.",
  },
  Tracking: {
    what: "Keep checking this token after the event and tell me what happened next.",
    caveat: "Off by default. Watching does not imply tracking, and neither implies the other.",
  },
  Candidate: {
    what: "A wallet RayTrack suggests is worth following. A recommendation, not a decision.",
  },
  Watcher: {
    what: "A wallet you approved. RayTrack monitors it because you said so.",
  },
  Dormant: {
    what: "A wallet that stopped trading and came back, judged against its own rhythm rather than a fixed number of days.",
    caveat: "A wallet that trades every nine days is not dormant on day eleven.",
  },
  Freshie: {
    what: "A newly created wallet buying in.",
  },
  Whale: {
    what: "A wallet large enough that its buy is worth knowing about on size alone.",
  },

  // ---- data states ----
  "Not measured": {
    what: "We have never collected this. It is not zero.",
  },
  Stale: {
    what: "The last reading we have is old. It is shown with its age rather than hidden.",
  },
  "Insufficient sample": {
    what: "Some data exists, but not enough for the number to mean anything.",
  },
  Unsupported: {
    what: "This chain or provider cannot supply it, and never will.",
    caveat: "Not a failure — a limit.",
  },
};

/** A term with its explanation on hover. Falls back to plain text when the
 *  word is not in the glossary, so a typo degrades rather than breaking. */
export function Term({
  name,
  children,
}: {
  name: string;
  children?: React.ReactNode;
}) {
  const t = GLOSSARY[name];
  if (!t) return <>{children ?? name}</>;
  const title = [t.what, t.high ? `High: ${t.high}` : null, t.caveat]
    .filter(Boolean)
    .join("\n\n");
  return (
    <abbr className="term" title={title}>
      {children ?? name}
    </abbr>
  );
}

/** The same explanation as a block, for page headers where there is room to
 *  say it properly rather than hiding it behind a hover. */
export function Explain({ name }: { name: string }) {
  const t = GLOSSARY[name];
  if (!t) return null;
  return (
    <p className="explain">
      <b>{name}</b> — {t.what}
      {t.caveat && <i> {t.caveat}</i>}
    </p>
  );
}
