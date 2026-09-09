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
    label: "Automation",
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
