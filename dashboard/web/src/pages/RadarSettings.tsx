// The radar's controls: chains, presets, and the tokens you choose yourself.
//
// Asked for as: "need a editing page here, to edit chain, all presets of
// watching, to turn off turn on any chain, adding specific ca's to radar,
// also link / watchlist ca's to radar directly but in a diff category".
//
// FOUR CONTROLS, IN THE ORDER THEY OUTRANK EACH OTHER. A chain switched
// off means nothing on it is swept whatever the presets say, so chains
// come first; a preset is the filter inside a chain; and the last two put
// a token on the radar with no filter at all, which is why they sit apart
// from the two that do the filtering.
//
// NOTHING HERE COMPUTES. Every button posts to `/product/radar/*` and the
// arithmetic stays in `services/radar.py` -- an address normalised in the
// browser would be normalised differently from one arriving through
// Telegram, and a bound evaluated here would be a second radar reachable
// only from the web.
//
// THE DRAFTS LIVE IN THIS COMPONENT, keyed by preset id, rather than in a
// row component of their own: `Table` takes an array of CELLS per row, so
// a row cannot be one component holding its own state without breaking
// the table's shape. One draft map is also what makes "only send what
// changed" possible, which is the rule below that matters most.

import { useState } from "react";
import { useLive } from "../lib/refresh";
import {
  Action, Badge, Body, Chain, Freshly, Panel, Table, ago, num,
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

interface ChainRow { chain: string; name: string; enabled: boolean }

// The bounds an operator actually sets, with the unit they think in. Hours
// rather than seconds: the store keeps seconds because that is what the
// filter arithmetic wants, and nobody types 172800.
const BOUNDS = [
  { key: "min_age_sec", label: "min age (h)", hours: true },
  { key: "max_age_sec", label: "max age (h)", hours: true },
  { key: "min_mc", label: "min mc ($)", hours: false },
  { key: "max_mc", label: "max mc ($)", hours: false },
  { key: "min_liquidity", label: "min liq ($)", hours: false },
  { key: "min_holders", label: "min holders", hours: false },
] as const;

const CHAINS = ["solana", "ethereum", "base", "bnb", "robinhood"];

type Draft = Record<string, string>;

export default function RadarSettings() {
  const live = useLive<{ ok: boolean; presets: Preset[]; chains: ChainRow[] }>(
    "/product/radar?state=SEEN&limit=1",
    { interval: 120 },
  );
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [name, setName] = useState("");
  const [chain, setChain] = useState("solana");
  const [token, setToken] = useState("");
  const presets = live.data?.presets ?? [];
  const chains = live.data?.chains ?? [];

  const edit = (id: number, key: string, v: string) =>
    setDrafts((d) => ({ ...d, [id]: { ...(d[id] ?? {}), [key]: v } }));
  const clear = (id: number) =>
    setDrafts((d) => { const n = { ...d }; delete n[id]; return n; });

  // ONLY WHAT CHANGED IS SENT. Posting every field every time would turn a
  // box somebody never touched into "remove this bound", which WIDENS a
  // filter rather than leaving it alone -- the one failure mode here that
  // costs provider calls instead of just being wrong.
  const bodyFor = (p: Preset): Record<string, unknown> => {
    const d = drafts[p.id] ?? {};
    const body: Record<string, unknown> = { id: p.id };
    for (const [k, v] of Object.entries(d)) {
      if (k === "name") body.name = v.trim() || p.name;
      else if (k === "chain") body.chain = v || null;
      else if (v.trim() === "") body[k] = null;
      else {
        const b = BOUNDS.find((x) => x.key === k);
        const n = Number(v);
        if (Number.isFinite(n)) body[k] = b?.hours ? n * 3600 : n;
      }
    }
    return body;
  };

  const shown = (p: Preset, key: string, hours: boolean) => {
    const d = drafts[p.id]?.[key];
    if (d !== undefined) return d;
    const raw = p[key as keyof Preset] as number | null;
    return raw == null ? "" : String(hours ? raw / 3600 : raw);
  };

  return (
    <>
      <div className="page-head">
        <h1>Radar Controls</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>
      <p className="muted">
        What the radar sweeps, what it looks for, and the tokens you put on
        it yourself. A chain switched off is not swept whatever the presets
        say.
      </p>

      <Panel title="CHAINS"
             note="Outranks every preset. A chain switched off is not read at all, so nothing on it is counted as considered — rather than counted and rejected.">
        <Body live={live} empty="No chains.">
          {() => (
            <Table
              head={["Chain", "Sweeping", ""]}
              rows={chains.map((c) => [
                <Chain chain={c.chain} />,
                c.enabled ? <Badge tone="ok">on</Badge> : <Badge>off</Badge>,
                <Action label={c.enabled ? "Turn off" : "Turn on"}
                        path="/product/radar/chain"
                        body={{ chain: c.chain, on: !c.enabled }}
                        onDone={live.reload} />,
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="PRESETS"
             note="Blank means no bound. Ages are in hours. Only the fields you change are sent, so an untouched box never removes a bound.">
        <Body live={live} empty="No presets yet.">
          {() => (
            <Table
              head={["Name", "Chain", ...BOUNDS.map((b) => b.label),
                     "Last run", "Seen", ""]}
              rows={presets.map((p) => {
                const dirty = Object.keys(drafts[p.id] ?? {}).length > 0;
                return [
                  <input className="cell-input" aria-label={`${p.name} name`}
                         value={shown(p, "name", false)}
                         onChange={(e) => edit(p.id, "name", e.target.value)} />,
                  <select className="cell-input" aria-label={`${p.name} chain`}
                          value={drafts[p.id]?.chain ?? (p.chain ?? "")}
                          onChange={(e) => edit(p.id, "chain", e.target.value)}>
                    <option value="">any</option>
                    {CHAINS.map((c) => <option key={c} value={c}>{c}</option>)}
                  </select>,
                  ...BOUNDS.map((b) => (
                    <input className="cell-input" inputMode="decimal"
                           placeholder="—" aria-label={`${p.name} ${b.label}`}
                           value={shown(p, b.key, b.hours)}
                           onChange={(e) => edit(p.id, b.key, e.target.value)} />
                  )),
                  p.last_run_ts ? ago(p.last_run_ts)
                    : <span className="muted">never</span>,
                  num(p.last_run_seen),
                  <span className="row-actions">
                    {dirty ? (
                      <Action label="Save" path="/product/radar/preset"
                              body={bodyFor(p)}
                              onDone={() => { clear(p.id); live.reload(); }} />
                    ) : (
                      <Action label={p.enabled ? "Turn off" : "Turn on"}
                              path={`/product/radar/preset/${p.id}/enabled`}
                              body={{ on: !p.enabled }} onDone={live.reload} />
                    )}
                    <Action label="Delete" danger body={{}}
                            path={`/product/radar/preset/${p.id}`}
                            confirm={`Delete "${p.name}"? The candidates only it found go with it; anything already escalated stays.`}
                            onDone={live.reload} />
                  </span>,
                ];
              })}
            />
          )}
        </Body>
      </Panel>

      <Panel title="NEW PRESET">
        <div className="inline-form">
          <input value={name} placeholder="name" aria-label="new preset name"
                 onChange={(e) => setName(e.target.value)} />
          <Action label="Create" path="/product/radar/preset" body={{ name }}
                  onDone={() => { setName(""); live.reload(); }} />
        </div>
        <p className="muted">
          A new preset arrives switched on with no bounds, so it matches
          everything on every enabled chain until you give it some.
        </p>
      </Panel>

      <Panel title="PUT A TOKEN ON THE RADAR"
             note="It lands as a candidate, not as a watch. Escalation is still the only way onto the watchlist and it still records a reason.">
        <div className="inline-form">
          <select value={chain} aria-label="chain"
                  onChange={(e) => setChain(e.target.value)}>
            {CHAINS.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <input value={token} placeholder="contract address"
                 aria-label="contract address"
                 onChange={(e) => setToken(e.target.value)} />
          <Action label="Add" path="/product/radar/candidate"
                  body={{ chain, token, why: "added by hand" }}
                  onDone={() => { setToken(""); live.reload(); }} />
        </div>
      </Panel>

      <Panel title="LINK THE WATCHLIST"
             note="A mirror, not a move. The watch stays the authority on its own token, and these arrive under their own category so the radar is never credited with finding them.">
        <div className="inline-form">
          <Action label="Link open watches"
                  path="/product/radar/link-watchlist" body={{ limit: 100 }}
                  onDone={live.reload} />
        </div>
      </Panel>
    </>
  );
}
