// Freshies (section 69): wallets whose stored verdict marks them FRESHIE --
// bought early in their own life, decided by the quality engine from the
// wallet's first transaction (or a stored fresh label from the alert judge
// or a scan). The overview's Freshies tile counts exactly these rows.

import WalletSetTable from "../components/WalletSetTable";

export default function Freshies() {
  return (
    <>
      <div className="page-head">
        <h1>Freshies</h1>
        <span className="sub">
          New wallets that started buying soon after their first transaction. Fresh says how
          young a wallet is, not how good it is — the evidence and trader verdicts beside each
          row say that.
        </span>
      </div>
      <WalletSetTable
        label="FRESHIE"
        title="Freshies"
        from="Freshies"
        defaultOrder="recent"
        blurb="Each row is a stored verdict marked FRESHIE: its first buy came within days of its first transaction, with few transactions in all. Newest first."
      />
    </>
  );
}
