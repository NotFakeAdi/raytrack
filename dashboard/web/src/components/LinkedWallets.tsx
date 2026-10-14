// The wallet page's "Linked wallets" panel: shown only when the wallet sits
// in an operator group (the page's one document carries it as
// `quality.operator_group`, a stored read).
//
// The wording is the evidence and its strength, nothing more. "Probably one
// operator" is what the derivation can support; "the same person", "a sybil"
// or a proven link are claims it cannot, and a wallet page is read by people
// who act on what it says.
//
// CONCISE (owner, 2026-10-14, of a 25-row table mostly reading "through
// another member of the group"): one summary line, at most five DIRECT links
// -- strongest first -- and the shared funders with whatever the derivation
// says each one IS. The component draws what the payload carries and infers
// nothing: whether a funder is an exchange or a universal airdrop sender is
// the derivation's call (`funders[].kind` / `label`), shown as a tag.

import { Link } from "react-router-dom";
import {
  OPERATOR_NOTE, STRENGTH_TONE, kindWord, type OperatorGroup, type SharedFunders,
} from "../lib/operators";
import { Badge, Panel, Table, WalletLink, ago, num, short } from "../lib/ui";

const same = (chain: string, a: string, b: string) =>
  chain === "solana" ? a === b : a.toLowerCase() === b.toLowerCase();

/** How many direct links the panel lists; the rest are one click away. */
const SHOWN = 5;
const RANK: Record<string, number> = { LIKELY: 2, POSSIBLE: 1 };

/** A funder kind that makes a shared funder WEAK evidence of one operator
 *  (many unrelated wallets share an exchange or an airdrop sender) is toned
 *  as a caution; every other kind is a plain tag. */
const WEAK_FUNDER = /exchange|cex|airdrop|distribut|universal|bridge|router/i;

export function LinkedWallets({ chain, address, group }: {
  chain: string; address: string; group: OperatorGroup;
}) {
  const others = group.wallets.filter((w) => !same(chain, w, address));
  const mineKey = Object.keys(group.links ?? {}).find((k) => same(chain, k, address));
  const mine = (mineKey && group.links?.[mineKey]) || [];
  const direct = others
    .map((w) => ({ w, l: mine.find((x) => same(chain, x.wallet, w)) }))
    .filter((x): x is { w: string; l: NonNullable<typeof x.l> } => !!x.l)
    .sort((a, b) => (RANK[b.l.strength] ?? 0) - (RANK[a.l.strength] ?? 0)
      || b.l.kinds.length - a.l.kinds.length);
  const through = others.length - direct.length;
  const ev = group.evidence ?? {};
  const funders = ev.funders ?? [];
  return (
    <Panel title="Linked wallets"
           note={group.note || OPERATOR_NOTE}
           actions={<Link className="button-link" to={`/admin/operators?view=${encodeURIComponent(group.operator_id)}`}>
             Open group
           </Link>}>
      <p className="wd-line">
        <Badge tone={STRENGTH_TONE[group.strength] ?? "muted"}
               title="POSSIBLE: one family of evidence. LIKELY: independent families agree.">
          {group.strength.toLowerCase()}
        </Badge>
        <span>
          One of <b>{num(group.size)}</b> wallets probably run by one operator
          {ev.families?.length ? <> — evidence from {ev.families.join(", ")}</> : null}
          {direct.length ? <> · {num(direct.length)} linked to this one directly</> : null}
          {through > 0 ? <> · {num(through)} only through other members</> : null}
          {group.computed_at ? <span className="muted"> · derived {ago(group.computed_at)} ago</span> : null}
        </span>
      </p>
      {!!direct.length && (
        <Table
          dense
          head={["Wallet", "Linked to this one by", "Strength"]}
          rows={direct.slice(0, SHOWN).map(({ w, l }) => [
            <WalletLink chain={chain} address={w} from="Operators" />,
            l.kinds.map(kindWord).join(", "),
            <Badge tone={STRENGTH_TONE[l.strength] ?? "muted"}>{l.strength.toLowerCase()}</Badge>,
          ])}
        />
      )}
      {direct.length > SHOWN && (
        <p className="muted small">{num(direct.length - SHOWN)} more direct links in the group.</p>
      )}
      {!!funders.length && (
        <p className="wd-line small">
          <span className="muted">Shared funder{funders.length > 1 ? "s" : ""}:</span>
          {funders.slice(0, 3).map((f) => (
            <span key={f.funder} className="wd-funder" title={f.funder}>
              <code>{short(f.funder, 6, 4)}</code>
              {f.fan_out != null && <span className="muted"> funded {num(f.fan_out)}</span>}
              {(f.label || f.kind) && (
                <Badge tone={WEAK_FUNDER.test(`${f.kind ?? ""} ${f.label ?? ""}`) ? "warn" : "muted"}
                       title="what the derivation says this funder is">
                  {(f.label || f.kind || "").replace(/_/g, " ").toLowerCase()}
                </Badge>
              )}
            </span>
          ))}
          {funders.length > 3 && <span className="muted">+{num(funders.length - 3)} more</span>}
        </p>
      )}
    </Panel>
  );
}

/**
 * EVERY SHARED FUNDER of the wallet, with what the derivation says it IS
 * (owner, 2026-10-14: "see if it's actually a real wallet or a universal
 * airdrop wallet, or a potential exchange wallet"). Drawn even when no group
 * survived, so a link that was refused is SAID ("not counted") instead of
 * silently missing. Fan-out is a floor (stored funding only). At most five
 * rows; the rest are counted.
 */
export function SharedFundersPanel({ chain, f }: { chain: string; f: SharedFunders }) {
  const rows = f.rows ?? [];
  if (!rows.length) return null;
  const shown = rows.slice(0, SHOWN);
  return (
    <Panel title="Shared funders"
           note={`${num(f.counted ?? 0)} counted as a link · ${num(f.not_counted ?? 0)} not counted`}>
      <Table head={["Funder", "What it is", "Wallets funded", "Link"]}
             rows={shown.map((r) => [
               <WalletLink key="w" chain={chain} address={r.funder} />,
               <span key="k" title={r.why}>
                 <Badge tone={r.counted ? "info" : "warn"}>
                   {r.word ?? (r.kind ? kindWord(r.kind) : "not classified yet")}
                 </Badge>
               </span>,
               <span key="n" className="muted small">at least {num(r.fan_out)}</span>,
               r.counted ? <Badge key="c" tone="ok">counted</Badge>
                 : <span key="c" className="muted small" title={r.why}>not counted</span>,
             ])} />
      {rows.length > shown.length && (
        <p className="muted small">{num(rows.length - shown.length)} more shared funders.</p>
      )}
    </Panel>
  );
}
