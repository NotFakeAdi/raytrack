// Forward returns and followability, on the wallet page (spec section 15/16).
//
// `services/forward_returns` measures what the token did after each of the
// wallet's OWN buys, from stored price snapshots, and the wallet terminal
// serves the stored aggregate in its `quality` section -- the same request
// the rest of the page reads, so this adds no clock.
//
// The numbers are SAMPLED. Snapshots land about every thirty minutes, so a
// +5m horizon is usually unknown. Every median carries its sample; a sample
// of zero is UNKNOWN, never 0% -- and since the owner's 2026-10-14 review
// ("never a wall of UNKNOWN") an unknown figure or horizon is LEFT OUT and
// COUNTED in one line, rather than drawn as a tile or a row that says so.

import { Panel, Table, ago, num, pct } from "../lib/ui";
import type { ForwardSection, FwdStat } from "../lib/walletintel";
import { dur } from "./WalletIntel";

/** A ratio (0.62) as a share ("62%"). */
const share = (v: number) => `${Math.round(v * 100)}%`;

/** One median, or null when nothing was sampled -- unknown, never 0. */
function med(s: FwdStat | undefined, fmt: (v: number) => string): React.ReactNode | null {
  const v = s?.median_pct ?? s?.median_sec ?? s?.median_share ?? s?.median ?? null;
  if (!s || !s.n || v === null) return null;
  return <span className={s.median_pct != null ? (v > 0 ? "ok" : v < 0 ? "bad" : "") : ""}>{fmt(v)}</span>;
}

function Fig({ label, children, hint }: {
  label: string; children: React.ReactNode; hint?: React.ReactNode;
}) {
  return (
    <div className="q-fig">
      <span className="q-fig-label">{label}</span>
      <span className="q-fig-value">{children}</span>
      {hint && <span className="q-fig-hint">{hint}</span>}
    </div>
  );
}

/** A figure only when it was sampled: an unknown one is left out. */
function Opt({ label, v, hint }: { label: string; v: React.ReactNode | null; hint: React.ReactNode }) {
  return v === null ? null : <Fig label={label} hint={hint}>{v}</Fig>;
}

const nOf = (n: number | undefined, of: number) =>
  `${num(n ?? 0)} of ${num(of)} buys`;

/** Nothing measured forward: the page draws no block (the wallet page gates
 *  on `stats` too). */
export function ForwardReturns({ f }: { f: ForwardSection | undefined }) {
  const m = f?.method;
  const s = f?.stats ?? null;
  if (!f || !s) return null;
  const every = m?.snapshot_every_sec ? Math.round(m.snapshot_every_sec / 60) : 30;
  const note = `Sampled about every ${every} minutes — short horizons are often unknown.`;
  const eps = s.episodes;
  const hit = (h: { pct?: number | null; n?: number } | undefined) =>
    h?.pct != null ? `${h.pct.toFixed(0)}%` : null;
  const v = {
    h24: hit(s.hit_rate_24h), h1: hit(s.hit_rate_1h), mfe: med(s.mfe, pct),
    mae: med(s.mae, pct), peak: med(s.time_to_peak, (x) => dur(x)),
    capture: med(s.peak_capture, share), persistence: med(s.persistence, share),
    first: med(s.first_move, (x) => dur(x)),
  };
  const figs = Object.values(v);
  const known = figs.filter((x) => x !== null);
  const horizons = (m?.horizons ?? []).map((h) => ({ h, v: med(s.horizons?.[h.label], pct) }));
  const follows = (m?.follow_delays ?? []).map((d) => ({ d, v: med(s.followability?.[d.label], share) }));
  const knownH = horizons.filter((x) => x.v !== null);
  const knownF = follows.filter((x) => x.v !== null);
  if (!known.length && !knownH.length && !knownF.length) return null;
  const unknown = (figs.length - known.length) + (horizons.length - knownH.length)
    + (follows.length - knownF.length);
  return (
    <Panel title="Forward returns & followability" note={note}>
      <div className="q-figs">
        <Fig label="Buys measured" hint={`${num(s.episodes)} decisions — buys of one token within ${dur(s.episode_sec)} count once${s.dust_buys ? `; ${num(s.dust_buys)} under $${s.meaningful_buy_usd ?? 25} are stored but never a sample` : ""}`}>
          {num(s.buys)}
        </Fig>
        <Opt label="Hit rate +24h" v={v.h24} hint={`up 24h later · ${nOf(s.hit_rate_24h?.n, eps)}`} />
        <Opt label="Hit rate +1h" v={v.h1} hint={`up 1h later · ${nOf(s.hit_rate_1h?.n, eps)}`} />
        <Opt label="Median MFE" v={v.mfe} hint={`best sampled price in 24h · ${nOf(s.mfe?.n, eps)}`} />
        <Opt label="Median MAE" v={v.mae} hint={`worst sampled dip in 24h · ${nOf(s.mae?.n, eps)}`} />
        <Opt label="Time to peak" v={v.peak} hint={`sampled · ${nOf(s.time_to_peak?.n, eps)}`} />
        <Opt label="Peak capture" v={v.capture}
             hint={`share of the sampled peak its exit kept · ${num(s.peak_capture?.n ?? 0)} closed${s.peak_capture?.open ? `, ${num(s.peak_capture.open)} still open` : ""}`} />
        {/* PERSISTENCE (section 17): does the move HOLD? The share of the
            sampled 24h peak still there at +24h -- 100% kept it all, 0%
            gave it all back. */}
        <Opt label="Persistence" v={v.persistence}
             hint={`share of the sampled peak still held at +24h · ${nOf(s.persistence?.n, eps)}`} />
        <Opt label={`First +${s.first_move?.threshold_pct ?? m?.meaningful_move_pct ?? 20}% move`} v={v.first}
             hint={`median time · reached on ${num(s.first_move?.n ?? 0)} of ${num(s.first_move?.of ?? 0)} buys with a 24h series`} />
      </div>
      {(!!knownH.length || !!knownF.length) && (
        <div className="wd-grid" style={{ marginTop: 10 }}>
          {!!knownH.length && (
            <div>
              <h3 className="small">Median return after the buy</h3>
              <Table
                dense
                head={["Horizon", "Median", "Sample"]}
                rows={knownH.map(({ h, v }) => [
                  <b>+{h.label}</b>, v,
                  <span title={`a snapshot within ±${dur(h.tolerance_sec)} of +${h.label}`}>
                    {nOf(s.horizons?.[h.label]?.n, eps)}
                  </span>,
                ])}
              />
            </div>
          )}
          {!!knownF.length && (
            <div>
              <h3 className="small">Followability — share of the move still ahead</h3>
              <Table
                dense
                head={["Bought after", "Move left", "Sample"]}
                rows={knownF.map(({ d, v }) => [
                  <b>+{d.label}</b>, v, nOf(s.followability?.[d.label]?.n, eps),
                ])}
              />
              <p className="muted small">
                100% means a follower buying that late still had the wallet's whole sampled move
                ahead; 0% means it was gone.
              </p>
            </div>
          )}
        </div>
      )}
      <p className="muted small">
        {unknown ? `${num(unknown)} figure${unknown === 1 ? "" : "s"} had no snapshot inside the tolerance — unknown, not 0, and left out. ` : ""}
        {m?.note}
        {s.computed_at ? ` Aggregate stored ${ago(s.computed_at)} ago.` : ""}
      </p>
    </Panel>
  );
}
