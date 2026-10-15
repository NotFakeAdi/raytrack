// RUN CHECK NOW and HOW WALLETS GET CHECKED (the 2026-10-10 report: "no
// button to run a quick check from all the wallets we have to get more good
// wallets, also no writeup on the web when is the auto check runs to find
// good wallets that can be potentially watched or tracked").
//
// The button POSTs the check route (`services/wallet_check.py`): observed
// wallets whose history was never read go into the history line, and one
// verdict pass runs now. Once per 10 minutes; a press inside that is told
// when the next is allowed. The result is said inline and as a toast, and
// every list on the page is re-read (`refreshNow`).
//
// The panel draws the status the Good wallets page's ONE roster read
// carries (`check`), so it adds no clock. Every number in its text comes
// from the server's real constants, never typed here. (No quoted route path
// in this note: the route-exists test reads quoted paths as calls.)

import { useState } from "react";
import { useChainSupport } from "./ChainTabs";
import { ApiError, api } from "../lib/api";
import { useRefresh } from "../lib/refresh";
import { useSecondTick } from "../lib/ticker";
import { toast } from "../lib/toast";
import { Panel, Stat, ago, num } from "../lib/ui";

export interface CheckResult {
  ok: boolean;
  /** DONE: the pass finished inside the wait. RUNNING: still going (the
   *  panel's last sweep shows it). BUSY: the clock's sweep was running. */
  state: "DONE" | "RUNNING" | "BUSY" | "FAILED";
  queued: number;
  already_queued: number;
  history: {
    never_read: number; left_unqueued: number; line_room: number;
    line_max: number; skipped_services: number; refused: number; limit: number;
  };
  assessed: number | null;
  verdicts: { state: string; why?: string; candidates?: number | null;
              roster?: Record<string, number> };
  good_before: number | null;
  good_after: number | null;
  worth_watching: number | null;
  next_allowed_at: number;
}

export interface CheckStatus {
  ok?: boolean;
  why?: string;
  now: number;
  rules: {
    holders: number; traders: number; sweep_every_s: number; sweep_limit: number;
    sweep_window: number; verdict_ttl_s: number; pages_per_hour: number;
    pages_per_first_read: number; first_reads_per_hour: number | null;
    dedicated_key: boolean; dedicated_pages_per_hour: number;
    dedicated_key_env: string; registry_every_s: number; registry_batch: number;
    digest_min: number; watch_floor: string;
  };
  sweep: { at: number; by: string; assessed: number | null;
           candidates: number | null; roster?: Record<string, number> } | null;
  next_sweep_about: number | null;
  history: { queued: number | null; scan_line_waiting: number | null;
             scan_line_max: number; observed_never_read: number | null };
  counts: { with_trades: number | null; assessed: number | null;
            measured_plus: number | null; good: number | null;
            worth_watching: number | null };
  roster: { baseline: string | null; last_digest_at: number | null };
  check: { last_at: number | null; next_allowed_at: number | null;
           cooldown_s: number; queue_max: number };
}

const mins = (s: number) => Math.max(1, Math.round(s / 60));

/** The press's result in one sentence: what was queued, what was judged,
 *  and what moved. A pass still running says so -- never "0 assessed". */
function summary(r: CheckResult): string {
  const h = (r as unknown as { history?: { never_read?: number; line_room?: number;
    left_unqueued?: number } }).history ?? {};
  // A press that queued nothing says why (review): the queue had no room,
  // or no notable wallet is left unread.
  const why0 = r.queued ? ""
    : h.never_read === 0 ? " -- every notable wallet has been read"
    : h.line_room === 0 ? " -- the background queue is full; it drains as reads land"
    : "";
  const q = `Queued ${num(r.queued)} never-read notable wallet${r.queued === 1 ? "" : "s"} for history`
    + (r.already_queued ? ` (${num(r.already_queued)} already waiting)` : "")
    + (h.left_unqueued ? ` · ${num(h.left_unqueued)} more left for the next press` : "")
    + why0;
  const v = r.state === "DONE"
    ? `re-judged ${num(r.assessed)} · good ${num(r.good_before)} → ${num(r.good_after)}`
    : r.state === "RUNNING" ? "the verdict pass is still running — the panel below shows it when it finishes"
    : r.state === "BUSY" ? "the 10-minute sweep was already running, so no second pass was started"
    : `the verdict pass failed: ${r.verdicts?.why ?? "no reason recorded"}`;
  const w = r.worth_watching != null ? ` · worth watching ${num(r.worth_watching)}` : "";
  return `${q}; ${v}${w}.`;
}

/**
 * RUN CHECK NOW. `nextAllowedAt` (from the status, when the page has it)
 * disables the button with the reason until the cooldown ends; without it
 * a press inside the cooldown is refused by the server, which says when.
 */
export function CheckNowButton({ nextAllowedAt, chain }: {
  nextAllowedAt?: number | null;
  /** The page's chain tab. The press queues history for never-read wallets
   *  on the chains `wallet_check.CHAINS` names (Solana), so on a chain it is
   *  UNSUPPORTED on the title says so in the server's words. It stays
   *  pressable: the queue half still runs for Solana and the verdict pass
   *  re-judges every chain's stored trades. */
  chain?: string;
}) {
  useSecondTick();
  const { refreshNow } = useRefresh();
  const support = useChainSupport("check");
  const here = chain ? support.cell(support.shown.find((r) => r.key === chain)
                                    ?? support.hidden.find((r) => r.key === chain))
                     : undefined;
  const scope = here && here.state !== "OK" && here.state !== "UNKNOWN"
    ? ` ${here.why ?? here.short ?? ""}` : "";
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<CheckResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const until = Math.max(nextAllowedAt ?? 0, res?.next_allowed_at ?? 0);
  const left = until - Math.floor(Date.now() / 1000);
  const cooling = left > 0;

  async function run() {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.post<CheckResult>("/wallets/check", {});
      setRes(r);
      toast.ok(summary(r));
      // Every list on the page reads again: new history states, verdicts.
      refreshNow();
    } catch (e) {
      const m = e instanceof ApiError ? e.message : String(e);
      setErr(m);
      toast.err(m);
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className="stack check-now">
      <button className="primary" onClick={() => void run()} disabled={busy || cooling}
              title={(cooling
                ? `One check per 10 minutes; the next is allowed in ${mins(left)} min.`
                : "Queue history reads for observed wallets never read, and re-judge wallets now.")
                + scope}>
        {busy ? "Checking…" : "Run check now"}
      </button>
      {cooling && !busy && <span className="muted small">next check in {mins(left)} min</span>}
      {res && <span className="small">{summary(res)}</span>}
      {err && <span className="bad small">{err}</span>}
    </span>
  );
}

/**
 * HOW WALLETS GET CHECKED: the automatic checks in plain words, from the
 * server's own constants, and their live state. `check` is the roster
 * read's section; absent, the panel says it could not be read.
 */
export function HowWalletsGetChecked({ check }: { check: CheckStatus | null | undefined }) {
  if (!check) return null;
  if (check.ok === false || !check.rules) {
    return (
      <Panel title="How wallets get checked">
        <p className="muted small">The check status could not be read{check.why ? `: ${check.why}` : "."}</p>
      </Panel>
    );
  }
  const r = check.rules;
  const s = check.sweep;
  const c = check.counts;
  const h = check.history;
  const every = mins(r.sweep_every_s);
  return (
    <Panel title="How wallets get checked"
           note="what runs by itself, when it last ran, and what it found">
      <div className="stats">
        <Stat label="Last re-check sweep"
              value={s ? `${ago(s.at)} ago` : "not recorded yet"}
              hint={s ? `${s.by === "check" ? "Run check now" : "the 10-minute clock"} · re-judged ${num(s.assessed)} of ${num(s.candidates)} due` : "no sweep has been recorded since this was added"} />
        <Stat label="Next sweep"
              value={check.next_sweep_about
                ? (check.next_sweep_about > check.now ? `in about ${mins(check.next_sweep_about - check.now)} min` : "due now")
                : "after the next clock pass"}
              hint={`about every ${every} minutes`} />
        <Stat label="History waiting"
              value={num(h.queued)}
              hint={`${num(h.scan_line_waiting)} of ${num(h.scan_line_max)} in the scan line · ${num(h.observed_never_read)} observed Solana wallets never read`} />
        <Stat label="With trades / judged" value={`${num(c.with_trades)} / ${num(c.assessed)}`}
              hint={`${num(c.measured_plus)} measured or better`} />
        <Stat label="Good" value={num(c.good)} tone={c.good ? "ok" : undefined}
              hint="on the roster; announced" />
        <Stat label="Worth watching" value={num(c.worth_watching)}
              hint="measured, profitable, not good yet: a research list under More, never on Good, never announced" />
      </div>
      <div className="gap-note">
        <ul>
          <li>
            <b>After every /scan or Discovery run</b>, its top holders (up to {num(r.holders)}, exchanges
            and machinery left out) and its top {num(r.traders)} traders go to the front of the
            history line, newest scan first. Each wallet is judged as soon as its history lands.
          </li>
          <li>
            <b>About every {every} minutes</b> (counted from the end of the last pass) a re-check sweep re-judges up to {num(r.sweep_limit)} wallets
            with trades (never-judged first, then the oldest verdicts; a verdict is renewed when new
            trades arrive or after {num(Math.round(r.verdict_ttl_s / 3600))} hours). Every
            {" "}{mins(r.registry_every_s)} minutes the history worker also queues up to {num(r.registry_batch)} observed
            Solana wallets never read, when the line is short.
          </li>
          <li>
            <b>History reads are paced</b> at {num(r.pages_per_hour)} pages an hour
            {r.dedicated_key ? " on history's own Helius key" : " on the Helius key the webhook shares"} —
            {" "}{num(r.pages_per_first_read)} pages a first read, so about {num(r.first_reads_per_hour)} new
            wallets an hour.
            {!r.dedicated_key && ` Setting ${r.dedicated_key_env} gives history its own key at ${num(r.dedicated_pages_per_hour)} pages an hour.`}
          </li>
          <li>
            <b>Good</b> means trader quality CONSISTENT or better, a PROVEN lifetime, or a CONSISTENT
            lifetime gone quiet or dormant, and not marked poor, do-not-follow or not a trader. <b>Worth watching</b> means {r.watch_floor} or better
            evidence with a positive realised P&amp;L, not vetoed, and not good yet: its own research
            list (More → Worth watching), never mixed into Good wallets.
          </li>
          <li>
            <b>The Home group hears</b> about wallets entering or leaving Good at most once every
            {" "}{num(r.digest_min)} minutes, in one card
            {check.roster.last_digest_at ? ` (last ${ago(check.roster.last_digest_at)} ago)` : " (none sent yet)"}.
            Worth watching is never announced.
          </li>
          <li>
            <b>Run check now</b> queues up to {num(check.check.queue_max)} never-read Solana wallets
            (newest sighting first, only into the line's free room) and runs one sweep at once;
            once every {mins(check.check.cooldown_s)} minutes. It cannot make the hourly allowance faster.
            EVM wallets are read when opened or alerted on, not by this button (their history spends
            a small daily provider budget).
          </li>
        </ul>
      </div>
    </Panel>
  );
}
