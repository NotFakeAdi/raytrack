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

export default function Candidates() {
  const [all, setAll] = useState(false);
  const live = useLive<{ rows: Candidate[] }>(
    `/intel/candidates?limit=60&all=${all ? 1 : 0}`,
    { interval: 90, isEmpty: (d) => !(d as { rows: unknown[] }).rows?.length },
  );
  const nav = useNavigate();
  const th = live.data?.rows?.[0]?.recommend?.thresholds;

  return (
    <>
      <div className="page-head">
        <h1>Candidates</h1>
        <span className="sub">
          recommended, never promoted — the system suggests and you approve
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <Lifecycle here="CANDIDATE" />

      <div className="filters">
        <label className="check">
          <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
          Show everything considered, including what did not clear the bar
        </label>
        {th && (
          <span className="note">
            Bar: discovery ≥ {th.min_value} · ≥ {th.min_observations} sightings ·
            ≥ {th.min_tokens} tokens · automation ≤ {th.max_bot}
          </span>
        )}
      </div>

      <Body
        live={live}
        empty={
          all
            ? "No wallet has been scored yet. Discovery value needs three sightings and three graded outcomes, so the queue fills over days rather than minutes."
            : "Nothing is being suggested right now. Tick the box above to see what was considered and why it did not clear the bar."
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
                  <WalletLink chain={c.chain} address={c.address} />
                  <Chain chain={c.chain} />
                  <Badge tone={c.recommend?.recommended ? "ok" : "muted"}>
                    {c.recommend?.recommended ? "suggested" : "considered"}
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
                  <button onClick={() => nav(`/admin/wallets/${c.chain}/${c.address}`)}>
                    Open dossier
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
