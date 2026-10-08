// Forward returns and followability, on the wallet page (spec section 15/16).
//
// `services/forward_returns` measures what the token did after each of the
// wallet's OWN buys, from stored price snapshots, and the wallet terminal
// serves the stored aggregate in its `quality` section -- the same request
// the rest of the page reads, so this adds no clock.
//
// The numbers are SAMPLED. Snapshots land about every thirty minutes, so a
// +5m horizon is usually unknown, and the section says that out loud instead
// of letting an empty cell read as a flat token. Every median carries its
// sample; a sample of zero is UNKNOWN, never 0%.

import { DataState, Panel, Table, ago, num, pct } from "../lib/ui";
import type { ForwardSection, FwdStat } from "../lib/walletintel";
import { dur } from "./WalletIntel";

/** A ratio (0.62) as a share ("62%"). */
const share = (v: number) => `${Math.round(v * 100)}%`;

/** One median, or UNKNOWN with the reason. */
function Med({ s, fmt, why }: {
  s: FwdStat | undefined; fmt: (v: number) => string; why: string;
}) {
  const v = s?.median_pct ?? s?.median_sec ?? s?.median_share ?? s?.median ?? null;
  if (!s || !s.n || v === null) return <DataState state="unknown" note={why} />;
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

const nOf = (n: number | undefined, of: number) =>
  `${num(n ?? 0)} of ${num(of)} buys`;

export function ForwardReturns({ f }: { f: ForwardSection | undefined }) {
  const m = f?.method;
  const s = f?.stats ?? null;
  const every = m?.snapshot_every_sec ? Math.round(m.snapshot_every_sec / 60) : 30;
  const note = `Sampled about every ${every} minutes — short horizons are often unknown.`;
  if (!f) {
    return (
      <Panel title="Forward returns & followability" note={note}>
        <p className="empty">
          This server did not send forward returns with the wallet document, so nothing is
          said about what its buys did next.
        </p>
      </Panel>
    );
  }
  if (!s) {
    return (
      <Panel title="Forward returns & followability" note={note}>
        <p className="empty">
          No buy of this wallet has been measured forward yet — UNKNOWN, not "no edge". A buy
          is measured once a priced fill is recorded and its +24h could have been sampled.
        </p>
        <p className="muted small">{m?.note}</p>
      </Panel>
    );
  }
  const eps = s.episodes;
  const unknownHorizon = (label: string) => {
    const h = m?.horizons.find((x) => x.label === label);
    return h
      ? `No buy had a snapshot within ±${dur(h.tolerance_sec)} of +${label}. Unknown, not 0.`
      : "No snapshot inside this horizon's tolerance. Unknown, not 0.";
  };
  return (
    <Panel title="Forward returns & followability" note={note}>
      <div className="q-figs">
        <Fig label="Buys measured" hint={`${num(s.episodes)} decisions — buys of one token within ${dur(s.episode_sec)} count once${s.dust_buys ? `; ${num(s.dust_buys)} under $${s.meaningful_buy_usd ?? 25} are stored but never a sample` : ""}`}>
          {num(s.buys)}
        </Fig>
        <Fig label="Hit rate +24h"
             hint={s.hit_rate_24h?.n ? `up 24h later · ${nOf(s.hit_rate_24h.n, eps)}` : "no +24h sample"}>
          {s.hit_rate_24h?.pct != null ? `${s.hit_rate_24h.pct.toFixed(0)}%`
            : <DataState state="unknown" note="No buy had a +24h snapshot in tolerance." />}
        </Fig>
        <Fig label="Hit rate +1h"
             hint={s.hit_rate_1h?.n ? `up 1h later · ${nOf(s.hit_rate_1h.n, eps)}` : "no +1h sample"}>
          {s.hit_rate_1h?.pct != null ? `${s.hit_rate_1h.pct.toFixed(0)}%`
            : <DataState state="unknown" note="No buy had a +1h snapshot in tolerance." />}
        </Fig>
        <Fig label="Median MFE" hint={`best sampled price in 24h · ${nOf(s.mfe?.n, eps)}`}>
          <Med s={s.mfe} fmt={pct} why="No snapshot in the 24h after any buy." />
        </Fig>
        <Fig label="Median MAE" hint={`worst sampled dip in 24h · ${nOf(s.mae?.n, eps)}`}>
          <Med s={s.mae} fmt={pct} why="No snapshot in the 24h after any buy." />
        </Fig>
        <Fig label="Time to peak" hint={`sampled · ${nOf(s.time_to_peak?.n, eps)}`}>
          <Med s={s.time_to_peak} fmt={(v) => dur(v)} why="No snapshot in the 24h after any buy." />
        </Fig>
        <Fig label="Peak capture"
             hint={`share of the sampled peak its exit kept · ${num(s.peak_capture?.n ?? 0)} closed${s.peak_capture?.open ? `, ${num(s.peak_capture.open)} still open` : ""}`}>
          <Med s={s.peak_capture} fmt={share}
               why="No round trip closed with a sampled peak above the entry yet." />
        </Fig>
        {/* PERSISTENCE (section 17): does the move HOLD? The share of the
            sampled 24h peak still there at +24h -- 100% kept it all, 0%
            gave it all back. An aggregate stored before it existed has no
            figure yet: unknown, never 0. */}
        <Fig label="Persistence"
             hint={`share of the sampled peak still held at +24h · ${nOf(s.persistence?.n, eps)}`}>
          <Med s={s.persistence} fmt={share}
               why="No buy had both a move above its entry and a +24h snapshot in tolerance." />
        </Fig>
        <Fig label={`First +${s.first_move?.threshold_pct ?? m?.meaningful_move_pct ?? 20}% move`}
             hint={s.first_move?.n
               ? `median time · reached on ${num(s.first_move.n)} of ${num(s.first_move.of)} buys with a 24h series`
               : `no sampled +${s.first_move?.threshold_pct ?? 20}% move in 24h`}>
          <Med s={s.first_move} fmt={(v) => dur(v)}
               why="No buy showed a sampled move this large in its first 24h." />
        </Fig>
      </div>

      <div className="grid two" style={{ marginTop: 10 }}>
        <div>
          <h3 className="small">Median return after the buy</h3>
          <Table
            dense
            head={["Horizon", "Median", "Sample"]}
            rows={(m?.horizons ?? []).map((h) => {
              const st = s.horizons?.[h.label];
              return [
                <b>+{h.label}</b>,
                <Med s={st} fmt={pct} why={unknownHorizon(h.label)} />,
                <span className={st?.n ? "" : "muted"}
                      title={`a snapshot within ±${dur(h.tolerance_sec)} of +${h.label}`}>
                  {nOf(st?.n, eps)}
                </span>,
              ];
            })}
            empty="No horizons were sent."
          />
        </div>
        <div>
          <h3 className="small">Followability — share of the move still ahead</h3>
          <Table
            dense
            head={["Bought after", "Move left", "Sample"]}
            rows={(m?.follow_delays ?? []).map((d) => {
              const st = s.followability?.[d.label];
              return [
                <b>+{d.label}</b>,
                <Med s={st} fmt={share}
                     why={`No snapshot within ±${dur(d.tolerance_sec)} of +${d.label} after a buy that went up. Unknown, not 0.`} />,
                <span className={st?.n ? "" : "muted"}>{nOf(st?.n, eps)}</span>,
              ];
            })}
            empty="No follow delays were sent."
          />
          <p className="muted small">
            100% means a follower buying that late still had the wallet's whole sampled move
            ahead; 0% means it was gone.
          </p>
        </div>
      </div>
      <p className="muted small">
        {m?.note}
        {s.computed_at ? ` Aggregate stored ${ago(s.computed_at)} ago.` : ""}
      </p>
    </Panel>
  );
}
