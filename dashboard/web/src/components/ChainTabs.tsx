// ALL · SOLANA · ETHEREUM · BASE · BNB · ROBINHOOD, as one control everywhere.
//
// Part 6. Chain was a <select> on some pages, a segmented row on none, and
// absent on others -- so "show me Robinhood" meant learning each page. The
// chains come from the backend's own registry (`/chains`, the same read
// ChainOptions makes, shared through the live store), and the choice lives in the URL
// under `chain`, which every list endpoint already filters on server side.
// Changing it drops the page offset: page 4 of Solana is not a place in BNB.

import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { useScrollFade } from "../lib/motion";

const FALLBACK = ["solana", "ethereum", "base", "bnb", "robinhood"];

export function useChains(): string[] {
  const v = useLive<{ chains: { key: string }[] }>("/chains",
                                                   { interval: REFRESH.fixed });
  return v.data?.chains?.length ? v.data.chains.map((c) => c.key) : FALLBACK;
}

export default function ChainTabs({
  urlKey = "chain",
  value,
  onChange,
}: {
  urlKey?: string;
  /** Controlled mode, for pages whose filters live in one URL object. */
  value?: string;
  onChange?: (v: string) => void;
}) {
  const chains = useChains();
  const [fromUrl, setUrl] = useUrlState<string>(urlKey, "");
  const current = value ?? fromUrl;
  const set = onChange ?? setUrl;
  const fade = useScrollFade<HTMLDivElement>();
  return (
    <div className="tabs chain-tabs" ref={fade} role="tablist" aria-label="Chain">
      {["", ...chains].map((c) => (
        <button
          key={c || "all"}
          role="tab"
          aria-selected={current === c}
          className={current === c ? "active" : ""}
          onClick={() => set(c)}
        >
          {c ? c.toUpperCase() : "ALL"}
        </button>
      ))}
    </div>
  );
}
