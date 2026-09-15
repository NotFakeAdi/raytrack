// The rows of the comparison table, as data.
//
// Kept apart from the page because there are thirty of them and a component
// with thirty inline rows is a component nobody edits carefully. Each row says
// what it measures and how to render it; the page just walks the list.

import type { CompareRow } from "../pages/Compare";
import { ScoreChip } from "../components/DataTable";
import { WINDOWS } from "./intel";
import { num, pct, usd } from "./ui";

export interface Row {
  label: string;
  hint?: string;
  group?: boolean;
  cell: (r: CompareRow) => React.ReactNode;
}

const w = (r: CompareRow, win: string, key: string) =>
  r.windows?.[win]?.[key] ?? null;

function rate(v: number | null): React.ReactNode {
  return v == null ? <span className="muted">—</span> : `${v.toFixed(0)}%`;
}

export const COMPARE_ROWS: Row[] = [
  {
    label: "Evidence",
    hint: "How much record the rest of the column stands on.",
    group: true,
    cell: (r) => (
      <span>
        {num(r.observations)} sightings · {num(r.unique_tokens)} tokens
        <em className="muted small"> · {r.data_quality ?? "quality unknown"}</em>
      </span>
    ),
  },
  {
    label: "Wallet quality",
    hint: "How good a trader it looks like, from its own trades.",
    cell: (r) => <ScoreChip value={r.wallet_quality} />,
  },
  {
    label: "Entry",
    hint: "How early it tends to buy, from the latest discovery run that judged it.",
    cell: (r) => <ScoreChip value={r.early_entry} />,
  },
  {
    label: "Exits",
    hint: "Median share of a move it actually realised, over closed positions with a recorded cost.",
    cell: (r) =>
      r.exits?.median_capture == null
        ? <span className="muted">not measured</span>
        : <span>{r.exits.median_capture.toFixed(0)}%<em className="muted small"> over {num(r.exits.measured)}</em></span>,
  },
  {
    label: "Consistency",
    hint: "How widely results are spread across tokens rather than one lucky contract.",
    cell: (r) => r.consistency == null
      ? <span className="muted">not scored</span> : `${r.consistency}%`,
  },
  {
    label: "Discovery value",
    hint: "How much this wallet has been worth to us — not how good a trader it is.",
    group: true,
    cell: (r) => <ScoreChip value={r.discovery_value} />,
  },
  {
    label: "Trust",
    hint: "How much the rest of this column should be believed.",
    cell: (r) => <ScoreChip value={r.trust?.score} band={r.trust?.band} />,
  },
  {
    label: "Automation risk",
    hint: "High is not bad. It means the buy says less about anyone's conviction.",
    cell: (r) => <ScoreChip value={r.bot_score} good={101} poor={-1} />,
  },
  {
    label: "Wallet worth",
    cell: (r) => (
      <span title={r.worth_kind ?? "no basis recorded"}>{usd(r.worth_usd)}</span>
    ),
  },
  {
    label: "Data quality",
    cell: (r) => r.data_quality ?? <span className="muted">unknown</span>,
  },

  // Per-window blocks. Generated rather than typed out five times, so a new
  // window appears in every block at once.
  ...WINDOWS.flatMap((win): Row[] => [
    {
      label: `${win.toUpperCase()} · signals`,
      group: true,
      cell: (r) => (
        <span>
          {num(w(r, win, "signals"))}
          <em className="muted small"> / {num(w(r, win, "graded"))} graded</em>
        </span>
      ),
    },
    {
      label: `${win.toUpperCase()} · win rate`,
      hint: "Over measured outcomes only. A pending horizon is not a loss.",
      cell: (r) => rate(w(r, win, "win_rate")),
    },
    {
      label: `${win.toUpperCase()} · median outcome`,
      cell: (r) => pct(w(r, win, "median_roi")),
    },
    {
      label: `${win.toUpperCase()} · peak`,
      cell: (r) => pct(w(r, win, "peak_roi")),
    },
    {
      label: `${win.toUpperCase()} · 2x / 5x / 10x`,
      cell: (r) => (
        <span>
          {rate(w(r, win, "x2_rate"))} · {rate(w(r, win, "x5_rate"))} ·{" "}
          {rate(w(r, win, "x10_rate"))}
        </span>
      ),
    },
    {
      label: `${win.toUpperCase()} · drawdown`,
      cell: (r) => pct(w(r, win, "max_drawdown")),
    },
    {
      label: `${win.toUpperCase()} · realised`,
      cell: (r) => {
        const v = w(r, win, "realised_usd");
        return (
          <span className={v == null ? "" : v >= 0 ? "ok" : "bad"}>{usd(v)}</span>
        );
      },
    },
  ]),
];
