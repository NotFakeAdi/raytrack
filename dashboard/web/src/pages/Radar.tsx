// DEX Radar: the scanner.
//
// §3: "Do NOT treat Radar as 'Choose a coin category.' Treat Radar as
// 'Define exact measurable conditions under which a token becomes
// interesting.'" So the page is CHAIN -> CONDITIONS -> the token universe
// being judged, and the tokens are the primary object on it.
//
// §3A: the three big summary cards (Presets / In State Seen / Last Sweep
// Saw) are gone. They were the loudest thing on a page whose subject is a
// list of tokens, and "3" in 48-point type is not worth the fold it cost.
// The same numbers are one line under the heading, where a count belongs.
//
// §3D and §3E: every token carries its VERDICT and, when it failed, the
// ONE bound that stopped it. A list of everything a token is not is not an
// explanation. "Seen" never means "qualified" -- they are different
// columns, because the first is "we looked at it" and the second is "it
// met your conditions", and conflating them is how a funnel flatters
// itself.
//
// Nothing is computed here. The verdicts come from `services/radar.py`,
// which is the same `passes()` the sweep uses -- a second implementation
// in the browser would drift from the one that actually opens watches.

import { useState } from "react";
import { useUrlState } from "../lib/urlstate";
import { useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, Table, TokenLink, num, usd,
} from "../lib/ui";

interface Row {
  chain: string;
  token: string;
  symbol: string | null;
  mc: number | null;
  liquidity: number | null;
  holders: number | null;
  age_sec: number | null;
  dex: string | null;
  dev_sold: boolean | null;
  passed: boolean;
  matched: string[];
  why: string;
  state: string | null;
}

interface Preset { id: number; name: string; chain: string | null;
                   enabled: number }
interface ChainRow { chain: string; name: string; enabled: boolean }

interface Scan {
  ok: boolean;
  considered: number;
  qualified: number;
  rejected: number;
  why: Record<string, number>;
  rows: Row[];
  filters: string[];
  unfiltered: boolean;
  presets: Preset[];
  chains: ChainRow[];
  bounds: Record<string, number | string>;
}

function hours(sec: number | null): string {
  if (sec == null) return "—";
  if (sec < 3600) return `${Math.round(sec / 60)}m`;
  if (sec < 86400) return `${Math.round(sec / 3600)}h`;
  return `${Math.round(sec / 86400)}d`;
}

// What a token IS, separately from whether it passed. A token can meet
// every condition and already be watched, and the page has to be able to
// say so rather than offering it as a discovery.
function State({ row }: { row: Row }) {
  if (row.state === "watching")
    return <Badge tone="ok">watching</Badge>;
  if (row.state === "escalated") return <Badge tone="ok">escalated</Badge>;
  if (row.state === "dropped") return <Badge>dropped</Badge>;
  if (row.state) return <Badge tone="warn">{row.state}</Badge>;
  return row.passed
    ? <Badge tone="warn">qualified</Badge>
    : <span className="muted">—</span>;
}

export default function Radar() {
  const [chain, setChain] = useUrlState<string>("chain", "");
  const [preset, setPreset] = useUrlState<string>("preset", "");
  const [showRejected, setShowRejected] = useState(false);

  const q = new URLSearchParams({ limit: "200" });
  if (chain) q.set("chain", chain);
  // "" means every enabled filter. "raw" is the unjudged feed, which
  // is a real question and a terrible default for a panel headed
  // QUALIFYING TOKENS.
  if (preset === "raw") q.set("unfiltered", "1");
  else if (preset) q.set("preset_id", preset);
  const live = useLive<Scan>(`/product/radar/scan?${q}`, { interval: 90 });

  const d = live.data;
  const rows = (d?.rows ?? []).filter((r) => showRejected || r.passed);
  const chains = d?.chains ?? [];
  const presets = (d?.presets ?? []).filter((p) => p.enabled);
  // The top reasons tokens failed. §3E in aggregate: if one bound is
  // rejecting everything, that is a misconfigured filter and not a quiet
  // market, and the difference has to be visible without reading 200 rows.
  const why = Object.entries(d?.why ?? {})
    .sort((a, b) => b[1] - a[1]).slice(0, 4);

  return (
    <>
      <div className="page-head">
        <h1>DEX Radar</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>
      {/* The counts, as a line. They were three cards above the fold on a
          page about tokens; a count is context, not the subject. */}
      <p className="muted">
        {d
          ? <>Judged <b>{num(d.considered)}</b> launches against{" "}
              <b>{d.unfiltered ? "nothing"
                : d.filters?.length
                  ? `${d.filters.length} filter${
                      d.filters.length === 1 ? "" : "s"}`
                  : "one filter"}</b> ·{" "}
              <b>{num(d.qualified)}</b> qualified ·{" "}
              {num(d.rejected)} did not. Reads what RayTrack already
              collected — no provider calls.</>
          : <>Reads the launches RayTrack already collected — no provider
              calls.</>}
      </p>

      <div className="scan-bar">
        <label className="scan-field">
          <span>Chain</span>
          <select value={chain} onChange={(e) => setChain(e.target.value)}>
            <option value="">every chain</option>
            {chains.map((c) => (
              <option key={c.chain} value={c.chain}
                      disabled={!c.enabled}>
                {c.chain}{c.enabled ? "" : " (sweep off)"}
              </option>
            ))}
          </select>
        </label>
        <label className="scan-field">
          <span>Conditions</span>
          <select value={preset} onChange={(e) => setPreset(e.target.value)}>
            <option value="">every filter I have on</option>
            {presets.map((p) => (
              <option key={p.id} value={String(p.id)}>{p.name}</option>
            ))}
            <option value="raw">— the raw feed, unjudged —</option>
          </select>
        </label>
        <label className="scan-toggle">
          <input type="checkbox" checked={showRejected}
                 onChange={(e) => setShowRejected(e.target.checked)} />
          <span>show what failed</span>
        </label>
        <a className="ghost tiny" href="/admin/radar/settings">Edit filters</a>
      </div>

      {why.length > 0 && showRejected && (
        <div className="gap-note">
          Mostly rejected for:{" "}
          {why.map(([w, n], i) => (
            <span key={w}>{i ? " · " : ""}<b>{w}</b> ({num(n)})</span>
          ))}
        </div>
      )}

      <Panel
        title={showRejected ? "TOKEN UNIVERSE" : "QUALIFYING TOKENS"}
        note="A token qualifies when it meets every condition you set. Qualified is not the same as watched — escalation still needs a reason, and the Status column says which have one."
      >
        <Body live={live}
              empty={preset
                ? "Nothing in this window met those conditions. Tick “show what failed” to see what was considered."
                : "No launches in the window."}>
          {() => rows.length === 0 ? (
            <p className="empty">
              {d && d.considered > 0
                ? <>None of the {num(d.considered)} launches judged met these
                    conditions. Tick <b>show what failed</b> to see which
                    bound stopped them.</>
                : "No launches in the window."}
            </p>
          ) : (
            <Table
              head={["Token", "Age", "Market cap", "Liquidity", "Holders",
                     "Dev", "Source", "Status", "Verdict"]}
              rows={rows.map((r) => [
                <>
                  <TokenLink chain={r.chain} token={r.token}
                             symbol={r.symbol} />{" "}
                  <Chain chain={r.chain} />
                </>,
                hours(r.age_sec),
                usd(r.mc),
                usd(r.liquidity),
                r.holders == null
                  ? <span className="muted" title="not audited yet">—</span>
                  : num(r.holders),
                r.dev_sold == null
                  ? <span className="muted" title="no trades on record">—</span>
                  : r.dev_sold
                    ? <Badge tone="bad">sold</Badge>
                    : <Badge tone="ok">holding</Badge>,
                r.dex ?? <span className="muted">—</span>,
                <State row={r} />,
                r.passed
                  ? <span className="ok small">
                      {/* WHICH filter, named. "meets every condition"
                          against no conditions read as an endorsement
                          of a minute-old pool holding $900. */}
                      ✓ {r.matched?.length
                        ? r.matched.slice(0, 2).join(", ")
                          + (r.matched.length > 2
                            ? ` +${r.matched.length - 2}` : "")
                        : "no conditions set"}
                    </span>
                  : <span className="muted small" title={r.why}>
                      ✕ {r.why}
                    </span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}
