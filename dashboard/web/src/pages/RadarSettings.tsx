// The radar's controls: what applies to everything, which presets are on,
// and the conditions behind each one.
//
// THIS IS THE THIRD DESIGN AND EACH FAILURE IS WORTH KEEPING.
//
// The first rendered a card per preset with every bound `passes()` can
// answer inside it -- twenty-five min/max pairs, eleven times down the
// page: "it should NOT feel like a database administration screen."
//
// The second cut that to a curated dozen in four tabs, and was still
// wrong in a way the screenshot made obvious: "we dont need to set
// indivual values for different presets ... some of them are just yes or
// no, and some are universal questions."
//
// Both shapes are real and neither is a form.
//
//   A YES/NO is a switch. "Dev is out" is not a thing to open and fill
//   in; its answer is on or off, so the chip IS the control and the
//   pencil beside it is there for the few that are more than that.
//
//   A UNIVERSAL QUESTION belongs above all of them. A liquidity floor or
//   "hide what we flagged risky" is a gate on the whole radar, and
//   typing it into eleven presets is eleven chances to get it wrong and
//   one place it silently was not. It is stored once and ANDed onto
//   every preset in `services/radar.evaluate_universe`, so a preset
//   created tomorrow is under it too.
//
// CONTROLS WE CANNOT ANSWER ARE SHOWN, DISABLED, WITH THE REASON. The
// rule is that a checkbox which cannot fire must not exist, and
// `services.md`'s own precedent for wanting one anyway is to print the
// limit on the form rather than ship a dead control.
//
// NOTHING HERE COMPUTES. Every button posts to `/product/radar/*` and
// the arithmetic stays in `services/radar.py`.

import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { useLive } from "../lib/refresh";
import { Action, Badge, Body, Chain, Freshly, Panel, Table, ago } from "../lib/ui";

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
      <div className="ctl-tabs">
        {tabs.map((t) => (
          <button key={t.key} type="button"
                  className={`chip${t.key === active.key ? " on" : ""}`}
                  onClick={() => setTab(t.key)}>
            {t.label}
          </button>
        ))}
      </div>
      <div className="ctl-panel">
        {active.controls.map(render)}
        {active.unavailable.length > 0 && (
          <div className="ctl-gap">
            {/* SHOWN, DISABLED, WITH THE REASON. Silence here sends
                somebody hunting for a control nobody built. */}
            {active.unavailable.map((u) => (
              <div className="ctl-row off" key={u.label}>
                <label>{u.label}</label>
                <span className="muted small">not collected — {u.why}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  );
}

export default function RadarSettings() {
  const live = useLive<{
    ok: boolean; presets: Preset[]; chains: ChainRow[]; tabs: Tab[];
    universal: Preset | null;
  }>("/product/radar?state=SEEN&limit=1", { interval: 120 });

  const presets = live.data?.presets ?? [];
  const chains = live.data?.chains ?? [];
  const tabs = live.data?.tabs ?? [];
  const universal = live.data?.universal ?? null;

  const [picked, setPicked] = useState<number | null>(null);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState<number | null>(null);

  const chosen = presets.find((p) => p.id === picked) ?? null;

  // Two working sets, each loaded from its own row and keyed so a
  // background re-poll never wipes what is being typed.
  const [gate, setGate] = useState<Cond>({});
  const [cond, setCond] = useState<Cond>({});
  useEffect(() => { setGate(condOf(universal, tabs)); },
            // eslint-disable-next-line react-hooks/exhaustive-deps
            [universal?.id, tabs.length]);
  useEffect(() => { setCond(condOf(chosen, tabs)); },
            // eslint-disable-next-line react-hooks/exhaustive-deps
            [picked, tabs.length]);

  // Straight to the route the Turn on / Turn off button uses, so a chip
  // and that button cannot disagree about what a preset's switch is.
  const flipPreset = async (p: Preset) => {
    setBusy(p.id);
    try {
      await api.post(`/product/radar/preset/${p.id}/enabled`,
                     { on: !p.enabled });
      live.reload();
    } finally { setBusy(null); }
  };

  const gateCount = Object.values(gate).filter((v) => v !== "").length;
  const condCount = Object.values(cond).filter((v) => v !== "").length;
  const onCount = presets.filter((p) => p.enabled).length;

  return (
    <>
      <div className="page-head">
        <h1>Radar Controls</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>
      <p className="muted">
        A preset is a question the radar asks, and a token qualifies if it
        matches any one that is switched on. What is set below applies to
        all of them. Blank means no bound.
      </p>

      <Panel title="APPLIES TO EVERYTHING"
             note="One gate over every preset — the ones on now and any added later. A token has to clear this before a preset is even asked.">
        <Conditions tabs={tabs} cond={gate}
                    set={(k, v) => setGate((c) => ({ ...c, [k]: v }))} />
        {universal && (
          <div className="preset-actions">
            <span className="muted small">
              {gateCount
                ? `${gateCount} condition${gateCount === 1 ? "" : "s"} on every preset`
                : "nothing set — each preset is judged on its own"}
            </span>
            <Action label="Apply to everything"
                    path="/product/radar/preset"
                    body={{ id: universal.id, ...bodyOf(gate, tabs) }}
                    onDone={live.reload} />
          </div>
        )}
      </Panel>

      <Panel title="PRESETS"
             note="Click one to switch it on or off. The pencil opens its own conditions, for the few that are more than a yes or no.">
        <Body live={live} empty="No presets yet.">
          {() => (
            <div className="preset-chips">
              {presets.map((p) => (
                <span key={p.id} className="chip-pair">
                  {/* A CHIP IS A SWITCH. "Dev is out" is a yes/no and
                      its answer is on or off, not a card to open. */}
                  <button type="button" disabled={busy === p.id}
                          className={`chip preset${p.enabled ? " on" : " off"}`}
                          title={`${p.name} — ${p.enabled ? "sweeping" : "off"}. `
                            + (p.last_run_ts
                              ? `Last run ${ago(p.last_run_ts)} ago.`
                              : "Never run.")}
                          onClick={() => flipPreset(p)}>
                    {p.name}
                  </button>
                  <button type="button" aria-label={`Edit ${p.name}`}
                          title={`Edit ${p.name}'s conditions`}
                          className={`chip edit${picked === p.id ? " on" : ""}`}
                          onClick={() =>
                            setPicked(picked === p.id ? null : p.id)}>
                    ✎
                  </button>
                </span>
              ))}
              <span className="inline-form">
                <input value={name} placeholder="new preset name"
                       aria-label="new preset name"
                       onChange={(e) => setName(e.target.value)} />
                <Action label="+ Save preset" path="/product/radar/preset"
                        body={{ name }}
                        onDone={() => { setName(""); live.reload(); }} />
              </span>
            </div>
          )}
        </Body>
        <p className="muted small">
          {onCount} of {presets.length} switched on.
        </p>
      </Panel>

      {chosen && (
        <Panel title={`CONDITIONS · ${chosen.name}`}
               note="What makes this preset different. Anything under APPLIES TO EVERYTHING holds here too and does not need repeating.">
          <Conditions tabs={tabs} cond={cond}
                      set={(k, v) => setCond((c) => ({ ...c, [k]: v }))} />
          <div className="preset-actions">
            <Badge tone={chosen.enabled ? "ok" : undefined}>
              {chosen.enabled ? "sweeping" : "off"}
            </Badge>
            <span className="muted small">
              {condCount} condition{condCount === 1 ? "" : "s"} set
            </span>
            <Action label="Apply" path="/product/radar/preset"
                    body={{ id: chosen.id, ...bodyOf(cond, tabs) }}
                    onDone={live.reload} />
            <Action label="Delete" danger body={{}}
                    path={`/product/radar/preset/${chosen.id}`}
                    confirm={`Delete "${chosen.name}"? The candidates only it found go with it; anything already escalated stays.`}
                    onDone={() => { setPicked(null); live.reload(); }} />
            <button type="button" className="ghost tiny"
                    onClick={() => setPicked(null)}>close</button>
          </div>
        </Panel>
      )}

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
