// The radar's controls: a compact panel, four tabs, and presets as chips.
//
// THIS IS THE SECOND DESIGN AND THE FIRST ONE'S FAILURE IS THE POINT.
// It rendered a card per preset, and inside each card every bound
// `passes()` can answer as its own min/max pair -- twenty-five of them,
// eleven times over. Reported as: "STOP OVERENGINEERING THE RADAR
// CONTROLS ... do NOT make users configure 20-30 numeric fields ... it
// should NOT feel like a database administration screen."
//
// Right, and the mistake was treating the filter's capability as the
// screen's specification. `services/radar.CONTROL_TABS` is the curated
// subset now: a few high-value controls in four tabs, while
// FILTER_GROUPS stays the complete set the presets can still carry and
// the scanner still answers. Richer data goes to scoring and to the
// reason a row was rejected -- not to the form.
//
// A PRESET IS A SAVED SET OF CONDITIONS, not an object with a card. Pick
// one and it loads into the controls; edit the conditions; Apply saves
// them back. "The user edits CONDITIONS, not giant preset cards."
//
// CONTROLS WE CANNOT ANSWER ARE SHOWN, DISABLED, WITH THE REASON. The
// rule is that a checkbox which cannot fire must not exist, and
// `services.md`'s own precedent for wanting one anyway is to print the
// limit on the form rather than ship a dead control -- somebody looking
// for "snipers %" deserves the answer on screen, not silence.
//
// NOTHING HERE COMPUTES. Every button posts to `/product/radar/*` and
// the arithmetic stays in `services/radar.py`.

import { useEffect, useState } from "react";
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

export default function RadarSettings() {
  const live = useLive<{
    ok: boolean; presets: Preset[]; chains: ChainRow[]; tabs: Tab[];
  }>("/product/radar?state=SEEN&limit=1", { interval: 120 });

  const presets = live.data?.presets ?? [];
  const chains = live.data?.chains ?? [];
  const tabs = live.data?.tabs ?? [];

  const [picked, setPicked] = useState<number | null>(null);
  const [tab, setTab] = useState("metrics");
  const [cond, setCond] = useState<Cond>({});
  const [name, setName] = useState("");

  const chosen = presets.find((p) => p.id === picked) ?? null;

  // LOAD THE PRESET'S CONDITIONS INTO THE CONTROLS. Keyed on the id, so
  // switching presets reloads and a re-poll of the list does not wipe
  // what is being typed.
  useEffect(() => {
    if (!chosen) { setCond({}); return; }
    const next: Cond = {};
    for (const t of tabs)
      for (const c of t.controls)
        for (const k of [c.bound, c.min, c.max])
          if (k) {
            const raw = chosen[k];
            if (raw !== null && raw !== undefined)
              next[k] = String(isHours(c) && k !== c.bound
                ? Number(raw) / 3600 : raw);
          }
    setCond(next);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [picked]);

  const set = (k: string, v: string) =>
    setCond((c) => ({ ...c, [k]: v }));

  // EVERY CONTROL ON EVERY TAB IS SENT, including the ones cleared --
  // this is a full save of a named configuration, not a patch, so a box
  // somebody emptied has to become "no bound" rather than silently
  // keeping the old one. The opposite failure (widening a filter you
  // did not touch) cannot happen here because the form is loaded from
  // the preset first.
  const body = (): Record<string, unknown> => {
    const out: Record<string, unknown> = {};
    for (const t of tabs)
      for (const c of t.controls)
        for (const k of [c.bound, c.min, c.max]) {
          if (!k) continue;
          const v = (cond[k] ?? "").trim();
          if (v === "") { out[k] = null; continue; }
          if (c.kind === "chips" || c.kind === "tristate") {
            out[k] = c.kind === "tristate" ? Number(v) : v;
          } else if (c.kind === "toggle") {
            out[k] = v === "1" ? 1 : null;
          } else {
            const n = Number(v);
            if (Number.isFinite(n)) out[k] = isHours(c) ? n * 3600 : n;
          }
        }
    return out;
  };

  const active = tabs.find((t) => t.key === tab) ?? tabs[0];
  const setCount = Object.values(cond).filter((v) => v !== "").length;

  const range = (c: Control) => (
    <div className="ctl-row" key={c.label}>
      <label>{c.label}{c.unit === "pct" ? " %" : c.unit === "hours" ? " (h)" : ""}</label>
      <span className="ctl-range">
        <input className="radar-in" inputMode="decimal" placeholder="Min"
               aria-label={`${c.label} min`} disabled={!chosen}
               value={c.min ? cond[c.min] ?? "" : ""}
               onChange={(e) => c.min && set(c.min, e.target.value)} />
        <input className="radar-in" inputMode="decimal" placeholder="Max"
               aria-label={`${c.label} max`}
               disabled={!chosen || !c.max}
               value={c.max ? cond[c.max] ?? "" : ""}
               onChange={(e) => c.max && set(c.max, e.target.value)} />
      </span>
    </div>
  );

  const chips = (c: Control) => (
    <div className="ctl-row" key={c.label}>
      <label>{c.label}</label>
      <span className="ctl-chips">
        {(c.options ?? []).map((o) => {
          const v = String(o);
          const on = c.bound ? cond[c.bound] === v : false;
          return (
            <button key={v} type="button" disabled={!chosen}
                    className={`chip${on ? " on" : ""}`}
                    onClick={() => c.bound && set(c.bound, on ? "" : v)}>
              {v.replace("_", " ")}
            </button>
          );
        })}
      </span>
    </div>
  );

  const toggle = (c: Control) => (
    <div className="ctl-row" key={c.label}>
      <label title={c.why}>{c.label}</label>
      <span>
        <input type="checkbox" disabled={!chosen}
               aria-label={c.label}
               checked={c.bound ? cond[c.bound] === "1" : false}
               onChange={(e) =>
                 c.bound && set(c.bound, e.target.checked ? "1" : "")} />
      </span>
    </div>
  );

  const tristate = (c: Control) => (
    <div className="ctl-row" key={c.label}>
      <label>{c.label}</label>
      <select className="radar-in" disabled={!chosen} aria-label={c.label}
              value={c.bound ? cond[c.bound] ?? "" : ""}
              onChange={(e) => c.bound && set(c.bound, e.target.value)}>
        {(c.options ?? []).map((o) => {
          const [v, label] = Array.isArray(o) ? o : [String(o), String(o)];
          return <option key={v} value={v}>{label}</option>;
        })}
      </select>
    </div>
  );

  return (
    <>
      <div className="page-head">
        <h1>Radar Controls</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>
      <p className="muted">
        A preset is a saved set of conditions. Pick one, change what you
        want, Apply. A chain switched off is not swept whatever the
        presets say; blank means no bound.
      </p>

      <Panel title="PRESETS"
             note="Saved configurations. Selecting one loads its conditions into the controls below.">
        <Body live={live} empty="No presets yet.">
          {() => (
            <div className="preset-chips">
              {presets.map((p) => (
                <button key={p.id} type="button"
                        className={`chip preset${picked === p.id ? " on" : ""}`
                          + (p.enabled ? "" : " off")}
                        // THE NAME LEADS. `title` becomes the button's
                        // accessible name here, so "never run" was what
                        // the whole chip announced itself as -- eleven
                        // buttons, all called the same thing.
                        title={`${p.name} — ${p.last_run_ts
                          ? `last run ${ago(p.last_run_ts)} ago`
                          : "never run"}`}
                        onClick={() =>
                          setPicked(picked === p.id ? null : p.id)}>
                  {p.name}
                  {!p.enabled && <span className="muted small"> · off</span>}
                </button>
              ))}
              <span className="inline-form">
                <input value={name} placeholder="new preset name"
                       aria-label="new preset name"
                       onChange={(e) => setName(e.target.value)} />
                <Action label="+ Save preset" path="/product/radar/preset"
                        body={{ name, ...(picked ? body() : {}) }}
                        onDone={() => { setName(""); live.reload(); }} />
              </span>
            </div>
          )}
        </Body>
        {chosen && (
          <div className="preset-actions">
            <Badge tone={chosen.enabled ? "ok" : undefined}>
              {chosen.enabled ? "sweeping" : "off"}
            </Badge>
            <Action label={chosen.enabled ? "Turn off" : "Turn on"}
                    path={`/product/radar/preset/${chosen.id}/enabled`}
                    body={{ on: !chosen.enabled }} onDone={live.reload} />
            <Action label="Delete" danger body={{}}
                    path={`/product/radar/preset/${chosen.id}`}
                    confirm={`Delete "${chosen.name}"? The candidates only it found go with it; anything already escalated stays.`}
                    onDone={() => { setPicked(null); live.reload(); }} />
          </div>
        )}
      </Panel>

      <Panel title={chosen ? `CONDITIONS · ${chosen.name}` : "CONDITIONS"}
             note="A curated few. The scanner answers more than this and the presets can carry more; what is here is what is worth setting by hand.">
        {!chosen && (
          <p className="empty">Pick a preset above to edit its conditions.</p>
        )}
        <div className="ctl-tabs">
          {tabs.map((t) => (
            <button key={t.key} type="button"
                    className={`chip${t.key === active?.key ? " on" : ""}`}
                    onClick={() => setTab(t.key)}>
              {t.label}
            </button>
          ))}
        </div>

        {active && (
          <div className="ctl-panel">
            {active.controls.map((c) =>
              c.kind === "range" ? range(c)
                : c.kind === "chips" ? chips(c)
                : c.kind === "toggle" ? toggle(c)
                : tristate(c))}

            {active.unavailable.length > 0 && (
              <div className="ctl-gap">
                {/* SHOWN, DISABLED, WITH THE REASON. Silence here sends
                    somebody hunting for a control that was never built. */}
                {active.unavailable.map((u) => (
                  <div className="ctl-row off" key={u.label}>
                    <label>{u.label}</label>
                    <span className="muted small">not collected — {u.why}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {chosen && (
          <div className="preset-actions">
            <span className="muted small">
              {setCount} condition{setCount === 1 ? "" : "s"} set
            </span>
            <Action label="Apply" path="/product/radar/preset"
                    body={{ id: chosen.id, ...body() }}
                    onDone={live.reload} />
          </div>
        )}
      </Panel>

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
