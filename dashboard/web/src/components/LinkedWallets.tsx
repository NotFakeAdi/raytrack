// The wallet page's "Linked wallets" panel: shown only when the wallet sits
// in an operator group (`/intel/operators/wallet`, a stored read).
//
// The wording is the evidence and its strength, nothing more. "Probably one
// operator" is what the derivation can support; "the same person", "a sybil"
// or "verified" are claims it cannot, and a wallet page is read by people who
// act on what it says.

import { Link } from "react-router-dom";
import {
  OPERATOR_NOTE, STRENGTH_TONE, kindWord, type OperatorGroup,
} from "../lib/operators";
import { Badge, Panel, Table, WalletLink, ago, short } from "../lib/ui";

const same = (chain: string, a: string, b: string) =>
  chain === "solana" ? a === b : a.toLowerCase() === b.toLowerCase();

export function LinkedWallets({ chain, address, group }: {
  chain: string; address: string; group: OperatorGroup;
}) {
  const others = group.wallets.filter((w) => !same(chain, w, address));
  const mineKey = Object.keys(group.links ?? {}).find((k) => same(chain, k, address));
  const direct = new Map(((mineKey && group.links?.[mineKey]) || [])
    .map((l) => [l.wallet.toLowerCase(), l]));
  const ev = group.evidence ?? {};
  return (
    <Panel title="Linked wallets"
           note={group.note || OPERATOR_NOTE}
           actions={<Link className="button-link" to={`/admin/operators?view=${encodeURIComponent(group.operator_id)}`}>
             Open group
           </Link>}>
      <p>
        <Badge tone={STRENGTH_TONE[group.strength] ?? "muted"}
               title="POSSIBLE: one family of evidence. LIKELY: independent families agree.">
          {group.strength.toLowerCase()}
        </Badge>{" "}
        This wallet is one of <b>{group.size}</b> wallets that observable evidence suggests
        are probably run by one operator
        {ev.families?.length ? <> — evidence from {ev.families.join(", ")}</> : null}.
      </p>
      {group.summary && <p className="muted small">{group.summary}</p>}
      <Table
        dense
        head={["Wallet", "Linked to this one by", "Strength"]}
        rows={others.map((w) => {
          const l = direct.get(w.toLowerCase());
          return [
            <WalletLink chain={chain} address={w} from="Operators" />,
            l ? l.kinds.map(kindWord).join(", ")
              : <span className="muted">through another member of the group</span>,
            l ? <Badge tone={STRENGTH_TONE[l.strength] ?? "muted"}>{l.strength.toLowerCase()}</Badge>
              : <span className="muted">—</span>,
          ];
        })}
        empty="No other member is stored for this group."
      />
      {!!ev.funders?.length && (
        <p className="muted small">
          Shared funder{ev.funders.length > 1 ? "s" : ""}:{" "}
          {ev.funders.map((f) => `${short(f.funder, 6, 4)}${f.fan_out != null ? ` (fan-out ${f.fan_out})` : ""}`).join(" · ")}
        </p>
      )}
      <p className="muted small">
        Group {group.operator_id}
        {group.computed_at ? ` · derived ${ago(group.computed_at)} ago` : ""}. Top Wallets lists
        the group once, through its best-placed member.
      </p>
    </Panel>
  );
}
