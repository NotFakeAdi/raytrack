// Where a wallet can stand, left to right, with how many stand there.
//
// Part 28. The registry's statuses are a workflow, but each page showed one
// status at a time, so nobody could see the pipeline a wallet moves along --
// or that "watcher" and "tracked" are different stages with different stores
// behind them. APPROVED is the registry's REVIEWED: a person looked and kept it.

import { Link } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import { num } from "../lib/ui";

interface Counts {
  status: Record<string, number>;
  watchers: number;
  tracked: number | null;
}

const STAGES: { key: string; label: string; to: string; what: string }[] = [
  { key: "OBSERVED", label: "Observed", to: "/admin/wallets",
    what: "seen on an alert or a scan; nothing decided" },
  { key: "CANDIDATE", label: "Candidate", to: "/admin/candidates",
    what: "suggested by the evidence, waiting for a person" },
  { key: "REVIEWED", label: "Approved", to: "/admin/wallets?status=REVIEWED",
    what: "a person looked and kept it" },
  { key: "WATCHER", label: "Watcher", to: "/admin/watchers",
    what: "checked on a schedule for new activity" },
  { key: "TRACKED", label: "Tracked", to: "/admin/wallets",
    what: "followed by the Telegram bot; its buys alert the rooms" },
];

export default function Lifecycle({ here }: { here: string }) {
  const live = useLive<Counts>("/intel/counts", { interval: REFRESH.slow });
  const c = live.data;
  const value = (k: string) =>
    // A status nobody holds is absent from the counts: a real zero once they
    // have loaded. The dash is kept for "not loaded" and an unreadable store.
    !c ? undefined
      : k === "TRACKED" ? c.tracked
        : k === "WATCHER" ? c.watchers
          : (c.status?.[k] ?? 0);
  return (
    <nav className="lifecycle" aria-label="Wallet lifecycle">
      {STAGES.map((s, i) => (
        <span key={s.key} className="lifecycle-step-wrap">
          {i > 0 && <span className="lifecycle-arrow" aria-hidden>→</span>}
          <Link to={s.to} title={s.what}
                className={s.key === here ? "lifecycle-step on" : "lifecycle-step"}>
            <b>{value(s.key) == null ? "—" : num(value(s.key) as number)}</b>
            <span>{s.label}</span>
          </Link>
        </span>
      ))}
      {c && (
        <span className="lifecycle-aside muted small">
          set aside: {num(c.status?.IGNORED ?? 0)} ignored · {num(c.status?.SNOOZED ?? 0)} snoozed
        </span>
      )}
    </nav>
  );
}
