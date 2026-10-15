// ALL · SOLANA · ETHEREUM · BASE · BNB · ROBINHOOD, as one control everywhere.
//
// Part 6. Chain was a <select> on some pages, a segmented row on none, and
// absent on others -- so "show me Robinhood" meant learning each page. The
// chains come from the backend's own registry (`/chains`, the same read
// ChainOptions makes, shared through the live store), and the choice lives in the URL
// under `chain`, which every list endpoint already filters on server side.
// Changing it drops the page offset: page 4 of Solana is not a place in BNB.
//
// `feature` -- WHICH CHAINS THIS PAGE'S FEATURE CAN ANSWER. The owner: show
// only the chains where the Wallets features are genuinely implemented,
// hide the rest rather than offer a misleading option, and never drop a
// working chain unverified. Every row of `/chains` carries the backend's
// capability map (`services/coverage.chain_features`, read from the
// operations' own code and the keys configured), and this reads it:
//   UNSUPPORTED  no code path on that chain: the tab is HIDDEN, and the note
//                after the tabs names it with the server's own why
//   UNAVAILABLE  built, nothing configured serves it now: the tab STAYS,
//                marked, its title naming the env var. Hidden, a missing key
//                would read as a removed chain and orphan the rows stored
//   UNKNOWN / no map  shown: our own failure never hides a chain
// A URL naming a chain the page does not offer (carried from another page)
// keeps a lit "· not offered" tab saying why, so an empty list is never
// unexplained. No feature: every chain, as before. Same path and interval
// as every other reader, so no new clock; before the registry lands the
// FALLBACK below shows all five (a second, static copy of the map would be
// the drift this replaces).

import { useCallback, useRef } from "react";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { useScrollFade, useSwap } from "../lib/motion";

const FALLBACK = ["solana", "ethereum", "base", "bnb", "robinhood"];

export type FeatureKey =
  | "discover" | "top_traders" | "history" | "quality"
  | "alert_signals" | "check" | "track_alerts";

export type FeatureState = "OK" | "UNAVAILABLE" | "UNSUPPORTED" | "UNKNOWN";

export interface FeatureCell {
  state: FeatureState;
  implemented: boolean | null;
  configured: boolean | null;
  why: string | null;
  /** At most 60 characters, for a chip. */
  short: string | null;
  /** Env var NAMES that would change an UNAVAILABLE -- never a value. */
  env: string[];
  via: string[];
}

export interface ChainRow {
  key: string;
  name: string;
  family?: string;
  features?: Partial<Record<FeatureKey, FeatureCell>>;
}

interface Registry {
  chains: ChainRow[];
  features?: Partial<Record<FeatureKey, string>>;
  states?: Partial<Record<FeatureState, string>>;
}

export interface ChainSupport {
  /** Every chain the feature can answer, or might (UNKNOWN, no map yet). */
  shown: ChainRow[];
  /** UNSUPPORTED: no code path for the feature on these. */
  hidden: ChainRow[];
  /** Shown, but nothing configured serves the feature right now. */
  unavailable: ChainRow[];
  loaded: boolean;
  /** The server's words for the feature ("" without one). */
  words: string;
  /** The server's words for EVERY feature (Health names what cannot run). */
  featureWords: Partial<Record<FeatureKey, string>>;
  cell: (r: ChainRow | undefined) => FeatureCell | undefined;
}

/** A chain's name on a tab: "Solana", "Base" -- and BNB, an acronym. The
 *  key is unchanged; only the shouted "SOLANA" went (the redesign override,
 *  2026-10-15: caps are for the tiny status pills). */
export function chainWord(key: string): string {
  return key === "bnb" ? "BNB" : key.charAt(0).toUpperCase() + key.slice(1);
}

export function useChainSupport(feature?: FeatureKey): ChainSupport {
  const v = useLive<Registry>("/chains", { interval: REFRESH.fixed });
  const rows = v.data?.chains?.length ? v.data.chains : null;
  const cell = (r: ChainRow | undefined) =>
    (feature && r?.features ? r.features[feature] : undefined);
  const words = (feature && v.data?.features?.[feature]) || "";
  const featureWords = v.data?.features ?? {};
  if (!rows) {
    return { shown: FALLBACK.map((key) => ({ key, name: key.toUpperCase() })),
             hidden: [], unavailable: [], loaded: false, words, featureWords, cell };
  }
  const hidden = rows.filter((r) => cell(r)?.state === "UNSUPPORTED");
  const shown = rows.filter((r) => cell(r)?.state !== "UNSUPPORTED");
  const unavailable = shown.filter((r) => cell(r)?.state === "UNAVAILABLE");
  return { shown, hidden, unavailable, loaded: true, words, featureWords, cell };
}

/** The chain keys a page offers for `feature` (every chain without one). */
export function useChains(feature?: FeatureKey): string[] {
  return useChainSupport(feature).shown.map((c) => c.key);
}

/** "BNB · ROBINHOOD not offered here", with every why in its title. Server
 *  words only; nothing when every chain is offered. */
export function ChainNote({ support }: { support: ChainSupport }) {
  const { hidden, cell, words } = support;
  if (!hidden.length) return null;
  const whys = hidden.map((r) => `${r.name}: ${cell(r)?.why ?? cell(r)?.short ?? "not offered"}`);
  return (
    <span className="chain-note small muted" tabIndex={0}
          title={(words ? `${words} -- ` : "") + whys.join("\n")}
          aria-label={`${hidden.map((r) => r.name).join(", ")} not offered here. ${whys.join(". ")}`}>
      {hidden.map((r) => r.key.toUpperCase()).join(" · ")} not offered here
    </span>
  );
}

export default function ChainTabs({
  urlKey = "chain",
  value,
  onChange,
  feature,
  only,
}: {
  urlKey?: string;
  /** Controlled mode, for pages whose filters live in one URL object. */
  value?: string;
  onChange?: (v: string) => void;
  /** The page's feature: hides the chains it is UNSUPPORTED on, marks the
   *  ones it is UNAVAILABLE on. Omitted: every chain. */
  feature?: FeatureKey;
  /** The chains this LIST has rows on (its payload's per-chain counts over
   *  the whole list). Given, a chain must work AND have rows to be a tab
   *  (owner, 2026-10-14: every good wallet was Solana and the strip still
   *  offered five chains). Undefined -- not loaded, or a list that does not
   *  count -- filters nothing: unknown never hides a chain. */
  only?: string[];
}) {
  const support = useChainSupport(feature);
  const { shown, hidden, cell, words } = support;
  const [fromUrl, setUrl] = useUrlState<string>(urlKey, "");
  const current = value ?? fromUrl;
  const set = onChange ?? setUrl;
  const fade = useScrollFade<HTMLDivElement>();
  // The lit chain glides and the list fades in once it lands, like the
  // STATE and ACTIVITY strips in the same filter band (the review,
  // 2026-10-15, L4: this strip snapped while they glided).
  const swap = useSwap<HTMLDivElement>(current);
  const ref = useCallback((el: HTMLDivElement | null) => {
    fade(el);
    swap(el);
  }, [fade, swap]);
  // A RELOAD IS NOT "NO COUNTS" (the review, 2026-10-15, L1). Switching
  // Good wallets from 30D to 60D re-reads the list, and while it loaded
  // `only` was undefined -- every WORKING chain, which with one chain
  // working is no strip -- so the strip vanished and came back. The counts
  // are over the whole list, not the window or the chain, so the last ones
  // stand until the next ones land. Never set: still "nothing hidden".
  const lastOnly = useRef<string[] | undefined>(undefined);
  if (only) lastOnly.current = only;
  const rows = only ?? lastOnly.current;
  // ONLY CHAINS THAT WORK (the owner, 2026-10-14: "sol eth base robinhood,
  // add only chains which are valid and supported"). With a feature, a tab
  // is a chain whose feature is OK (or UNKNOWN, before the map answers);
  // UNAVAILABLE (no key configured) is hidden like UNSUPPORTED, and there
  // is no "not offered here" chip -- it was noise on every list.
  const works = shown.filter((r) => {
    const st = cell(r)?.state;
    return !feature || !st || st === "OK" || st === "UNKNOWN";
  }).map((r) => r.key);
  // AND HAS ROWS: a chain this list holds nothing on is not a tab either.
  const offered = rows ? works.filter((k) => rows.includes(k)) : works;
  // A chain the URL carries that this page does not offer stays visible and
  // lit, saying why -- never a silently empty list.
  const stray = current && !offered.includes(current) ? current : "";
  const strayRow = [...hidden, ...shown].find((r) => r.key === stray);
  const strayWhy = (rows && works.includes(stray))
    ? `nothing on this list is on ${stray.toUpperCase()}`
    : cell(strayRow)?.why
      ?? `${stray.toUpperCase()} is not one of the chains this page offers`;
  // One chain only: ALL and that chain are the same list -- no strip. With
  // the list's own counts that is a fact about its ROWS, not the tabs: one
  // chain offered while rows sit on another (Ethereum UNAVAILABLE, its
  // stored verdicts still listed) makes ALL and SOLANA different lists, so
  // the strip stays.
  const oneList = rows ? rows.length <= 1 : offered.length <= 1;
  // NO CHAIN OFFERED AT ALL: a lone ALL is a control that cannot change
  // anything (the wallet-pages QA, L1: Good wallets on a server where no
  // chain the roster holds works) -- no strip either.
  const nothing = offered.length === 0;
  if (((feature && support.loaded) || rows) && (oneList || nothing) && !stray) return null;
  return (
    <>
      <div className="tabs chain-tabs" ref={ref} role="tablist" aria-label="Chain">
        {["", ...offered].map((c) => {
          const row = shown.find((r) => r.key === c);
          const fc = c ? cell(row) : undefined;
          const unavailable = fc?.state === "UNAVAILABLE";
          return (
            <button
              key={c || "all"}
              role="tab"
              aria-selected={current === c}
              className={[current === c ? "active" : "", unavailable ? "unavailable" : ""]
                .filter(Boolean).join(" ")}
              title={unavailable
                ? `${words || "This feature"} unavailable on ${row?.name ?? c}: ${fc?.why ?? fc?.short ?? ""}`
                : undefined}
              onClick={() => set(c)}
            >
              {c ? chainWord(c) : "All"}
            </button>
          );
        })}
        {stray && (
          <button key={`stray-${stray}`} role="tab" aria-selected
                  className="active not-offered"
                  title={`${strayWhy} -- click to show every chain`}
                  onClick={() => set("")}>
            {chainWord(stray)} · not offered
          </button>
        )}
      </div>
    </>
  );
}
