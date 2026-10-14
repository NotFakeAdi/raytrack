// Slide-over quick views, for the lists an operator scans fast.
//
// Part 35 / Part 5. A token, a wallet or an alert is opened dozens of
// times an hour to decide one thing: is this worth the full page. The full page is a navigation away and back; this is a
// glance that keeps the list, its filters and its scroll position exactly
// where they were. It never replaces the detail page -- the first action in
// every drawer is "Open".
//
// What is open lives in the URL (`?peek=kind:chain:id`), so Back and a copied
// link keep it. Mounted ONCE, in the app shell, so any page can open any kind.
// Reads the same routes the detail pages read, through the shared live store,
// so a peek followed by opening the page is one request -- and no drawer ever
// reaches a provider: every route here is a stored read.

import { useEffect, useRef } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { usePresence } from "../lib/motion";
import { REFRESH, useLive, type FailureCause } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { exportToken, exportWallet, type Status } from "../lib/intel";
import { intelPath, walletHref, type QuickIntel } from "../lib/walletintel";
import { ExportMenu, StatusControl } from "./WalletActions";
import { PinButton } from "./Workspace";
import { NicknameEditor } from "./NicknameEditor";
import { useNickname } from "../lib/nicknames";
import { Icon } from "../lib/icons";
import {
  Badge, Chain, Copy, DataState, Field, Loading, Skeleton, WalletLink, ago, explorer,
  num, short, usd,
} from "../lib/ui";

export type PeekKind = "token" | "wallet" | "alert";
const KINDS: PeekKind[] = ["token", "wallet", "alert"];

export function usePeek(): [
  { kind: PeekKind; chain: string; id: string } | null,
  (kind: PeekKind, chain: string, id: string) => void,
  () => void,
] {
  const [raw, setRaw] = useUrlState<string>("peek", "");
  const [kind, chain, ...rest] = raw.split(":");
  const open = raw && (KINDS as string[]).includes(kind) && chain && rest.length
    ? { kind: kind as PeekKind, chain, id: rest.join(":") }
    : null;
  return [open, (k, c, id) => setRaw(`${k}:${c}:${id}`), () => setRaw("")];
}

function Drawer({ title, onClose, children, closing }: {
  title: React.ReactNode; onClose: () => void; children: React.ReactNode;
  /** Leaving: the exit plays (`data-closing`), and it takes no more input. */
  closing?: boolean;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (closing) return;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, closing]);
  return (
    <>
      <div className="peek-veil" onClick={onClose}
           data-closing={closing || undefined} />
      <aside className="peek" role="dialog" aria-modal="true"
             data-closing={closing || undefined} aria-hidden={closing || undefined}>
        <header className="peek-head">
          <div className="peek-title">{title}</div>
          <button ref={closeRef} className="ghost icon-btn" onClick={onClose}
                  aria-label="Close quick view" title="Close (Esc)">
            <Icon name="close" size={16} />
          </button>
        </header>
        <div className="peek-body">{children}</div>
      </aside>
    </>
  );
}

function Explorer({ chain, kind, value }: {
  chain: string; kind: "addr" | "token" | "tx"; value: string;
}) {
  const url = explorer(chain, kind, value);
  return url ? (
    <a className="button-link" href={url} target="_blank" rel="noreferrer">Explorer ↗</a>
  ) : null;
}

/** While a drawer's read is out: the shaped skeleton every panel uses (the
 *  word "Loading…" was the last of its kind), and a failure the same
 *  state block as a panel's (the 2026-10-14 UX brief): why in plain words
 *  from the read's cause, a retry, and the raw text behind a disclosure. */
function Pending({ error, cause, retry }: {
  error: string | null;
  cause?: FailureCause;
  retry?: () => void;
}) {
  if (!error) return <Skeleton rows={6} label="Loading this quick view" />;
  return <Loading error={error} cause={cause} what="this quick view" onRetry={retry} />;
}

// --------------------------------------------------------------- token ----

interface Reading { mcap: number | null; liquidity: number | null; at: number | null;
                    source: string; measure?: string; freshness?: string }
interface TokenPeek {
  ok: boolean; reason?: string; chain: string; token: string;
  identity: { symbol: string | null; name: string | null; holder_count: number | null };
  market: { latest: Reading | null; at_first_alert: Reading | null } | null;
  alert_count: number;
  watch: { until: number } | null;
}

function TokenBody({ chain, token }: { chain: string; token: string }) {
  const live = useLive<TokenPeek>(`/tokens/${chain}/${token}`, { interval: REFRESH.active });
  const d = live.data;
  if (!d) return <Pending error={live.error} cause={live.cause} retry={live.reload} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "Nothing stored for this token."}</p>;
  const now = d.market?.latest ?? null;
  const label = d.identity.symbol ? `$${d.identity.symbol}` : "Unnamed token";
  return (
    <>
      <h3 className="peek-name">
        {label}
        {d.identity.name && <span className="dim small"> {d.identity.name}</span>}
      </h3>
      <div className="addr small">
        <Chain chain={d.chain} /> <code>{short(d.token, 8, 6)}</code> <Copy value={d.token} />
      </div>
      <Field label="Market cap" value={now?.mcap != null
        ? <>{usd(now.mcap)} <span className="muted small">
            {now.at ? `${ago(now.at)} ago` : ""}{now.freshness === "STALE" ? " · stale" : ""}
          </span></>
        : <DataState state="not_measured" />} />
      <Field label="Liquidity" value={now?.liquidity != null ? usd(now.liquidity)
        : <DataState state="not_measured" />} />
      <Field label="MC at first alert" value={d.market?.at_first_alert?.mcap != null
        ? usd(d.market.at_first_alert.mcap) : "no alert recorded"} />
      <Field label="Holders" value={d.identity.holder_count != null
        ? num(d.identity.holder_count) : <DataState state="not_measured" />} />
      <Field label="Wallet alerts" value={num(d.alert_count)} />
      <Field label="Watch" value={d.watch ? <Badge tone="ok">watching</Badge> : "not watched"} />
      <div className="peek-actions">
        {/* Link buttons, not a <button> inside a <Link>: an interactive
            element inside another is two tab stops and one action. */}
        <Link className="button-link primary" to={`/admin/tokens/${chain}/${token}`}>Open</Link>
        <Link className="button-link ghost" to={`/admin/tokens/${chain}/${token}#tracking`}>Watch / Track</Link>
        <Link className="button-link ghost" to={`/admin/alerts?q=${encodeURIComponent(token)}`}>Alerts</Link>
        <Copy value={token} label="Copy CA" />
        <Explorer chain={chain} kind="token" value={token} />
        <PinButton entity={{ kind: "token", href: `/admin/tokens/${chain}/${token}`,
                             label, chain }} />
      </div>
      <ExportMenu label="Holders" run={(f) => exportToken(chain, token, f)} />
    </>
  );
}

// -------------------------------------------------------------- wallet ----

/**
 * The wallet drawer: why it was found, what it is worth, what it holds.
 *
 * Deliberately NOT a smaller copy of the wallet page. The question here is
 * "is this worth opening", so it leads with the event that produced the
 * wallet and the money, and carries no tables at all. It reads the same
 * intelligence route the page does, in its `view=quick` form, so the two can
 * never disagree about a figure they both show.
 */
function WalletBody({ chain, address }: { chain: string; address: string }) {
  const [params] = useSearchParams();
  const from = params.get("from") ?? undefined;
  const live = useLive<QuickIntel>(
    intelPath(chain, address, from, { view: "quick" }),
    { interval: REFRESH.steady });
  // Before the early returns: a hook must run on every render.
  const nick = useNickname(address);
  const w = live.data;
  if (!w) return <Pending error={live.error} cause={live.cause} retry={live.reload} />;
  if (!w.ok) return <p className="muted">{w.reason ?? "Nothing stored for this wallet."}</p>;
  const p = w.profile;
  const f = w.financials;
  const status = ((p.status?.status ?? "OBSERVED") as Status);
  const found = w.found;
  const href = walletHref(chain, address, from);
  return (
    <>
      <div className="addr small">
        <Chain chain={chain} />{" "}
        {nick && <><b className="wl-name">{nick}</b>{" "}</>}
        <code>{short(address, 8, 6)}</code> <Copy value={address} />{" "}
        <NicknameEditor address={address} showLabel />
      </div>
      {found ? (
        <div className="peek-found">
          <b>{(found.signal ?? found.found_from_type ?? "sighting")
            .replace(/_/g, " ").toLowerCase()}</b>
          {found.token && (
            <>
              {" on "}
              <Link to={`/admin/tokens/${chain}/${found.token}`}>
                {found.symbol ?? short(found.token, 4, 4)}
              </Link>
            </>
          )}
          <div className="muted small">
            {found.capital_usd != null ? `${usd(found.capital_usd)} in` : "size not priced"}
            {found.entry_mcap != null ? ` at ${usd(found.entry_mcap)} MC` : ""}
            {found.detected_at ? ` · ${ago(found.detected_at)} ago` : ""}
          </div>
        </div>
      ) : (
        <p className="muted small">No sighting recorded — RayTrack has never
          seen this wallet on an alert or a scan.</p>
      )}
      {w.opened_from?.label && (
        <Field label="Opened from" value={w.opened_from.label} />
      )}
      <Field label="Status" value={String(status).toLowerCase()} />
      <Field label="Tracked by the bot"
             value={p.tracked ? `yes · ${p.tracked.tier ?? "?"}-tier` : "no"} />
      <Field label="Portfolio (last read)" value={p.portfolio_usd != null
        ? usd(p.portfolio_usd) : <DataState state="not_measured" />} />
      <Field label="Ledger value" value={f.value_usd != null ? usd(f.value_usd)
        : "no open position could be valued"} />
      <Field label="Realised PnL" value={f.realised_usd != null
        ? usd(f.realised_usd) : "no sell recorded"} />
      <Field label="Unrealised PnL" value={f.unrealised_usd != null
        ? `${usd(f.unrealised_usd)}${f.holding_verified ? "" : " (if still held)"}`
        : <DataState state="not_measured" />} />
      <Field label="30D PnL" value={<Horizon row={w.pnl_30d} />} />
      <Field label="60D PnL" value={<Horizon row={w.pnl_60d} />} />
      <Field label="Positions" value={`${num(f.open_positions)} open · ${num(f.trades)} trades`} />
      {(w.holdings ?? []).length > 0 && (
        <>
          <h4>Top holdings</h4>
          <ul className="tiny-list">
            {w.holdings.map((h) => (
              <li key={h.token}>
                <Link to={`/admin/tokens/${chain}/${h.token}`}>
                  {h.symbol ?? short(h.token, 4, 4)}
                </Link>
                {" · "}{h.value_usd != null ? usd(h.value_usd) : "not priced"}
                {h.unrealised_usd != null && (
                  <span className={h.unrealised_usd >= 0 ? "ok" : "bad"}>
                    {" "}{usd(h.unrealised_usd)}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      {w.latest_alert && (
        <Field label="Latest alert" value={
          <Link to={`/admin/alerts/${w.latest_alert.id}`}>
            {w.latest_alert.alert_type} · {ago(w.latest_alert.triggered_at)} ago
          </Link>
        } />
      )}
      {w.last_activity && (
        <Field label="Last activity" value={
          `${w.last_activity.kind.toLowerCase()} · ${ago(w.last_activity.ts)} ago`} />
      )}
      <Field label="Data" value={
        <span className="muted small">
          {num(w.coverage.priced)} of {num(w.coverage.trades)} trades priced ·{" "}
          {w.coverage.sells_visible ? "exits visible" : "buys only"}
        </span>
      } />
      <h4>Lifecycle</h4>
      <StatusControl chain={chain} address={address} current={status} compact
                     onDone={() => live.reload?.()} />
      <div className="peek-actions">
        <Link className="button-link primary" to={href}>View full wallet</Link>
        <Link className="button-link ghost"
              to={`${href}${href.includes("?") ? "&" : "?"}watch=1#lifecycle`}>
          Watch
        </Link>
        <Link className="button-link ghost"
              to={`${href}${href.includes("?") ? "&" : "?"}#lifecycle`}>
          Track
        </Link>
        <Link className="button-link ghost" to={`/admin/compare?w=${chain}:${address}`}>Compare</Link>
        <Copy value={address} label="Copy" />
        <Explorer chain={chain} kind="addr" value={address} />
        <PinButton entity={{ kind: "wallet", href: `/admin/wallets/${chain}/${address}`,
                             label: short(address, 6, 4), chain }} />
      </div>
      <ExportMenu label="Export" run={(f2) => exportWallet(chain, address, f2)} />
    </>
  );
}

/** A period's PnL, or the reason that period cannot be answered. */
function Horizon({ row }: { row: QuickIntel["pnl_30d"] }) {
  if (!row) return <span className="muted">not measured</span>;
  if (!row.covers_full_period) {
    return (
      <span className="muted" title={row.why}>
        unavailable — {row.days_covered ?? 0} days of history
      </span>
    );
  }
  if (row.total_pnl_usd == null) {
    return <span className="muted">nothing recorded in this period</span>;
  }
  return (
    <span className={row.total_pnl_usd >= 0 ? "ok" : "bad"}>
      {usd(row.total_pnl_usd)}
    </span>
  );
}

// --------------------------------------------------------------- alert ----

interface AlertPeek {
  ok: boolean; reason?: string;
  alert: {
    id: number; chain: string; token: string; symbol: string | null;
    alert_type: string; triggered_at: number;
    trigger_mcap: number | null; trigger_liquidity: number | null;
    wallets_involved: number; peak_roi_pct: number | null;
    wallets: { wallet: string; labels: string[]; buy_usd: number | null }[];
    intel: { signal_score: number | null; signal_band: string | null } | null;
  };
}

function AlertBody({ id }: { id: string }) {
  const live = useLive<AlertPeek>(`/alerts/${id}`, { interval: REFRESH.steady });
  const d = live.data;
  if (!d) return <Pending error={live.error} cause={live.cause} retry={live.reload} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "No such alert."}</p>;
  const a = d.alert;
  const lead = a.wallets?.[0];
  return (
    <>
      <h3 className="peek-name">
        {a.symbol ? `$${a.symbol}` : "Unnamed token"}
        <span className="dim small"> {a.alert_type.replace(/_/g, " ")}</span>
      </h3>
      <div className="addr small">
        <Chain chain={a.chain} /> <code>{short(a.token, 8, 6)}</code> <Copy value={a.token} />
      </div>
      <Field label="When" value={`${ago(a.triggered_at)} ago`} />
      <Field label="Signal" value={a.intel?.signal_score != null
        ? `${a.intel.signal_score.toFixed(0)}${a.intel.signal_band ? ` · ${a.intel.signal_band.toLowerCase()}` : ""}`
        : <DataState state="not_measured" />} />
      <Field label="MC at alert" value={a.trigger_mcap != null ? usd(a.trigger_mcap) : "not recorded"} />
      <Field label="Liquidity at alert" value={a.trigger_liquidity != null ? usd(a.trigger_liquidity) : "not recorded"} />
      <Field label="Peak sampled" value={a.peak_roi_pct != null ? `${a.peak_roi_pct.toFixed(0)}%` : "not measured yet"} />
      <Field label="Wallets" value={num(a.wallets_involved)} />
      {lead && <Field label="Lead wallet" value={<WalletLink chain={a.chain} address={lead.wallet} />} />}
      <div className="peek-actions">
        <Link className="button-link primary" to={`/admin/alerts/${a.id}`}>Open</Link>
        <Link className="button-link ghost" to={`/admin/tokens/${a.chain}/${a.token}`}>Token</Link>
        {lead && <Link className="button-link ghost" to={`/admin/wallets/${a.chain}/${lead.wallet}`}>Wallet</Link>}
        <Copy value={a.token} label="Copy CA" />
      </div>
    </>
  );
}

const TITLES: Record<PeekKind, string> = {
  token: "Token quick view", wallet: "Wallet quick view", alert: "Alert quick view",
};

export default function QuickView() {
  const [open, , close] = usePeek();
  // The URL forgets what was open the moment it closes, so the drawer keeps
  // the last one to show while it slides out.
  const last = useRef(open);
  if (open) last.current = open;
  const { mounted, closing } = usePresence(!!open);
  const shown = open ?? (mounted ? last.current : null);
  if (!shown) return null;
  return (
    <Drawer onClose={close} title={TITLES[shown.kind]} closing={closing}>
      {shown.kind === "token" && <TokenBody chain={shown.chain} token={shown.id} />}
      {shown.kind === "wallet" && <WalletBody chain={shown.chain} address={shown.id} />}
      {shown.kind === "alert" && <AlertBody id={shown.id} />}
    </Drawer>
  );
}
