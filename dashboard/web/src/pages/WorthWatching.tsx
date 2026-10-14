// Worth watching: a RESEARCH list, never a second "good".
//
// The 2026-10-10 report ("it shows only one? earlier it was showing 50 ish")
// added this tier beside Good on the Good wallets page; the 2026-10-11 spec
// took it off ("Do NOT mix unqualified candidates or merely promising wallets
// ('Worth watching') into the Good Wallets roster view ... Worth watching
// belongs in a research view"). It is this page now, in the Wallets More
// menu, over the same one shared list with the label WATCH
// (`wallet_overview.members`, the rule's one home `wallet_roster.watch_sql`):
// MEASURED or better evidence, a positive realised P&L, not vetoed, and NOT
// on the roster -- so a wallet is on Good wallets or here, never both. Never
// announced and never counted as good.

import { PageHeader } from "../components/PageHeader";
import WalletSetTable from "../components/WalletSetTable";

export default function WorthWatching() {
  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the conclusion in one
          line, the rule one hover away; the list's panel has the live pill. */}
      <PageHeader
        title="Worth watching"
        purpose="Measured wallets in profit that are not good yet: a research list, never announced."
        // The list's blurb (a second floating line) is the note's end now.
        note="Measured wallets with a positive realised P&L that are not marked poor, do-not-follow or not a trader, and are not good yet. Never on Good wallets, never announced, never counted as good. A wallet that passes the quality rule moves to Good wallets and leaves this list. Best evidence first; each row says why it is worth watching (its evidence, its realised P&L and its trader verdict). Track opens the tracking form; the export is this list under the same filters."
      />
      <WalletSetTable
        label="WATCH"
        title="Worth watching"
        from="Worth watching"
        track
        empty="No wallet is worth watching yet: none has a measured record with a positive realised P&L that is not already good."
        tableNote="From the worth-watching rule over each wallet's stored verdict. Not good wallets — a dash is unknown, never zero."
      />
    </>
  );
}
