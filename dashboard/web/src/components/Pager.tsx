// "1–50 of 10,042", with first / previous / next / last.
//
// Part 8. "Page 1 / 201" hides the one number an operator reads a list for --
// how many match -- and a pager without First and Last makes the end of a
// long list a forty-click walk. The offset lives in the URL (the caller's
// useUrlNumber), so Back and a copied link land on the same slice.

import { num } from "../lib/ui";

export default function Pager({
  offset,
  limit,
  total,
  onOffset,
}: {
  offset: number;
  limit: number;
  /** null when the endpoint could not count: shown as "more", never as 0. */
  total: number | null | undefined;
  onOffset: (o: number) => void;
}) {
  const known = typeof total === "number";
  const t = known ? (total as number) : 0;
  if (known && t <= limit && offset === 0) {
    return <span className="pager-text">{num(t)} {t === 1 ? "row" : "rows"}</span>;
  }
  const last = known ? Math.max(0, Math.floor((t - 1) / limit) * limit) : null;
  const from = known && t === 0 ? 0 : offset + 1;
  const to = known ? Math.min(offset + limit, t) : offset + limit;
  return (
    <span className="pager">
      <button disabled={offset === 0} onClick={() => onOffset(0)} title="First page">«</button>
      <button disabled={offset === 0} onClick={() => onOffset(Math.max(0, offset - limit))}
              title="Previous page">‹</button>
      <span className="pager-text">
        {num(from)}–{num(to)} of {known ? num(t) : "more"}
      </span>
      <button disabled={known && offset + limit >= t}
              onClick={() => onOffset(offset + limit)} title="Next page">›</button>
      <button disabled={!known || offset >= (last ?? 0)}
              onClick={() => last !== null && onOffset(last)} title="Last page">»</button>
    </span>
  );
}
