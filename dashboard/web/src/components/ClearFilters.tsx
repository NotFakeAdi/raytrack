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
}: {
  keys: readonly string[];
  /** Friendlier names for keys, e.g. { min_alerts: "min alerts" }. */
  labels?: Record<string, string>;
}) {
  const { active, clearAll } = useActiveFilters(keys);
  const [, setParams] = useSearchParams();
  if (!active.length) return null;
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
      {active.map(([k, v]) => {
        const word = v === "1" ? "" : v.replace(/_/g, " ");
        const name = labels?.[k] ?? k.replace(/_/g, " ");
        const text = SELF_EVIDENT.has(k) && word ? word : `${name}${word ? ` ${word}` : ""}`;
        return (
          <button key={k} className="filter-chip" onClick={() => drop(k)}
                  title={`Remove ${name} filter`}>
            {text.toUpperCase()} <i aria-hidden="true">×</i>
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
