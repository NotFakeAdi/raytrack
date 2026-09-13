// The chain <option>s every filter uses, from the backend's own registry.
//
// Six pages hardcoded solana / base / ethereum, so BNB and Robinhood could not
// be filtered to anywhere -- an operator looking at an unfiltered list had no
// way to tell "no BNB rows" from "BNB is not offered". Read once through the
// shared live store, however many filters are on screen.
//
// The fallback is only for the moment before the vocabulary arrives (or if it
// cannot be read): a filter that briefly offers the five supported chains is
// better than one that offers none.

import { REFRESH, useLive } from "../lib/refresh";

const FALLBACK = ["solana", "ethereum", "base", "bnb", "robinhood"];

export default function ChainOptions() {
  const v = useLive<{ chains: { key: string; name: string }[] }>(
    "/deployments/vocabulary",
    { interval: REFRESH.fixed },
  );
  const keys = v.data?.chains?.length
    ? v.data.chains.map((c) => c.key)
    : FALLBACK;
  return (
    <>
      {keys.map((k) => (
        <option key={k} value={k}>
          {k}
        </option>
      ))}
    </>
  );
}
