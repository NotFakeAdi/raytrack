// "Clear all", for any filter row whose filters live in the URL.
//
// Shown only when something is actually filtered, and says how many: a
// button that is always there, clearing nothing, teaches people to ignore it.
// Clearing resets the page offset too -- page 4 of the old filter is not a
// place in the new one.

import { useActiveFilters } from "../lib/urlstate";

export default function ClearFilters({ keys }: { keys: readonly string[] }) {
  const { active, clearAll } = useActiveFilters(keys);
  if (!active.length) return null;
  return (
    <button
      className="tiny clear-filters"
      onClick={clearAll}
      title={active.map(([k, v]) => `${k}: ${v}`).join("\n")}
    >
      Clear all ({active.length})
    </button>
  );
}
