// RUN RECENT CHECKUP (owner, 2026-10-14, section 9): what this wallet did
// since its last checkup, read from the chain through the backfill's own
// newest-pages pass and summed by the one ledger (`services/wallet_checkup`).
//
// The summary card carries the button; ONE panel under the card carries the
// result, in the order the UX pass (2026-10-14) asks of every page: the
// CONCLUSION first (what changed since when), the evidence under it, what
// is missing in one line, and how the chain was read collapsed. The rules
// it follows are the page's:
//   * a figure the checkup could not produce is LEFT OUT, never a zero --
//     and when the chain was NOT read (Helius quota exhausted, no provider,
//     the worker already reading it) that leads the panel, above anything
//     the store already held, so a blocked checkup never reads "nothing new";
//   * every number is the server's (ledger diff, ledger window, the Good
//     list's records); this file only words them;
//   * it never claims a Good-wallets change: the roster pass decides, and
//     the panel says so in the server's words.

import { useEffect, useState } from "react";
import { ApiError, api } from "../lib/api";
import { toast } from "../lib/toast";
import { Icon } from "../lib/icons";
import { Badge, Panel, TokenLink, ago, num, stamp, usd } from "../lib/ui";
import { verdictWords } from "../lib/words";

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

/** Run recent checkup: one POST, answered at once; the panel polls while it
 *  runs. `className` and `icon`: the summary card draws it as one of its two
 *  equal actions, with its icon (the UX pass, 2026-10-14). */
export function CheckupButton({ chain, address, status, onStarted, className, icon }: {
  chain: string; address: string; status: CheckupStatus | null | undefined;
  onStarted: () => void; className?: string; icon?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const running = status?.running === true;
  const pages = status?.rules?.pages;
  // ONE checkup per wallet per `cooldown_s`: the button waits it out from
  // the status's own `next_allowed_at`, so a second press is not a 429
  // shown as a red "!" error toast (the wallet-pages QA, L9). One timer to
  // re-enable it -- no ticking clock. "Ran", never "Checked": a run that
  // could not read the chain is "not checked" in the panel below.
  const until = status?.next_allowed_at ?? null;
  const [, rerender] = useState(0);
  const cooling = !running && until != null && until * 1000 > Date.now();
  useEffect(() => {
    if (!cooling || until == null) return;
    const t = setTimeout(() => rerender((n) => n + 1), until * 1000 - Date.now() + 250);
    return () => clearTimeout(t);
  }, [cooling, until]);
  async function go() {
    setBusy(true);
    try {
      await api.post(checkupPath(chain, address), {});
      onStarted();
    } catch (e) {
      const msg = e instanceof ApiError ? e.message : String(e);
      toast.err(msg ? msg[0].toUpperCase() + msg.slice(1) : msg);
    } finally {
      setBusy(false);
    }
  }
  return (
    <button className={className} onClick={() => void go()} disabled={busy || running || cooling}
            aria-busy={running || busy}
            title={cooling
              ? `${status?.rules?.cooldown_s ? `One checkup per wallet per ${status.rules.cooldown_s}s: t` : "T"}he next is allowed from ${stamp(until)}.`
              : "Read what is new on the chain since this wallet's last checkup"
                + (pages ? ` (at most ${pages} pages of 100 transactions)` : "")
                + " and summarise it from the ledger. Never changes Good-wallets membership."}>
      {icon && <Icon name="clock" size={18} />}
      <span>{running || busy ? "Checking…" : cooling ? "Ran just now" : "Run recent checkup"}</span>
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
// BLOCKED is amber like its banner: nothing about the wallet failed, a read
// could not run (the wallet-pages QA, M3: a red badge over an amber banner).
const STATE_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  COMPLETE: "ok", PARTIAL: "warn", BLOCKED: "warn", BUSY: "warn", FAILED: "bad",
  INTERRUPTED: "warn", RUNNING: "info",
};

const STATE_WORD: Record<string, string> = {
  COMPLETE: "checked", PARTIAL: "partly checked", BLOCKED: "not checked",
  BUSY: "not checked", FAILED: "failed", INTERRUPTED: "interrupted", RUNNING: "checking",
};

/**
 * Why the chain was not (fully) read, as ONE plain sentence for the banner,
 * from the result's own fields. The server's `why` is the diagnostic --
 * "no provider can read solana's history on this plan (helius: neither
 * HELIUS_BACKFILL_API_KEY nor HELIUS_API_KEY is set; solscan: ...)" led
 * the panel on a phone (the UX review, 2026-10-14) -- so it goes under
 * "How this checkup read the chain", collapsed, or, for a read that got
 * part of the way, in the Missing line, where what was not covered is said.
 */
function plainWhy(r: CheckupResult): string {
  const f = r.fetch;
  if (r.state === "BUSY") return "Another read of this wallet's history was already running";
  if (r.state === "BLOCKED") {
    if (f?.quota) return "The Helius allowance is used up";
    if (f?.retry_at) return "This hour's checkup reads are used up";
    if ((r.why ?? "").includes("CHECKUP_PAGES_PER_HOUR=0")) return "Checkup reads are switched off";
    return "No history provider can read this chain right now";
  }
  if (r.state === "FAILED") return "The history read failed";
  return "Only part of the period was read";
}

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

// NEVER "First bought" (the fifth review): five rounds found five more
// paths -- a kept PARTIAL checkup, an EVM baseline from older pages, a
// refresh short of the mark -- on which `full` was true over a stretch
// nobody read. A checkup reads five pages; it cannot vouch for a first
// buy, so it always says what it can: the first buy ON RECORD. Claiming
// less than was read is allowed; claiming more never is.
const KINDS: [keyof NonNullable<CheckupResult["positions"]>, string][] = [
  ["opened", "First buy on record"],
  ["added", "Bought more"], ["reduced", "Reduced"], ["closed", "Closed"]];

/**
 * THE CONCLUSION, first: how many trades the period held, in the server's
 * own period words ("since the last checkup", "since its history was last
 * read"), and what they did to positions. Drawn only for a checkup that
 * READ the chain: a blocked one is never "no new trades" -- its banner
 * leads instead -- and a partial one is a floor ("at least N").
 */
function Conclusion({ chain, r }: { chain: string; r: CheckupResult }) {
  const n = r.activity?.trades ?? 0;
  const basis = r.period?.basis ?? "";
  const since = basis.startsWith("since");
  // A partial read is a FLOOR: "at least N" (QA: "104 trades in what was
  // read" when the provider returned nothing and the 104 were the store's).
  const partial = r.state !== "COMPLETE";
  const what = n > 0
    ? `${partial ? "At least " : ""}${num(n)} ${since ? "new " : ""}trade${n === 1 ? "" : "s"}`
    : `No ${since ? "new " : ""}trades${partial ? " found" : ""}`;
  const head = basis ? `${what} ${since ? basis : `in ${basis}`}` : what;
  const period = r.period;
  const pos = r.positions;
  const counts = pos?.counts ?? {};
  const shown = KINDS.filter(([k]) => (counts[k as string] ?? 0) > 0);
  return (
    <div className="ck-lead">
      <p className="ck-head">{head}</p>
      {period?.since_ts ? (
        <p className="ck-line ck-muted">
          {r.first ? "First checkup · " : ""}
          {/* One edge when both fall in the same minute ("08:41 → 08:41"
              read like a stuck clock in QA). */}
          {when(period.since_ts) === when(period.until_ts ?? r.finished_at)
            ? when(period.since_ts)
            : `${when(period.since_ts)} → ${when(period.until_ts ?? r.finished_at)}`}
        </p>
      ) : r.first ? <p className="ck-line ck-muted">First checkup</p> : null}
      {shown.length > 0 && (
        <p className="ck-line ck-changed">
          {shown.map(([k, label], i) => (
            <span key={k as string}>
              {i > 0 && " · "}<b>{label}</b>{" "}
              <Tokens chain={chain} rows={pos?.[k] as Pos[]} count={counts[k as string]} />
            </span>
          ))}
        </p>
      )}
    </div>
  );
}

/** ONE panel: progress while it runs, then the last checkup -- conclusion,
 *  evidence, what is missing, and how it was read (collapsed). */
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
  // WHEN, never the state again: the badge says the state, the banner why
  // (the wallet-pages QA, M3: "not checked 3s ago", a "not checked" badge
  // and "Not checked." -- one fact said three times, the first unclear).
  const note = running
    ? "reading now"
    : earlier ? (s.started_at ? `started ${ago(s.started_at)} ago` : undefined)
    : r?.finished_at ? `ran ${ago(r.finished_at)} ago` : undefined;

  const act = r?.activity;
  const ch = r?.change;
  const rc = ch?.realised;
  const figs: { k: string; label: string; value: React.ReactNode; hint?: string }[] = [];
  // A checkup that did NOT read the chain has no period of its own: its
  // figures are what the store already held, said "on record", never "in
  // period" (the UX review, 2026-10-14: a blocked first checkup printed the
  // whole stored record as "Realised in period +$12.0K").
  const read = r?.checked === true;
  const stored = read ? "" : " · from what RayTrack had already recorded; the chain was not read";
  if (r && act && (act.trades ?? 0) > 0) {
    // The count is the conclusion's; the evidence splits it.
    figs.push({ k: "trades", label: read ? "Buys · sells" : "Buys · sells on record",
                value: `${num(act.buys ?? 0)} · ${num(act.sells ?? 0)}`,
                hint: `${num(act.trades ?? 0)} trades from the ledger over the period${stored}` });
  }
  // The realised CHANGE is a tile of its own only when it says something
  // the period's realised does not: with no older trade read since, the
  // ledger's total moves by exactly the period's profit, and two adjacent
  // tiles both read +$105 (the same review).
  const sameMove = rc?.change != null && act?.realised_usd != null
    && usd(rc.change) === usd(act.realised_usd);
  if (r && act?.realised_usd != null) {
    figs.push({ k: "rp", label: read ? "Realised in period" : "Realised on record", value: signed(act.realised_usd),
                hint: (read ? "profit taken on sells in the period whose cost was seen" : "profit taken on recorded sells whose cost was seen")
                  + (act.ungraded_sells ? ` · ${num(act.ungraded_sells)} sells had no known cost` : "")
                  + (sameMove && rc ? ` · the ledger's realised total moved the same, ${usd(rc.before)} → ${usd(rc.after)}` : "")
                  + stored });
  }
  if (rc?.change != null && !sameMove) {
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

  const hist = r?.coverage?.history;
  const forms = Object.entries(r?.form ?? {})
    .map(([h, f]) => ({ h, before: rate(f.before), after: rate(f.after), why: f.after?.why }))
    .filter((x) => x.after);
  const v = r?.verdict;
  const tq = v?.after?.trader_quality as string | undefined;
  const was = v?.before?.trader_quality as string | undefined;
  // Every gap and provider failure, whatever the state: a PARTIAL /
  // BLOCKED / FAILED result dropped all but its `why` (review). A gap that
  // only names the `why` with its provider ("helius: Helius quota
  // exhausted") is the same fact -- said once (seen in QA). The banner says
  // `plainWhy`; the server's own `why` leads this line for a read that got
  // part of the way (it says what was not covered), and sits in the
  // collapsed technical detail for one that did not read at all.
  // A checkup that read nothing: "history not read yet" is the banner's
  // fact again ("Missing: Not covered: history not read yet." under "No
  // history provider can read this chain", the wallet-pages QA, M3).
  const rest = (r?.coverage?.missing ?? []).filter((m) => m !== r?.why)
    .filter((m) => !(r?.why && m.endsWith(`: ${r.why}`)))
    .filter((m) => r?.checked || m !== "history not read yet");
  const missing = r?.checked && r.why && r.state !== "COMPLETE"
    ? [r.why.replace(/\.$/, ""), ...rest] : rest;
  // A realised / unrealised change the server left out says why, never a
  // silent gap where the figure was -- in the ONE missing line.
  const rcGap = !!(rc && rc.change == null && rc.why && rc.after != null);
  const ucGap = !!(uc && uc.change == null && uc.after != null);
  const f = r?.fetch;
  const sentenceOf = (s: string) => `${s.charAt(0).toUpperCase()}${s.slice(1).replace(/[.\s]+$/, "")}.`;
  const missParts: string[] = [];
  // Unread: "no change shown: the chain was not read" is the banner's fact.
  if (rcGap && rc && r?.checked) {
    missParts.push(sentenceOf(`realised total now ${usd(rc.after)}; no change shown: ${rc.why}`));
  }
  if (ucGap && uc && r?.checked) {
    missParts.push(sentenceOf(`unrealised now ${usd(uc.after)}${uc.if_still_held ? " if still held" : ""}`
      + (uc.why ? `; no change shown: ${uc.why}` : "")));
  }
  // "Not covered:" only beside a change left out: alone, "Missing:" says it.
  if (missing.length > 0) {
    missParts.push(sentenceOf(`${missParts.length ? "not covered: " : ""}${missing.join("; ")}`));
  }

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
      {/* A checkup that did not read (or read part) LEADS with that: a
          blocked one never reads "nothing new". */}
      {r && r.state !== "COMPLETE" && (
        <p className="gap-note warn ck-line">
          {/* The reason leads; the state is the badge's. */}
          <b>{plainWhy(r)}.</b>
          {f?.retry_at ? (f.quota ? ` The key is asked again from ${stamp(f.retry_at)}.`
            : ` The next read is allowed from ${stamp(f.retry_at)}.`) : ""}
          {nextStart(r)}
          {!r.checked && " Below is only what RayTrack had already recorded."}
        </p>
      )}
      {r && (
        <>
          {r.checked && <Conclusion chain={chain} r={r} />}
          {figs.length > 0 && (
            <div className="ck-figs">
              {figs.map((x) => (
                <div className="ck-fig" key={x.k} title={x.hint}>
                  {/* Its own label class: the strip's `wd-kpi-label`
                      ellipsized "Realised P&L change" in a two-up tile. */}
                  <span className="ck-fig-label">{x.label}</span>
                  <span className="ck-fig-value">{x.value}</span>
                </div>
              ))}
            </div>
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
              {/* A sentence, not a run of labels ("Verdict trader quality
                  consistent", the QA's M3). */}
              <b>Verdict:</b>{" "}
              {tq ? `trader quality is ${verdictWords(tq).toLowerCase()}` : ""}
              {tq && was && was !== tq ? ` (was ${verdictWords(was).toLowerCase()})` : ""}
              {v?.roster?.note ? `${tq ? " · " : ""}${verdictWords(v.roster.note)}` : ""}
            </p>
          )}
          {/* What is missing, in ONE line of whole sentences: a change the
              server left out (with its why) and every gap the read did not
              cover. A change left out because the chain was not read is
              the banner's sentence already -- not said twice -- and the
              parts are joined with a space ("...was not read.Not covered:",
              the QA's M3). */}
          {(missParts.length > 0) && (
            <p className="ck-line ck-muted ck-gaps">
              <b>Missing:</b> {missParts.join(" ")}
            </p>
          )}
          {/* HOW it was read, collapsed: the pages, the period's basis,
              the history the ledger holds and when this checkup ran --
              technical detail, said on demand. */}
          <details className="ck-tech">
            <summary>How this checkup read the chain</summary>
            {!r.checked && r.why && (
              <p className="ck-line ck-muted">Not read: {r.why.replace(/\.$/, "")}.</p>
            )}
            <p className="ck-line ck-muted">
              {f && (f.pages ?? 0) > 0
                // `seen` is the signatures the pages listed -- the ones
                // already read are compared, never parsed -- so it is not
                // "read N".
                ? `Read ${num(f.pages)} page${f.pages === 1 ? "" : "s"} · ${num(f.seen ?? 0)} signatures checked`
                  + (f.provider ? ` · ${f.provider}` : "")
                  + (f.caught_up ? " · caught up with the last read" : "")
                : "The chain was not read"}
              {r.recorded && (r.recorded.new ?? 0) > 0
                ? ` · ${num(r.recorded.new)} trades newly recorded`
                  + (r.recorded.older ? ` (${num(r.recorded.older)} older history)` : "")
                : ""}
            </p>
            {period && (
              <p className="ck-line ck-muted">
                {r.first ? "First checkup — " : ""}{period.basis}
                {period.since_ts
                  ? ` (${when(period.since_ts)} → ${when(period.until_ts ?? r.finished_at)})`
                  : ""}
                {r.first && ch?.basis ? `; money change is ${ch.basis}` : ""}.
                {r.state === "COMPLETE" ? nextStart(r) : ""}
              </p>
            )}
            <p className="ck-line ck-muted">
              {hist?.from_ts
                ? `History read ${when(hist.from_ts)} → ${when(hist.to_ts)}`
                  // Never "its whole history" (the same review): the
                  // stretches the read names are said; completeness is
                  // never claimed.
                  + (!hist.full && hist.why ? ` · ${hist.why}` : "")
                : hist?.why ? `History: ${hist.why}` : ""}
              {r.started_at ? `${hist?.from_ts || hist?.why ? " · " : ""}Started ${stamp(r.started_at)}` : ""}
              {r.started_at && r.elapsed_s != null ? `, took ${num(r.elapsed_s)}s` : ""}
            </p>
          </details>
        </>
      )}
    </Panel>
  );
}
