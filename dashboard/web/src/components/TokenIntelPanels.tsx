// Parts 33/34 on the token page: smart-money consensus and early-buyer
// cohorts, from the trades RayTrack recorded. Descriptive; the coverage
// limit is printed on both panels because "3 wallets buying" means three we
// know of, not three in the market.

import { Panel, Stat, Table, WalletLink, num, usd } from "../lib/ui";

interface Side {
  wallets: number; buying: number; selling: number; both: number;
  capital_bought_usd: number; capital_sold_usd: number;
}

export interface Consensus {
  window_days: number;
  all: Side;
  smart: Side;
  scored_wallets: number;
  unscored_wallets: number;
  median_alert_mcap: number | null;
  mcap_basis: string;
  timing_concentration: number | null;
  wallets: { wallet: string; side: string; bought: number; sold: number;
             buys: number; sells: number; smart: number | null }[];
  smart_from: number;
  note: string;
}

export interface EarlyCohorts {
  buckets: { bucket: string; wallets: number; capital_usd: number;
             still_holding: number; exited: number; realised_usd: number | null;
             realised_known: number }[];
  reference: { ts: number; basis: string } | null;
  recurring: { wallet: string; other_early_tokens: number }[];
  note: string;
}

export function ConsensusPanel({ chain, c }: { chain: string; c?: Consensus }) {
  if (!c) return null;
  const a = c.all, s = c.smart;
  return (
    <Panel title={`Smart-money consensus · last ${c.window_days}d`} note={c.note}>
      <div className="stats tight">
        <Stat label="Wallets seen" value={num(a.wallets)}
              hint={`${num(c.scored_wallets)} scored, ${num(c.unscored_wallets)} unscored`} />
        <Stat label="Buying / selling / both"
              value={`${num(a.buying)} / ${num(a.selling)} / ${num(a.both)}`} />
        <Stat label="Capital in / out"
              value={`${usd(a.capital_bought_usd)} / ${usd(a.capital_sold_usd)}`} />
        <Stat label={`Smart (score ${c.smart_from}+)`}
              value={s.wallets ? `${num(s.buying)} buying · ${num(s.selling)} selling` : "none scored this high"} />
        <Stat label="Median alert MC" value={c.median_alert_mcap != null ? usd(c.median_alert_mcap) : "no alert cap"}
              hint={c.mcap_basis} />
        <Stat label="Timing concentration"
              value={c.timing_concentration != null ? `${(c.timing_concentration * 100).toFixed(0)}% in one hour` : "no buys"}
              hint="share of recorded buys that landed in the busiest hour" />
      </div>
      <Table
        dense
        head={["Wallet", "Side", "Bought", "Sold", "Smart"]}
        rows={c.wallets.map((w) => [
          <WalletLink key="w" chain={chain} address={w.wallet} from="Token consensus" />,
          w.side, usd(w.bought), usd(w.sold),
          w.smart != null ? num(Math.round(w.smart)) : <span key="u" className="muted">unscored</span>,
        ])}
        empty="No recorded trades on this token in the window."
      />
    </Panel>
  );
}

export function EarlyCohortsPanel({ chain, e }: { chain: string; e?: EarlyCohorts }) {
  if (!e) return null;
  return (
    <Panel title="Early-buyer cohorts" note={e.note}>
      <Table
        dense
        head={["Entered", "Wallets", "Capital", "Still holding", "Exited", "Realised"]}
        rows={e.buckets.map((b) => [
          b.bucket, num(b.wallets), usd(b.capital_usd), num(b.still_holding),
          num(b.exited),
          b.realised_usd == null
            ? <span key="r" className="muted">{b.exited ? "cost unknown" : "none exited"}</span>
            : usd(b.realised_usd),
        ])}
        empty="No recorded buys of this token yet."
      />
      {e.recurring.length > 0 && (
        <Table
          dense
          head={["Recurring early buyer", "Other tokens it was early on"]}
          rows={e.recurring.map((r) => [
            <WalletLink key="w" chain={chain} address={r.wallet} from="Early cohorts" />,
            num(r.other_early_tokens),
          ])}
        />
      )}
    </Panel>
  );
}
