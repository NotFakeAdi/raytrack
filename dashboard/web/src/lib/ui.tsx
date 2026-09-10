// Shared pieces, and one rule they all follow.
//
// **A missing value renders as "—", never as 0.** That is the same rule the
// Telegram cards follow and it matters more on a dashboard, because a table of
// zeros looks like a finding: a column of 0% ROI reads as "these signals do
// nothing", when the truth may be that nothing has been measured yet. `num()`
// and `pct()` return a dash for null and undefined, and only for those.

import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "./api";
import { Freshness, useAgeSeconds } from "./refresh";

export function num(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function usd(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const s = v < 0 ? "-" : "";
  const a = Math.abs(v);
  if (a >= 1_000_000_000) return `${s}$${(a / 1_000_000_000).toFixed(2)}b`;
  if (a >= 1_000_000) return `${s}$${(a / 1_000_000).toFixed(2)}m`;
  if (a >= 1_000) return `${s}$${(a / 1_000).toFixed(1)}k`;
  if (a >= 1) return `${s}$${a.toFixed(0)}`;
  if (a === 0) return "$0";
  return `${s}$${a.toPrecision(2)}`;
}

export function pct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${v > 0 ? "+" : ""}${v.toFixed(1)}%`;
}

export function ago(ts: number | null | undefined): string {
  if (!ts) return "—";
  const s = Math.max(0, Math.floor(Date.now() / 1000) - ts);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  return `${Math.floor(s / 86400)}d`;
}

export function clock(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function stamp(ts: number | null | undefined): string {
  if (!ts) return "—";
  return new Date(ts * 1000).toLocaleString();
}

/** A countdown that ticks. Whole seconds, because a watch ending matters. */
export function Countdown({ until }: { until: number | null | undefined }) {
  const [, force] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => force((n) => n + 1), 1000);
    return () => window.clearInterval(id);
  }, []);
  if (!until) return <span className="muted">—</span>;
  const left = Math.max(0, until - Math.floor(Date.now() / 1000));
  if (left === 0) return <span className="bad">ended</span>;
  const h = Math.floor(left / 3600);
  const m = Math.floor((left % 3600) / 60);
  const s = left % 60;
  const urgent = left < 300;
  return (
    <span className={`mono countdown ${urgent ? "warn" : ""}`}>
      {String(h).padStart(2, "0")}:{String(m).padStart(2, "0")}:
      {String(s).padStart(2, "0")}
    </span>
  );
}

export function short(a: string | null | undefined, head = 6, tail = 4): string {
  if (!a) return "—";
  if (a.length <= head + tail + 1) return a;
  return `${a.slice(0, head)}…${a.slice(-tail)}`;
}

// ------------------------------------------------------------- chain bits --

// One place a chain becomes a colour and a URL, for the same reason
// audit/render.py has _EXPLORERS: a link built at a call site is a link that
// gets it wrong on one page and right on the others.
const EXPLORERS: Record<string, { addr: string; tx: string; token: string }> = {
  solana: {
    addr: "https://solscan.io/account/",
    tx: "https://solscan.io/tx/",
    token: "https://solscan.io/token/",
  },
  ethereum: {
    addr: "https://eth.blockscout.com/address/",
    tx: "https://eth.blockscout.com/tx/",
    token: "https://eth.blockscout.com/token/",
  },
  base: {
    addr: "https://base.blockscout.com/address/",
    tx: "https://base.blockscout.com/tx/",
    token: "https://base.blockscout.com/token/",
  },
  bnb: {
    addr: "https://bscscan.com/address/",
    tx: "https://bscscan.com/tx/",
    token: "https://bscscan.com/token/",
  },
};

export function explorer(
  chain: string | null | undefined,
  kind: "addr" | "tx" | "token",
  value: string,
): string | null {
  const row = EXPLORERS[(chain ?? "").toLowerCase()];
  return row ? row[kind] + value : null;
}

export function Chain({ chain }: { chain: string | null | undefined }) {
  const key = (chain ?? "unknown").toLowerCase();
  return <span className={`chip chain-${key}`}>{key}</span>;
}

export function Copy({ value, label }: { value: string; label?: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      className="ghost tiny"
      title="Copy to clipboard"
      onClick={() => {
        navigator.clipboard?.writeText(value).then(
          () => {
            setDone(true);
            window.setTimeout(() => setDone(false), 1200);
          },
          () => setDone(false),
        );
      }}
    >
      {done ? "copied" : (label ?? "copy")}
    </button>
  );
}

export function TokenLink({
  chain,
  token,
  symbol,
}: {
  chain: string;
  token: string;
  symbol?: string | null;
}) {
  return (
    <Link className="entity" to={`/admin/tokens/${chain}/${token}`}>
      {symbol || short(token, 8, 4)}
    </Link>
  );
}

export function WalletLink({
  chain,
  address,
}: {
  chain: string;
  address: string;
}) {
  return (
    <Link className="entity mono" to={`/admin/wallets/${chain}/${address}`}>
      {short(address, 6, 4)}
    </Link>
  );
}

// ---------------------------------------------------------------- shells --

export function Panel({
  title,
  children,
  note,
  actions,
  live,
}: {
  title: string;
  children: React.ReactNode;
  note?: string;
  actions?: React.ReactNode;
  live?: { state: Freshness; updatedAt: number | null; error?: string | null };
}) {
  return (
    <section className="panel">
      <header>
        <h2>{title}</h2>
        {live && <Freshly {...live} />}
        {note && <span className="note">{note}</span>}
        {actions && <span className="panel-actions">{actions}</span>}
      </header>
      {children}
    </section>
  );
}

/**
 * The five states, said out loud.
 *
 * §4 of the brief, and the reason it is a component rather than a convention:
 * a panel that quietly keeps showing a number after its source stopped
 * answering is indistinguishable from one that is working.
 */
export function Freshly({
  state,
  updatedAt,
  error,
}: {
  state: Freshness;
  updatedAt: number | null;
  error?: string | null;
}) {
  const age = useAgeSeconds(updatedAt);
  if (state === "loading") return <span className="fresh loading">loading…</span>;
  if (state === "error")
    return (
      <span className="fresh err" title={error ?? ""}>
        ● error — {error?.slice(0, 60)}
      </span>
    );
  if (state === "stale")
    return (
      <span className="fresh stale" title={error ?? ""}>
        ● STALE — last good read {age === null ? "—" : `${age}s`} ago
      </span>
    );
  if (state === "empty")
    return <span className="fresh empty">● no rows yet</span>;
  return (
    <span className="fresh live">
      ● live — updated {age === null ? "just now" : `${age}s ago`}
    </span>
  );
}

export function Stat({
  label,
  value,
  hint,
  tone,
  to,
  big,
}: {
  // ReactNode, so a label can carry its own glossary definition rather than
  // repeating the wording in a `hint` that then drifts from it.
  label: React.ReactNode;
  value: React.ReactNode;
  hint?: React.ReactNode;
  tone?: "ok" | "warn" | "bad" | "muted";
  to?: string;
  big?: boolean;
}) {
  const body = (
    <>
      <span className="stat-label">{label}</span>
      <span className={`stat-value ${big ? "big" : ""} ${tone ?? ""}`}>
        {value}
      </span>
      {hint && <span className="stat-hint">{hint}</span>}
    </>
  );
  return to ? (
    <Link className="stat linked" to={to}>
      {body}
    </Link>
  ) : (
    <div className="stat">{body}</div>
  );
}

export function Dot({ tone }: { tone: "ok" | "warn" | "bad" | "off" }) {
  return <span className={`dot ${tone}`} />;
}

export function Badge({
  children,
  tone,
  title,
}: {
  children: React.ReactNode;
  tone?: "ok" | "warn" | "bad" | "info" | "muted";
  title?: string;
}) {
  return (
    <span className={`badge ${tone ?? "muted"}`} title={title}>
      {children}
    </span>
  );
}

/** Colour-coded label for an alert type or a wallet label. */
export function Signal({ kind }: { kind: string | null | undefined }) {
  const k = (kind ?? "").toLowerCase();
  const tone = k.includes("whale")
    ? "whale"
    : k.includes("fresh")
      ? "fresh"
      : k.includes("dormant")
        ? "dormant"
        : k.includes("smart")
          ? "smart"
          : "plain";
  const icon = tone === "whale" ? "◆" : tone === "fresh" ? "▲" : tone === "dormant" ? "◐" : "•";
  return (
    <span className={`signal ${tone}`}>
      <i>{icon}</i>
      {kind ?? "—"}
    </span>
  );
}

export function Table({
  head,
  rows,
  empty = "Nothing recorded yet.",
  onRow,
  dense,
}: {
  head: React.ReactNode[];
  rows: React.ReactNode[][];
  empty?: string;
  /** Makes the whole row clickable. §33: important tables are not dead ends. */
  onRow?: (i: number) => void;
  dense?: boolean;
}) {
  if (!rows.length) return <p className="empty">{empty}</p>;
  return (
    <div className="table-wrap">
      <table className={dense ? "dense" : ""}>
        <thead>
          <tr>
            {head.map((h, i) => (
              <th key={i}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr
              key={i}
              className={onRow ? "clickable" : ""}
              onClick={onRow ? () => onRow(i) : undefined}
            >
              {r.map((c, j) => (
                <td key={j}>{c}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Loading({ error }: { error?: string | null }) {
  if (error) return <p className="error">Could not load: {error}</p>;
  return <p className="empty skeleton">Loading…</p>;
}

/** The body of a panel while it has nothing to show, said precisely. */
export function Body<T>({
  live,
  children,
  empty,
}: {
  live: { data: T | null; error: string | null; state: Freshness };
  children: (data: T) => React.ReactNode;
  empty?: string;
}) {
  if (live.data === null)
    return live.error ? (
      <p className="error">Could not load: {live.error}</p>
    ) : (
      <p className="empty skeleton">Loading…</p>
    );
  if (live.state === "empty")
    return <p className="empty">{empty ?? "Nothing recorded yet."}</p>;
  return <>{children(live.data)}</>;
}

// A count that is too small to draw a conclusion from is LABELLED, not hidden.
// Hiding it would leave a reader wondering why a signal vanished; showing it
// bare would let three data points set the tone.
export function Sample({ n, meaningful }: { n: number; meaningful: boolean }) {
  return (
    <span className={meaningful ? "sample" : "sample thin"}>
      {n}
      {meaningful ? "" : " · too few to conclude"}
    </span>
  );
}

export function Confirm({
  label,
  onConfirm,
  warning = "This cannot be undone.",
}: {
  label: string;
  onConfirm: () => void;
  warning?: string;
}) {
  const [armed, setArmed] = useState(false);
  if (!armed)
    return (
      <button className="danger" onClick={(e) => {
        e.stopPropagation();
        setArmed(true);
      }}>
        {label}
      </button>
    );
  return (
    <span className="confirm" onClick={(e) => e.stopPropagation()}>
      <span>Sure? {warning}</span>
      <button
        className="danger"
        onClick={() => {
          setArmed(false);
          onConfirm();
        }}
      >
        Yes, {label.toLowerCase()}
      </button>
      <button onClick={() => setArmed(false)}>Cancel</button>
    </span>
  );
}

/**
 * A button that performs a real operation and reports what happened.
 *
 * §34: no button that only looks functional. This one shows "working…", then
 * the server's own answer -- including a refusal, which is a result and not a
 * silence.
 */
export function Action({
  label,
  path,
  body,
  onDone,
  confirm,
  danger,
}: {
  label: string;
  path: string;
  body: unknown;
  onDone?: () => void;
  confirm?: string;
  danger?: boolean;
}) {
  const [state, setState] = useState<"idle" | "busy" | "ok" | "fail">("idle");
  const [msg, setMsg] = useState<string | null>(null);

  const run = async () => {
    setState("busy");
    setMsg(null);
    try {
      const res = await api.post<{ ok?: boolean; reason?: string }>(path, body);
      if (res?.ok === false) {
        setState("fail");
        setMsg(res.reason ?? "refused");
      } else {
        setState("ok");
        onDone?.();
        window.setTimeout(() => setState("idle"), 2500);
      }
    } catch (e) {
      setState("fail");
      setMsg(e instanceof ApiError ? e.message : String(e));
    }
  };

  if (state === "busy")
    return <span className="action busy">{label.toLowerCase()}…</span>;
  if (state === "ok") return <span className="action done">done</span>;
  if (state === "fail")
    return (
      <span className="action failed" title={msg ?? ""}>
        failed — {msg?.slice(0, 48)}{" "}
        <button className="ghost tiny" onClick={() => setState("idle")}>
          retry
        </button>
      </span>
    );
  if (confirm)
    return <Confirm label={label} onConfirm={run} warning={confirm} />;
  return (
    <button className={danger ? "danger" : ""} onClick={(e) => {
      e.stopPropagation();
      run();
    }}>
      {label}
    </button>
  );
}

export function Tabs<T extends string>({
  value,
  onChange,
  options,
}: {
  value: T;
  onChange: (v: T) => void;
  options: readonly (T | [T, string])[];
}) {
  return (
    <div className="tabs">
      {options.map((o) => {
        const [v, label] = Array.isArray(o) ? o : [o, o];
        return (
          <button
            key={v}
            className={v === value ? "active" : ""}
            onClick={() => onChange(v)}
          >
            {label}
          </button>
        );
      })}
    </div>
  );
}

export function Field({
  label,
  value,
}: {
  label: string;
  value: React.ReactNode;
}) {
  return (
    <div className="field">
      <span className="field-label">{label}</span>
      <span className="field-value">{value}</span>
    </div>
  );
}

/** What a chain cannot look for, said rather than left as an absence. */
export function Missing({ signals }: { signals: string[] | undefined }) {
  if (!signals?.length) return <span className="ok small">all signals</span>;
  return (
    <Badge
      tone="warn"
      title="This chain has no free source for these, so the bot does not look for them. It is not that it looked and found nothing."
    >
      no {signals.join(", ")}
    </Badge>
  );
}
