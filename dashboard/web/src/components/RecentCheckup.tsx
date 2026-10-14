// RUN RECENT CHECKUP (owner, 2026-10-14, section 9): what this wallet did
// since its last checkup, read from the chain through the backfill's own
// newest-pages pass and summed by the one ledger (`services/wallet_checkup`).
//
// The header carries the button; ONE compact panel under the figure strip
// carries the result. The rules it follows are the page's:
//   * a figure the checkup could not produce is LEFT OUT, never a zero --
//     and when the chain was NOT read (Helius quota exhausted, no provider,
//     the worker already reading it) that leads the panel, above anything
//     the store already held, so a blocked checkup never reads "nothing new";
//   * every number is the server's (ledger diff, ledger window, the Good
//     list's records); this file only words them;
//   * it never claims a Good-wallets change: the roster pass decides, and
//     the panel says so in the server's words.

import { useState } from "react";
import { ApiError, api } from "../lib/api";
import { toast } from "../lib/toast";
import { Badge, Panel, TokenLink, ago, num, stamp, usd } from "../lib/ui";

type Rec = { state?: string | null; win_rate?: number | null; graded?: number | null;
             why?: string | null } | null | undefined;
type Pos = { token: string; symbol?: string | null; open?: boolean };
type Money = { before?: number | null; after?: number | null; change?: number | null;
               why?: string | null; reliable?: boolean; if_still_held?: boolean };

export interface CheckupResult {
  state: string;
  why?: string | null;
  started_at?: number;
  finished_at?: number;
  elapsed_s?: number;
  first?: boolean;
  checked?: boolean;
  /** complete | baseline | rebased | kept: what this checkup did with the
   *  point the next one starts from (`checkpoint_at`). */
  checkpoint?: string;
  checkpoint_kept?: boolean;
  checkpoint_at?: number | null;
  last_ok_at?: number | null;
  period?: { since_ts?: number | null; until_ts?: number | null; basis?: string;
             trades_since_ts?: number | null };
  fetch?: { state?: string; mode?: string; provider?: string | null; pages?: number;
            seen?: number; trades?: number; caught_up?: boolean | null; quota?: boolean;
            retry_at?: number | null; why?: string | null };
  activity?: { trades?: number; buys?: number | null; sells?: number | null;
               tokens?: number | null; realised_usd?: number | null;
               ungraded_sells?: number | null };
  positions?: { opened?: Pos[]; added?: Pos[]; reduced?: Pos[]; closed?: Pos[];
                counts?: Record<string, number> };
  recorded?: { new?: number; older?: number };
  change?: { basis?: string; realised?: Money; unrealised?: Money;
             open_positions?: { before?: number | null; after?: number | null } };
  form?: Record<string, { before?: Rec; after?: Rec }>;
  verdict?: {
    assessed?: boolean;
    before?: Record<string, string | number | null> | null;
    after?: Record<string, string | number | null> | null;
    roster?: { member?: boolean | null; meets_rule?: boolean | null; note?: string | null;
               rule_label?: string | null } | null;
  };
  coverage?: {
    missing?: string[];
    history?: { state?: string | null; from_ts?: number | null; to_ts?: number | null;
                full?: boolean; why?: string | null } | null;
  };
  last_activity_ts?: number | null;
}

export interface CheckupStatus {
  ok: boolean;
  state?: string;
  why?: string | null;
  running?: boolean;
  stage?: string | null;
  started_at?: number | null;
  finished_at?: number | null;
  last_ok_at?: number | null;
  checkpoint_at?: number | null;
  next_allowed_at?: number | null;
  result?: CheckupResult | null;
  rules?: { pages: number; cooldown_s: number; max_running: number;
            pages_per_hour?: number; windows: string[] };
}

/** The route both halves use. */
export function checkupPath(chain: string, address: string): string {
  return `/wallets/${chain}/${address}/checkup`;
}

/** Run recent checkup: one POST, answered at once; the panel polls while it runs. */
export function CheckupButton({ chain, address, status, onStarted }: {
  chain: string; address: string; status: CheckupStatus | null | undefined;
  onStarted: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const running = status?.running === true;
  const pages = status?.rules?.pages;
  async function go() {
    setBusy(true);
    try {
      await api.post(checkupPath(chain, address), {});
      onStarted();
    } catch (e) {
      toast.err(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <button onClick={() => void go()} disabled={busy || running} aria-busy={running || busy}
            title={"Read what is new on the chain since this wallet's last checkup"
              + (pages ? ` (at most ${pages} pages of 100 transactions)` : "")
              + " and summarise it from the ledger. Never changes Good-wallets membership."}>
      {running || busy ? "Checking…" : "Run recent checkup"}
    </button>
  );
}

const STAGE_WORDS: Record<string, string> = {
  starting: "Starting…",
  reading: "Reading new transactions…",
  analysing: "Summing the ledger…",
};

// BUSY (the worker was reading the wallet) is its own state: stored as
// PARTIAL, its badge read "partly checked" beside "Not checked." (review).
const STATE_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  COMPLETE: "ok", PARTIAL: "warn", BLOCKED: "bad", BUSY: "warn", FAILED: "bad",
  INTERRUPTED: "warn", RUNNING: "info",
};

const STATE_WORD: Record<string, string> = {
  COMPLETE: "checked", PARTIAL: "partly checked", BLOCKED: "not checked",
  BUSY: "not checked", FAILED: "failed", INTERRUPTED: "interrupted", RUNNING: "checking",
};

/** Where the next checkup starts, in words -- the server decided it. */
function nextStart(r: CheckupResult): string {
  if (r.checkpoint === "baseline") {
    return " This first checkup is the baseline: the next one is measured from it.";
  }
  if (r.checkpoint === "rebased") {
    return " No later read will cover that stretch, so the next checkup starts from this one.";
  }
  if (r.checkpoint_kept === false) return "";
  return r.checkpoint_at
    ? ` The next checkup still starts from the last checkpoint (${stamp(r.checkpoint_at)}).`
    : " No checkup has set a checkpoint yet; the next one starts from the last history read.";
}

function signed(v: number) {
  return <span className={v > 0 ? "ok" : v < 0 ? "bad" : undefined}>
    {v > 0 ? "+" : ""}{usd(v)}
  </span>;
}

/** A period edge to the minute: checkups can be minutes apart, so a bare
 *  date would print the same day twice. */
function when(ts: number | null | undefined): string {
  return ts ? new Date(ts * 1000).toLocaleString([], {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
}

function Tokens({ chain, rows, count }: { chain: string; rows?: Pos[]; count?: number }) {
  const list = rows ?? [];
  const more = Math.max(0, (count ?? list.length) - list.length);
  return (
    <>
      {list.map((p, i) => (
        <span key={p.token}>
          {i > 0 && ", "}
          <TokenLink chain={chain} token={p.token} symbol={p.symbol} />
        </span>
      ))}
      {more > 0 && ` +${num(more)}`}
    </>
  );
}

/** A window's record in a few characters, or nothing when it is not measured. */
function rate(r: Rec): string | null {
  return r?.state === "measured" && r.win_rate != null ? `${r.win_rate.toFixed(0)}%` : null;
}

/** ONE compact panel: progress while it runs, then the last checkup. */
export function CheckupPanel({ chain, s }: { chain: string; s: CheckupStatus | null | undefined }) {
  if (!s || !s.ok) return null;
  const r = s.result;
  const running = s.running === true;
  if (!running && !r && s.state !== "INTERRUPTED") return null;
  const state = running ? "RUNNING" : (s.state ?? r?.state ?? "");
  const period = r?.period;
  // While one runs (or after one was cut off) the stored result is the
  // PREVIOUS checkup's: it is still worth showing, never as this one's.
  const earlier = running || s.state === "INTERRUPTED";
  const note = running
    ? "reading now"
    : earlier ? (s.started_at ? `started ${ago(s.started_at)} ago` : undefined)
    : r?.finished_at ? `${STATE_WORD[state] ?? state.toLowerCase()} ${ago(r.finished_at)} ago` : undefined;

  const act = r?.activity;
  const ch = r?.change;
  const pos = r?.positions;
  const counts = pos?.counts ?? {};
  const figs: { k: string; label: string; value: React.ReactNode; hint?: string }[] = [];
  if (r && act) {
    figs.push({ k: "trades", label: "Trades", value: `${num(act.trades ?? 0)}`,
                hint: `${num(act.buys ?? 0)} buys · ${num(act.sells ?? 0)} sells, from the ledger over the period` });
    if (act.realised_usd != null) {
      figs.push({ k: "rp", label: "Realised in period", value: signed(act.realised_usd),
                  hint: "profit taken on sells in the period whose cost was seen"
                    + (act.ungraded_sells ? ` · ${num(act.ungraded_sells)} sells had no known cost` : "") });
    }
  }
  const rc = ch?.realised;
  if (rc?.change != null) {
    figs.push({ k: "rc", label: "Realised P&L change", value: signed(rc.change),
                hint: `${ch?.basis ?? ""}: ${usd(rc.before)} → ${usd(rc.after)} (the ledger's realised total)` });
  }
  const uc = ch?.unrealised;
  if (uc?.change != null && uc.reliable) {
    figs.push({ k: "uc", label: uc.if_still_held ? "Unrealised change (if still held)" : "Unrealised change",
                value: signed(uc.change),
                hint: `${usd(uc.before)} → ${usd(uc.after)} at stored prices under 24h old` });
  }
  const op = ch?.open_positions;
  if (op?.after != null) {
    figs.push({ k: "op", label: "Open positions",
                value: op.before != null && op.before !== op.after
                  ? `${num(op.before)} → ${num(op.after)}` : num(op.after) });
  }
  if (r?.last_activity_ts) {
    figs.push({ k: "last", label: "Last activity", value: `${ago(r.last_activity_ts)} ago`,
                hint: stamp(r.last_activity_ts) });
  }

  // NEVER "First bought" (the fifth review): five rounds found five more
  // paths -- a kept PARTIAL checkup, an EVM baseline from older pages, a
  // refresh short of the mark -- on which `full` was true over a stretch
  // nobody read. A checkup reads five pages; it cannot vouch for a first
  // buy, so it always says what it can: the first buy ON RECORD. Claiming
  // less than was read is allowed; claiming more never is.
  const hist = r?.coverage?.history;
  const kinds: [keyof NonNullable<CheckupResult["positions"]>, string][] = [
    ["opened", "First buy on record"],
    ["added", "Bought more"], ["reduced", "Reduced"], ["closed", "Closed"]];
  const shownKinds = kinds.filter(([k]) => (counts[k as string] ?? 0) > 0);
  const forms = Object.entries(r?.form ?? {})
    .map(([h, f]) => ({ h, before: rate(f.before), after: rate(f.after), why: f.after?.why }))
    .filter((x) => x.after);
  const v = r?.verdict;
  const tq = v?.after?.trader_quality as string | undefined;
  const was = v?.before?.trader_quality as string | undefined;
  // Every gap and provider failure, whatever the state: the banner prints
  // only `why` (the first of them), and a PARTIAL / BLOCKED / FAILED
  // result dropped the rest (review).
  const missing = (r?.coverage?.missing ?? []).filter((m) => m !== r?.why);
  const f = r?.fetch;

  return (
    <Panel title="Recent checkup" note={note}
           actions={<Badge tone={STATE_TONE[state] ?? "muted"}>{STATE_WORD[state] ?? state.toLowerCase()}</Badge>}>
      {running && (
        <div className="ck-progress" role="status" aria-live="polite">
          <span className="ck-bar" aria-hidden="true" />
          <span>{STAGE_WORDS[s.stage ?? ""] ?? "Checking…"}</span>
        </div>
      )}
      {!running && s.state === "INTERRUPTED" && (
        <p className="gap-note warn ck-line"><b>Interrupted.</b> {s.why}</p>
      )}
      {earlier && r && (
        <p className="ck-line ck-muted">
          The previous checkup ({STATE_WORD[r.state] ?? r.state.toLowerCase()}
          {r.finished_at ? ` ${stamp(r.finished_at)}` : ""}):
        </p>
      )}
      {r && r.state !== "COMPLETE" && (
        <p className="gap-note warn ck-line">
          <b>{r.checked ? "Partly checked." : "Not checked."}</b>
          {r.why ? ` ${r.why.replace(/\.$/, "")}.` : ""}
          {f?.quota && f.retry_at ? ` The key is asked again from ${stamp(f.retry_at)}.` : ""}
          {nextStart(r)}
          {!r.checked && " Below is only what RayTrack had already recorded."}
        </p>
      )}
      {r && (
        <>
          {period && (
            <p className="ck-line ck-muted">
              {r.first ? "First checkup — " : ""}{period.basis}
              {period.since_ts
                ? ` (${when(period.since_ts)} → ${when(period.until_ts ?? r.finished_at)})`
                : ""}
              {r.first && ch?.basis ? `; money change is ${ch.basis}` : ""}.
            </p>
          )}
          {figs.length > 0 && (
            <div className="ck-figs">
              {figs.map((x) => (
                <div className="ck-fig" key={x.k} title={x.hint}>
                  <span className="wd-kpi-label">{x.label}</span>
                  <span className="ck-fig-value">{x.value}</span>
                </div>
              ))}
            </div>
          )}
          {/* A realised change the server left out (older history read
              since the last checkup moved the total too) says why, never
              a silent gap where the figure was. */}
          {rc && rc.change == null && rc.why && rc.after != null && (
            <p className="ck-line ck-muted">
              Realised total now {usd(rc.after)}; no change shown: {rc.why}.
            </p>
          )}
          {uc && uc.change == null && uc.after != null && (
            <p className="ck-line ck-muted">
              Unrealised now {usd(uc.after)}{uc.if_still_held ? " if still held" : ""}
              {uc.why ? `; no change shown: ${uc.why}` : ""}.
            </p>
          )}
          {shownKinds.length > 0 && (
            <p className="ck-line">
              {shownKinds.map(([k, label], i) => (
                <span key={k as string}>
                  {i > 0 && " · "}<b>{label}</b>{" "}
                  <Tokens chain={chain} rows={pos?.[k] as Pos[]} count={counts[k as string]} />
                </span>
              ))}
            </p>
          )}
          {forms.length > 0 && (
            <p className="ck-line">
              <b>Recent form</b>{" "}
              {forms.map((x, i) => (
                <span key={x.h} title={x.why ?? undefined}>
                  {i > 0 && " · "}{x.h.toUpperCase()} {x.before && x.before !== x.after ? `${x.before} → ` : ""}{x.after}
                </span>
              ))}
              <span className="ck-muted"> win rate</span>
            </p>
          )}
          {(tq || v?.roster?.note) && (
            <p className="ck-line">
              <b>Verdict</b>{" "}
              {tq ? `trader quality ${tq.toLowerCase()}` : ""}
              {tq && was && was !== tq ? ` (was ${was.toLowerCase()})` : ""}
              {v?.roster?.note ? `${tq ? " · " : ""}${v.roster.note}` : ""}
            </p>
          )}
          <p className="ck-line ck-muted">
            {f && (f.pages ?? 0) > 0
              // `seen` is the signatures the pages listed -- the ones already
              // read are compared, never parsed -- so it is not "read N".
              ? `Read ${num(f.pages)} page${f.pages === 1 ? "" : "s"} · ${num(f.seen ?? 0)} signatures checked`
                + (f.provider ? ` · ${f.provider}` : "")
                + (f.caught_up ? " · caught up with the last read" : "")
              : "The chain was not read"}
            {r.recorded && (r.recorded.new ?? 0) > 0
              ? ` · ${num(r.recorded.new)} trades newly recorded`
                + (r.recorded.older ? ` (${num(r.recorded.older)} older history)` : "")
              : ""}
            {missing.length > 0 ? ` · not covered: ${missing.join("; ")}` : ""}
          </p>
          {/* How much of the history the ledger holds, and when this
              checkup ran: both were in the payload and never shown. */}
          <p className="ck-line ck-muted">
            {hist?.from_ts
              ? `History read ${when(hist.from_ts)} → ${when(hist.to_ts)}`
                // Never "its whole history" (the same review): the stretches
                // the read names are said; completeness is never claimed.
                + (!hist.full && hist.why ? ` · ${hist.why}` : "")
              : hist?.why ? `History: ${hist.why}` : ""}
            {r.started_at ? `${hist?.from_ts || hist?.why ? " · " : ""}Started ${stamp(r.started_at)}` : ""}
            {r.started_at && r.elapsed_s != null ? `, took ${num(r.elapsed_s)}s` : ""}
          </p>
        </>
      )}
    </Panel>
  );
}
