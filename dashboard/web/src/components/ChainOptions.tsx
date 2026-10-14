// The chain <option>s every filter uses, from the backend's own registry.
//
// Six pages hardcoded solana / base / ethereum, so BNB and Robinhood could not
// be filtered to anywhere -- an operator looking at an unfiltered list had no
// way to tell "no BNB rows" from "BNB is not offered". Read once through the
// shared live store, however many filters are on screen.
//
// The fallback is only for the moment before the registry arrives (or if it
// cannot be read): a filter that briefly offers the five supported chains is
// better than one that offers none. It lives in ChainTabs, with the
// capability map: `feature` hides the chains that feature is UNSUPPORTED on
// and marks the UNAVAILABLE ones, exactly as the tabs do.

import { type FeatureKey, useChainSupport } from "./ChainTabs";

export default function ChainOptions({ feature }: { feature?: FeatureKey } = {}) {
  const { shown, cell } = useChainSupport(feature);
  return (
    <>
      {shown.map((r) => {
        const fc = cell(r);
        const off = fc?.state === "UNAVAILABLE";
        return (
          <option key={r.key} value={r.key}
                  title={off ? (fc?.why ?? fc?.short ?? undefined) : undefined}>
            {r.key}{off ? ` (${fc?.short ?? "unavailable"})` : ""}
          </option>
        );
      })}
    </>
  );
}
