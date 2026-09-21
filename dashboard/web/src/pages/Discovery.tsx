// Wallet Discovery: paste a contract, get the wallets worth watching.
//
// Web only (§1). There is deliberately no Telegram command for this — the
// alert path is unchanged and discovery is a research tool somebody opens,
// not something that interrupts a room.
//
// The page holds no scoring, no exclusion rules and no thresholds. Every
// number and every word comes from /discovery/*, including the exclusion
// codes and the sort keys, because a TypeScript copy of those silently stops
// matching the day one is renamed in Python.
//
// Structure follows §39: input, token summary, run summary, top candidates,
// filters, the qualified table, the excluded table, run history. Not a CRUD
// table — the top of the page answers "did this find anything", and the
// evidence panel answers "why this wallet" without a click.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { useUrlNumber, useUrlState } from "../lib/urlstate";
import { useSearchParams } from "react-router-dom";
import { Segmented } from "../components/Segmented";
import { WalletActions, WalletRowActions } from "../components/WalletActions";
import Pager from "../components/Pager";
import { Changed, Who, type LedgerRun } from "./Scans";
import { usePeek } from "../components/QuickView";
import {
  Badge,
  Chain,
  Copy,
  Panel,
  Stat,
  Table,
  WalletLink,
  ago,
  num,
  short,
  stamp,
  usd,
} from "../lib/ui";

interface ChainOpt {
  key: string;
  name: string;
  can_discover: boolean;
  missing: string[];
}
interface Vocab {
  exclusions: { code: string; label: string }[];
  labels: string[];
  sorts: string[];
  caps: { max_holders: number; max_deep: number };
  chains: ChainOpt[];
}
interface Run {
  id: number;
  chain: string;
  token: string;
  symbol: string | null;
  started_at: number;
  finished_at: number | null;
  status: string;
  analysed: number;
  excluded: number;
  qualified: number;
  /** §21. `qualified` counts every wallet that was not EXCLUDED, INSUFFICIENT
   *  DATA ones included — so it was being read as "these are good" while
   *  meaning "we did not reject these". These two say which. Nullable
   *  because runs recorded before the split have neither. */
  usable: number | null;
  needs_evidence: number | null;
  high_confidence: number;
  duration_ms: number | null;
  error: string | null;
  stages?: Record<string, number>;
  token_context?: Record<string, unknown>;
  /** The global ledger (.165): where the run came from and who asked, and
   *  the counts kept apart -- read, notable, enriched, not notable. */
  source?: string;
  telegram_id?: number | null;
  telegram_username?: string | null;
  telegram_name?: string | null;
  holders_read?: number | null;
  notable?: number | null;
  enriched?: number | null;
  not_notable?: number | null;
  what_changed?: LedgerRun["what_changed"];
}

const HISTORY_PAGE = 10;
interface DWallet {
  wallet: string;
  chain: string;
  rank: number | null;
  alpha_quality: number | null;
  discovery_score: number | null;
  trust_score: number | null;
  early_entry: number | null;
  wallet_quality: number | null;
  bot_score: number | null;
  mm_score: number | null;
  excluded: number;
  exclusion_code: string | null;
  exclusion_reason: string | null;
  label: string | null;
  sample_size: number | null;
  data_quality: string | null;
  token_metrics: (Record<string, number | string | null> & {
    /** What the holder scan read about this wallet: facts, not scores. */
    scan?: {
      worth_usd?: number | null; tx_count?: number | null;
      buys?: number | null; sells?: number | null;
      entry_mcap?: number | null; pnl_pct?: number | null;
      net_usd?: number | null; realised_usd?: number | null;
      record_closes?: number | null; record_wins?: number | null;
      record_win_rate?: number | null;
      gmgn_period?: string | null; gmgn_win_rate?: number | null;
      gmgn_tokens?: number | null; gmgn_realised_usd?: number | null;
      first_ever_action?: boolean | null;
    };
  }) | null;
  performance: Record<string, number | string | null> | null;
  early: { score?: number | null; band?: string; evidence?: string[];
           timing?: { median_sec?: number | null } } | null;
  evidence: { alpha?: string[]; cautions?: string[]; missing?: string[];
              early?: string[]; trust?: string[] } | null;
}

const LABEL_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  ELITE: "ok",
  STRONG: "ok",
  PROMISING: "info",
  WATCH: "warn",
  "INSUFFICIENT DATA": "muted",
  EXCLUDED: "bad",
};

const THIN = "INSUFFICIENT DATA";

/** A score, or a dash. Never a zero — an unmeasured score is not a low one.
 *  On a wallet with too little record the number is shown greyed and marked,
 *  so an 80 earned on two trades cannot look like an 80 earned on forty. */
function Score({ v, hint, thin }: { v: number | null | undefined; hint?: string;
                                    thin?: boolean }) {
  if (v === null || v === undefined)
    return <span className="muted" title="not measured">—</span>;
  if (thin)
    return (
      <span className="muted" title={`${hint ? hint + " · " : ""}too little record to rely on`}>
        {v.toFixed(0)}<sup>?</sup>
      </span>
    );
  return (
    <span title={hint} className={v >= 70 ? "ok" : v >= 50 ? "" : "muted"}>
      {v.toFixed(0)}
    </span>
  );
}

/** The wallet's own trading record, as the holder scan read it. */
function Record_({ w }: { w: DWallet }) {
  const sc = w.token_metrics?.scan;
  if (!sc) return <span className="muted">—</span>;
  const parts: string[] = [];
  if (sc.record_closes)
    parts.push(`${sc.record_wins ?? 0}/${sc.record_closes} wins`);
  if (sc.gmgn_win_rate != null)
    parts.push(`${sc.gmgn_win_rate.toFixed(0)}% GMGN ${sc.gmgn_period ?? ""}`.trim());
  if (!parts.length && sc.first_ever_action) return <span className="muted">first-ever action</span>;
  if (!parts.length) return <span className="muted">not read</span>;
  return (
    <span title={sc.gmgn_realised_usd != null
      ? `GMGN realised ${usd(sc.gmgn_realised_usd)} over ${num(sc.gmgn_tokens ?? null)} tokens` : undefined}>
      {parts.join(" · ")}
    </span>
  );
}

function PnlHere({ w }: { w: DWallet }) {
  const sc = w.token_metrics?.scan;
  // Said, not dashed: the scan reads PnL only for the holders it read trades
  // for, and a blank here meant "not read", never "zero".
  if (sc?.pnl_pct == null)
    return <span className="muted" title="The scan did not read this wallet's trades on this token.">not read</span>;
  return (
    <span className={sc.pnl_pct >= 0 ? "ok" : "bad"}
          title={sc.net_usd != null ? `net ${usd(sc.net_usd)} on this token` : undefined}>
      {sc.pnl_pct > 0 ? "+" : ""}{sc.pnl_pct.toFixed(0)}%
    </span>
  );
}

/** The run's rows as the screen shows them, as CSV. Built from what the page
 *  already holds -- no new request, nothing the table did not display. */
function exportRun(id: number, rows: DWallet[]) {
  const cols = ["rank", "chain", "wallet", "label", "discovery_score", "alpha_quality",
                "early_entry", "trust_score", "bot_score", "sample_size",
                "excluded", "exclusion_code"] as const;
  const esc = (v: unknown) => {
    const t = v == null ? "" : String(v);
    return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t;
  };
  const csv = [cols.join(","), ...rows.map((r) => cols.map((c) => esc(r[c])).join(","))].join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  a.download = `raytrack-discovery-run-${id}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
}

export default function Discovery() {
  const nav = useNavigate();
  const [, peek] = usePeek();
  const [vocab, setVocab] = useState<Vocab | null>(null);
  // A link can hand this page a token to analyse (a token page's "Run a
  // holder scan") and ask for the box to be focused (the Command Centre's
  // quick action). Prefilled, never auto-run: a run reads a provider, and
  // only a click should spend that.
  const [params] = useSearchParams();
  const [chain, setChain] = useState(params.get("chain") || "solana");
  const [ca, setCa] = useState(params.get("token") ?? "");
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (params.get("focus") || params.get("token")) input.current?.focus();
  }, [params]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [run, setRun] = useState<Run | null>(null);
  const [history, setHistory] = useState<Run[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyOffset, setHistoryOffset] = useUrlNumber("hoff", 0);
  const [historySource, setHistorySource] = useUrlState<string>(
    "src", "", ["", "TELEGRAM", "DASHBOARD"]);
  // The open run, its view and its sort live in the URL. Held in state
  // alone, opening a wallet and pressing Back returned to an empty page.
  const [runParam, setRunParam] = useUrlNumber("run", 0);
  const [scope, setScope] = useUrlState<"qualified" | "excluded" | "not_notable">(
    "scope", "qualified", ["qualified", "excluded", "not_notable"]);
  const [order] = useUrlState<string>("sort", "rank");
  const [rows, setRows] = useState<DWallet[]>([]);
  const [total, setTotal] = useState(0);
  /** A run recorded before the top-wallet rule, shown through it: how many
   *  of its stored rows could not prove they qualify. */
  const [legacy, setLegacy] = useState<{ hidden: number; rule: string } | null>(null);

  // Filters (§21). Held as strings so an empty box means "no filter" rather
  // than 0 — a minimum of zero and no minimum are different requests.
  const [minAlpha, setMinAlpha] = useState("");
  const [minTrust, setMinTrust] = useState("");
  const [minEarly, setMinEarly] = useState("");
  const [minSample, setMinSample] = useState("");
  const [maxBot, setMaxBot] = useState("");

  useEffect(() => {
    api
      .get<Vocab>("/discovery/vocabulary")
      .then((v) => {
        setVocab(v);
        const first = v.chains.find((c) => c.can_discover);
        const asked = v.chains.find((c) => c.key === params.get("chain") && c.can_discover);
        if (asked) setChain(asked.key);
        else if (first) setChain(first.key);
      })
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, []);

  // The ledger, ten at a time, #1 first. Telegram and dashboard runs in one
  // list; the source filter narrows it.
  const loadHistory = useCallback(() => {
    const q = new URLSearchParams({
      limit: String(HISTORY_PAGE), offset: String(historyOffset), order: "asc" });
    if (historySource) q.set("source", historySource);
    return api
      .get<{ runs: Run[]; total: number }>(`/discovery/runs?${q}`)
      .then((d) => { setHistory(d.runs); setHistoryTotal(d.total ?? d.runs.length); })
      .catch(() => undefined);
  }, [historyOffset, historySource]);
  useEffect(() => { loadHistory(); }, [loadHistory]);

  // Reopen the run named in the URL -- after Back, a refresh or a pasted link.
  useEffect(() => {
    if (!runParam || run?.id === runParam) return;
    api.get<Run>(`/discovery/runs/${runParam}`)
      .then(setRun)
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [runParam, run?.id]);

  const query = useMemo(() => {
    const p = new URLSearchParams({ scope, order, limit: "200" });
    if (minAlpha) p.set("min_alpha", minAlpha);
    if (minTrust) p.set("min_trust", minTrust);
    if (minEarly) p.set("min_early", minEarly);
    if (minSample) p.set("min_sample", minSample);
    if (maxBot) p.set("max_bot", maxBot);
    return p.toString();
  }, [scope, order, minAlpha, minTrust, minEarly, minSample, maxBot]);
  void setMinAlpha; void setMinTrust; void setMinEarly; void setMinSample; void setMaxBot;

  const load = useCallback(
    async (runId: number, q: string) => {
      try {
        const d = await api.get<{ rows: DWallet[]; total: number; legacy?: boolean;
                                  hidden?: number; rule?: string }>(
          `/discovery/runs/${runId}/wallets?${q}`,
        );
        setRows(d.rows);
        setTotal(d.total);
        setLegacy(d.legacy ? { hidden: d.hidden ?? 0, rule: d.rule ?? "" } : null);
      } catch (e) {
        setError(e instanceof ApiError ? e.message : String(e));
      }
    },
    [],
  );

  useEffect(() => {
    if (run) load(run.id, query);
  }, [run, query, load]);

  const selected = vocab?.chains.find((c) => c.key === chain);

  async function discover(override?: { chain: string; token: string }) {
    const token = (override?.token ?? ca).trim();
    const onChain = override?.chain ?? chain;
    if (override) { setChain(override.chain); setCa(override.token); }
    if (!token) return;
    setBusy(true);
    setError(null);
    setRows([]);
    setTotal(0);
    try {
      const res = await api.post<{ run_id: number }>("/discovery/runs", {
        chain: onChain,
        token,
      });
      const full = await api.get<Run>(`/discovery/runs/${res.run_id}`);
      setRun(full);
      setRunParam(full.id);
      loadHistory();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function openRun(id: number) {
    setError(null);
    try {
      setRun(await api.get<Run>(`/discovery/runs/${id}`));
      setRunParam(id);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    }
  }

  // Only wallets with a record worth the name. A thin wallet can carry a
  // high alpha score off two trades, and the top of the page is exactly
  // where that would be read as proven.
  const top = rows.filter((r) => !r.excluded && r.label !== THIN).slice(0, 3);

  return (
    <>
      <div className="page-head">
        <h1>Discovery</h1>
        <span className="sub">
          A contract's top 50 holders, the notable ones among them, and why each
          surfaced. Telegram /scan runs land here too. Insufficient data is never
          called qualified.
        </span>
      </div>

      <Panel
        title="Analyse a contract"
        note={
          vocab
            ? `reads the top ${vocab.caps.max_holders} holders and keeps only top wallets — freshies, dormant wallets and whales, plus any holder with $100K+ in the wallet, the holding or stablecoins — and enriches only those`
            : undefined
        }
      >
        <div className="discover-input">
          <select value={chain} onChange={(e) => setChain(e.target.value)}>
            {(vocab?.chains ?? []).map((c) => (
              <option key={c.key} value={c.key} disabled={!c.can_discover}>
                {c.name}
                {c.can_discover ? "" : " — no wallet history"}
              </option>
            ))}
          </select>
          <input
            ref={input}
            value={ca}
            aria-label="Token contract address"
            placeholder="Paste a token contract address to read its holders and rank the wallets"
            onChange={(e) => setCa(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") discover();
            }}
          />
          <button
            className="primary"
            onClick={() => discover()}
            disabled={busy || !ca.trim() || !selected?.can_discover}
          >
            {busy ? "scanning holders…" : "Run holder scan"}
          </button>
        </div>

        {/* §38: a chain that cannot answer says so, rather than returning an
            empty list that reads as "no good wallets here". */}
        {selected && !selected.can_discover && (
          <div className="gap-note">
            {selected.name} cannot supply wallet history on a free provider, so
            there would be nothing to judge. Missing:{" "}
            {selected.missing.join(", ") || "wallet history"}.
          </div>
        )}
        {error && <div className="gap-note">{error}</div>}
      </Panel>

      {run && (
        <>
          <div className="detail-head">
            <div>
              <h2>
                {run.symbol ? `$${run.symbol}` : "Unnamed token"}{" "}
                {typeof run.token_context?.name === "string" && (
                  <span className="dim">{run.token_context.name as string}</span>
                )}{" "}
                <span className="muted">run #{run.id}</span>{" "}
                <Badge tone={run.source === "TELEGRAM" ? "info" : "muted"}>
                  {run.source === "TELEGRAM" ? "Telegram" : "Dashboard"}
                </Badge>{" "}
                {run.source === "TELEGRAM" && (
                  <span className="small dim">by <Who r={run as unknown as LedgerRun} /></span>
                )}
              </h2>
              <div className="addr">
                <Chain chain={run.chain} />
                <code>{run.token}</code>
                <Copy value={run.token} />
                {typeof run.token_context?.mcap === "number" && (
                  <span className="small dim">MC {usd(run.token_context.mcap as number)}</span>
                )}
                {typeof run.token_context?.liquidity === "number" && (
                  <span className="small dim">· Liq {usd(run.token_context.liquidity as number)}</span>
                )}
                {typeof run.token_context?.holders === "number" && (
                  <span className="small dim">· {num(run.token_context.holders as number)} holders</span>
                )}
              </div>
            </div>
            <div className="detail-actions">
              {run.status === "done" ? (
                <Badge tone="ok">complete</Badge>
              ) : (
                <Badge tone="bad">{run.status}</Badge>
              )}
              <span className="muted">
                {stamp(run.started_at)} · {run.duration_ms == null ? "—"
                  : run.duration_ms >= 1000 ? `${(run.duration_ms / 1000).toFixed(1)}s`
                    : `${run.duration_ms}ms`}
              </span>
              <button
                onClick={() =>
                  nav(`/admin/tokens/${run.chain}/${run.token}`)
                }
              >
                Open token
              </button>
            </div>
          </div>

          {/* §21. A low-sample wallet must never sit in the same number as a
              proven one. `Usable` is what a reader thought `Qualified` meant;
              `Needs more evidence` is the rest of it, named rather than
              folded in. Older runs have neither, and fall back rather than
              rendering a confident zero. */}
          {/* The .165 workflow, counted apart: the top 50 read, the notable
              ones among them, the ones enriched, and how the notable split.
              Older runs recorded fewer of these and fall back to their stages
              or say "not recorded" -- never a confident zero. */}
          <div className="stats" style={{ marginBottom: 12 }}>
            <Stat label="Top holders read" big
                  value={run.holders_read != null ? num(run.holders_read)
                    : run.stages?.stage1_holders != null ? num(run.stages.stage1_holders) : "not recorded"}
                  hint="the holders the scan read for this contract (top 50)" />
            <Stat label="Notable"
                  value={run.notable != null ? num(run.notable) : "not recorded"}
                  hint="top wallets: freshie, dormant, whale — or $100K+ in the wallet, the holding or stablecoins" />
            <Stat label="Enriched"
                  value={run.enriched != null ? num(run.enriched) : "not recorded"}
                  hint="only notable holders get the deeper profile" />
            {run.usable != null ? (
              <Stat label="Usable" value={num(run.usable)}
                    hint="notable, and with enough history to judge" />
            ) : (
              <Stat label="Not excluded (older run)" value={num(run.qualified)}
                    hint="run predates the usable / needs-evidence split, so this is the old combined count" />
            )}
            <Stat label="Needs evidence" value={num(run.needs_evidence ?? 0)}
                  hint="notable, but too little record to judge yet" />
            <Stat label="Excluded" value={num(run.excluded)}
                  hint="a filter rejected these — exchange, pool, bot, dust" />
            <Stat label="Read, not notable"
                  value={run.not_notable != null ? num(run.not_notable) : "not recorded"}
                  hint="under $100K in wallet, holding and stables, and not a freshie, dormant wallet or whale — discarded, never enriched" />
          </div>

          {/* Part 42: who the run found, and how much of the holder list it
              did NOT examine closely -- so "40 analysed" is never read as the
              whole population. Older runs recorded no cohorts and show none. */}
          {(() => {
            const st = (run.stages ?? {}) as Record<string, unknown>;
            const c = st.cohorts_found as Record<string, number> | undefined;
            if (!c) return null;
            return (
              <div className="gap-note">
                Found among candidates: <b>{num(c.whale)}</b> whales ·{" "}
                <b>{num(c.freshie)}</b> freshies · <b>{num(c.dormant)}</b> dormants ·{" "}
                <b>{num(c.early_buyer)}</b> early buyers · <b>{num(c.cluster)}</b> cluster
                participants. Deep-profiled <b>{num(st.stage4_deep as number)}</b>; not
                examined closely this run: <b>{num(st.stage4_skipped as number)}</b>.{" "}
                <span className="muted">Selection: {String(st.selection ?? "")}.</span>
              </div>
            );
          })()}

          {/* §32: "why this wallet?" is one of the most prominent things on
              the page, not something behind a click. */}
          {top.length === 0 && rows.some((r) => !r.excluded) && (
            <div className="gap-note">
              No wallet in this run has enough record to be a top candidate
              yet. The kept list below still has them, marked as thin.
            </div>
          )}
          {top.length > 0 && (
            <Panel title="Top candidates" note="why each one ranks — only wallets with enough record to judge">
              <div className="candidates">
                {top.map((w) => (
                  <div className="candidate" key={w.wallet}>
                    <div className="cand-head">
                      <span className="cand-rank">#{w.rank}</span>
                      <WalletLink chain={w.chain} address={w.wallet}
                                  from={run ? `discovery:${run}` : "discovery"} />
                      <Badge tone={LABEL_TONE[w.label ?? ""] ?? "muted"}>
                        {w.label ?? "—"}
                      </Badge>
                    </div>
                    <div className="cand-scores">
                      <span><em>Discovery</em><b><Score v={w.discovery_score ?? w.alpha_quality} /></b></span>
                      <span><em>Early</em><b><Score v={w.early_entry} /></b></span>
                      <span><em>Trust</em><b><Score v={w.trust_score} /></b></span>
                      <span><em>Automation</em><b><Score v={w.bot_score} /></b></span>
                      <span><em>Sample</em><b>{num(w.sample_size)}</b></span>
                      <span><em>Tokens</em><b>{num(w.token_metrics?.scan?.gmgn_tokens ?? null)}</b></span>
                      <span><em>Wealth</em><b>{usd(w.token_metrics?.scan?.worth_usd ?? null)}</b></span>
                    </div>
                    <h4 className="sub-head" style={{ margin: "8px 0 4px" }}>Why</h4>
                    <ul className="cand-why" style={{ display: "block" }}>
                      {(w.evidence?.alpha ?? []).slice(0, 5).map((e, i) => (
                        <li key={i}>✓ {e}</li>
                      ))}
                      {!(w.evidence?.alpha ?? []).length && <li className="muted">no reasons recorded</li>}
                    </ul>
                    {/* Cautions are shown, not hidden. A capped score with no
                        visible reason is a number somebody acts on. */}
                    {(w.evidence?.cautions ?? []).map((c, i) => (
                      <div className="cand-caution" key={i}>! {c}</div>
                    ))}
                    <h4 className="sub-head" style={{ margin: "8px 0 4px" }}>Missing evidence</h4>
                    <div className="small muted">
                      {(w.evidence?.missing ?? []).length
                        ? (w.evidence?.missing ?? []).join(", ")
                        : "nothing named — every input this score reads was present"}
                    </div>
                    <div style={{ marginTop: 10, paddingTop: 8, borderTop: "1px solid var(--line-soft)" }}>
                      <WalletActions chain={w.chain} address={w.wallet}
                                     compare={{ on: false, toggle: () => nav(
                                       `/admin/compare?w=${top.map((x) => `${x.chain}:${x.wallet}`).join(",")}`) }} />
                    </div>
                  </div>
                ))}
              </div>
            </Panel>
          )}

          <Panel
            title={scope === "qualified" ? "Notable wallets"
              : scope === "excluded" ? "Excluded wallets" : "Read, not notable"}
            note={scope === "qualified"
              ? `${total} top wallets: freshies, dormant wallets and whales, plus holders with $100K+ in the wallet, the holding or stablecoins. Everything under that is discarded. "Needs evidence" means RayTrack has too few of its own sightings to judge the wallet, not that nothing is known.`
              : scope === "excluded"
                ? `${total} excluded — a filter rejected these`
                : `${total} read and not notable — no whale, fresh, dormant, early or cluster signal, so never enriched`}
            actions={
              <>
                <Segmented value={scope}
                           onChange={(v) => setScope(v as "qualified" | "excluded" | "not_notable")}
                           options={[["qualified", "Notable"], ["excluded", "Excluded"],
                                     ["not_notable", "Not notable"]]} />
                <button onClick={() => exportRun(run.id, rows)} disabled={!rows.length}
                        title="The rows on screen, as CSV">
                  Export {num(rows.length)}
                </button>
              </>
            }
          >
            {scope === "qualified" && legacy && (
              <div className="gap-note" style={{ marginBottom: 10 }}>
                Run #{run.id} was recorded before the top-wallet rule, so its rows carry no
                category. Shown through the rule ({legacy.rule}):{" "}
                <b>{num(legacy.hidden)}</b> stored row{legacy.hidden === 1 ? "" : "s"} could not
                prove {legacy.hidden === 1 ? "it qualifies" : "they qualify"} and {legacy.hidden === 1 ? "is" : "are"} hidden.{" "}
                <button className="primary" disabled={busy}
                        onClick={() => discover({ chain: run.chain, token: run.token })}>
                  {busy ? "scanning holders…" : "Re-run this contract"}
                </button>
              </div>
            )}
            {scope === "qualified" ? (
              <Table
                head={["Wallet", "Category", "Why it surfaced", "Position", "Worth",
                       "PnL here", "Track record", "Evidence", ""]}
                onRow={(i) => peek("wallet", rows[i].chain, rows[i].wallet)}
                empty={legacy
                  ? "No stored row of this older run proves it is a top wallet. Re-run the contract to apply the rule."
                  : `${num(run.holders_read ?? run.analysed)} holders read, and none is a top wallet (freshie, dormant, whale, or $100K+ in wallet, holding or stables).`}
                rows={rows.map((w) => {
                  const cats = (w.token_metrics?.categories as string[] | undefined) ?? [];
                  const because = (w.token_metrics?.selected_because as string[] | undefined) ?? [];
                  const reasons = ((w.token_metrics?.scan as { reasons?: string[] } | undefined)?.reasons) ?? [];
                  const why = reasons.length ? reasons : because.filter((b) => b.startsWith("top wallet"));
                  return [
                    <WalletLink key="w" chain={w.chain} address={w.wallet}
                                from={run ? `discovery:${run.id}` : "discovery"} />,
                    cats.length
                      ? <span key="c">{cats.map((c) => <Badge key={c} tone="info">{c.replace("_", " ")}</Badge>)}</span>
                      : because.some((b) => b.startsWith("top wallet"))
                        ? <Badge key="c" tone="ok">top wallet</Badge>
                        : <span key="c" className="muted">not recorded</span>,
                    why.length
                      ? <span key="y" className="small">{why.slice(0, 2).join(" · ")}</span>
                      : <span key="y" className="muted small">no reason recorded</span>,
                    usd((w.token_metrics?.usd as number) ?? null),
                    w.token_metrics?.scan?.worth_usd != null
                      ? usd(w.token_metrics.scan.worth_usd)
                      : <span key="wo" className="muted">not read</span>,
                    <PnlHere key="p" w={w} />,
                    <Record_ key="r" w={w} />,
                    <Badge key="e" tone={LABEL_TONE[w.label ?? ""] ?? "muted"}
                           title={w.label === THIN
                             ? "RayTrack has too few of its own sightings of this wallet to judge it. The scan's facts beside it are real."
                             : `sample: ${w.sample_size ?? 0} sightings`}>
                      {w.label === THIN ? "needs evidence" : (w.label ?? "not computed").toLowerCase()}
                    </Badge>,
                    <WalletRowActions key="a" chain={w.chain} address={w.wallet} />,
                  ];
                })}
              />
            ) : (
              <Table
                head={["Wallet", scope === "excluded" ? "Why excluded" : "State", "Reason", "Position"]}
                rows={rows.map((w) => [
                  <WalletLink key="w" chain={w.chain} address={w.wallet} />,
                  <Badge key="b" tone={scope === "excluded" ? "bad" : "muted"}>
                    {(w.exclusion_code ?? "").replace("_", " ").toLowerCase() || "unknown"}</Badge>,
                  <span key="r" className="small">{w.exclusion_reason ?? "no reason recorded"}</span>,
                  usd((w.token_metrics?.usd as number) ?? null),
                ])}
              />
            )}
          </Panel>
        </>
      )}

      <Panel
        title="Discovery runs"
        note="Telegram /scan and dashboard runs, one ledger, #1 first. Every run is kept — a newer one never replaces an older one. Opening one shows its stored result; it does not scan again."
        actions={
          <>
            <Segmented value={historySource}
                       onChange={(v) => { setHistoryOffset(0); setHistorySource(v); }}
                       options={[["", "All"], ["TELEGRAM", "Telegram"], ["DASHBOARD", "Dashboard"]]} />
            <Pager offset={historyOffset} limit={HISTORY_PAGE} total={historyTotal}
                   onOffset={setHistoryOffset} />
          </>
        }
      >
        <Table
          head={["Run", "Token", "Chain", "When", "Top holders read", "Notable", "Usable",
                 "Needs evidence", "Excluded", "Status", "Source", ""]}
          empty={historySource === "TELEGRAM" ? "No Telegram scans yet. A /scan <CA> in any chat lands here."
            : historySource === "DASHBOARD" ? "No dashboard scans yet. Run one above."
              : "No discovery runs yet — run one above, or /scan a token in Telegram."}
          rows={history.map((r) => [
            `#${r.id}`,
            <span key="t" title={r.token}>
              {r.symbol ? <b>${r.symbol}</b> : <span className="muted">unnamed</span>}{" "}
              <span className="muted small mono">{short(r.token, 4, 4)}</span>
            </span>,
            <Chain key="c" chain={r.chain} />,
            `${ago(r.started_at)} ago`,
            r.holders_read != null ? num(r.holders_read) : <span key="h" className="muted">not recorded</span>,
            r.notable != null ? num(r.notable) : <span key="n" className="muted">not recorded</span>,
            num(r.usable ?? r.qualified),
            num(r.needs_evidence ?? 0),
            num(r.excluded),
            r.status === "done" ? <span key="s" className="ok">done</span>
              : r.status === "failed" ? <span key="s" className="bad" title={r.error ?? ""}>failed</span>
                : <span key="s" className="muted">{r.status}</span>,
            <span key="src">{r.source === "TELEGRAM" ? <>Telegram · <Who r={r as unknown as LedgerRun} /></> : "Dashboard"}</span>,
            <button key="o" onClick={() => openRun(r.id)}>Open</button>,
          ])}
        />
        {history.some((r) => r.what_changed) && (
          <div className="small muted" style={{ marginTop: 6 }}>
            Telegram runs also carry what changed since that chat's previous scan:{" "}
            {history.filter((r) => r.what_changed).slice(0, 1).map((r) =>
              <Changed key={r.id} r={r as unknown as LedgerRun} />)}
          </div>
        )}
      </Panel>
    </>
  );
}
