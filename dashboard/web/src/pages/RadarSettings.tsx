// The radar's controls: chains, presets, and the tokens you choose yourself.
//
// Asked for as: "need a editing page here, to edit chain, all presets of
// watching, to turn off turn on any chain, adding specific ca's to radar,
// also link / watchlist ca's to radar directly but in a diff category",
// then: "add more presets and improve this overall. Also Presets must
// include like market cap 'from to to', fees paid, dev sold etc? cto or
// not? Like we get presets on axiom or terminal trading app."
//
// A CARD PER PRESET, NOT A ROW. The first version was a twelve-column
// table and it asked you to count headers to work out which box you were
// typing in. A range has to look like one, too: "min mc" and "max mc" as
// two separate columns is the same pair of numbers saying less.
//
// WHAT IS NOT HERE IS DELIBERATE. Fees paid and CTO are not fields this
// bot holds, from any source, and a filter on a number nothing can supply
// would match nothing for ever while looking like a screen that works --
// the "checkbox that cannot fire must not exist" rule, which the radar has
// already paid for once. `docs/RADAR_FIELDS.md` records what each bound
// reads and what it would take to add the missing ones.
//
// NOTHING HERE COMPUTES. Every button posts to `/product/radar/*` and the
// arithmetic stays in `services/radar.py` -- an address normalised in the
// browser would normalise differently from one arriving through Telegram.

import { useState } from "react";
import { useLive } from "../lib/refresh";
import { Action, Badge, Body, Chain, Freshly, Panel, Table, ago, num } from "../lib/ui";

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
  max_liquidity: number | null;
  min_holders: number | null;
  max_holders: number | null;
  dev_sold: number | null;
  dex: string | null;
  last_run_ts: number | null;
  last_run_seen: number | null;
}

interface ChainRow { chain: string; name: string; enabled: boolean }

// THE BOUNDS COME FROM THE SERVER. `services/radar.FILTER_GROUPS` is the
// one list, and `passes()` reads the same keys -- a control offering a
// bound the filter does not answer is a control that silently does
// nothing, and it looks exactly like one that works. The shapes below
// describe what arrives; they do not decide what it is.
interface Bound {
  key: string; label: string; unit: string;
  min: string | null; max: string | null;
}
interface Group { key: string; label: string; bounds: Bound[] }

// Hours rather than seconds, because the store keeps seconds for the
// arithmetic and nobody types 172800.
const inHours = (b: Bound) => b.unit === "hours";

const CHAINS = ["solana", "ethereum", "base", "bnb", "robinhood"];

// The launchpads this bot actually records, as `deployments.factory` or
// `.source`. Typed rather than free text so a filter cannot be set on a
// spelling the feed never writes.
const LAUNCHPADS = ["pump", "bonk", "boop", "bags", "meteora", "raydium",
                    "jupiter_studio", "uniswap"];

type Draft = Record<string, string>;

export default function RadarSettings() {
  const live = useLive<{ ok: boolean; presets: Preset[]; chains: ChainRow[];
                        groups: Group[] }>(
    "/product/radar?state=SEEN&limit=1",
    { interval: 120 },
  );
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [name, setName] = useState("");
  const [chain, setChain] = useState("solana");
  const [token, setToken] = useState("");
  const presets = live.data?.presets ?? [];
  const chains = live.data?.chains ?? [];
  // FROM THE SERVER. `services/radar.FILTER_GROUPS` is the one
  // list and `passes()` reads the same keys, so the editor
  // cannot offer a bound the filter ignores.
  const groups = live.data?.groups ?? [];
  const bounds = groups.flatMap((g) => g.bounds);

  const edit = (id: number, key: string, v: string) =>
    setDrafts((d) => ({ ...d, [id]: { ...(d[id] ?? {}), [key]: v } }));
  const clear = (id: number) =>
    setDrafts((d) => { const n = { ...d }; delete n[id]; return n; });

  const shown = (p: Preset, key: string, hours = false) => {
    const d = drafts[p.id]?.[key];
    if (d !== undefined) return d;
    const raw = p[key as keyof Preset] as number | null;
    return raw == null ? "" : String(hours ? raw / 3600 : raw);
  };

  // ONLY WHAT CHANGED IS SENT. Posting every field every time would turn a
  // box nobody touched into "remove this bound", which WIDENS a filter
  // rather than leaving it alone -- the one failure mode here that costs
  // provider calls instead of merely being wrong.
  const bodyFor = (p: Preset): Record<string, unknown> => {
    const d = drafts[p.id] ?? {};
    const body: Record<string, unknown> = { id: p.id };
    for (const [k, v] of Object.entries(d)) {
      if (k === "name") body.name = v.trim() || p.name;
      else if (k === "chain" || k === "dex") body[k] = v || null;
      else if (k === "dev_sold") body.dev_sold = v === "" ? null : Number(v);
      else if (v.trim() === "") body[k] = null;
      else {
        const b = bounds.find((x) => x.min === k || x.max === k);
        const n = Number(v);
        if (Number.isFinite(n)) body[k] = inHours(b!) ? n * 3600 : n;
      }
    }
    return body;
  };

  const numField = (p: Preset, key: string, hours: boolean, ph: string) => (
    <input className="radar-in" inputMode="decimal" placeholder={ph}
           aria-label={`${p.name} ${key}`} value={shown(p, key, hours)}
           onChange={(e) => edit(p.id, key, e.target.value)} />
  );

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
        say. Blank means no bound.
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
             note="Every bound here is answered by the free feed or by this bot's own store — none of them costs a provider call. Fees paid and CTO are not fields this bot holds from any source, so they are not offered rather than offered and dead.">
        <Body live={live} empty="No presets yet.">
          {() => (
            <div className="radar-presets">
              {presets.map((p) => {
                const dirty = Object.keys(drafts[p.id] ?? {}).length > 0;
                return (
                  <div key={p.id}
                       className={`preset-card${p.enabled ? "" : " off"}`}>
                    <div className="preset-head">
                      <span className="grow">
                        <input className="preset-name"
                               aria-label={`${p.name} name`}
                               value={shown(p, "name")}
                               onChange={(e) =>
                                 edit(p.id, "name", e.target.value)} />
                      </span>
                      {p.enabled
                        ? <Badge tone="ok">on</Badge>
                        : <Badge>off</Badge>}
                      <Action label={p.enabled ? "Turn off" : "Turn on"}
                              path={`/product/radar/preset/${p.id}/enabled`}
                              body={{ on: !p.enabled }} onDone={live.reload} />
                      <Action label="Delete" danger body={{}}
                              path={`/product/radar/preset/${p.id}`}
                              confirm={`Delete "${p.name}"? The candidates only it found go with it; anything already escalated stays.`}
                              onDone={live.reload} />
                    </div>

                    <div className="preset-grid">
                      <div className="preset-field">
                        <label htmlFor={`chain-${p.id}`}>chain</label>
                        <select id={`chain-${p.id}`} className="radar-in"
                                value={drafts[p.id]?.chain ?? (p.chain ?? "")}
                                onChange={(e) =>
                                  edit(p.id, "chain", e.target.value)}>
                          <option value="">any</option>
                          {CHAINS.map((c) =>
                            <option key={c} value={c}>{c}</option>)}
                        </select>
                      </div>
                      <div className="preset-field">
                        <label htmlFor={`dex-${p.id}`}>launchpad</label>
                        <select id={`dex-${p.id}`} className="radar-in"
                                value={drafts[p.id]?.dex ?? (p.dex ?? "")}
                                onChange={(e) =>
                                  edit(p.id, "dex", e.target.value)}>
                          <option value="">any</option>
                          {LAUNCHPADS.map((d) =>
                            <option key={d} value={d}>{d}</option>)}
                        </select>
                      </div>

                      {groups.map((g) => g.bounds.map((b) => {
                        if (b.unit === "tristate" || b.unit === "text")
                          return null;   // rendered as their own controls
                        const h = inHours(b);
                        return (
                          <div className="preset-field" key={b.key}>
                            <label>{b.label}</label>
                            <span className="preset-range">
                              {b.min
                                ? numField(p, b.min, h, "from")
                                : <span className="muted small">any</span>}
                              <span className="to">→</span>
                              {b.max
                                ? numField(p, b.max, h, "to")
                                : <span className="muted small">any</span>}
                            </span>
                          </div>
                        );
                      }))}

                      <div className="preset-field">
                        <label htmlFor={`dev-${p.id}`}>dev</label>
                        <select id={`dev-${p.id}`} className="radar-in"
                                value={drafts[p.id]?.dev_sold
                                  ?? (p.dev_sold == null
                                    ? "" : String(p.dev_sold))}
                                onChange={(e) =>
                                  edit(p.id, "dev_sold", e.target.value)}>
                          <option value="">any</option>
                          <option value="0">still holding</option>
                          <option value="1">has sold</option>
                        </select>
                      </div>
                    </div>

                    <div className="preset-foot">
                      <span className="why">
                        {p.last_run_ts
                          ? <>last run {ago(p.last_run_ts)} · considered{" "}
                              {num(p.last_run_seen)}</>
                          : "never run"}
                      </span>
                      {dirty && (
                        <Action label="Save changes"
                                path="/product/radar/preset" body={bodyFor(p)}
                                onDone={() => { clear(p.id); live.reload(); }} />
                      )}
                      {dirty && (
                        <button className="ghost tiny"
                                onClick={() => clear(p.id)}>discard</button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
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
