// The filters that are on, as chips: SOLANA ×  DORMANT ×  24H ×  Clear all.
//
// Part 7. A count on a "Clear all (3)" button said something was filtered but
// not what, so an operator reading a short list had to scan every control to
// learn why it was short. Each chip removes just its own filter; Clear all
// removes every one. Both reset the page offset -- page 4 of the old filter
// is not a place in the new one. Shown only when something is filtered.

import { useSearchParams } from "react-router-dom";
import { useActiveFilters } from "../lib/urlstate";

// Keys whose value reads fine on its own. Anything else gets its name too,
// so "2" becomes "min alerts 2" rather than a bare number.
const SELF_EVIDENT = new Set(["chain", "type", "kind", "status", "window",
  "time", "days", "range", "protocol", "tab", "outcome", "trigger"]);

export default function ClearFilters({
  keys,
  labels,
  shown = [],
}: {
  keys: readonly string[];
  /** Friendlier names for keys, e.g. { min_alerts: "min alerts" }. */
  labels?: Record<string, string>;
  /** Keys whose OWN control already shows the value (a lit tab, tile or
   *  segment, a filled box): no chip -- Clear all still clears them. Every
   *  filter was printed twice, "BNB" lit in the strip and a "BNB ×" chip
   *  beside it, and on Wallet Alerts the chip pushed Views onto a row of
   *  its own (the 2026-10-15 visual QA, D16). A chip is for a filter with
   *  nothing else on screen saying it (a token from a quick view). */
  shown?: readonly string[];
}) {
  const { active, clearAll } = useActiveFilters(keys);
  const [, setParams] = useSearchParams();
  if (!active.length) return null;
  const chips = active.filter(([k]) => !shown.includes(k));
  if (!chips.length && active.length < 2) return null;
  const drop = (k: string) =>
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      next.delete(k);
      next.delete("offset");
      next.delete("page");
      return next;
    }, { replace: true });
  return (
    <span className="filter-chips" aria-label="Active filters">
      {chips.map(([k, v]) => {
        // An address is shortened and keeps its case. A 44-character wallet
        // printed whole (and upper-cased, which is no longer the address)
        // pushed the Tracked Alerts page 100px past a phone's width.
        const long = v.length > 20 && !/\s/.test(v);
        const word = v === "1" ? "" : long ? `${v.slice(0, 6)}…${v.slice(-4)}` : v.replace(/_/g, " ");
        const name = labels?.[k] ?? k.replace(/_/g, " ");
        const text = SELF_EVIDENT.has(k) && word ? word : `${name}${word ? ` ${word}` : ""}`;
        return (
          <button key={k} className="filter-chip" onClick={() => drop(k)}
                  title={`Remove ${name} filter${long ? ` (${v})` : ""}`}>
            {long ? `${name.toUpperCase()} ${word}` : text.toUpperCase()} <i aria-hidden="true">×</i>
          </button>
        );
      })}
      {active.length > 1 && (
        <button className="tiny ghost clear-filters" onClick={clearAll}>
          Clear all
        </button>
      )}
    </span>
  );
}
