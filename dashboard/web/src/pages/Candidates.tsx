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
import { ApiError, download } from "../lib/api";
import { setStatus, type Status } from "../lib/intel";
import ChainTabs from "../components/ChainTabs";
import { usePeek } from "../components/QuickView";
import { ExportMenu } from "../components/WalletActions";
import { useUrlState } from "../lib/urlstate";
import { ScoreChip } from "../components/DataTable";
import { StatusControl } from "../components/WalletActions";
import Lifecycle from "../components/Lifecycle";
import { useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, WalletLink, ago, num, usd,
} from "../lib/ui";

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
      <div className="page-head">
        <h1>Candidates</h1>
        <span className="sub">
          recommended, never promoted — the system suggests and you approve
        </span>
        <span className="spacer" />
        {/* §11: this tab had no export at all. It takes the TAB and
            CHAIN on screen, so the file is the queue being looked at
            rather than every candidate ever surfaced. */}
        <ExportMenu label="Export" run={(fmt) => download(
          `/intel/candidates/export?fmt=${fmt}&tab=${tab}`
          + (chain ? `&chain=${chain}` : ""))} />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Lifecycle here={tab === "suggested" ? "SUGGESTED" : tab === "approved" ? "REVIEWED"
                       : tab === "watcher" ? "WATCHER" : tab === "tracked" ? "TRACKED" : "CANDIDATE"}
                 suggested={counts?.suggested ?? null} />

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
       </div>
       <div className="filter-row">
        <ChainTabs />
        <span className="note">{TABS.find((t) => t[0] === tab)?.[2]}</span>
        {counts?.[tab] != null && live.data?.rows && counts[tab] > live.data.rows.length && (
          <span className="note warn">
            showing {live.data.rows.length} of {counts[tab]} — highest discovery value first
          </span>
        )}
        {th && (
          <span className="note">
            Bar: discovery ≥ {th.min_value} · ≥ {th.min_observations} sightings ·
            ≥ {th.min_tokens} tokens · automation ≤ {th.max_bot}
          </span>
        )}
       </div>
      </div>

      <Body
        live={live}
        empty={
          all
            ? "No wallet has been scored yet. Discovery value needs three sightings and three graded outcomes, so the queue fills over days rather than minutes."
            : tab === "suggested"
              ? "Nothing is being suggested right now. Nothing is broken — open All considered to see what was scored and why it did not clear the bar."
              : `No wallet is in this stage${chain ? ` on ${chain}` : ""}. A wallet only arrives here when a person moves it.`
        }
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
