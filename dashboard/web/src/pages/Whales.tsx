// Whales and Rich (section 69): wallets whose stored verdict puts them in a
// size tier -- WHALE at $100K+, RICH at $20K-$100K, from the largest KNOWN
// figure (an unknown value is never read as small). One page, two tabs,
// because they are one question asked at two sizes; the overview's Whales
// and Rich tiles each open their own tab and count exactly its rows.

import { PageHeader } from "../components/PageHeader";
import WalletSetTable from "../components/WalletSetTable";
import { Tabs } from "../lib/ui";
import { useUrlState } from "../lib/urlstate";

const TABS: [string, string][] = [["whale", "Whales"], ["rich", "Rich"]];

export default function Whales() {
  const [tab, setTab] = useUrlState<string>("tab", "whale", TABS.map(([k]) => k));
  const rich = tab === "rich";
  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief); the list's panel
          carries the one live pill. What each tab lists is the note, one
          hover away -- it was a second floating line (the list's blurb). */}
      <PageHeader
        purpose="Wallets by size: whales hold $100K or more, rich wallets $20K–$100K."
        note={`${rich
          ? "Each row is a stored verdict marked RICH: its largest known figure is $20K–$100K."
          : "Each row is a stored verdict marked WHALE: its largest known figure is $100K or more."} Largest first. Sized by the largest KNOWN figure, so an unknown value is never read as small. Size says what a wallet can move, not how well it trades.`}
      />
      <div className="filters wrap">
        <Tabs value={tab} onChange={setTab} options={TABS} />
      </div>
      {/* `key`: the two tabs are two lists, so a tab switch is a fresh
          table (its own column choice and scroll), not a re-filter. */}
      <WalletSetTable
        key={tab}
        label={rich ? "RICH" : "WHALE"}
        title={rich ? "Rich wallets" : "Whales"}
        from={rich ? "Rich" : "Whales"}
        defaultOrder="worth"
      />
    </>
  );
}
