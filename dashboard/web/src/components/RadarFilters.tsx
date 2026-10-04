// The DEX Radar's filter panel: ONE configuration, four sections, in a modal.
//
// THE DATA MODEL IS THE WHOLE POINT, and getting it wrong is what four
// previous designs did. Stated plainly in the report:
//
//   "There must be exactly ONE current Radar condition configuration...
//    PROTOCOLS / AUDIT / METRICS / SOCIALS are sections/TABS of the SAME
//    configuration. Changing tabs does NOT change the preset. Changing a
//    metric does NOT switch presets... There must NEVER be separate
//    preset state per tab/category."
//
// So there is one `cond` object here and the tab only decides which slice
// of it is on screen. A preset is a saved snapshot of ALL FOUR sections
// together -- never "a Metrics preset" -- and loading one replaces the
// whole configuration. Touch any field afterwards and the indicator says
// Custom, because what is on screen is no longer that saved copy.
//
// A MODAL, because the Radar page is the scanner and these are the knobs
// on it. The earlier designs made the knobs a page of their own, which is
// why the tokens being filtered were never on screen beside them.

import { useEffect, useMemo, useState } from "react";

export interface Control {
  kind: "range" | "picks" | "chips" | "toggle" | "tristate";
  floor?: number | null;
  label: string;
  unit?: string;
  bound?: string;
  min?: string | null;
  max?: string | null;
  why?: string;
  options?: (string | [string, string])[];
}
export interface Tab {
  key: string; label: string;
  // What the whole tab can and cannot speak for, when that is not the
  // same for every control on it. Socials is the case it exists for:
  // the controls work, and they only know about tokens somebody has
  // read -- which the tab says rather than leaving the list to imply.
  note?: string;
  controls: Control[];
  unavailable: { label: string; why: string }[];
}
export type Cond = Record<string, string>;
export interface PresetRow {
  id: number; name: string; [k: string]: unknown;
}

const isHours = (c: Control) => c.unit === "hours";

/** A stored row -> the shape the controls edit. */
export function condOf(row: Record<string, unknown> | null, tabs: Tab[]): Cond {
  const out: Cond = {};
  if (!row) return out;
  for (const t of tabs)
    for (const c of t.controls)
      for (const k of [c.bound, c.min, c.max])
        if (k) {
          const raw = row[k];
          if (raw !== null && raw !== undefined) {
            let v = isHours(c) && k !== c.bound ? Number(raw) / 3600 : raw;
            // SHOW WHAT IS IN FORCE, NOT WHAT WAS TYPED. A stored
            // minimum below the hard floor was displayed as-is -- the
            // market cap box read 15,000 beside a note saying nothing
            // under 100,000 is read, so the form stated a condition
            // that was not the one being applied. The clamp on the
            // input only fires when somebody edits and leaves the
            // field; a value loaded from the store never does.
            if (k === c.min && c.floor != null
                && Number.isFinite(Number(v)) && Number(v) < c.floor) {
              v = c.floor;
            }
            out[k] = String(v);
          }
        }
  return out;
}

/** What the controls send back: every control on EVERY tab, because a
 *  save is a save of the whole configuration. A box somebody emptied has
 *  to become "no bound" rather than silently keeping the old value. */
export function bodyOf(cond: Cond, tabs: Tab[]): Record<string, unknown> {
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

const same = (a: Cond, b: Cond) => {
  const keys = new Set([...Object.keys(a), ...Object.keys(b)]);
  for (const k of keys) if ((a[k] ?? "") !== (b[k] ?? "")) return false;
  return true;
};

export interface Socials {
  total: number; read: number; unread: number;
  twitter: number; telegram: number; website: number;
}

export function RadarFilters({
  tabs, presets, initial, open, onClose, onApply, onSavePreset, busy,
  socials, saveError,
}: {
  tabs: Tab[];
  presets: PresetRow[];
  initial: Cond;
  socials?: Socials | null;
  open: boolean;
  onClose: () => void;
  onApply: (c: Cond) => void | Promise<void>;
  /** Resolves false when the save was refused, so the dropdown does not
   *  select a preset that does not exist. */
  onSavePreset: (name: string, c: Cond) => Promise<boolean>;
  busy?: boolean;
  /** What went wrong with the last save, shown beside the buttons. §35:
   *  every failure is visible and every error gets a retry. */
  saveError?: string | null;
}) {
  const [tab, setTab] = useState(tabs[0]?.key ?? "metrics");
  // HOW FAR THESE THREE CONTROLS REACH, on the tab that owns them. The
  // links come from market reads that happen for other reasons, so most
  // of the universe is UNREAD rather than link-less -- and asking for
  // "has an X account" excludes every one of those. A number here is
  // the difference between a filter that looks broken and one that is
  // telling you what it does not know.
  const coverage = tab === "socials" && socials && socials.total > 0 ? (
    <p className="ctl-note muted small">
      Links read for <b>{socials.read}</b> of {socials.total} tokens in
      view{socials.unread > 0 && <> — the other {socials.unread} are{" "}
      <b>unknown</b>, and asking for one of these leaves them out</>}.
      {socials.read > 0 && <> Of those read: {socials.twitter} with X,{" "}
      {socials.telegram} with Telegram, {socials.website} with a site.</>}
    </p>
  ) : null;
  // ONE configuration. Not one per tab, not one per preset.
  const [cond, setCond] = useState<Cond>(initial);
  const [from, setFrom] = useState<string | null>(null);
  const [name, setName] = useState("");

  // MIRROR THE FILTER UNTIL SOMEBODY TYPES. Capturing it once, when the
  // modal opens, was destructive: `condOf` walks `tabs`, so opening
  // before the scan had answered produced an EMPTY configuration, every
  // box blank -- and Apply then posted a null for every bound and wiped
  // the live filter. Seen directly: a modal reading "no conditions"
  // while the server held five.
  //
  // `touched` is the whole guard. Until the first edit the form is a
  // view of the filter and re-syncs as it arrives; after it, it is the
  // operator's and nothing overwrites it mid-sentence.
  const [touched, setTouched] = useState(false);
  useEffect(() => { if (open) { setTouched(false); setFrom(null); } }, [open]);
  useEffect(() => {
    if (open && !touched) setCond(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, touched, JSON.stringify(initial)]);
  useEffect(() => { if (!tabs.find((t) => t.key === tab) && tabs[0])
                      setTab(tabs[0].key); },
            // eslint-disable-next-line react-hooks/exhaustive-deps
            [tabs.length]);

  // CUSTOM the moment it stops matching the snapshot it came from.
  const dirty = useMemo(() => {
    if (!from) return false;
    const p = presets.find((x) => x.name === from);
    return !p || !same(cond, condOf(p, tabs));
  }, [cond, from, presets, tabs]);

  const count = Object.values(cond).filter((v) => v !== "").length;
  const active = tabs.find((t) => t.key === tab) ?? tabs[0];
  if (!open || !active) return null;

  const set = (k: string, v: string) => {
    setTouched(true);
    setCond((c) => ({ ...c, [k]: v }));
  };

  // EVERY UNIT IS SAID, in the same shape. "Token age (h)" named its
  // unit and the money fields did not, so Market cap, Liquidity and
  // Volume read as bare numbers -- and 5000 is a very different filter
  // depending on whether it means dollars. Reported as: "mc, liq, volume
  // all taken in $. it's not mentioned."
  //
  // From the control's own `unit`, which `services/radar.CONTROL_TABS`
  // already carries, rather than from a list of field names here: a
  // bound added there would otherwise arrive unlabelled.
  const UNITS: Record<string, string> = {
    usd: " ($)", pct: " (%)", hours: " (h)", ratio: " (×)",
  };

  const row = (label: string, unit: string | undefined, body: JSX.Element,
               why?: string) => (
    <div className="ctl-row" key={label}>
      <label title={why}>
        {label}
        {UNITS[unit ?? ""] ?? ""}
      </label>
      {body}
      {/* THE CONTROL'S OWN NOTE. The server has been sending `why` for
          the market-cap floor and only the toggle renderer ever read it,
          so the one control with a hard limit was the one that never
          said so. */}
      {why && <span className="ctl-why muted small">{why}</span>}
    </div>
  );

  const rowWhy = (c: Control, body: JSX.Element) =>
    row(c.label, c.unit, body, c.why);

  const render = (c: Control) => {
    if (c.kind === "range")
      return rowWhy(c, (
        <span className="ctl-range">
          <input className="radar-in" inputMode="decimal"
                 // THE FLOOR IS THE PLACEHOLDER, so an empty box says
                 // where it starts. A minimum typed under it was being
                 // accepted and then ignored by the scanner, which is a
                 // control that lies rather than one that is absent.
                 placeholder={c.floor != null ? `${c.floor}` : "Min"}
                 min={c.floor ?? undefined}
                 aria-label={`${c.label} min`}
                 value={c.min ? cond[c.min] ?? "" : ""}
                 onChange={(e) => c.min && set(c.min, e.target.value)}
                 onBlur={(e) => {
                   // Clamped on blur, not per keystroke: raising "5" to
                   // the floor mid-type makes "50000" impossible to
                   // enter.
                   if (!c.min || c.floor == null) return;
                   const n = Number(e.target.value);
                   if (e.target.value.trim() !== "" && Number.isFinite(n)
                       && n < c.floor) set(c.min, String(c.floor));
                 }} />
          <input className="radar-in" inputMode="decimal" placeholder="Max"
                 aria-label={`${c.label} max`} disabled={!c.max}
                 value={c.max ? cond[c.max] ?? "" : ""}
                 onChange={(e) => c.max && set(c.max, e.target.value)} />
        </span>
      ));
    // A RANGE AS A ROW OF CHOICES. Two empty boxes made somebody invent
    // a number; these are the questions actually being asked. Each value
    // is "minHours:maxHours", either side optional, so it writes the
    // same two bounds a typed range would.
    if (c.kind === "picks") {
      // NOTHING SELECTED USED TO BE THE NORMAL STATE OF THIS ROW, and
      // the row is the only thing on screen saying what age band is in
      // force. Two faults, both silent:
      //
      //   * `cur` was always "lo:hi", so with no bound set it read ":"
      //     and the "Any" chip, whose value is "", never lit either.
      //   * the shipped preset is min 0 / max 48h -- "0:48" -- which is
      //     not one of the offered picks, so the row showed no selection
      //     at all beside a filter that was excluding most of the feed.
      //
      // Empty now normalises to "", and a bound that matches no pick is
      // SHOWN rather than left blank: a filter the form cannot display
      // is the "never print a claim the data does not support" rule
      // inverted -- the form claiming no condition while one applies.
      const lo = c.min ? cond[c.min] ?? "" : "";
      const hi = c.max ? cond[c.max] ?? "" : "";
      const cur = lo || hi ? `${lo}:${hi}` : "";
      const opts = (c.options ?? []).map((o) =>
        (Array.isArray(o) ? o : [String(o), String(o)]) as [string, string]);
      const known = opts.some(([v]) => v === cur);
      return row(c.label, undefined, (
        <span className="ctl-chips">
          {opts.map(([v, label]) => (
            <button key={v || "any"} type="button"
                    className={`chip${cur === v ? " on" : ""}`}
                    onClick={() => {
                      const [a, b] = v.split(":");
                      if (c.min) set(c.min, a ?? "");
                      if (c.max) set(c.max, b ?? "");
                    }}>
              {label}
            </button>
          ))}
          {!known && (
            <span className="chip on" title={
              `This range is not one of the picks above, so none of them `
              + `is highlighted — it is what the saved filter holds.`}>
              {lo || "0"}–{hi || "∞"}{c.unit === "hours" ? "h" : ""}
            </span>
          )}
        </span>
      ));
    }
    if (c.kind === "chips")
      return row(c.label, c.unit, (
        <span className="ctl-chips">
          {(c.options ?? []).map((o) => {
            // A PAIR CARRIES THE NAME THE REGISTRY GIVES IT. The chips
            // are built from the launchpad table now, whose keys are
            // `pump_fun` and `meteora_dbc`; printing the key with its
            // underscore swapped for a space put "meteora dbc" on a
            // button whose platform is called "Meteora DBC". The select
            // branch below already took pairs, and this one did not.
            const [v, label] = Array.isArray(o)
              ? [String(o[0]), String(o[1])]
              : [String(o), String(o).replace(/_/g, " ")];
            const on = c.bound ? cond[c.bound] === v : false;
            return (
              <button key={v} type="button"
                      className={`chip${on ? " on" : ""}`}
                      onClick={() => c.bound && set(c.bound, on ? "" : v)}>
                {label}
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
    <div className="modal-scrim" role="presentation"
         onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal filters-modal" role="dialog" aria-modal="true"
           aria-label="Radar filters">
        <div className="modal-head">
          <b>Filters</b>
          <span className="spacer" />
          <button type="button" className="ghost tiny" aria-label="Close"
                  onClick={onClose}>✕</button>
        </div>

        {/* A PRESET IS A SAVED SNAPSHOT OF THE WHOLE CONFIGURATION, so it
            is one dropdown above the tabs -- not a chip row per section,
            which is what made it look like each tab had its own. */}
        <div className="modal-preset">
          <label htmlFor="radar-preset">Preset</label>
          <select id="radar-preset"
                  value={dirty ? "" : (from ?? "")}
                  onChange={(e) => {
                    const p = presets.find((x) => x.name === e.target.value);
                    if (!p) { setFrom(null); return; }
                    setTouched(true);
                    setCond(condOf(p, tabs));   // the WHOLE configuration
                    setFrom(p.name);
                  }}>
            <option value="">{dirty || !from ? "Custom" : "Custom"}</option>
            {presets.map((p) => (
              <option key={p.id} value={p.name}>{p.name}</option>
            ))}
          </select>
          {from && dirty && (
            <span className="muted small" title="Edited since it was loaded">
              {from} *
            </span>
          )}
          <span className="inline-form">
            <input value={name} placeholder="save as…"
                   aria-label="preset name"
                   onChange={(e) => setName(e.target.value)} />
            <button type="button" disabled={!name.trim() || busy}
                    onClick={async () => {
                      const n = name.trim();
                      // AWAITED, and only on success. This fired and
                      // forgot: the dropdown selected the new preset the
                      // instant the button was pressed, so a refused save
                      // left somebody looking at a preset that does not
                      // exist, with nothing on screen saying so.
                      if (!(await onSavePreset(n, cond))) return;
                      // SELECT IT. Saving and leaving the box reading
                      // "Custom" gives no sign it worked, which is how
                      // somebody comes back expecting it and finds the
                      // dropdown looking untouched.
                      setFrom(n);
                      setName("");
                    }}>
              Save preset
            </button>
          </span>
        </div>

        {/* THE TAB ONLY CHANGES WHICH SECTION IS VISIBLE. It does not
            change the preset and it does not change the configuration. */}
        <div className="tabs" role="tablist" aria-label="Filter sections">
          {tabs.map((t) => (
            <button key={t.key} type="button" role="tab"
                    aria-selected={t.key === active.key}
                    className={t.key === active.key ? "active" : ""}
                    onClick={() => setTab(t.key)}>
              {t.label}
            </button>
          ))}
        </div>

        <div className="modal-body">
          {active.note && (
            <p className="ctl-note muted small">{active.note}</p>
          )}
          <div className="ctl-panel">
            {active.controls.map(render)}
          </div>
          {coverage}
          {active.unavailable.length > 0 && (
            <div className="ctl-gap">
              <span className="muted small">Not collected yet:</span>
              <ul>
                {active.unavailable.map((u) => (
                  <li key={u.label}><b>{u.label}</b> — {u.why}</li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <div className="modal-foot">
          <span className="muted small">
            {count ? `${count} condition${count === 1 ? "" : "s"}` : "no conditions"}
            {from && !dirty ? ` · ${from}` : from ? " · Custom" : ""}
          </span>
          <span className="spacer" />
          {saveError && (
            <span className="bad small" role="alert">{saveError}</span>
          )}
          <button type="button" className="ghost tiny" onClick={onClose}>
            Cancel
          </button>
          {/* WITHOUT `tabs` THERE IS NO BODY TO POST, only a null for
              every bound -- which is the wipe this guard exists to
              prevent. */}
          <button type="button" disabled={busy || tabs.length === 0}
                  title={tabs.length === 0
                    ? "Still loading the controls" : undefined}
                  onClick={() => onApply(cond)}>
            {busy ? "applying…" : "Apply"}
          </button>
        </div>
      </div>
    </div>
  );
}
