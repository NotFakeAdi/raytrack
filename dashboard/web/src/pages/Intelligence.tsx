// Rankings, and an honest account of what each one is ranked BY.
//
// An empty "top smart money" reads as "no wallet is smart". This page
// used to answer that with "no wallet has enough graded history to
// score on this axis" -- which was itself untrue: nothing has ever
// scored five of these axes, so no history was read to be insufficient.
// `repo.put_score` writes those kinds and has no callers.
//
// They are answered from the LABELS the alert path records instead,
// which is a weaker claim and has to look like one: `basis` rides on
// every row, the column is headed "Seen" rather than "Score", and the
// gaps are printed at the top rather than left for a reader to
// misinterpret.

import { REFRESH, useLive } from "../lib/refresh";
import { download } from "../lib/api";
import { ExportMenu } from "../components/WalletActions";
import {
  Body, Chain, Freshly, Panel, Table, WalletLink, ago, num, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { InsufficientBlock } from "../components/StateBlock";

interface Scored {
  wallet: string; chain: string; score: number | null; computed_at: number;
  worth_usd: number | null; worth_kind: string | null; tx_count: number | null;
  // "score" when a real score exists, "sightings" when the axis is
  // ranked by how often the wallet was SEEN under the label. Five of
  // these axes have never had a scorer, so the distinction is the
  // whole honesty of the panel.
  basis?: "score" | "sightings";
  sightings?: number | null;
}
interface Intel {
  ok: boolean;
  smart_money: Scored[]; bots: Scored[]; kol_like: Scored[];
  traders: Scored[]; whales: Scored[];
  profitable: { chain: string; wallet: string; realised: number;
                tokens: number; buys: number; sells: number }[];
  active: { chain: string; wallet: string; trades: number;
            last_trade: number }[];
  clusters: { id: number; chain: string; kind: string; score: number | null;
              confidence: string; size: number; updated_at: number }[];
  relationships: { chain: string; wallet_a: string; wallet_b: string;
                   kind: string; score: number; confidence: string;
                   updated_at: number }[];
  repeat_signals: { chain: string; wallet: string; appearances: number;
                    tokens: number; last_seen: number }[];
  gaps: string[];
  note: string;
}

function ScoreTable({ rows, chain: _c }: { rows: Scored[]; chain?: string }) {
  const bySighting = (rows ?? []).some((r) => r.basis === "sightings");
  return (
    <>
      {bySighting && (
        <p className="muted small" style={{ margin: "0 0 8px" }}>
          Ranked by <b>how often we saw the label</b>, not by a score —
          nothing scores this axis. A count is not a rating.
        </p>
      )}
      <Table
        dense
        head={["Wallet", "Chain", bySighting ? "Seen" : "Score", "Worth", "Txs"]}
        rows={(rows ?? []).map((r) => [
          <WalletLink chain={r.chain} address={r.wallet} />,
          <Chain chain={r.chain} />,
          // NEVER render a sighting count in a column headed "Score".
          r.basis === "sightings"
            ? <span>{num(r.sightings)}&times;</span>
            : r.score != null ? <b>{r.score.toFixed(0)}</b> : <span>—</span>,
          usd(r.worth_usd),
          num(r.tx_count),
        ])}
        // THE OLD MESSAGE WAS A CLAIM ABOUT HISTORY NOBODY READ. It
        // said "no wallet has enough graded history to score on this
        // axis" while nothing had ever scored the axis at all.
        empty="No wallet has ever been seen under this label, and nothing scores this axis — so this is what we have not recorded, not what we judged and rejected."
      />
    </>
  );
}

export default function Intelligence() {
  const live = useLive<Intel>("/intelligence?limit=15", { interval: REFRESH.slow });

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): the purpose said
          as a sentence (it was the fragment "who the bot knows, and how
          well"), the ONE live pill, Export as the secondary action. */}
      <PageHeader
        title="Behaviour"
        purpose="Who the bot knows, and how well: the wallets each behaviour ranks highest."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
        actions={
          // §25. The page asks for 15 because fifteen fits on a screen;
          // the export asks for the ceiling, because a download limited
          // to the visible rows is a screenshot with a .xlsx extension.
          <ExportMenu run={(fmt) => download(`/intel/behaviour/export?fmt=${fmt}`)} />
        }
      />

      <Body live={live} what="the behaviour rankings">
        {(d) => (
          <>
            {/* What cannot be ranked yet, and why: the shared insufficient
                block (the 2026-10-14 UX brief) -- no conclusion drawn. The
                gaps are SENTENCES (what cannot be ranked and why), one per
                line as the old bulleted list had them: under "Missing",
                joined with " · ", they were one run-on line naming things
                that do not exist (the adopt review, 2026-10-15). */}
            {d.gaps?.length > 0 && (
              <InsufficientBlock title="Some rankings below cannot be produced yet"
                                 reasons={d.gaps} />
            )}

            <div className="grid two">
              <Panel title="Top smart money" note={d.note}>
                <ScoreTable rows={d.smart_money} />
              </Panel>
              <Panel title="Most profitable"
                     note="Realised only, over positions that could be priced.">
                <Table
                  dense
                  head={["Wallet", "Chain", "Realised", "Tokens", "Sells"]}
                  rows={(d.profitable ?? []).map((r) => [
                    <WalletLink chain={r.chain} address={r.wallet} />,
                    <Chain chain={r.chain} />,
                    <span className={r.realised >= 0 ? "ok" : "bad"}>
                      {usd(r.realised)}
                    </span>,
                    num(r.tokens), num(r.sells),
                  ])}
                  empty="No wallet has a closed, priced position yet."
                />
              </Panel>
            </div>

            <div className="grid two">
              <Panel title="Most active">
                <Table
                  dense
                  head={["Wallet", "Chain", "Trades", "Last"]}
                  rows={(d.active ?? []).map((r) => [
                    <WalletLink chain={r.chain} address={r.wallet} />,
                    <Chain chain={r.chain} />,
                    num(r.trades),
                    `${ago(r.last_trade)} ago`,
                  ])}
                  empty="No trades recorded yet."
                />
              </Panel>
              <Panel title="Repeat signal wallets"
                     note="Wallets that have appeared on more than one alert.">
                <Table
                  dense
                  head={["Wallet", "Chain", "Alerts", "Tokens", "Last"]}
                  rows={(d.repeat_signals ?? []).map((r) => [
                    <WalletLink chain={r.chain} address={r.wallet} />,
                    <Chain chain={r.chain} />,
                    <b>{num(r.appearances)}</b>,
                    num(r.tokens),
                    `${ago(r.last_seen)} ago`,
                  ])}
                  empty="No wallet has appeared on two alerts yet."
                />
              </Panel>
            </div>

            <div className="grid three">
              <Panel title="Likely automated"
                     note="A high bot score is not a bad wallet — it is a wallet whose buy says less about anyone's conviction.">
                <ScoreTable rows={d.bots} />
              </Panel>
              <Panel title="KOL-like"
                     note="Behaviour, never identity. This never names a person.">
                <ScoreTable rows={d.kol_like} />
              </Panel>
              <Panel title="Whales" note="Size, not skill.">
                <ScoreTable rows={d.whales} />
              </Panel>
            </div>

            <div className="grid two">
              <Panel title="Newest relationships"
                     note="possible / likely / strong. Common ownership is never claimed.">
                <Table
                  dense
                  head={["A", "B", "Why", "Strength", "Confidence"]}
                  rows={(d.relationships ?? []).map((r) => [
                    <WalletLink chain={r.chain} address={r.wallet_a} />,
                    <WalletLink chain={r.chain} address={r.wallet_b} />,
                    r.kind.replace(/_/g, " "),
                    r.score.toFixed(2),
                    r.confidence,
                  ])}
                  empty="No relationships derived yet."
                />
              </Panel>
              <Panel title="Clusters">
                <Table
                  dense
                  head={["Chain", "Kind", "Size", "Confidence", "Updated"]}
                  rows={(d.clusters ?? []).map((c) => [
                    <Chain chain={c.chain} />,
                    c.kind, num(c.size), c.confidence,
                    `${ago(c.updated_at)} ago`,
                  ])}
                  empty="No clusters derived yet."
                />
              </Panel>
            </div>
          </>
        )}
      </Body>
    </>
  );
}
