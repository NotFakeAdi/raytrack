// The review queue: wallets the system suggests, with the evidence on each.
//
// §21, and the sentence that shapes the whole page: **the system recommends
// and a person approves.** Nothing here promotes anything by itself, and the
// page is built so that is obvious rather than merely true — every row shows
// what it was judged on, the thresholds it was judged against, and (when it
// did not clear them) exactly which one it failed.
//
// A queue that only shows what passed is a queue nobody can disagree with, so
// the toggle for "everything considered" is one click away and the blockers
// travel with each row.

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, api, download } from "../lib/api";
import { setStatus, type Status } from "../lib/intel";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import { ExportMenu } from "../components/WalletActions";
import { useUrlState } from "../lib/urlstate";
import { DataTable, ScoreChip, type Column } from "../components/DataTable";
import { Segmented } from "../components/Segmented";
import { StatusControl } from "../components/WalletActions";
import Lifecycle from "../components/Lifecycle";
import { useLive } from "../lib/refresh";
import { TrackWalletModal } from "../components/TrackWalletModal";
import type { TrackBody, TrackResult } from "../lib/tracked";
import { toast } from "../lib/toast";
import {
  Badge, Body, Chain, Freshly, NoteTip, Panel, WalletLink, ago, num, short, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";

// ------------------------------------------------- the candidate inbox --
//
// `wallet_candidates`: wallets the winner excavation and Discovery proposed.
// Triaged HERE and never in Telegram (.396) -- the bot posted a card per
// pending candidate and the home group read it as spam. Track puts it in the
// owner's tracked wallets in the home room; Reject takes it out of the inbox.

interface InboxRow {
  id: number;
  chain: string;
  address: string;
  status: string;
  trigger_token: string | null;
  winners: { token: string; symbol: string | null; rank: number | null;
             milestone: string | null }[];
  hits: number;
  evidence: string | null;
  trader_quality: string | null;
  realised_usd: number | null;
  history_complete: boolean;
  created_at: number | null;
  decided_why: string | null;
}

const INBOX_VIEWS: [string, string][] = [
  ["qualified", "Qualified"], ["tracked", "Tracked"], ["rejected", "Rejected"],
];
const EVIDENCE = ["NEW", "INSUFFICIENT", "EARLY_EVIDENCE", "MEASURED",
                  "CONSISTENT", "PROVEN", "NOTABLE", "EXCEPTIONAL"];
const MEASURED = EVIDENCE.indexOf("MEASURED");

function InboxActions({ row, onDone }: { row: InboxRow; onDone: () => void }) {
  const [state, setState] = useState<"idle" | "busy" | "done" | "fail">("idle");
  const [msg, setMsg] = useState("");
  // '+ Track' opens the Track modal (owner section 39): nickname, alerts,
  // bars and room, posted to the candidate route, which tracks through the
  // ONE tracking service and then promotes the candidate.
  const [modal, setModal] = useState(false);
  const [tracked, setTracked] = useState(false);
  if (row.status !== "qualified") {
    return <span className="muted small">{row.decided_why ?? row.status}</span>;
  }
  // Two literal routes, not `/${verb}`: the dashboard QA audit reads each
  // page's API calls and checks every one against a mounted route.
  const reject = async () => {
    setState("busy");
    try {
      await api.post(`/candidates/${encodeURIComponent(row.address)}/reject`, {});
      setState("done");
      setMsg("rejected");
      // The reload below takes this row (and its inline word) away, so the
      // result is also said where it stays on screen.
      toast.ok(`Rejected ${short(row.address, 4, 4)}`);
      onDone();
    } catch (e) {
      setState("fail");
      const why = e instanceof ApiError ? e.message : String(e);
      setMsg(why);
      toast.err(`Reject ${short(row.address, 4, 4)}: ${why}`);
    }
  };
  const trackWith = (body: TrackBody) =>
    api.post<TrackResult>(`/candidates/${encodeURIComponent(row.address)}/track`, body);
  return (
    <>
      <button className="primary" disabled={state === "busy" || state === "done"}
              title="Track it: nickname, alerts and room, in the owner's tracked wallets. Sends no Telegram message."
              aria-haspopup="dialog"
              onClick={() => setModal(true)}>+ Track</button>
      {modal && (
        <TrackWalletModal chain={row.chain} address={row.address}
                          title="Track candidate" submit={trackWith}
                          onTracked={() => {
                            setTracked(true);
                            setState("done");
                            setMsg("tracked");
                          }}
                          onClose={() => {
                            setModal(false);
                            // Reloaded on CLOSE, not on success: the reload
                            // moves the row to Tracked and would take the
                            // modal -- and what it said -- with it.
                            if (tracked) onDone();
                          }} />
      )}
      <button className="danger" disabled={state === "busy" || state === "done"}
              title="Take it out of the inbox. Forgotten after 14 days."
              onClick={() => void reject()}>Reject</button>
      {state === "busy" && <span className="action busy">…</span>}
      {state === "done" && <span className="action done">{msg}</span>}
      {state === "fail" && <span className="action failed">{msg.slice(0, 48)}</span>}
    </>
  );
}

function CandidateInbox() {
  const [view, setView] = useUrlState<string>(
    "inbox", "qualified", INBOX_VIEWS.map((v) => v[0]));
  const live = useLive<{ rows: InboxRow[]; counts: Record<string, number> }>(
    `/candidates?status=${view}`, { interval: 90 });
  const counts = live.data?.counts ?? {};
  const columns: Column<InboxRow>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => <WalletLink chain={r.chain} address={r.address} from="candidates" /> },
    { key: "trigger", label: "Trigger token",
      hint: "the winners it was early in, with its buyer rank in each",
      cell: (r) => r.winners.length
        ? r.winners.slice(0, 3).map((w) =>
            `${w.symbol || short(w.token, 4, 3)} #${w.rank ?? "?"}`).join(" · ")
        : (r.trigger_token ? short(r.trigger_token, 4, 3) : "—") },
    { key: "hits", label: "Hits", align: "right", sort: (r) => r.hits,
      hint: "distinct winners it was early in",
      cell: (r) => num(r.hits) },
    { key: "evidence", label: "Evidence",
      sort: (r) => (r.evidence ? EVIDENCE.indexOf(r.evidence) : -1),
      hint: "the quality engine's stored verdict on its whole record",
      cell: (r) => r.evidence
        ? <Badge tone={EVIDENCE.indexOf(r.evidence) >= MEASURED ? "ok" : "muted"}>
            {r.evidence.replace("_", " ").toLowerCase()}</Badge>
        : <span className="muted">not read yet</span> },
    { key: "pnl", label: "Realised", align: "right",
      sort: (r) => r.realised_usd,
      hint: "realised P&L; verified only on a complete history",
      cell: (r) => usd(r.realised_usd) },
    { key: "found", label: "Found", sort: (r) => r.created_at,
      cell: (r) => (r.created_at ? `${ago(r.created_at)} ago` : "—") },
    { key: "actions", label: "",
      cell: (r) => <InboxActions row={r} onDone={live.reload} /> },
  ];
  return (
    <Panel title="Qualified candidates"
           note="wallets early in winners — triaged here, never sent to Telegram"
           live={{ state: live.state, updatedAt: live.updatedAt, error: live.error,
                   cause: live.cause }}
           actions={
             // Section 57: the inbox view on screen, every row of it (not
             // the 200 the panel reads), with the verdicts beside each.
             <ExportMenu label="Export" run={(fmt) => download(
               `/candidates/export?fmt=${fmt}&view=${view}`)} />
           }>
      <div className="filter-row">
        <Segmented label="Inbox" value={view} onChange={setView}
                   options={INBOX_VIEWS.map(([v, l]) =>
                     [v, `${l} ${counts[v] ?? "—"}`] as [string, string])} />
      </div>
      {/* Through Body (the 2026-10-14 UX brief): a failed read was an
          empty table saying "No candidate is waiting" -- a failed lookup
          printed as a finding. Now it is the failure block with a Retry,
          and the skeleton until the first answer. */}
      <Body live={live} rows={4} what="the candidate inbox">
        {(d) => (
          <DataTable rows={d.rows ?? []} columns={columns} dense pageSize={25}
                     tableId="candidate-inbox"
                     rowKey={(r) => `${r.chain}:${r.address}`}
                     initialSort={{ key: "hits", dir: "desc" }}
                     empty={view === "qualified"
                       ? "No candidate is waiting. They arrive when a wallet is early in a winner and in at least one other."
                       : `No ${view} candidate.`} />
        )}
      </Body>
    </Panel>
  );
}

interface Candidate {
  chain: string;
  address: string;
  discovery_value: number | null;
  discovery_count: number | null;
  unique_tokens: number | null;
  best_signal: number | null;
  avg_signal: number | null;
  worth_usd: number | null;
  last_observed_ts: number | null;
  status: string;
  recommend: {
    recommended: boolean;
    confidence: string;
    evidence: string[];
    blockers: string[];
    missing: string[];
    thresholds: Record<string, number>;
  };
  score_detail: { reason?: string; missing?: string[] } | null;
}

// Part 19. OBSERVED → SUGGESTED → CANDIDATE → APPROVED → WATCHER → TRACKED,
// with the two ways out. Each tab's number is its own list counted by the
// same rule on the server, so the counter and the cards can never disagree.
/** Rows one tab shows. The tab's count is the whole stage, so a longer stage
 *  says how much of it is on screen rather than silently stopping here. */
const SHOWN = 60;
const TABS: [string, string, string][] = [
  ["all", "All", "every scored wallet not yet triaged, cleared the bar or not"],
  ["suggested", "Suggested", "the evidence clears the bar; nobody has decided yet"],
  ["candidate", "Candidate", "a person marked it for review"],
  ["approved", "Approved", "a person reviewed it and kept it"],
  ["watcher", "Watcher", "approved for recurring checks"],
  ["tracked", "Tracked", "streamed live through the bot's webhook (Solana only)"],
  ["ignored", "Ignored", "a person set it aside"],
  ["snoozed", "Snoozed", "set aside for now"],
];

// One step along the lifecycle, named for where it goes. The full set of
// moves (with a reason box) is still beside it; this is the one a reviewer
// makes most, as a single obvious button.
const NEXT: Record<string, Status> = {
  OBSERVED: "CANDIDATE", INTERESTING: "CANDIDATE", CANDIDATE: "REVIEWED",
  REVIEWED: "WATCHER",
};
const NEXT_WORD: Record<string, string> = {
  CANDIDATE: "Promote to candidate", REVIEWED: "Approve", WATCHER: "Make watcher",
};

function Promote({ chain, address, status, onDone }: {
  chain: string; address: string; status: string; onDone: () => void;
}) {
  const [state, setState] = useState<"idle" | "busy" | "fail">("idle");
  const [msg, setMsg] = useState("");
  const to = NEXT[status];
  if (!to) return null;
  return (
    <>
      <button className="primary" disabled={state === "busy"}
              title={`Move this wallet to ${to.toLowerCase()}. Stored with who and when.`}
              onClick={async () => {
                setState("busy");
                try {
                  await setStatus(chain, address, { status: to, reason: "promoted from the review queue" });
                  setState("idle");
                  onDone();
                } catch (e) {
                  setState("fail");
                  setMsg(e instanceof ApiError ? e.message : String(e));
                }
              }}>
        {state === "busy" ? "…" : NEXT_WORD[to]}
      </button>
      {state === "fail" && <span className="action failed">{msg.slice(0, 48)}</span>}
    </>
  );
}

export default function Candidates() {
  const [tab, setTab] = useUrlState<string>("tab", "suggested", TABS.map((t) => t[0]));
  const [chain] = useUrlState<string>("chain", "");
  const [, peek] = usePeek();
  const live = useLive<{ rows: Candidate[]; counts: Record<string, number> }>(
    `/intel/candidates?limit=${SHOWN}&tab=${tab}${chain ? `&chain=${chain}` : ""}`,
    { interval: 90, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  const nav = useNavigate();
  const counts = live.data?.counts;
  const all = tab === "all";
  // READ OFF ANY ROW THAT HAS THEM, and the page says what the bar is
  // when there is none -- rather than off `rows[0]`, which means the bar
  // explaining what it takes to be recommended vanished at exactly the
  // moment somebody is asking why nothing is: an empty queue.
  const th = (live.data?.rows ?? [])
    .map((r) => r.recommend?.thresholds)
    .find(Boolean);

  return (
    <>
      {/* The shared header (the 2026-10-14 UX brief): ONE line of
          purpose and NO live pill, as on Freshies, Whales and Worth
          watching: each of the page's two lists carries its own beside
          it. The lifecycle list's pill sat here (the adopt review,
          2026-10-15) and read as the page's -- "no rows yet" over the
          inbox's two rows and its own "live" pill. */}
      <PageHeader
        title="Candidates"
        purpose="Recommended, never promoted: the system suggests and you approve."
      />

      <CandidateInbox />

      {/* The path only: the stage tabs below carry every count. */}
      <Lifecycle bare here={tab === "suggested" ? "SUGGESTED" : tab === "approved" ? "REVIEWED"
                       : tab === "watcher" ? "WATCHER" : tab === "tracked" ? "TRACKED" : "CANDIDATE"} />

      <div className="filters">
       <div className="filter-row">
        <div className="tabs" role="tablist" aria-label="Lifecycle stage">
          {TABS.map(([k, label, what]) => (
            <button key={k} className={tab === k ? "active" : ""} title={what}
                    onClick={() => setTab(k)}>
              {label} <span className="muted">{counts?.[k] != null ? counts[k] : "—"}</span>
            </button>
          ))}
        </div>
        <span className="tabs-note muted small">
          Tracked is the bot's own webhook list, not a registry stage.
        </span>
        {/* The bar, one hover away beside the stages it decides, rather than
            a line of parameters in the band. */}
        {th && (
          <NoteTip text={`Bar: discovery ≥ ${th.min_value} · ≥ ${th.min_observations} sightings · ` +
            `≥ ${th.min_tokens} tokens · automation ≤ ${th.max_bot}`} />
        )}
       </div>
       <div className="filter-row">
        {/* "quality": this lifecycle lists SCORED wallets, and scores are
            judged from stored trades on any chain a history read serves.
            (Not "top_traders": the Solana-only proposals are the inbox
            above, which has no chain control.) */}
        <ChainTabs feature="quality" />
        <span className="note">{TABS.find((t) => t[0] === tab)?.[2]}</span>
        {counts?.[tab] != null && live.data?.rows && counts[tab] > live.data.rows.length && (
          <span className="note warn">
            showing {live.data.rows.length} of {counts[tab]} — highest discovery value first
          </span>
        )}
        <span className="spacer" />
        {/* §11: this tab had no export at all. It takes the TAB and
            CHAIN on screen, so the file is the queue being looked at
            rather than every candidate ever surfaced. Beside the list it
            exports (the adopt pass, 2026-10-15): in the page header it sat
            over the inbox's own Export and read as the inbox's twice. */}
        <ExportMenu label="Export" run={(fmt) => download(
          `/intel/candidates/export?fmt=${fmt}&tab=${tab}`
          + (chain ? `&chain=${chain}` : ""))} />
        {/* This list's live pill, beside its own Export: the header has
            none (the inbox above carries its own). */}
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                 cause={live.cause} />
       </div>
      </div>

      {/* The empty block's conclusion, what was looked at, why, and the
          one next step (the 2026-10-14 UX brief) -- each on its own line:
          packed into "checked" they named a tab "All considered" that is
          labelled All (the adopt review, 2026-10-15). */}
      <Body
        live={live}
        what="the candidate list"
        empty={
          all
            ? "No wallet has been scored yet."
            : tab === "suggested"
              ? "Nothing is being suggested right now. Nothing is broken."
              : `No wallet is in this stage${chain ? ` on ${chain}` : ""}.`
        }
        checked={
          all
            ? "every wallet's discovery value"
            : tab === "suggested"
              ? "every scored wallet against the bar"
              : "this stage"
        }
        why={
          all
            ? "It needs three sightings and three graded outcomes, so the queue fills over days rather than minutes."
            : tab === "suggested"
              ? "No scored wallet clears the bar yet. All lists what was scored and why it did not clear it."
              : "A wallet only arrives here when a person moves it."
        }
        action={tab === "suggested"
          ? <button className="ghost tiny" onClick={() => setTab("all")}>Show All</button>
          : undefined}
      >
        {(d) => (
          <div className="cards">
            {d.rows.map((c) => (
              <section
                key={`${c.chain}:${c.address}`}
                className={c.recommend?.recommended ? "cand yes" : "cand"}
              >
                <header>
                  <WalletLink chain={c.chain} address={c.address} from="candidates" />
                  <Chain chain={c.chain} />
                  {/* On Tracked, "considered" would claim a discovery review
                      that most webhook wallets never had. */}
                  <Badge tone={c.recommend?.recommended ? "ok" : "muted"}>
                    {c.recommend?.recommended ? "suggested"
                      : tab === "tracked" ? "tracked" : "considered"}
                  </Badge>
                  <span className="spacer" />
                  <Badge tone="info">{c.status.toLowerCase()}</Badge>
                </header>

                <div className="cand-scores">
                  <span>
                    <em>Discovery</em>
                    <ScoreChip
                      value={c.discovery_value}
                      lines={[c.score_detail?.reason].filter(Boolean) as string[]}
                      cautions={c.score_detail?.missing}
                    />
                  </span>
                  <span>
                    <em>Confidence</em>
                    <b>{c.recommend?.confidence ?? "none"}</b>
                  </span>
                  <span>
                    <em>Signals</em>
                    <b>{num(c.discovery_count)}</b>
                  </span>
                  <span>
                    <em>Tokens</em>
                    <b>{num(c.unique_tokens)}</b>
                  </span>
                  <span>
                    <em>Best signal</em>
                    <ScoreChip value={c.best_signal} />
                  </span>
                  <span>
                    <em>Worth</em>
                    <b>{usd(c.worth_usd)}</b>
                  </span>
                  <span>
                    <em>Last seen</em>
                    <b>{c.last_observed_ts ? `${ago(c.last_observed_ts)} ago` : "—"}</b>
                  </span>
                </div>

                <div className="cand-why">
                  <div>
                    <h4>Evidence</h4>
                    <ul>
                      {(c.recommend?.evidence ?? []).map((e) => <li key={e}>{e}</li>)}
                      {!(c.recommend?.evidence ?? []).length && (
                        <li className="muted">nothing measurable yet</li>
                      )}
                    </ul>
                  </div>
                  <div>
                    <h4>{c.recommend?.recommended ? "Caveats" : "Why not yet"}</h4>
                    <ul className="blockers">
                      {(c.recommend?.blockers ?? []).map((b) => <li key={b}>{b}</li>)}
                      {(c.recommend?.missing ?? []).map((m) => (
                        <li key={m} className="muted">could not read: {m}</li>
                      ))}
                      {!(c.recommend?.blockers ?? []).length &&
                        !(c.recommend?.missing ?? []).length && (
                          <li className="muted">none</li>
                        )}
                    </ul>
                  </div>
                </div>

                <footer>
                  <Promote chain={c.chain} address={c.address} status={c.status}
                           onDone={live.reload} />
                  <button onClick={() => nav(
                    `/admin/wallets/${c.chain}/${c.address}?from=candidates`)}>
                    Open dossier
                  </button>
                  <button className="ghost" onClick={() => peek("wallet", c.chain, c.address)}>
                    Quick view
                  </button>
                  <StatusControl
                    chain={c.chain}
                    address={c.address}
                    current={c.status as never}
                    onDone={live.reload}
                  />
                </footer>
              </section>
            ))}
          </div>
        )}
      </Body>
    </>
  );
}
