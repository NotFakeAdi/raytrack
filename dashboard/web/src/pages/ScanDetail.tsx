// One room's scans of one token, and what changed between the last two.
//
// Recomputed from the two STORED snapshots rather than by re-scanning: the
// page has to show what the room was actually told, and a fresh scan would
// both cost the API budget and answer a different question.

import { Link, useSearchParams } from "react-router-dom";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Badge, Body, Chain, Freshly, Panel, Table, WalletLink, ago, num, stamp, usd,
} from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { EmptyBlock, InsufficientBlock } from "../components/StateBlock";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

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
  /** 0 when the read ANSWERED with no stored scan: a finding, not a refusal. */
  stored?: number;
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

  // The header stands outside the read (the 2026-10-14 UX brief): the page
  // says what it is while the read loads or fails, and the subject -- the
  // chain, the token and the room -- is its line, not a second title.
  const head = (
    <PageHeader
      title="Scan history"
      purpose={token
        ? <><Chain chain={chain} /> <code>{token}</code> · chat {chat}</>
        : null}
      // No scan open: no subject, so no purpose -- and an (i) alone on its
      // own line under the title (the review, L8). The block below says it.
      note={token
        ? "Recomputed from the two STORED snapshots, never by re-scanning: this shows what the room was actually told."
        : undefined}
      meta={token
        ? <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                   cause={live.cause} />
        : undefined}
    />
  );

  if (!token)
    return (
      <>
        {head}
        <EmptyBlock title="No scan is open."
                    why="Open a scan from the scan log to see what changed between that room's last two reads of a token."
                    action={<Link className="button-link" to="/admin/scans">Scan History</Link>} />
      </>
    );

  // ok:false with `stored: 0` is the route's finding that nothing is stored
  // ("this chat has not scanned that token") -- an empty answer, said with
  // what was looked at. `Body` draws every ok:false as a refusal to read,
  // so this one is answered before it. Any other ok:false -- a reason
  // included: a snapshot read that FAILED sent the same "has not scanned"
  // reason until the route told the two apart (the brief's review, L8) --
  // is the read failing, which `Body` says as the server's refusal.
  const none = live.data && live.data.ok === false && live.data.stored === 0
    ? live.data.reason ?? "nothing is stored" : null;

  return (
    <>
    {head}
    {none ? (
      <EmptyBlock title="No stored scan to compare."
                  checked="this room's stored scans of the token"
                  why={`The server said: ${none}.`}
                  at={live.updatedAt}
                  action={<Link className="button-link" to="/admin/scans">Scan History</Link>} />
    ) : (
    <Body live={live} what="this room's scans of the token">
      {(d) => {
        const m = d.diff?.market ?? {};
        return (
          <>
            {/* THE KPI ROW (the redesign, 2026-10-15): four figures, each
                with its basis -- liquidity rides the market cap, the scanned
                count rides the notable figure. */}
            <SummaryRow label="The latest scan" min={150}>
              {/* The age is the figure, the full stamp its basis: the stamp
                  wrapped to three lines at a tile's figure size. */}
              <SummaryTile label="Latest scan"
                           value={d.latest?.ts ? `${ago(d.latest.ts)} ago` : null}
                           basis={d.latest?.ts ? stamp(d.latest.ts) : undefined} />
              <SummaryTile label="Market cap" value={usd(d.latest?.mcap_usd)}
                           delta={{ change: m.mcap_pct,
                                    format: (n) => `${n}%`,
                                    vs: "since the previous scan" }}
                           basis={d.latest?.liquidity_usd != null
                             ? `${usd(d.latest.liquidity_usd)} liquidity` : undefined} />
              <SummaryTile label="Holders" value={num(d.latest?.holder_count)} />
              <SummaryTile label="Notable" value={num(d.latest?.notable)}
                           basis={`of ${num(d.latest?.scanned)} scanned`} />
            </SummaryRow>

            {/* MAIN + SIDE (the redesign): what changed and who is notable
                are the working area; the stored scans are the timeline. */}
            <div className="page-grid with-side sys-grid">
              <div>
                <Panel
                  title="Changes since the previous scan"
                  note={d.diff?.note}
                >
                  {!d.diff?.available ? (
                    // "First scan" and "nothing changed" are different sentences:
                    // the first is not enough to compare (no conclusion), the
                    // second a read of both scans that found nothing.
                    <InsufficientBlock title="Nothing to compare yet"
                                       missing={["a comparable earlier scan"]}
                                       have={d.diff?.reason} />
                  ) : !(d.diff.changes ?? []).length ? (
                    <EmptyBlock title="No wallet moved enough to report between these two scans."
                                checked="every holder in both stored scans" />
                  ) : (
                    <Table
                      variant="cards"
                      head={["Change", "Wallet", "Detail"]}
                      rows={d.diff.changes.map((c) => {
                        const [word, tone] = KINDS[c.kind] ?? [c.kind, "muted"];
                        return [
                          <Badge tone={tone}>{word}</Badge>,
                          <WalletLink chain={chain} address={c.owner} />,
                          describe(c),
                        ];
                      })}
                    />
                  )}
                </Panel>

                <Panel title="Notable wallets in the latest scan">
                  <Table
                    variant="cards"
                    head={["Wallet", "Position", "Labels"]}
                    align={[, "right"]}
                    rows={(d.latest?.holders ?? [])
                      .filter((h) => h.notable)
                      .slice(0, 25)
                      .map((h) => [
                        <WalletLink chain={chain} address={h.owner} />,
                        usd(h.usd),
                        (h.labels ?? []).map((l) => (
                          <Badge key={l} tone="info">{l}</Badge>
                        )),
                      ])}
                    empty="No notable wallet in this scan."
                  />
                </Panel>
              </div>
              <aside>
                <section className="card">
                  <div className="card-head">
                    <h2 className="card-title">Every stored scan</h2>
                    <span className="ph-count"><b>{num(d.history?.length)}</b> kept</span>
                  </div>
                  <p className="muted small sd-note">Bounded history: the oldest are dropped as new ones arrive.</p>
                  {(d.history ?? []).length ? (
                    <ol className="sd-timeline">
                      {(d.history ?? []).map((h) => (
                        <li key={h.id}>
                          <span className="sd-when">{stamp(h.ts)}</span>
                          <span className="sd-figs">
                            <span>{usd(h.mcap_usd)} <i>cap</i></span>
                            <span>{usd(h.liquidity_usd)} <i>liquidity</i></span>
                            <span>{num(h.notable)} <i>notable</i></span>
                          </span>
                        </li>
                      ))}
                    </ol>
                  ) : <p className="empty">No scan history.</p>}
                </section>
              </aside>
            </div>
          </>
        );
      }}
    </Body>
    )}
    </>
  );
}
