// Slide-over quick views, for the lists an operator scans fast.
//
// Part 35 / Part 5. A deployment row, a token, a wallet, an alert or a
// launchpad is opened dozens of times an hour to decide one thing: is this
// worth the full page. The full page is a navigation away and back; this is a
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
import { lpStatus } from "../lib/launchpads";
import { REFRESH, useLive } from "../lib/refresh";
import { Actionable, RiskCell, Tradeable } from "../lib/verdicts";
import { useUrlState } from "../lib/urlstate";
import { exportToken, exportWallet, type Status } from "../lib/intel";
import { intelPath, walletHref, type QuickIntel } from "../lib/walletintel";
import { ExportMenu, StatusControl } from "./WalletActions";
import { PinButton } from "./Workspace";
import {
  Badge, Chain, Copy, DataState, Field, WalletLink, ago, explorer, num,
  short, usd,
} from "../lib/ui";

export type PeekKind = "token" | "wallet" | "alert" | "deployment" | "launchpad";
const KINDS: PeekKind[] = ["token", "wallet", "alert", "deployment", "launchpad"];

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

function Drawer({ title, onClose, children }: {
  title: React.ReactNode; onClose: () => void; children: React.ReactNode;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <>
      <div className="peek-veil" onClick={onClose} />
      <aside className="peek" role="dialog" aria-modal="true">
        <header className="peek-head">
          <div className="peek-title">{title}</div>
          <button ref={closeRef} className="ghost tiny" onClick={onClose}
                  aria-label="Close quick view">✕</button>
        </header>
        <div className="peek-body">{children}</div>
      </aside>
    </>
  );
}

const words = (v: string | null | undefined, fallback: string) =>
  v ? v.replace(/_/g, " ").toLowerCase() : fallback;

function Explorer({ chain, kind, value }: {
  chain: string; kind: "addr" | "token" | "tx"; value: string;
}) {
  const url = explorer(chain, kind, value);
  return url ? (
    <a className="button-link" href={url} target="_blank" rel="noreferrer">Explorer ↗</a>
  ) : null;
}

function Pending({ error }: { error: string | null }) {
  return <p className="muted">{error ? "Could not load this quick view." : "Loading…"}</p>;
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
  deployment: {
    detected_at: number; protocol: string | null; protocol_confidence: string | null;
    deployer: string | null; resolution: string | null; score: number | null;
    tradeability: string | null; risk_level: string | null;
    /** Optional on purpose: `RiskCell` tells an absent list from an empty
     *  one, and only an empty one may say "nothing flagged". */
    risk_flags?: string[] | null;
    actionability: string | null; actionability_why: string | null;
  } | null;
}

function TokenBody({ chain, token }: { chain: string; token: string }) {
  const live = useLive<TokenPeek>(`/tokens/${chain}/${token}`, { interval: REFRESH.active });
  const d = live.data;
  if (!d) return <Pending error={live.error} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "Nothing stored for this token."}</p>;
  const now = d.market?.latest ?? null;
  const dep = d.deployment;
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
      {dep ? (
        <>
          <h4>Deployment</h4>
          <Field label="Launchpad" value={dep.protocol
            ? `${dep.protocol}${dep.protocol_confidence ? ` · ${dep.protocol_confidence.toLowerCase()}` : ""}`
            : "not attributed"} />
          <Field label="Deployer" value={dep.deployer
            ? <WalletLink chain={chain} address={dep.deployer} />
            : words(dep.resolution, "not resolved")} />
          <Field label="Signal" value={dep.score != null ? dep.score.toFixed(0)
            : <DataState state="not_measured" />} />
          {/* `lib/verdicts`, the same renderer every list uses. A drawer
              that describes a row in different words from the row it was
              opened from is the drift §18 exists to stop. */}
          <Field label="Tradeability" value={<Tradeable state={dep.tradeability} />} />
          <Field label="Risk" value={<RiskCell level={dep.risk_level}
                                               flags={dep.risk_flags} />} />
          <Field label="Actionability" value={
            <span title={dep.actionability_why ?? undefined}>
              <Actionable mode={dep.actionability} />
            </span>} />
        </>
      ) : (
        <p className="muted small">Detection has no deployment record for this token.</p>
      )}
      <div className="peek-actions">
        <Link to={`/admin/tokens/${chain}/${token}`}><button>Open</button></Link>
        <Link to={`/admin/tokens/${chain}/${token}#tracking`}><button className="ghost">Watch / Track</button></Link>
        <Link to={`/admin/alerts?q=${encodeURIComponent(token)}`}><button className="ghost">Alerts</button></Link>
        {dep && <Link to={`/admin/deployments/${chain}/${token}`}><button className="ghost">Deployment</button></Link>}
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
  const w = live.data;
  if (!w) return <Pending error={live.error} />;
  if (!w.ok) return <p className="muted">{w.reason ?? "Nothing stored for this wallet."}</p>;
  const p = w.profile;
  const f = w.financials;
  const status = ((p.status?.status ?? "OBSERVED") as Status);
  const found = w.found;
  const href = walletHref(chain, address, from);
  return (
    <>
      <div className="addr small">
        <Chain chain={chain} /> <code>{short(address, 8, 6)}</code> <Copy value={address} />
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
        <Link to={href}><button>View full wallet</button></Link>
        <Link to={`${href}${href.includes("?") ? "&" : "?"}watch=1#lifecycle`}>
          <button className="ghost">Watch</button>
        </Link>
        <Link to={`${href}${href.includes("?") ? "&" : "?"}#lifecycle`}>
          <button className="ghost">Track</button>
        </Link>
        <Link to={`/admin/compare?w=${chain}:${address}`}><button className="ghost">Compare</button></Link>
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
  if (!d) return <Pending error={live.error} />;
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
        <Link to={`/admin/alerts/${a.id}`}><button>Open</button></Link>
        <Link to={`/admin/tokens/${a.chain}/${a.token}`}><button className="ghost">Token</button></Link>
        {lead && <Link to={`/admin/wallets/${a.chain}/${lead.wallet}`}><button className="ghost">Wallet</button></Link>}
        <Link to={`/admin/deployments/${a.chain}/${a.token}`}><button className="ghost">Deployment</button></Link>
        <Copy value={a.token} label="Copy CA" />
      </div>
    </>
  );
}

// ---------------------------------------------------------- deployment ----

export interface Stage { stage: string; state: string; detail: string; meaning: string }
interface DeploymentPeek {
  ok: boolean; reason?: string;
  chain: string; token: string; symbol: string | null; deployer: string | null;
  score: number | null;
  evidence: { detected_at: number; protocol: string | null;
              protocol_confidence: string | null; fdv_usd: number | null;
              liq_usd: number | null; deployer_worth: number | null;
              tradeability: string | null; risk_level: string | null;
              actionability: string | null; kind: string | null; source: string | null };
  first_stop: Stage | null;
  alerts: { delivered: boolean }[];
}

export const STAGE_TONE: Record<string, "ok" | "warn" | "bad" | "muted" | "info"> = {
  DONE: "ok", STOPPED: "bad", UNKNOWN: "warn", PENDING: "info", NOT_REACHED: "muted",
};

function DeploymentBody({ chain, token }: { chain: string; token: string }) {
  const live = useLive<DeploymentPeek>(`/deployments/detail/${chain}/${token}`,
                                       { interval: REFRESH.steady });
  const d = live.data;
  if (!d) return <Pending error={live.error} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "No deployment record."}</p>;
  const e = d.evidence;
  const label = d.symbol ? `$${d.symbol}` : "Unnamed token";
  return (
    <>
      <h3 className="peek-name">{label}
        <span className="dim small"> {words(e.kind, "event")}</span>
      </h3>
      <div className="addr small">
        <Chain chain={d.chain} /> <code>{short(d.token, 8, 6)}</code> <Copy value={d.token} />
      </div>
      <Field label="Detected" value={`${ago(e.detected_at)} ago · ${e.source ?? "feed"}`} />
      <Field label="Launchpad" value={e.protocol
        ? `${e.protocol}${e.protocol_confidence ? ` · ${e.protocol_confidence.toLowerCase()}` : ""}`
        : "not attributed"} />
      <Field label="Deployer" value={d.deployer
        ? <WalletLink chain={d.chain} address={d.deployer} /> : "not resolved"} />
      <Field label="Deployer wealth" value={e.deployer_worth != null
        ? usd(e.deployer_worth) : <DataState state="not_measured" />} />
      <Field label="FDV · liquidity" value={`${usd(e.fdv_usd)} · ${usd(e.liq_usd)}`} />
      <Field label="Signal" value={d.score != null ? d.score.toFixed(0)
        : <DataState state="not_measured" />} />
      <Field label="Tradeability" value={words(e.tradeability, "not checked")} />
      <Field label="Risk" value={words(e.risk_level, "not checked")} />
      <Field label="Actionability" value={words(e.actionability, "not decided")} />
      <Field label="Cards sent" value={num(d.alerts.filter((a) => a.delivered).length)} />
      {d.first_stop && (
        <p className="small" style={{ marginTop: 8 }}>
          <Badge tone={STAGE_TONE[d.first_stop.state] ?? "muted"}>
            {d.first_stop.state.replace("_", " ")} at {d.first_stop.stage}
          </Badge>{" "}
          <span className="muted">{d.first_stop.detail || d.first_stop.meaning}</span>
        </p>
      )}
      <div className="peek-actions">
        <Link to={`/admin/deployments/${chain}/${token}`}><button>Open</button></Link>
        <Link to={`/admin/tokens/${chain}/${token}`}><button className="ghost">Token</button></Link>
        {d.deployer && <Link to={`/admin/wallets/${chain}/${d.deployer}`}><button className="ghost">Deployer</button></Link>}
        <Copy value={token} label="Copy CA" />
        <PinButton entity={{ kind: "deployment", href: `/admin/deployments/${chain}/${token}`,
                             label, chain }} />
      </div>
    </>
  );
}

// ----------------------------------------------------------- launchpad ----

export interface LaunchpadWindow {
  state: string; detected: number; alerts: number; confidence: string | null;
  last_seen_age: number | null; why: string;
  by_confidence?: Record<string, number>;
}
interface LaunchpadPeek {
  ok: boolean; reason?: string; key: string; name: string; chain: string;
  attribution: string | null; issues_through: string | null; samples: number;
  windows: Record<string, LaunchpadWindow | null>;
}

// `LAUNCHPAD_TONE` was the second copy of the mapping `lib/launchpads.ts`
// exists to be the only one of -- and it diverged exactly as that
// module's header predicts: it rendered the RAW state, so a verified
// launchpad with nothing detected read "VERIFIED" in green here and
// "NOT DETECTED" in amber on the tab, for the same row in the same
// window. Both surfaces call `lpStatus` now.

function LaunchpadBody({ id }: { id: string }) {
  const live = useLive<LaunchpadPeek>(`/deployments/launchpads/${id}`, { interval: REFRESH.steady });
  const d = live.data;
  if (!d) return <Pending error={live.error} />;
  if (!d.ok) return <p className="muted">{d.reason ?? "Not an active launchpad."}</p>;
  const day = d.windows?.["24h"];
  return (
    <>
      <h3 className="peek-name">{d.name}</h3>
      <div className="addr small"><Chain chain={d.chain} /></div>
      <Field label="Status (24h)" value={day
        ? <Badge tone={lpStatus(day).tone} title={day.why}>
            {lpStatus(day).word}
          </Badge>
        : "not reported"} />
      <Field label="Launches (24h)" value={num(day?.detected ?? null)} />
      <Field label="Alerts (24h)" value={num(day?.alerts ?? null)} />
      <Field label="Best confidence" value={words(day?.confidence, "none this window")} />
      <Field label="Last seen" value={day?.last_seen_age != null
        ? `${ago(Math.floor(Date.now() / 1000) - day.last_seen_age)} ago` : "not in this window"} />
      <Field label="Attributed by" value={words(d.attribution, "—")} />
      {d.issues_through && <Field label="Issues through" value={d.issues_through} />}
      <p className="muted small">{day?.why}</p>
      <div className="peek-actions">
        <Link to={`/admin/deployments/launchpads/${d.key}`}><button>Open</button></Link>
        <Link to={`/admin/deployments?tab=feed&protocol=${d.key}`}><button className="ghost">Its launches</button></Link>
        <PinButton entity={{ kind: "launchpad", href: `/admin/deployments/launchpads/${d.key}`,
                             label: d.name, chain: d.chain }} />
      </div>
    </>
  );
}

const TITLES: Record<PeekKind, string> = {
  token: "Token quick view", wallet: "Wallet quick view", alert: "Alert quick view",
  deployment: "Deployment quick view", launchpad: "Launchpad quick view",
};

export default function QuickView() {
  const [open, , close] = usePeek();
  if (!open) return null;
  return (
    <Drawer onClose={close} title={TITLES[open.kind]}>
      {open.kind === "token" && <TokenBody chain={open.chain} token={open.id} />}
      {open.kind === "wallet" && <WalletBody chain={open.chain} address={open.id} />}
      {open.kind === "alert" && <AlertBody id={open.id} />}
      {open.kind === "deployment" && <DeploymentBody chain={open.chain} token={open.id} />}
      {open.kind === "launchpad" && <LaunchpadBody id={open.id} />}
    </Drawer>
  );
}
