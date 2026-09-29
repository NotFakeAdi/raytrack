// DEX Radar: the second way a token gets in, and what it costs.
//
// §16, §17. Radar is a FUNNEL and this page is built to show that rather
// than to list tokens: universe -> cheap filter -> candidate -> escalation
// on evidence. A page that only showed candidates would hide the part that
// matters, which is how few of them there are and why.
//
// THE PRESET TABLE CARRIES ITS OWN WARNING. A preset can be configured
// against a field the free universe does not carry -- a holder floor, most
// obviously, since the deployments feed has no holder count -- and such a
// preset matches nothing FOR EVER while looking like it is working. The
// backend names those in `run_once`, and this page says so on the row
// rather than leaving somebody to wonder why a filter never fires.

import { useUrlState } from "../lib/urlstate";
import { useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, Stat, Table, TokenLink, ago, num, usd,
} from "../lib/ui";

interface Preset {
  id: number;
  name: string;
  chain: string | null;
  enabled: number;
  min_age_sec: number | null;
  max_age_sec: number | null;
  min_mc: number | null;
  max_mc: number | null;
  min_liquidity: number | null;
  min_holders: number | null;
  last_run_ts: number | null;
  last_run_seen: number | null;
}

interface Candidate {
  id: number;
  source: string;
  chain: string;
  token: string;
  symbol: string | null;
  seen_at: number;
  mc: number | null;
  liquidity: number | null;
  holders: number | null;
  age_sec: number | null;
  dex: string | null;
  preset_id: number | null;
  state: string;
  escalated_at: number | null;
  escalate_why: string | null;
  dropped_why: string | null;
}

// HOW a token got here, which is a different question from how it is
// doing. A token a preset found is a discovery; one somebody typed in
// is not, and counting the second as the first would flatter the radar
// with work it did not do -- so the two never share a number.
const SOURCES = [
  { key: "", label: "All" },
  { key: "SWEEP", label: "Found by a preset" },
  { key: "MANUAL", label: "Added by hand" },
  { key: "WATCHLIST", label: "From the watchlist" },
];

const SOURCE_LABEL: Record<string, string> = {
  SWEEP: "preset", MANUAL: "by hand", WATCHLIST: "watchlist",
};

const STATES = [
  { key: "SEEN", label: "Seen" },
  { key: "OBSERVING", label: "Observing" },
  { key: "ESCALATED", label: "Escalated" },
  { key: "DROPPED", label: "Dropped" },
];

function hours(sec: number | null): string {
  if (sec == null) return "—";
  if (sec < 3600) return `${Math.round(sec / 60)}m`;
  if (sec < 86400) return `${Math.round(sec / 3600)}h`;
  return `${Math.round(sec / 86400)}d`;
}

// Which bounds the free universe cannot answer. Kept here rather than
// inferred from data, because a preset that has never run has no evidence
// yet and should still carry the warning the first time it is looked at.
const UNSERVED = ["min_holders", "min_volume"];

function Bounds({ p }: { p: Preset }) {
  const bits: string[] = [];
  // A one-sided bound reads as one-sided. "mc —–$500K" looks like a range
  // whose floor failed to load; "mc ≤ $500K" is what it actually means.
  const span = (label: string, lo: string | null, hi: string | null) => {
    if (lo && hi) bits.push(`${label} ${lo}–${hi}`);
    else if (hi) bits.push(`${label} ≤ ${hi}`);
    else if (lo) bits.push(`${label} ≥ ${lo}`);
  };
  span("age", p.min_age_sec != null ? hours(p.min_age_sec) : null,
       p.max_age_sec != null ? hours(p.max_age_sec) : null);
  span("mc", p.min_mc != null ? usd(p.min_mc) : null,
       p.max_mc != null ? usd(p.max_mc) : null);
  if (p.min_liquidity != null) bits.push(`liq ≥ ${usd(p.min_liquidity)}`);
  if (p.min_holders != null) bits.push(`holders ≥ ${num(p.min_holders)}`);
  return <span className="muted">{bits.join(" · ") || "no bounds"}</span>;
}

export default function Radar() {
  const [state, setState] = useUrlState<string>("state", "SEEN");
  const [source, setSource] = useUrlState<string>("source", "");
  const live = useLive<{ ok: boolean; presets: Preset[]; rows: Candidate[] }>(
    `/product/radar?state=${state}&limit=200`
      + (source ? `&source=${source}` : ""),
    { interval: 90, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  const presets = live.data?.presets ?? [];
  const rows = live.data?.rows ?? [];
  const barren = presets.filter(
    (p) => p.enabled && UNSERVED.some(
      (k) => (p as unknown as Record<string, unknown>)[k] != null));

  return (
    <>
      <div className="page-head">
        <h1>DEX Radar</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                  error={live.error} />
      </div>
      <p className="muted">
        Secondary discovery. It reads the deployments RayTrack already
        collected — no provider calls — and a candidate becomes a real watch
        only when something justifies it.
      </p>

      <section className="kpis">
        <Stat label="Presets" value={num(presets.length)}
              hint={`${presets.filter((p) => p.enabled).length} enabled`} />
        <Stat label={`In state ${state.toLowerCase()}`}
              value={num(rows.length)}
              hint="switch below to see the others" />
        <Stat label="Last sweep saw"
              value={num(presets.reduce(
                (n, p) => Math.max(n, p.last_run_seen ?? 0), 0))}
              hint="tokens considered" />
      </section>

      {barren.length > 0 && (
        <div className="gap-note">
          {barren.length} preset{barren.length === 1 ? "" : "s"} filter on a
          field the free universe does not carry (holders or volume), so
          {barren.length === 1 ? " it matches" : " they match"} nothing until
          a source providing it is added — not because nothing qualifies.
        </div>
      )}

      <Panel title="PRESETS">
        <Body live={live} empty="No presets yet.">
          {(d) => (
            <Table
              head={["Preset", "Chain", "Bounds", "Enabled", "Last run",
                     "Seen"]}
              rows={d.presets.map((p) => {
                const blind = UNSERVED.some(
                  (k) => (p as unknown as Record<string, unknown>)[k] != null);
                return [
                  <>
                    {p.name}{" "}
                    {blind ? <Badge tone="warn">cannot fire</Badge> : null}
                  </>,
                  p.chain ? <Chain chain={p.chain} />
                    : <span className="muted">any</span>,
                  <Bounds p={p} />,
                  p.enabled ? <Badge tone="ok">on</Badge> : <Badge>off</Badge>,
                  p.last_run_ts ? ago(p.last_run_ts)
                    : <span className="muted">never</span>,
                  num(p.last_run_seen),
                ];
              })}
            />
          )}
        </Body>
      </Panel>

      <nav className="chips" aria-label="Candidate state">
        {STATES.map((s) => (
          <button key={s.key} className={s.key === state ? "on" : ""}
                  onClick={() => setState(s.key)}>{s.label}</button>
        ))}
      </nav>
      <nav className="chips" aria-label="How it got here">
        {SOURCES.map((s) => (
          <button key={s.key || "all"} className={s.key === source ? "on" : ""}
                  onClick={() => setSource(s.key)}>{s.label}</button>
        ))}
      </nav>

      <Panel title="CANDIDATES">
        <Body live={live} empty="Nothing in this state.">
          {(d) => (
            <Table
              head={["Token", "How", "Preset", "Seen", "Age", "Market cap",
                     "Liquidity", "DEX", "State", "Why"]}
              rows={d.rows.map((r) => [
                <>
                  <TokenLink chain={r.chain} token={r.token}
                             symbol={r.symbol} />{" "}
                  <Chain chain={r.chain} />
                </>,
                <Badge tone={r.source === "SWEEP" ? undefined : "warn"}>
                  {SOURCE_LABEL[r.source] ?? "preset"}
                </Badge>,
                <span className="muted">
                  {presets.find((p) => p.id === r.preset_id)?.name
                    ?? "—"}
                </span>,
                ago(r.seen_at),
                hours(r.age_sec),
                usd(r.mc),
                usd(r.liquidity),
                r.dex ?? <span className="muted">—</span>,
                <Badge tone={r.state === "ESCALATED" ? "ok"
                  : r.state === "DROPPED" ? undefined : "warn"}>
                  {r.state.toLowerCase()}
                </Badge>,
                <span className="muted">
                  {r.escalate_why || r.dropped_why || "—"}
                </span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </>
  );
}
