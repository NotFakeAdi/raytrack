// Freshies (section 69): wallets whose stored verdict marks them FRESHIE --
// bought early in their own life, decided by the quality engine from the
// wallet's first transaction (or a stored fresh label from the alert judge
// or a scan). The overview's Freshies tile counts exactly these rows.

import { PageHeader } from "../components/PageHeader";
import WalletSetTable from "../components/WalletSetTable";

export default function Freshies() {
  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): ONE line of purpose,
          the method and the caveat one hover away -- the list's blurb was a
          second floating line under it. The list's own panel carries its
          live pill, so the header draws none (one read, one pill). */}
      <PageHeader
        purpose="New wallets that started buying soon after their first transaction."
        note="Each row is a stored verdict marked FRESHIE: its first buy came within days of its first transaction, with few transactions in all. Newest first. Fresh says how young a wallet is, not how good it is — the evidence and trader verdicts beside each row say that."
      />
      <WalletSetTable
        label="FRESHIE"
        title="Freshies"
        from="Freshies"
        defaultOrder="recent"
      />
    </>
  );
}
