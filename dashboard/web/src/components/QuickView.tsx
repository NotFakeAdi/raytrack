// Slide-over quick views, for the lists an operator scans fast.
//
// Part 35. A deployment row, a token or a deployer is opened dozens of times
// an hour to decide one thing: is this worth the full page. The full page is
// a navigation away and back; this is a glance that keeps the list, its
// filters and its scroll position exactly where they were. It never replaces
// the detail page -- the one action in every drawer is "Open full detail".
//
// What is open lives in the URL (`?peek=token:chain:address`), so Back and a
// copied link keep it. Reads the same routes the detail pages read, through
// the shared live store, so a peek followed by opening the page is one request.

import { useEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import { useUrlState } from "../lib/urlstate";
import { Badge, Chain, Copy, Field, WalletLink, ago, num, short, usd } from "../lib/ui";

type Kind = "token" | "wallet";

export function usePeek(): [
  { kind: Kind; chain: string; id: string } | null,
  (kind: Kind, chain: string, id: string) => void,
  () => void,
] {
  const [raw, setRaw] = useUrlState<string>("peek", "");
  const [kind, chain, ...rest] = raw.split(":");
  const open = raw && (kind === "token" || kind === "wallet") && chain && rest.length
    ? { kind: kind as Kind, chain, id: rest.join(":") }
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

interface TokenPeek {
  ok: boolean; reason?: string; chain: string; token: string;
  identity: { symbol: string | null; name: string | null; holder_count: number | null };
  snapshots: { ts: number; mcap_usd: number | null; liquidity_usd: number | null }[];
  alert_count: number;
  watch: { until: number } | null;
  deployment: {
    detected_at: number; protocol: string | null; protocol_confidence: string | null;
    deployer: string | null; resolution: string | null; score: number | null;
    tradeability: string | null; risk_level: string | null;
    actionability: string | null; actionability_why: string | null;
    disposition: string | null; disposition_why: string | null;
  } | null;
}

function TokenBody({ chain, token }: { chain: string; token: string }) {
  const live = useLive<TokenPeek>(`/tokens/${chain}/${token}`, { interval: REFRESH.active });
  const d = live.data;
  if (!d) return <p className="muted">{live.error ?? "Loading…"}</p>;
  if (!d.ok) return <p className="muted">{d.reason ?? "Nothing stored for this token."}</p>;
  const last = d.snapshots?.[d.snapshots.length - 1];
  const dep = d.deployment;
  return (
    <>
      <h3 className="peek-name">
        {d.identity.symbol ? `$${d.identity.symbol}` : "Unnamed token"}
        {d.identity.name && <span className="dim small"> {d.identity.name}</span>}
      </h3>
      <div className="addr small">
        <Chain chain={d.chain} /> <code>{short(d.token, 8, 6)}</code> <Copy value={d.token} />
      </div>
      <Field label="Market cap" value={last?.mcap_usd != null
        ? `${usd(last.mcap_usd)} · ${ago(last.ts)} ago` : "not measured"} />
      <Field label="Liquidity" value={usd(last?.liquidity_usd ?? null)} />
      <Field label="Holders" value={num(d.identity.holder_count)} />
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
            : (dep.resolution ?? "not resolved").replace(/_/g, " ").toLowerCase()} />
          <Field label="Signal" value={dep.score != null ? dep.score.toFixed(0) : "—"} />
          <Field label="Tradeability" value={(dep.tradeability ?? "not checked").replace(/_/g, " ").toLowerCase()} />
          <Field label="Risk" value={dep.risk_level ?? "not checked"} />
          <Field label="Actionability" value={dep.actionability
            ? <span title={dep.actionability_why ?? undefined}>{dep.actionability.replace(/_/g, " ")}</span>
            : "not decided"} />
          <Field label="Outcome" value={dep.disposition
            ? <span title={dep.disposition_why ?? undefined}>{dep.disposition}</span> : "—"} />
        </>
      ) : (
        <p className="muted small">Detection has no deployment record for this token.</p>
      )}
      <div className="peek-actions">
        <Link to={`/admin/tokens/${chain}/${token}`}><button>Open full detail</button></Link>
      </div>
    </>
  );
}

interface WalletPeek {
  chain: string; address: string;
  status: { status: string } | null;
  discovery: { score: { score: number | null } };
  trust: { score: number | null; band: string };
  registry: { worth_usd?: number | null; discovery_count?: number | null;
              unique_tokens?: number | null } | null;
  tracked: { tier: string | null } | null;
  deployments: { token: string; symbol: string | null; deployed_at: number | null;
                 detected_at: number; disposition: string | null }[];
}

function WalletBody({ chain, address }: { chain: string; address: string }) {
  const live = useLive<WalletPeek>(`/intel/wallets/${chain}/${address}`,
                                   { interval: REFRESH.steady });
  const w = live.data;
  if (!w) return <p className="muted">{live.error ?? "Loading…"}</p>;
  return (
    <>
      <div className="addr small">
        <Chain chain={chain} /> <code>{short(address, 8, 6)}</code> <Copy value={address} />
      </div>
      <Field label="Status" value={(w.status?.status ?? "OBSERVED").toLowerCase()} />
      <Field label="Tracked by the bot" value={w.tracked ? `yes · ${w.tracked.tier ?? "?"}-tier` : "no"} />
      <Field label="Discovery value" value={w.discovery?.score?.score != null
        ? w.discovery.score.score.toFixed(0) : "not enough sightings"} />
      <Field label="Trust" value={w.trust?.score != null
        ? `${w.trust.score.toFixed(0)} · ${w.trust.band}` : "too little evidence"} />
      <Field label="Worth" value={usd(w.registry?.worth_usd ?? null)} />
      <Field label="Sightings" value={`${num(w.registry?.discovery_count ?? null)} across ${num(w.registry?.unique_tokens ?? null)} tokens`} />
      {(w.deployments ?? []).length > 0 && (
        <>
          <h4>Deployed</h4>
          <ul className="tiny-list">
            {w.deployments.slice(0, 6).map((x) => (
              <li key={x.token}>
                <Link to={`/admin/tokens/${chain}/${x.token}`}>${x.symbol ?? short(x.token, 4, 4)}</Link>
                {" · "}{ago(x.deployed_at ?? x.detected_at)} ago
                {x.disposition ? ` · ${x.disposition}` : ""}
              </li>
            ))}
          </ul>
        </>
      )}
      <div className="peek-actions">
        <Link to={`/admin/wallets/${chain}/${address}`}><button>Open full detail</button></Link>
      </div>
    </>
  );
}

export default function QuickView() {
  const [open, , close] = usePeek();
  if (!open) return null;
  return (
    <Drawer
      onClose={close}
      title={open.kind === "token" ? "Token quick view" : "Wallet quick view"}
    >
      {open.kind === "token"
        ? <TokenBody chain={open.chain} token={open.id} />
        : <WalletBody chain={open.chain} address={open.id} />}
    </Drawer>
  );
}
