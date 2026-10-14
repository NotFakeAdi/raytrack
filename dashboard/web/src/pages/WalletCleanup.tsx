// Wallet cleanup (master spec section 33): classify the whole population,
// then -- only when a person confirms -- take the classes that are not
// traders out of the rankings.
//
// Two steps, and only the second changes anything (`services/wallet_cleanup`):
//
//   Scan / filter population   POST /intel/cleanup/preview. Classifies every
//                              wallet into ONE class with its reason and a
//                              PROPOSED flag. Changes no ranking.
//   Apply                      POST /intel/cleanup/apply, behind a confirm
//                              that names how many wallets leave the
//                              rankings. Changes the ACTIVE / EXCLUDED flag
//                              only, and records who ran it.
//
// Nothing here deletes a wallet, and a dormant wallet is never excluded or
// changed (section 21 overrides cleanup) -- the page says both before the
// first button, not after the last one.

import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, api } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, StaleNote, Table, WalletLink, ago,
  num, stamp,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";
import Pager from "../components/Pager";
import { useUrlNumber, useUrlState } from "../lib/urlstate";

interface Example { chain: string; wallet: string; reason: string; dormant: boolean }

interface Run {
  id: number;
  state: "running" | "previewed" | "applied" | "failed" | string;
  created_at: number | null;
  created_by: string | null;
  finished_at: number | null;
  population: number | null;
  classified: number | null;
  counts: Record<string, number> | null;
  examples: Record<string, Example[]> | null;
  changes: { to_exclude?: number; to_activate?: number; unchanged?: number;
             dormant_protected?: number; capped?: boolean } | null;
  applied: { excluded?: number; activated?: number; unchanged?: number } | null;
  applied_at: number | null;
  applied_by: string | null;
  error: string | null;
}

interface Last {
  ok: boolean;
  run: Run | null;
  last_applied: Run | null;
  classes: string[];
  exclude_classes: string[];
  recent_days: number;
  preview_ttl_s: number;
  note: string;
}

interface ClassRow {
  chain: string; wallet: string; class: string; reason: string | null;
  dormant: number | boolean; operator_id: string | null;
  evidence_state: string | null; proposed_flag: string | null;
  ranking_flag: string | null; flag_changed_at: number | null;
  flag_changed_by: string | null;
}

const PAGE = 50;

/** What each class means, in the service's own terms. */
const CLASS_WORDS: Record<string, string> = {
  notable: "evidence NOTABLE or EXCEPTIONAL — the top rungs",
  proven: "evidence PROVEN",
  measured: "measured on the evidence ladder",
  poor: "enough graded positions, expectancy at or below $0",
  recent: "first seen recently — too new to judge, not judged poor",
  insufficient: "not enough record to judge — unknown, never read as poor",
  infrastructure: "exchange, router or machinery — not a trader",
  linked: "probably the same operator as a wallet counted instead",
  non_trader: "moves tokens and never trades, under full coverage — not a trader",
};

const STATE_TONE: Record<string, "ok" | "warn" | "bad" | "info" | "muted"> = {
  running: "info", previewed: "warn", applied: "ok", failed: "bad",
};

export default function WalletCleanup() {
  const live = useLive<Last>("/intel/cleanup/last", { interval: REFRESH.slow });
  const run = live.data?.run ?? null;
  const isRunning = run?.state === "running";
  // Quick only while a preview is classifying -- as a SECOND reader of the
  // same path, never by changing the first one's interval. Measured in the
  // browser: switching the interval re-subscribed the only reader, which
  // aborted the reload the Scan button had just started, and the page sat
  // on the previous run for three minutes. A second reader speeds the one
  // shared clock up and leaves the in-flight read alone (WalletDetail).
  useLive<Last>("/intel/cleanup/last", { interval: REFRESH.live, skip: !isRunning });

  // Set by the class cards' links (`?cls=`), which also drop the offset.
  const [cls] = useUrlState<string>("cls", "");
  const [offset, setOffset] = useUrlNumber("offset", 0);
  const list = useLive<{ ok: boolean; rows: ClassRow[]; total: number }>(
    `/intel/cleanup/wallets?run_id=${run?.id ?? 0}&cls=${encodeURIComponent(cls)}&limit=${PAGE}&offset=${offset}`,
    { skip: !cls || !run || isRunning, interval: REFRESH.slow });

  const [busy, setBusy] = useState<"" | "preview" | "apply">("");
  const [msg, setMsg] = useState<{ tone: "ok" | "bad"; text: string } | null>(null);
  const [confirming, setConfirming] = useState(false);

  async function preview() {
    setBusy("preview");
    setMsg(null);
    setConfirming(false);
    try {
      const res = await api.post<{ ok: boolean; why?: string }>(
        "/intel/cleanup/preview", { by: "dashboard" });
      if (res.ok === false) setMsg({ tone: "bad", text: res.why ?? "refused" });
      live.reload();
    } catch (e) {
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : String(e) });
    } finally {
      setBusy("");
    }
  }

  async function apply(runId: number) {
    setBusy("apply");
    setMsg(null);
    try {
      const res = await api.post<{ ok: boolean; applied?: Run["applied"] }>(
        "/intel/cleanup/apply", { run_id: runId, by: "dashboard" });
      const a = res.applied ?? {};
      setMsg({ tone: "ok", text:
        `Applied run #${runId}: ${num(a.excluded ?? 0)} left the rankings, `
        + `${num(a.activated ?? 0)} returned, ${num(a.unchanged ?? 0)} unchanged. Nothing was deleted.` });
      setConfirming(false);
      live.reload();
    } catch (e) {
      // 409: stale, superseded, already applied or in progress -- the
      // server's own sentence, which says what to do next.
      setMsg({ tone: "bad", text: e instanceof ApiError ? e.message : String(e) });
    } finally {
      setBusy("");
    }
  }

  const v = live.data;
  const leaves = new Set(v?.exclude_classes ?? ["infrastructure", "poor", "linked"]);
  const classes = v?.classes ?? Object.keys(CLASS_WORDS);
  const ch = run?.changes ?? {};
  const stale = !!(run?.finished_at && v?.preview_ttl_s
    && Date.now() / 1000 - run.finished_at > v.preview_ttl_s);
  const applyWhy = !run ? "Run a preview first."
    : run.state === "running" ? "The preview is still classifying."
    : run.state === "applied" ? `Run #${run.id} is already applied. Preview again to review the population now.`
    : run.state !== "previewed" ? `Run #${run.id} is ${run.state}, not a finished preview.`
    : stale ? `This preview is older than ${Math.round((v?.preview_ttl_s ?? 86400) / 3600)}h; the population has moved. Preview again.`
    : !((ch.to_exclude ?? 0) + (ch.to_activate ?? 0)) ? "Applying this preview would change no wallet's flag."
    : null;
  const applied = v?.last_applied ?? null;

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): ONE line of
          purpose, the rest one hover away -- the "never deletes" promise
          stays in full under it, before the scan button. */}
      <PageHeader
        title="Wallet cleanup"
        purpose="Put every wallet in one class with its reason, then decide which leave the rankings."
        note="Scanning changes nothing; only Apply does, and only after you confirm."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />
      <StaleNote reads={[{ what: "the cleanup run", ...live },
                         ...(cls ? [{ what: "the class list", ...list }] : [])]} />

      <div className="gap-note" role="note" style={{ marginBottom: 12 }}>
        <b>Never deletes. Never touches dormant wallets.</b>{" "}
        {v?.note ?? "Apply changes only the ACTIVE/EXCLUDED ranking flag. No wallet is deleted, and dormant wallets are never excluded or changed."}{" "}
        An excluded wallet keeps its page, its trades and its history, and is back in the
        rankings the day a preview proposes it again.
      </div>

      <Panel title="Population"
             note="Classifies the whole population from stored rows — no provider is called."
             actions={
               <button className="primary" onClick={preview}
                       disabled={!!busy || isRunning}
                       title={isRunning ? "A preview is already classifying." : busy ? "Working…" : undefined}>
                 {busy === "preview" ? "Starting…" : isRunning ? "Scanning…" : "Scan / filter population"}
               </button>
             }>
        <Body live={live} rows={4} what="the cleanup run">
          {(d) => !d.run ? (
            <EmptyBlock
              title="No cleanup has run yet."
              why={<>
                <b>Scan / filter population</b> classifies every wallet and shows what an apply
                would change; it changes nothing by itself.
              </>}
              at={live.updatedAt} />
          ) : (
            <>
              {/* The shared tiles (the 2026-10-14 UX brief): the figure,
                  then ONE basis line; six balance without a hole. */}
              <SummaryRow label="The cleanup run at a glance">
                <SummaryTile label="Run" value={<>#{d.run.id}{" "}
                  <Badge tone={STATE_TONE[d.run.state] ?? "muted"}>{d.run.state}</Badge></>}
                      basis={`started ${d.run.created_at ? `${ago(d.run.created_at)} ago` : "—"} by ${d.run.created_by ?? "unknown"}`} />
                <SummaryTile label="Population" value={num(d.run.population)}
                      basis={d.run.changes?.capped ? "capped: the population is larger than one run reads"
                        : `${num(d.run.classified)} classified`}
                      tone={d.run.changes?.capped ? "warn" : undefined} />
                <SummaryTile label="Would leave rankings" value={num(ch.to_exclude ?? null)} tone="warn"
                      basis={`classes ${[...leaves].join(", ")}`} />
                <SummaryTile label="Would return" value={num(ch.to_activate ?? null)}
                      basis="excluded before, proposed active now" />
                <SummaryTile label="Unchanged" value={num(ch.unchanged ?? null)} />
                <SummaryTile label="Dormant, protected" value={num(ch.dormant_protected ?? null)} tone="ok"
                      basis="classified for the counts; never excluded or changed" />
              </SummaryRow>
              {d.run.state === "running" && (
                <p className="muted">Classifying… this updates by itself every few seconds.</p>
              )}
              {d.run.state === "failed" && (
                <p className="bad">
                  The preview failed: {d.run.error ?? "no reason was recorded"}. Nothing was
                  changed. Scan again.
                </p>
              )}
              {d.run.finished_at && (
                <p className="muted small">
                  Finished {stamp(d.run.finished_at)} ({ago(d.run.finished_at)} ago).
                  {stale ? " Older than the apply window — preview again before applying." : ""}
                </p>
              )}
            </>
          )}
        </Body>
      </Panel>

      {run && run.counts && (
        <Panel title="Classes"
               note="One class per wallet. Pick one to list its wallets with the reason for each.">
          {/* Each class a linked tile (the shared SummaryTile): the
              count, what the class means, the whole tile opens its list. */}
          <SummaryRow label="Wallets by class" min={150}>
            {classes.map((c) => (
              <SummaryTile key={c}
                    label={`${c}${leaves.has(c) ? " · leaves" : ""}`}
                    value={num(run.counts?.[c] ?? 0)}
                    tone={leaves.has(c) ? "warn" : c === "notable" || c === "proven" ? "ok" : undefined}
                    basis={CLASS_WORDS[c] ?? c}
                    href={`?cls=${encodeURIComponent(c)}`} />
            ))}
          </SummaryRow>
          {cls && (
            <p className="small" style={{ marginTop: 8 }}>
              Showing <b>{cls}</b>. <Link to="?">Show examples of every class</Link>
            </p>
          )}
        </Panel>
      )}

      {run && run.counts && !cls && (
        <Panel title="Examples" note="Up to five per class, with the reason the classifier gave.">
          <Table
            dense
            head={["Class", "Wallet", "Reason", ""]}
            rows={classes.flatMap((c) => (run.examples?.[c] ?? []).map((e) => [
              <Badge tone={leaves.has(c) ? "warn" : "muted"}>{c}</Badge>,
              <span className="stack"><WalletLink chain={e.chain} address={e.wallet} from="Cleanup" /><Chain chain={e.chain} /></span>,
              e.reason,
              e.dormant ? <Badge tone="ok" title="Dormant: never excluded or changed by cleanup">dormant · protected</Badge> : "",
            ]))}
            empty="The run recorded no examples."
          />
        </Panel>
      )}

      {run && cls && (
        <Panel title={`${cls} — ${num(list.data?.total ?? run.counts?.[cls] ?? null)} wallets`}
               note={CLASS_WORDS[cls]}
               actions={<Pager offset={offset} limit={PAGE} total={list.data?.total ?? null}
                               onOffset={setOffset} />}>
          {isRunning ? <p className="muted">The class lists come back when the preview finishes.</p> : (
            <Body live={list} rows={8} what="the class list">
              {(l) => (
                <Table
                  dense stickyFirst
                  head={["Wallet", "Reason", "Evidence", "Proposed", "Now", ""]}
                  rows={l.rows.map((r) => [
                    <span className="stack"><WalletLink chain={r.chain} address={r.wallet} from="Cleanup" /><Chain chain={r.chain} /></span>,
                    r.reason ?? <span className="muted">no reason stored</span>,
                    r.evidence_state ? r.evidence_state.toLowerCase().replace(/_/g, " ")
                      : <span className="muted">no record</span>,
                    r.proposed_flag
                      ? <Badge tone={r.proposed_flag === "EXCLUDED" ? "warn" : "ok"}>{r.proposed_flag.toLowerCase()}</Badge>
                      : <Badge tone="ok" title="Dormant wallets are never changed by cleanup">unchanged · dormant</Badge>,
                    <span title={r.flag_changed_at ? `set ${stamp(r.flag_changed_at)} by ${r.flag_changed_by ?? "unknown"}` : undefined}>
                      {(r.ranking_flag ?? "ACTIVE").toLowerCase()}
                    </span>,
                    r.operator_id ? <Link to={`/admin/operators?view=${encodeURIComponent(r.operator_id)}`}>group</Link> : "",
                  ])}
                  empty="No wallet in this class in this run."
                />
              )}
            </Body>
          )}
        </Panel>
      )}

      <Panel title="Apply"
             note="Changes only the ACTIVE / EXCLUDED ranking flag of the newest preview.">
        {msg && <p className={msg.tone === "ok" ? "ok" : "bad"}>{msg.text}</p>}
        {!confirming ? (
          <button className="danger" disabled={!!applyWhy || !!busy}
                  title={applyWhy ?? undefined}
                  onClick={() => setConfirming(true)}>
            Review apply…
          </button>
        ) : run && (
          <div className="gap-note warn" role="alertdialog" aria-label="Confirm apply">
            <b>Apply run #{run.id}?</b>
            <ul>
              <li><b>{num(ch.to_exclude ?? 0)}</b> wallets leave the rankings (classes {[...leaves].join(", ")}).</li>
              <li><b>{num(ch.to_activate ?? 0)}</b> wallets return to them.</li>
              <li>{num(ch.unchanged ?? 0)} stay as they are; {num(ch.dormant_protected ?? 0)} dormant
                {ch.dormant_protected === 1 ? " wallet is" : " wallets are"} not touched.</li>
              <li>No wallet, trade or observation is deleted.</li>
            </ul>
            <span className="confirm">
              <button className="danger" disabled={!!busy} onClick={() => apply(run.id)}>
                {busy === "apply" ? "Applying…" : `Yes, apply — ${num(ch.to_exclude ?? 0)} leave the rankings`}
              </button>
              <button onClick={() => setConfirming(false)} disabled={!!busy}>Cancel</button>
            </span>
          </div>
        )}
        {applyWhy && !confirming && <p className="muted small">{applyWhy}</p>}
        <p className="small" style={{ marginTop: 10 }}>
          {applied ? (
            <>Last applied: run #{applied.id} by <b>{applied.applied_by ?? "unknown"}</b>,{" "}
              {applied.applied_at ? `${stamp(applied.applied_at)} (${ago(applied.applied_at)} ago)` : "time not recorded"}
              {applied.applied ? ` — ${num(applied.applied.excluded ?? 0)} excluded, ${num(applied.applied.activated ?? 0)} returned.` : "."}</>
          ) : (
            <span className="muted">No cleanup has ever been applied, so no wallet has been left out of the rankings by one.</span>
          )}
        </p>
        <p className="muted small">
          Which source found the wallets that proved out is on{" "}
          <Link to="/admin/discovery-effectiveness">Discovery effectiveness</Link>, from this
          classification.
        </p>
      </Panel>
    </>
  );
}
