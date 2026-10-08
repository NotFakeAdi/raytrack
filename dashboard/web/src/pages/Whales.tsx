// Whales and Rich (section 69): wallets whose stored verdict puts them in a
// size tier -- WHALE at $100K+, RICH at $20K-$100K, from the largest KNOWN
// figure (an unknown value is never read as small). One page, two tabs,
// because they are one question asked at two sizes; the overview's Whales
// and Rich tiles each open their own tab and count exactly its rows.

import WalletSetTable from "../components/WalletSetTable";
import { Tabs } from "../lib/ui";
import { useUrlState } from "../lib/urlstate";

const TABS: [string, string][] = [["whale", "Whales"], ["rich", "Rich"]];

export default function Whales() {
  const [tab, setTab] = useUrlState<string>("tab", "whale", TABS.map(([k]) => k));
  const rich = tab === "rich";
  return (
    <>
      <div className="page-head">
        <h1>Whales</h1>
        <span className="sub">
          Wallets by size: whales hold $100K or more by their largest known figure, rich wallets
          $20K–$100K. Size says what a wallet can move, not how well it trades.
        </span>
      </div>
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
        blurb={rich
          ? "Each row is a stored verdict marked RICH: its largest known figure is $20K–$100K. Largest first."
          : "Each row is a stored verdict marked WHALE: its largest known figure is $100K or more. Largest first."}
      />
    </>
  );
}
