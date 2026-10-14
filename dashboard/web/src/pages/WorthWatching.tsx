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

import WalletSetTable from "../components/WalletSetTable";

export default function WorthWatching() {
  return (
    <>
      <div className="page-head">
        <h1>Worth watching</h1>
        <span className="sub">
          Measured wallets with a positive realised P&amp;L that are not marked poor, do-not-follow
          or not a trader, and are not good yet. A research list: never on Good wallets, never
          announced, never counted as good. A wallet that passes the quality rule moves to Good
          wallets and leaves this list.
        </span>
      </div>
      <WalletSetTable
        label="WATCH"
        title="Worth watching"
        from="Worth watching"
        track
        blurb="Best evidence first. Each row says why it is worth watching: its evidence, its realised P&L and its trader verdict. Track opens the tracking form; the export is this list under the same filters."
        empty="No wallet is worth watching yet: none has a measured record with a positive realised P&L that is not already good."
        tableNote="From the worth-watching rule over each wallet's stored verdict. Not good wallets — a dash is unknown, never zero."
      />
    </>
  );
}
