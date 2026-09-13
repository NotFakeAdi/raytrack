// The high-value feed: what actually happened that somebody should look at.
//
// §33, and the sentence that decides the whole design: **do not turn this into
// a raw transaction feed.** So the rows are selected by THRESHOLD, not by
// recency — an event that would not make somebody look does not appear, however
// recent it is. The thresholds are printed at the top rather than hidden in
// the service, because a feed whose bar nobody can see is a feed nobody can
// calibrate against.
//
// The Activity page is still the firehose. This is the opposite of it.

import { Link, useNavigate } from "react-router-dom";
import { useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, Signal, TokenLink, WalletLink,
  ago, stamp, usd,
} from "../lib/ui";
import ChainOptions from "../components/ChainOptions";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";

interface Event {
  kind: string;
  ts: number;
  why: string;
  also?: string[];
  chain?: string;
  wallet?: string;
  token?: string | null;
  symbol?: string | null;
  alert_id?: number | null;
  alert_type?: string | null;
  signal_score?: number | null;
  buy_usd?: number | null;
  worth_usd?: number | null;
  discovery_value?: number | null;
  status?: string;
  reason?: string | null;
  changed_by?: string | null;
  wallet_b?: string;
  relation?: string;
  confidence?: string;
}

const TONE: Record<string, "ok" | "warn" | "info" | "muted"> = {
  HIGH_SCORE_SIGNAL: "ok",
  LARGE_POSITION: "warn",
  WHALE_EVENT: "warn",
  NEW_CANDIDATE: "ok",
  PROMOTION: "info",
  RELATIONSHIP: "muted",
};

const LABEL: Record<string, string> = {
  HIGH_SCORE_SIGNAL: "High-score signal",
  LARGE_POSITION: "Large position",
  WHALE_EVENT: "Whale event",
  NEW_CANDIDATE: "New candidate",
  PROMOTION: "Promotion",
  RELATIONSHIP: "Relationship",
};

const SPANS: [string, number][] = [
  ["24h", 86400],
  ["7d", 604800],
  ["30d", 2592000],
];

const FILTER_KEYS = ["span", "chain", "kind"] as const;

export default function Alpha() {
  const nav = useNavigate();
  const [span, setSpan] = useUrlNumber("span", 604800);
  const [chain, setChain] = useUrlState<string>("chain", "");
  const [kind, setKind] = useUrlState<string>("kind", "");

  const since = Math.floor(Date.now() / 1000) - span;
  const p = new URLSearchParams({ limit: "80", since_ts: String(since) });
  if (chain) p.set("chain", chain);
  const live = useLive<{ rows: Event[]; thresholds: Record<string, number> }>(
    `/intel/alpha?${p}`,
    { interval: 45, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  const th = live.data?.thresholds;

  return (
    <>
      <div className="page-head">
        <h1>Alpha feed</h1>
        <span className="sub">only the events worth interrupting for</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="filters wrap">
        <label>Since</label>
        {SPANS.map(([l, s]) => (
          <button key={l} className={span === s ? "active" : ""} onClick={() => setSpan(s)}>
            {l}
          </button>
        ))}
        <label>Chain</label>
        <select value={chain} onChange={(e) => setChain(e.target.value)}>
          <option value="">all</option>
          <ChainOptions />
        </select>
        <label>Kind</label>
        <select value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">everything</option>
          {Object.entries(LABEL).map(([k, l]) => (
            <option key={k} value={k}>{l}</option>
          ))}
        </select>
        <ClearFilters keys={FILTER_KEYS} />
        {th && (
          <span className="note">
            Bar: signal ≥ {th.min_signal} · buy ≥ {usd(th.min_buy_usd)} · wallet
            worth ≥ {usd(th.min_worth_usd)}. Anything quieter is on Activity.
          </span>
        )}
      </div>

      <Panel title="Feed">
        <Body
          live={live}
          empty="Nothing has cleared the bar in this window. That is a quiet market or a quiet watchlist — the Activity page shows whether anything else is moving."
        >
          {(d) => (
            <ul className="feed">
              {d.rows
                .filter((e) => !kind || e.kind === kind)
                .map((e, i) => (
                  <li
                    key={i}
                    className={`feed-row ${e.wallet ? "clickable" : ""}`}
                    onClick={
                      e.wallet && e.chain
                        ? () => nav(`/admin/wallets/${e.chain}/${e.wallet}`)
                        : undefined
                    }
                  >
                    <span className="f-when" title={stamp(e.ts)}>
                      {ago(e.ts)} ago
                    </span>
                    <Badge tone={TONE[e.kind] ?? "muted"}>
                      {LABEL[e.kind] ?? e.kind}
                    </Badge>
                    {e.chain && <Chain chain={e.chain} />}
                    {e.wallet && e.chain && (
                      <WalletLink chain={e.chain} address={e.wallet} />
                    )}
                    {e.token && e.chain && (
                      <TokenLink chain={e.chain} token={e.token} symbol={e.symbol} />
                    )}
                    {e.alert_type && <Signal kind={e.alert_type} />}
                    <span className="f-why">{e.why}</span>
                    {(e.also ?? []).map((a) => (
                      <span key={a} className="muted small">
                        · {a}
                      </span>
                    ))}
                    {e.alert_id ? (
                      <Link to={`/admin/alerts/${e.alert_id}`} className="f-link"
                            onClick={(ev) => ev.stopPropagation()}>
                        alert →
                      </Link>
                    ) : null}
                  </li>
                ))}
            </ul>
          )}
        </Body>
      </Panel>
    </>
  );
}
