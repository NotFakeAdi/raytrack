// Trade quality, on the wallet page (owner sections 14, 15 and 31).
//
// The profile line the owner asked for -- ENTRY QUALITY, PEAK CAPTURE, EXIT
// EFFICIENCY, POSITION SIZE -- from the stored per-buy rows
// (`services/forward_returns`), served in the page's ONE document
// (`quality.trade_quality`), so this section adds no clock. Every figure is
// a median WITH its n: a median of three is not a median of thirty, and n=0
// is UNKNOWN, never 0.
//
// The per-buy table is the one thing fetched separately, and only when the
// operator opens it (`GET /wallets/{chain}/{address}/entries`, stored reads
// only) -- a button, not a poll.

import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { Panel, Table, TokenLink, ago, num, pct, usd } from "../lib/ui";
import type { EntryPage, FwdStat, TradeQuality as TQ } from "../lib/walletintel";
import Pager from "./Pager";
import { TimingBadge, dur } from "./WalletIntel";

const PAGE = 20;

/** A ratio (0.62) as a share ("62%"). */
const share = (v: number) => `${Math.round(v * 100)}%`;

/** One median with its sample, or null when nothing was sampled -- unknown,
 *  never 0, and LEFT OUT (owner, 2026-10-14: never a wall of UNKNOWN). */
function med(s: FwdStat | undefined, fmt: (v: number) => string): React.ReactNode | null {
  const v = s?.median_usd ?? s?.median_share ?? s?.median_pct ?? s?.median_sec
    ?? s?.median ?? null;
  if (!s || !s.n || v === null) return null;
  return <span>{fmt(v)}</span>;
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

/** A figure only when it was measured. */
function Opt({ label, v, hint }: { label: string; v: React.ReactNode | null; hint: React.ReactNode }) {
  return v === null ? null : <Fig label={label} hint={hint}>{v}</Fig>;
}
const nOf = (s: FwdStat | undefined, of: number) => `n=${num(s?.n ?? 0)} of ${num(of)}`;

export function TradeQuality({ chain, address, t }: {
  chain: string; address: string; t: TQ | undefined;
}) {
  const [open, setOpen] = useState(false);
  const [offset, setOffset] = useState(0);
  const [page, setPage] = useState<EntryPage | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!open) return;
    setFailed(false);
    api.get<EntryPage>(`/wallets/${chain}/${address}/entries?limit=${PAGE}&offset=${offset}`)
      .then(setPage).catch(() => { setPage(null); setFailed(true); });
  }, [open, offset, chain, address]);

  const note = "Medians over meaningful buys, one per decision; each says its n.";
  // Nothing measured: no block. The wallet page gates on `measured` too.
  if (!t || !t.measured) return null;
  const r = t.reconstruction;
  const tm = t.entry_timing;
  const eps = t.episodes;
  const v = {
    mcap: med(t.entry_mcap, usd), liq: med(t.entry_liquidity, usd),
    age: med(t.token_age, (x) => dur(x)),
    timing: tm && tm.classified ? `${num(tm.EARLY)} early · ${num(tm.MID)} mid · ${num(tm.LATE)} late` : null,
    capture: med(t.peak_capture, share), exit: med(t.exit_efficiency, share),
    ret: med(t.exit_return, pct), size: med(t.typical_size, usd),
  };
  const unknown = Object.values(v).filter((x) => x === null).length;
  // `measured` with every median unknown is still nothing measured: the
  // panel was eight blanks and "8 figures could not be measured" (the
  // review). Left out, like any block of Full analysis with no value.
  if (unknown === Object.keys(v).length) return null;
  return (
    <Panel title="Trade quality" note={note}
           actions={
             <button onClick={() => setOpen(!open)} aria-expanded={open}>
               {open ? "Hide buys" : "Per-buy entries"}
             </button>
           }>
      <div className="q-figs">
        <Opt label="Median entry MC" v={v.mcap} hint={`market cap at the buy · ${nOf(t.entry_mcap, eps)}`} />
        <Opt label="Median entry liquidity" v={v.liq} hint={`pool liquidity at the buy · ${nOf(t.entry_liquidity, eps)}`} />
        <Opt label="Token age at entry" v={v.age} hint={`from a stored launch time · ${nOf(t.token_age, eps)}`} />
        <Opt label="Entry timing" v={v.timing}
             hint={`${num(tm?.UNKNOWN ?? 0)} unknown · early under ${dur(t.thresholds.early_age_sec)} old or before a ${t.thresholds.early_move_x}x; late under +${t.thresholds.late_mfe_pct}%`} />
        <Opt label="Peak capture" v={v.capture} hint={`share of the sampled move its exit kept · ${nOf(t.peak_capture, eps)}`} />
        <Opt label="Exit efficiency" v={v.exit} hint={`exit as a share of the sampled peak price while held · ${nOf(t.exit_efficiency, eps)}`} />
        <Opt label="Realised vs entry" v={v.ret} hint={`median return from the buy to its exit · ${nOf(t.exit_return, eps)}`} />
        <Opt label="Typical size" v={v.size}
             hint={`median buy · n=${num(t.typical_size?.n ?? 0)}${t.dust_buys ? ` · ${num(t.dust_buys)} under $${t.meaningful_buy_usd} not counted` : ""}`} />
      </div>
      {unknown > 0 && (
        <p className="muted small">
          {num(unknown)} figure{unknown === 1 ? "" : "s"} could not be measured from the stored buys —
          unknown, not 0, and left out.
        </p>
      )}
      <p className="muted small">
        {r.transfers_read === false
          ? "Transfers out could not be read, so a bag sent away may still look open. "
          : r.transfers_out
            ? `${num(r.transfers_out)} token transfer${r.transfers_out === 1 ? "" : "s"} out${r.internal_transfers ? ` (${num(r.internal_transfers)} to linked wallets)` : ""} — not sales: cost removed, nothing realised${r.transferred_positions ? `, ${num(r.transferred_positions)} position${r.transferred_positions === 1 ? "" : "s"} emptied this way and never graded` : ""}. `
            : ""}
        {r.orphan_exits ? `${num(r.orphan_exits)} sell${r.orphan_exits === 1 ? "" : "s"} with no recorded buy before ${r.orphan_exits === 1 ? "it" : "them"} — no entry to measure, never profit. ` : ""}
        {r.note}
      </p>
      {open && (
        <>
          {failed && <p className="empty">The per-buy rows could not be read. Nothing is shown rather than a guess.</p>}
          {page && (
            <>
              <Table
                dense
                head={["When", "Token", "Size", "Entry MC", "Liquidity", "Age", "Timing",
                       "MFE 24h", "MAE 24h", "To peak", "+24h", "Exit", "Capture",
                       "Exit eff.", "Persistence"]}
                rows={page.rows.map((e) => {
                  const why = (k: string) => e.unknown?.[k] ?? "no reason was stored for this gap";
                  const gap = (k: string) => <span className="muted" title={why(k)}>—</span>;
                  return [
                    `${ago(e.buy_ts)} ago`,
                    <TokenLink chain={chain} token={e.token} />,
                    <span className={e.meaningful ? "" : "muted"}
                          title={e.meaningful ? undefined : `under $${page.meaningful_buy_usd}: stored, never a signal sample`}>
                      {e.entry_usd != null ? usd(e.entry_usd) : "—"}
                    </span>,
                    e.entry_mcap_usd != null
                      ? <span title={e.entry_market_basis ?? undefined}>{usd(e.entry_mcap_usd)}</span>
                      : gap("entry_mcap"),
                    e.entry_liq_usd != null ? usd(e.entry_liq_usd) : gap("entry_liq"),
                    e.token_age_sec != null
                      ? <span title={`basis: ${e.age_basis}`}>{dur(e.token_age_sec)}</span>
                      : gap("token_age"),
                    <TimingBadge timing={e.entry_timing} basis={e.timing_basis} />,
                    e.mfe_pct != null ? pct(e.mfe_pct) : gap("mfe"),
                    e.mae_pct != null ? pct(e.mae_pct) : gap("mae"),
                    e.time_to_peak_sec != null ? dur(e.time_to_peak_sec) : gap("time_to_peak"),
                    e.ret_24h_pct != null ? pct(e.ret_24h_pct) : gap("24h"),
                    e.exit_return_pct != null ? pct(e.exit_return_pct)
                      : <span className="muted" title={why("peak_capture")}>{(e.capture_state ?? "—").toLowerCase().replace(/_/g, " ")}</span>,
                    e.peak_capture != null ? share(e.peak_capture) : gap("peak_capture"),
                    e.exit_efficiency != null ? share(e.exit_efficiency) : gap("peak_capture"),
                    e.persistence != null ? share(e.persistence) : gap("persistence"),
                  ];
                })}
                empty="No buy of this wallet has been measured yet."
              />
              <Pager offset={offset} limit={PAGE} total={page.total} onOffset={setOffset} />
            </>
          )}
        </>
      )}
    </Panel>
  );
}
