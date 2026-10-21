// A labelled segmented filter bound to one URL key: STATE  ALL · WATCHING · UNWATCHED.
//
// Part 11. Filters were a mix of <select>s and button rows, each page making
// its own, so the same dimension looked different on every page and a
// dropdown hid its options until opened. One control, one look: the options
// are visible, the lit one is the filter, and the value lives in the URL
// (useUrlState drops the page offset, so page 4 of the old filter is never
// shown for the new one).
//
// An option can be disabled with a reason. That is how a dimension the brief
// names but the store cannot serve (DCA, SELL, CLUSTER on wallet alerts) is
// shown honestly: present, greyed, and saying why, rather than a button that
// can only ever return nothing.

import { useCallback } from "react";
import { useUrlState } from "../lib/urlstate";
import { useScrollFade, useSwap } from "../lib/motion";

// The label may carry a count beside the word (the Pulse's segments).
export type SegOption = [value: string, label: React.ReactNode, disabledWhy?: string];

export function Segmented({
  label,
  value,
  onChange,
  options,
  title,
}: {
  label?: string;
  value: string;
  onChange: (v: string) => void;
  options: SegOption[];
  title?: string;
}) {
  // Eight providers in one row ran off a phone; the row scrolls now, and
  // the fade says which side has more.
  const fade = useScrollFade<HTMLSpanElement>();
  // The lit option glides to the new one and what the filter controls fades
  // in (the 2026-10-14 UX brief's motion pass, `useSwap`): read from the
  // DOM, so none of the pages using this had to change.
  const swap = useSwap<HTMLSpanElement>(value);
  const ref = useCallback((el: HTMLSpanElement | null) => {
    fade(el);
    swap(el);
  }, [fade, swap]);
  return (
    <span className="filter-group" title={title}>
      {label && <label>{label}</label>}
      <span className="tabs" ref={ref} role="tablist" aria-label={label}>
        {options.map(([v, text, why]) => (
          <button
            key={v || "all"}
            type="button"
            role="tab"
            aria-selected={value === v}
            className={value === v ? "active" : ""}
            disabled={!!why}
            title={why}
            onClick={() => onChange(v)}
          >
            {text}
          </button>
        ))}
      </span>
    </span>
  );
}

export default function UrlSegmented({
  urlKey,
  label,
  options,
  fallback = "",
  title,
}: {
  urlKey: string;
  label?: string;
  options: SegOption[];
  fallback?: string;
  title?: string;
}) {
  const [value, set] = useUrlState<string>(urlKey, fallback);
  return (
    <Segmented label={label} value={value} onChange={set} options={options}
               title={title} />
  );
}
