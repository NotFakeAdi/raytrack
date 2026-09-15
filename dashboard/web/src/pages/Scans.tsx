import { useNavigate } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Body, Chain, Freshly, Panel, Table, TokenLink, ago, num, short,
} from "../lib/ui";
import ChainOptions from "../components/ChainOptions";
import { useUrlState } from "../lib/urlstate";
import ClearFilters from "../components/ClearFilters";

interface S {
  chain: string; token: string; telegram_id: number | null;
  chat_id: string | null;
  holders_read: number | null; notable: number | null;
  duration_ms: number | null; ok: number; error: string | null; ts: number;
}

const FILTER_KEYS = ["chain", "result"] as const;

export default function Scans() {
  const nav = useNavigate();
  const [chain, setChain] = useUrlState<string>("chain", "");
  const [okOnly, setOkOnly] = useUrlState<string>("result", "");
  const p = new URLSearchParams({ days: "30", limit: "150" });
  if (chain) p.set("chain", chain);
  if (okOnly) p.set("ok", okOnly);
  const live = useLive<{ scans: S[] }>(`/scans?${p}`, {
    interval: REFRESH.steady,
    isEmpty: (d) => !(d as { scans: S[] }).scans?.length,
  });

  return (
    <>
      <div className="page-head">
        <h1>Scans</h1>
        <span className="sub">who scanned what, and how it went</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="filters">
        <label>Chain</label>
        <select value={chain} onChange={(e) => setChain(e.target.value)}>
          <option value="">all</option>
          <ChainOptions />
        </select>
        <label>Result</label>
        <select value={okOnly} onChange={(e) => setOkOnly(e.target.value)}>
          <option value="">any</option>
          <option value="true">succeeded</option>
          <option value="false">failed</option>
        </select>
        <ClearFilters keys={FILTER_KEYS} />
      </div>

      <Panel title="Scan log"
             note="Click a row to see what changed since that room's previous scan of the same token.">
        <Body live={live} empty="No scan recorded in this window.">
          {(d) => (
            <Table
              head={["When", "User", "Token", "Chain", "Holders", "Notable",
                     "Took", "Result"]}
              onRow={(i) => {
                const s = d.scans[i];
                nav(`/admin/scans/detail?chat_id=${encodeURIComponent(
                  s.chat_id ?? "")}&chain=${s.chain}&token=${s.token}`);
              }}
              rows={d.scans.map((s) => [
                `${ago(s.ts)} ago`,
                s.telegram_id
                  ? <span className="mono small">{s.telegram_id}</span>
                  : <span className="muted">—</span>,
                <TokenLink chain={s.chain} token={s.token} symbol={(s as { symbol?: string | null }).symbol} />,
                <Chain chain={s.chain} />,
                num(s.holders_read),
                num(s.notable),
                s.duration_ms ? `${(s.duration_ms / 1000).toFixed(1)}s` : "—",
                s.ok ? <span className="ok">ok</span>
                  : <span className="bad">{short(s.error ?? "failed", 30, 0)}</span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}
