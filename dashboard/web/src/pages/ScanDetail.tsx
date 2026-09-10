// One room's scans of one token, and what changed between the last two.
//
// Recomputed from the two STORED snapshots rather than by re-scanning: the
// page has to show what the room was actually told, and a fresh scan would
// both cost the API budget and answer a different question.

import { Link, useSearchParams } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, Stat, Table, num, short, stamp, usd,
} from "../lib/ui";

interface Change {
  kind: string; owner: string; usd?: number | null; was?: number | null;
  pct?: number | null; labels?: string[]; worth?: number | null;
  score?: string; now?: number; trades?: number;
}
interface Snap {
  id: number; ts: number; mcap_usd: number | null; liquidity_usd: number | null;
  volume24h_usd: number | null; holder_count: number | null;
  scanned: number | null; notable: number | null;
  holders?: { owner: string; usd: number | null; notable: boolean;
              labels: string[] }[];
}
interface D {
  ok: boolean; reason?: string;
  latest: Snap; previous: Snap | null;
  diff: { available: boolean; reason?: string; changes: Change[];
          counts: Record<string, number>; gap_seconds?: number;
          market?: Record<string, number | null>; note?: string };
  history: Snap[];
}

// The colour and word for each change kind. One table, so a kind the backend
// adds cannot render as a bare slug.
const KINDS: Record<string, [string, "ok" | "warn" | "bad" | "info" | "muted"]> = {
  new: ["New", "ok"],
  gone: ["Gone", "bad"],
  upsized: ["Upsized", "ok"],
  reduced: ["Reduced", "warn"],
  now_notable: ["Now notable", "info"],
  worth_up: ["Worth up", "info"],
  labelled: ["Newly tagged", "info"],
  score: ["Score moved", "info"],
  active: ["Started trading", "warn"],
};

function describe(c: Change): string {
  switch (c.kind) {
    case "gone":
      return `held ${usd(c.was ?? null)}, holds nothing now`;
    case "upsized":
    case "reduced":
      return `${usd(c.was ?? null)} → ${usd(c.usd ?? null)}` +
        (c.pct != null ? ` (${c.pct > 0 ? "+" : ""}${c.pct.toFixed(0)}%)` : "");
    case "worth_up":
      return `worth ${usd(c.was ?? null)} → ${usd(c.worth ?? null)}`;
    case "labelled":
      return `now ${(c.labels ?? []).join(", ")}`;
    case "score":
      return `${(c.score ?? "").replace(/_/g, " ")} ${c.was} → ${c.now}`;
    case "active":
      return `${c.was} → ${c.trades} trades`;
    default:
      return [usd(c.usd ?? null), (c.labels ?? []).join(", ")]
        .filter(Boolean).join(" · ");
  }
}

export default function ScanDetail() {
  const [params] = useSearchParams();
  const chat = params.get("chat_id") ?? "";
  const chain = params.get("chain") ?? "";
  const token = params.get("token") ?? "";
  const q = `chat_id=${encodeURIComponent(chat)}&chain=${chain}&token=${token}`;
  const live = useLive<D>(`/scans/detail?${q}`, { interval: REFRESH.fixed, skip: !token });

  if (!token)
    return (
      <p className="empty">
        Open a scan from the <Link to="/admin/scans">scan log</Link> to see what
        changed between that room's last two reads of a token.
      </p>
    );

  return (
    <Body live={live}>
      {(d) => {
        if (!d.ok) return <p className="empty">{d.reason}</p>;
        const m = d.diff?.market ?? {};
        return (
          <>
            <div className="detail-head">
              <div>
                <Link className="back" to="/admin/scans">← scans</Link>
                <h1>Scan history</h1>
                <div className="addr">
                  <Chain chain={chain} />
                  <code>{token}</code>
                  <span className="muted">chat {chat}</span>
                </div>
              </div>
              <span className="spacer" />
              <Freshly state={live.state} updatedAt={live.updatedAt}
                       error={live.error} />
            </div>

            <div className="stats" style={{ marginBottom: 12 }}>
              <Stat label="Latest scan" value={stamp(d.latest?.ts)} big />
              <Stat label="Market cap" value={usd(d.latest?.mcap_usd)}
                    hint={m.mcap_pct != null
                      ? `${m.mcap_pct > 0 ? "+" : ""}${m.mcap_pct}% since last`
                      : undefined} />
              <Stat label="Liquidity" value={usd(d.latest?.liquidity_usd)} />
              <Stat label="Holders" value={num(d.latest?.holder_count)} />
              <Stat label="Notable" value={num(d.latest?.notable)}
                    hint={`of ${num(d.latest?.scanned)} scanned`} />
              <Stat label="Scans stored" value={num(d.history?.length)} />
            </div>

            <Panel
              title="Changes since the previous scan"
              note={d.diff?.note}
            >
              {!d.diff?.available ? (
                // "First scan" and "nothing changed" are different sentences.
                <p className="empty">{d.diff?.reason}</p>
              ) : !(d.diff.changes ?? []).length ? (
                <p className="empty">
                  No wallet moved enough to report between these two scans.
                </p>
              ) : (
                <Table
                  head={["Change", "Wallet", "Detail"]}
                  rows={d.diff.changes.map((c) => {
                    const [word, tone] = KINDS[c.kind] ?? [c.kind, "muted"];
                    return [
                      <Badge tone={tone}>{word}</Badge>,
                      <Link className="entity mono"
                            to={`/admin/wallets/${chain}/${c.owner}`}>
                        {short(c.owner, 6, 4)}
                      </Link>,
                      describe(c),
                    ];
                  })}
                />
              )}
            </Panel>

            <div className="grid two">
              <Panel title="Notable wallets in the latest scan">
                <Table
                  dense
                  head={["Wallet", "Position", "Labels"]}
                  rows={(d.latest?.holders ?? [])
                    .filter((h) => h.notable)
                    .slice(0, 25)
                    .map((h) => [
                      <Link className="entity mono"
                            to={`/admin/wallets/${chain}/${h.owner}`}>
                        {short(h.owner, 6, 4)}
                      </Link>,
                      usd(h.usd),
                      (h.labels ?? []).map((l) => (
                        <Badge key={l} tone="info">{l}</Badge>
                      )),
                    ])}
                  empty="No notable wallet in this scan."
                />
              </Panel>

              <Panel title="Every stored scan"
                     note="Bounded history: the oldest are dropped as new ones arrive.">
                <Table
                  dense
                  head={["When", "Market cap", "Liquidity", "Notable"]}
                  rows={(d.history ?? []).map((h) => [
                    stamp(h.ts), usd(h.mcap_usd), usd(h.liquidity_usd),
                    num(h.notable),
                  ])}
                  empty="No scan history."
                />
              </Panel>
            </div>
          </>
        );
      }}
    </Body>
  );
}
