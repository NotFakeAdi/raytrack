// The radar's controls: what applies to everything, which presets are on,
// and the conditions behind each one.
//
// THE FOURTH, AND THE THREE FAILURES ARE ALL ONE MISTAKE: treating a
// preset as a THING TO CONFIGURE rather than a saved copy of the filter.
//
//   1. A card per preset, every bound inside it, eleven down the page:
//      "it should NOT feel like a database administration screen."
//   2. A curated dozen in four tabs -- but still per preset.
//   3. A gate ABOVE the per-preset editor, which answered "some are
//      universal questions" by adding a SECOND place to configure. The
//      reply was "we dont need to set indivual values for different
//      presets", and a layer on top is the opposite of that.
//
// There is ONE filter. The controls edit it, Apply saves it, and the
// sweep reads it. A preset is a saved copy: picking one LOADS it into
// the controls, and "+ Save preset" writes the controls back out under
// a name. Nothing is configured per preset, because nothing has to be.
//
// ONE PANEL, as asked: tabs, the controls, Apply. The chains switchboard
// and the by-hand token box are separate concerns and sit below it.
//
// CONTROLS WE CANNOT ANSWER ARE SHOWN, as a footnote with the reason.
// The rule is that a checkbox which cannot fire must not exist, and
// `services.md`'s own precedent for wanting one anyway is to print the
// limit on the form rather than ship a dead control.
//
// NOTHING HERE COMPUTES. Every button posts to `/product/radar/*` and
// the arithmetic stays in `services/radar.py`.

import { useEffect, useState } from "react";
import { useLive } from "../lib/refresh";
import { Segmented } from "../components/Segmented";
import { Action, Badge, Body, Chain, Freshly, Panel, Table } from "../lib/ui";

interface Preset {
  id: number;
  name: string;
  chain: string | null;
  enabled: number;
  last_run_ts: number | null;
  last_run_seen: number | null;
  [key: string]: unknown;
}

interface ChainRow { chain: string; name: string; enabled: boolean }

/** One control on a tab. `bound` (or min/max) names a key `passes()`
 *  really reads -- the server guarantees it, and a test asserts it. */
interface Control {
  kind: "range" | "chips" | "toggle" | "tristate";
  label: string;
  unit?: string;
  bound?: string;
  min?: string | null;
  max?: string | null;
  why?: string;
  options?: (string | [string, string])[];
}
interface Tab {
  key: string; label: string;
  controls: Control[];
  unavailable: { label: string; why: string }[];
}

const CHAINS = ["solana", "ethereum", "base", "bnb", "robinhood"];

// Hours rather than seconds: the store keeps seconds for the arithmetic
// and nobody types 172800.
const isHours = (c: Control) => c.unit === "hours";

type Cond = Record<string, string>;

/** Load a preset row into the shape the controls edit. */
function condOf(row: Preset | null, tabs: Tab[]): Cond {
  const out: Cond = {};
  if (!row) return out;
  for (const t of tabs)
    for (const c of t.controls)
      for (const k of [c.bound, c.min, c.max])
        if (k) {
          const raw = row[k];
          if (raw !== null && raw !== undefined)
            out[k] = String(isHours(c) && k !== c.bound
              ? Number(raw) / 3600 : raw);
        }
  return out;
}

/** What the controls send back: EVERY control on every tab, including
 *  the cleared ones. This is a full save of a named set of conditions,
 *  so a box somebody emptied has to become "no bound" rather than
 *  silently keeping the old one. Widening a filter nobody touched cannot
 *  happen here, because the form was loaded from the row first. */
function bodyOf(cond: Cond, tabs: Tab[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const t of tabs)
    for (const c of t.controls)
      for (const k of [c.bound, c.min, c.max]) {
        if (!k) continue;
        const v = (cond[k] ?? "").trim();
        if (v === "") { out[k] = null; continue; }
        if (c.kind === "chips") out[k] = v;
        else if (c.kind === "tristate") out[k] = Number(v);
        else if (c.kind === "toggle") out[k] = v === "1" ? 1 : null;
        else {
          const n = Number(v);
          if (Number.isFinite(n)) out[k] = isHours(c) ? n * 3600 : n;
        }
      }
  return out;
}

/**
 * The tabbed conditions, used by the universal gate and by one preset.
 *
 * ONE COMPONENT FOR BOTH, so the two can never offer different controls
 * for the same filter -- the drift this file has already paid for once
 * at the server end.
 */
function Conditions({ tabs, cond, set }: {
  tabs: Tab[]; cond: Cond; set: (k: string, v: string) => void;
}) {
  const [tab, setTab] = useState(tabs[0]?.key ?? "metrics");
  const active = tabs.find((t) => t.key === tab) ?? tabs[0];
  if (!active) return null;

  const row = (label: string, unit: string | undefined, body: JSX.Element) => (
    <div className="ctl-row" key={label}>
      <label>
        {label}
        {unit === "pct" ? " %" : unit === "hours" ? " (h)" : ""}
      </label>
      {body}
    </div>
  );

  const render = (c: Control) => {
    if (c.kind === "range")
      return row(c.label, c.unit, (
        <span className="ctl-range">
          <input className="radar-in" inputMode="decimal" placeholder="Min"
                 aria-label={`${c.label} min`}
                 value={c.min ? cond[c.min] ?? "" : ""}
                 onChange={(e) => c.min && set(c.min, e.target.value)} />
          <input className="radar-in" inputMode="decimal" placeholder="Max"
                 aria-label={`${c.label} max`} disabled={!c.max}
                 value={c.max ? cond[c.max] ?? "" : ""}
                 onChange={(e) => c.max && set(c.max, e.target.value)} />
        </span>
      ));
    if (c.kind === "chips")
      return row(c.label, c.unit, (
        <span className="ctl-chips">
          {(c.options ?? []).map((o) => {
            const v = String(o);
            const on = c.bound ? cond[c.bound] === v : false;
            return (
              <button key={v} type="button"
                      className={`chip${on ? " on" : ""}`}
                      onClick={() => c.bound && set(c.bound, on ? "" : v)}>
                {v.replace("_", " ")}
              </button>
            );
          })}
        </span>
      ));
    if (c.kind === "toggle")
      return row(c.label, undefined, (
        <span title={c.why}>
          <input type="checkbox" aria-label={c.label}
                 checked={c.bound ? cond[c.bound] === "1" : false}
                 onChange={(e) =>
                   c.bound && set(c.bound, e.target.checked ? "1" : "")} />
        </span>
      ));
    return row(c.label, c.unit, (
      <select className="radar-in" aria-label={c.label}
              value={c.bound ? cond[c.bound] ?? "" : ""}
              onChange={(e) => c.bound && set(c.bound, e.target.value)}>
        {(c.options ?? []).map((o) => {
          const [v, label] = Array.isArray(o) ? o : [String(o), String(o)];
          return <option key={v} value={v}>{label}</option>;
        })}
      </select>
    ));
  };

  return (
    <>
      {/* THE APP'S OWN SEGMENTED CONTROL, not a row of blue pills this
          page invented. Eleven things in brand blue is no hierarchy at
          all -- `--brand` has to mean "the one you picked". */}
      <div className="ctl-tabs">
        <Segmented value={active.key} onChange={setTab}
                   options={tabs.map((t) => [t.key, t.label] as [string, string])} />
      </div>
      <div className="ctl-panel">
        {active.controls.map(render)}
        {active.unavailable.length > 0 && (
          <div className="ctl-gap">
            {/* SHOWN WITH THE REASON, but as a footnote. Four greyed
                rows with the same weight as the live controls read as
                four things that are broken. */}
            <span className="muted small">Not collected yet:</span>
            <ul>
              {active.unavailable.map((u) => (
                <li key={u.label}>
                  <b>{u.label}</b> — {u.why}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </>
  );
}

export default function RadarSettings() {
  const live = useLive<{
    ok: boolean; presets: Preset[]; chains: ChainRow[]; tabs: Tab[];
    active: Preset | null;
  }>("/product/radar?state=SEEN&limit=1", { interval: 120 });

  const presets = live.data?.presets ?? [];
  const chains = live.data?.chains ?? [];
  const tabs = live.data?.tabs ?? [];
  const active = live.data?.active ?? null;

  const [name, setName] = useState("");
  const [loaded, setLoaded] = useState<string | null>(null);

  // ONE working set. There was a second one, per preset, and removing it
  // is the whole of this change.
  const [cond, setCond] = useState<Cond>({});
  useEffect(() => { setCond(condOf(active, tabs)); },
            // eslint-disable-next-line react-hooks/exhaustive-deps
            [active?.id, tabs.length]);

  const count = Object.values(cond).filter((v) => v !== "").length;

  return (
    <>
      <div className="page-head">
        <h1>Radar Controls</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>
      <p className="muted">
        One set of conditions. A preset is a saved copy of them — pick
        one to load it, change what you want, Apply. Blank means no bound.
      </p>

      <Panel title="RADAR CONTROLS"
             note="What the radar looks for. Every bound here is answered by the free feed or by this bot's own store, so none of them costs a provider call.">
        <div className="preset-row">
          <span className="preset-row-label">Presets</span>
          {presets.map((p) => (
            <button key={p.id} type="button"
                    className={`chip preset${loaded === p.name ? " on" : ""}`}
                    title={`Load ${p.name}'s conditions into the controls`}
                    onClick={() => {
                      setCond(condOf(p, tabs));
                      setLoaded(p.name);
                    }}>
              {p.name}
            </button>
          ))}
        </div>

        <Conditions tabs={tabs} cond={cond}
                    set={(k, v) => {
                      // Typing makes it yours, so the chip stops claiming
                      // these are still that preset's conditions.
                      setLoaded(null);
                      setCond((c) => ({ ...c, [k]: v }));
                    }} />

        <div className="preset-actions">
          <span className="muted small">
            {count
              ? `${count} condition${count === 1 ? "" : "s"}`
              : "no conditions — every launch qualifies"}
            {loaded && ` · loaded from ${loaded}`}
          </span>
          {active && (
            <Action label="Apply" path="/product/radar/preset"
                    body={{ id: active.id, ...bodyOf(cond, tabs) }}
                    onDone={live.reload} />
          )}
          <span className="inline-form">
            <input value={name} placeholder="save these as…"
                   aria-label="new preset name"
                   onChange={(e) => setName(e.target.value)} />
            <Action label="+ Save preset" path="/product/radar/preset"
                    body={{ name, ...bodyOf(cond, tabs) }}
                    onDone={() => { setName(""); live.reload(); }} />
          </span>
        </div>
      </Panel>

      <Panel title="CHAINS"
             note="Outranks the filter. A chain switched off is not read at all, so nothing on it is counted as considered — rather than counted and rejected.">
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

      <Panel title="PUT A TOKEN ON THE RADAR"
             note="It lands as a candidate, not as a watch. Escalation is still the only way onto the watchlist and it still records a reason.">
        <ManualAdd onDone={live.reload} />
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

function ManualAdd({ onDone }: { onDone: () => void }) {
  const [chain, setChain] = useState("solana");
  const [token, setToken] = useState("");
  return (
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
              onDone={() => { setToken(""); onDone(); }} />
    </div>
  );
}
