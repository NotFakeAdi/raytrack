// Where RayTrack found a wallet: the plays, scans, Discovery runs and alerts
// that surfaced it (services/found_from.py), newest first.
//
// Asked for beside the Top Traders table: "add Found from and list where
// this wallet was found, like if any specific play". Why a wallet was found
// is kept apart from whether it is good -- this cell says only where.
import { Link } from "react-router-dom";
import { short } from "../lib/ui";

export interface FoundEntry {
  kind: string;
  label: string;
  token?: string | null;
  symbol?: string | null;
  rank?: number | null;
  /** False: a top-traders rank from a walk that read PART of the token's
   *  history -- within what was read, never the token's (the Cali review). */
  walk_complete?: boolean | null;
  return_pct?: number | null;
  at?: number | null;
  times?: number | null;
}

const TONE: Record<string, string> = {
  top_traders: "ok", early_buyer: "ok", scan: "info", discovery: "info",
};

function phrase(e: FoundEntry): string {
  const tok = e.symbol || (e.token ? short(e.token, 4, 3) : "");
  let out = tok ? `${e.label} · ${tok}` : e.label;
  if (e.rank != null) out += ` #${e.rank}${e.walk_complete === false ? " (partial read)" : ""}`;
  if (e.return_pct != null) out += ` ${e.return_pct >= 0 ? "+" : ""}${e.return_pct.toFixed(0)}%`;
  return out;
}

/** Up to `show` entries as chips (a token chip opens the token), the rest
 *  counted, and every entry in the hover title. Nothing recorded is said
 *  as unknown, never as "nowhere". */
export function FoundFrom({ chain, entries, total, show = 2 }: {
  chain: string;
  entries?: FoundEntry[] | null;
  total?: number | null;
  show?: number;
}) {
  const list = entries ?? [];
  if (!list.length) return <span className="muted small">not recorded</span>;
  const more = Math.max(0, (total ?? list.length) - show);
  const all = list.map(phrase).join("\n") +
    ((total ?? 0) > list.length ? `\n…and ${(total ?? 0) - list.length} more` : "");
  return (
    <span className="found-from" title={all}>
      {list.slice(0, show).map((e, i) => (
        <span key={`${e.kind}-${e.token ?? i}`} className={`ff-chip ${TONE[e.kind] ?? ""}`}>
          <span className="ff-kind">{e.label}</span>
          {e.token && (
            <Link className="ff-tok" to={`/admin/tokens/${chain}/${e.token}`}
                  onClick={(ev) => ev.stopPropagation()}>
              {e.symbol || short(e.token, 4, 3)}
            </Link>
          )}
          {e.rank != null && (
            <span className="ff-rank"
                  title={e.walk_complete === false
                    ? "Ranked in a partial read of the token's history — not the token's own rank" : undefined}>
              #{e.rank}{e.walk_complete === false ? " · partial" : ""}
            </span>
          )}
          {e.return_pct != null && (
            <span className={e.return_pct >= 0 ? "ok" : "bad"}>
              {e.return_pct >= 0 ? "+" : ""}{e.return_pct.toFixed(0)}%
            </span>
          )}
        </span>
      ))}
      {more > 0 && <span className="ff-more">+{more}</span>}
    </span>
  );
}
