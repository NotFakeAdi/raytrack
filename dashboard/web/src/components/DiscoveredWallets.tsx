// Every wallet Discovery has found, once each (.172; traders since .399).
//
// The Wallets page's default view. The general inventory lists every wallet
// RayTrack ever glimpsed and most of its columns were dashes; these are the
// wallets the top-wallet rule kept, with what the scan read, why each one
// qualified, and what RayTrack has since learned of its trades.
//
// Since .399 a /scan or Discovery run also walks its token's top 30
// historical TRADERS, and those wallets are listed here too -- ONE row per
// wallet, with how it was found (holder, trader, or both) as a chip and a
// server-side filter, so the wallets stay in one place and are told apart
// rather than split into a second list.
//
// The 2026-10-09 brief: this is "All wallets", and every row says whether
// the wallet is GOOD (on the good-wallet roster, the Good wallets tab's
// rule), NOT GOOD (judged, and not on it) or NOT JUDGED YET -- always with
// why it is waiting, because "history not read yet" is not a bad record.
// Verdict and Type (the holder's scan-time group) filter on the SERVER, so
// the pager's total and the export are the filtered set's.
//
// The 2026-10-10 report ("no list of wallets which were found from
// /watchlist ca's which were put under /watch"): every wallet a /watch alert
// named is here too, `found_as` "watch" -- merged into the same row when a
// scan also found it ("holder+watch") -- with the watched tokens it was seen
// on, and a "from watches" chip.
//
// THE SOURCE / ROLE FILTER (the master prompt, 2026-10-14, section 6: "Do
// not make a separate Top Traders primary navigation category ... All
// Wallets must offer a visible source/role filter (holder / top trader /
// watch / tracked ...)"): Found as is holders / top traders / from watches
// -- how each wallet was found -- plus TRACKED, a role (the listed wallets
// somebody tracks now; the server reads it per page, `tracked_count` its
// chip). The Top traders tab left the Wallets strip for this filter.

import { Column, DataTable } from "./DataTable";
import Pager from "./Pager";
import { usePeek } from "./QuickView";
import { Segmented } from "./Segmented";
import { RosterWarnings, type RosterWarning } from "./RosterAction";
import { ExportMenu, WalletRowActions } from "./WalletActions";
import { VerdictChip } from "./WalletQuality";
import { download } from "../lib/api";
import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Chain, DataState, Panel, TokenLink, WalletLink, ago, num, price, stamp, usd } from "../lib/ui";
import { useUrlNumber, useUrlState } from "../lib/urlstate";

/** What the walk measured for the wallet ON the token it was found on. */
interface TraderSide {
  token: string; symbol: string | null; rank: number | null; run_id: number | null;
  realised_usd: number | null; return_pct: number | null; invested_usd: number | null;
  /** The rank's P&L said apart (the 2026-10-10 report): the open bag at the
   *  walk's price, and the total it ranked by. Absent/null on a play ranked
   *  by realised alone. */
  unrealised_usd?: number | null; total_usd?: number | null; pnl_basis?: string | null;
  /** No realised figure is "never sold" (sells 0) or UNKNOWN (it sold, no
   *  sale priced -- `realised_why`). Null on a play recorded before. */
  sells?: number | null; realised_why?: string | null;
  /** What the open bag was valued at, and when; or why it has no mark. */
  mark_usd?: number | null; mark_ts?: number | null;
  still_holding?: boolean | null; unrealised_why?: string | null;
  strong: boolean; found_at: number | null; tokens: number | null;
}

/** The trader's realised word when it has no figure: "unknown" when it
 *  sold (never "nothing" -- unknown is not zero), "nothing" when it never
 *  sold, "unpriced" when the play does not say (recorded before sells). */
function noRealised(t: TraderSide | null | undefined): { word: string; why?: string } {
  if ((t?.sells ?? 0) > 0) {
    return { word: "unknown", why: t?.realised_why ?? "it sold, but no sale could be priced against a known cost" };
  }
  if (t?.sells === 0) return { word: "nothing", why: "it has not sold" };
  return { word: "unpriced" };
}

/** The watched tokens a /watch alert named the wallet on, newest first. */
interface WatchSide {
  tokens: { token: string; symbol: string | null; alerts: number; last_ts: number | null }[];
  token_count: number; alerts: number; first_ts: number | null; last_ts: number | null;
}

interface Row {
  chain: string; wallet: string; run_id: number | null;
  found_on: { token: string; symbol: string | null };
  found_at: number; runs: number; categories: string[]; because: string | null;
  category?: string | null;
  /** Every way it was found, "+"-joined in the order holder, trader,
   *  watch (holder+trader since .399; watch since the 2026-10-10 report).
   *  Absent on an older server. */
  found_as?: string;
  holder_rank?: number | null;
  trader?: TraderSide | null;
  /** Present when a /watch alert named it. */
  watch?: WatchSide | null;
  worth_usd: number | null; position_usd: number | null; stable_usd: number | null;
  trades: number; last_trade_ts: number | null; realised_usd: number | null;
  open_positions: number | null; history: string; evidence: string | null;
  /** The roster's one rule on this wallet (the 2026-10-09 brief). Absent on
   *  a server that does not judge this list yet -- unknown, not "not good". */
  verdict_state?: "GOOD" | "NOT_GOOD" | "NOT_JUDGED" | null;
  /** Why a NOT_JUDGED wallet is waiting ("history not read yet", ...). */
  verdict_why?: string | null;
  /** Owner, 2026-10-11 (E): the one engine's words for the verdict --
   *  the roster's label and reason for GOOD, `wallet_roster.judge`'s for
   *  NOT_GOOD -- how much history backs it, and when RayTrack first and
   *  last observed the wallet. Absent on an older server. */
  verdict_label?: string | null;
  verdict_reason?: string | null;
  /** A GOOD member's stored warnings (`wallet_roster.warnings`): kept on
   *  Good wallets under the rule, or in a weak quarter. */
  verdict_warnings?: RosterWarning[] | null;
  evidence_state?: string | null;
  coverage_mode?: string | null;
  history_complete?: boolean | null;
  first_seen?: number | null;
  last_seen?: number | null;
  /** Every scan / Discovery run / walk that found it, with run ids (page
   *  slice only; null when the read failed -- unknown, never "nowhere"). */
  found_from?: { kind: string; label: string; token: string | null;
                 symbol: string | null; rank: number | null;
                 run_id: number | null; at: number | null }[] | null;
  found_from_text?: string | null;
  /** The holder's scan-time group (whales / rich / dormants / freshies);
   *  traders have no size category, so none. */
  group?: string | null;
}

type VerdictCounts = { good?: number; not_good?: number; not_judged?: number };

interface Page {
  rows: Row[]; total: number;
  counts?: { holder: number; trader: number; "holder+trader": number };
  /** Per way found, inclusive (a holder+watch wallet counts under each):
   *  the Found as chips' numbers. Absent on an older server. */
  found_counts?: { holder: number; trader: number; watch: number };
  /** The listed wallets somebody tracks (the Tracked chip's number); null
   *  when who is tracked could not be read -- unknown, never 0. Absent on an
   *  older server. */
  tracked_count?: number | null;
  /** Said by the server when a filter could not be answered (who is
   *  tracked was unreadable) -- never an empty list read as "none". */
  error?: string;
  /** Per verdict over the list before the verdict filter; absent on a
   *  server that does not judge this list yet. */
  verdict_counts?: VerdictCounts;
}

const PAGE = 50;
const HISTORY: Record<string, [string, "ok" | "warn" | "muted" | "info" | "bad"]> = {
  COMPLETE: ["history read", "ok"], PARTIAL: ["history part-read", "info"],
  RUNNING: ["reading…", "warn"], QUEUED: ["queued", "warn"],
  FAILED: ["read failed", "bad"], RATE_LIMITED: ["rate-limited", "warn"],
  NOT_STARTED: ["not read", "muted"],
};

const VERDICTS: [string, string][] = [
  ["all", "All"], ["good", "Good"], ["not_good", "Not good"], ["not_judged", "Not judged yet"],
];
const GROUPS: [string, string][] = [
  ["all", "Any"], ["whales", "Whale"], ["rich", "Rich"], ["dormants", "Dormant"],
  ["freshies", "Freshie"],
];
const VERDICT_WORD: Record<string, [string, "ok" | "bad" | "muted"]> = {
  GOOD: ["good", "ok"], NOT_GOOD: ["not good", "bad"], NOT_JUDGED: ["not judged yet", "muted"],
};

/** The Verdict cell: good / not good / not judged yet, and WHY it is not
 *  judged. A row with no verdict field at all is unknown, never "not good". */
function Verdict({ r }: { r: Row }) {
  if (!r.verdict_state) {
    return <DataState state="unknown" note="This server does not report a verdict on this list yet." />;
  }
  const [w, tone] = VERDICT_WORD[r.verdict_state] ?? [r.verdict_state.toLowerCase(), "muted"];
  // The verdict's own words, passing or failing (`_verdict_states`), and
  // what backs it -- in the chip's hover, no new column.
  const backing = [r.evidence_state && `evidence ${r.evidence_state.toLowerCase()}`,
                   r.coverage_mode && `history ${r.coverage_mode.replace(/_/g, " ")}`
                     + (r.history_complete ? " (complete)" : "")]
    .filter(Boolean) as string[];
  const why = r.verdict_state === "NOT_JUDGED"
    ? [r.verdict_why || "no reason recorded"]
    : r.verdict_state === "GOOD"
      ? ["on the good-wallet roster", ...(r.verdict_label ? [r.verdict_label] : []),
         ...(r.verdict_reason ? [r.verdict_reason] : []), ...backing]
      : [...(r.verdict_label ? [r.verdict_label] : []),
         ...(r.verdict_reason ? [r.verdict_reason] : []), ...backing];
  return (
    <span className="stack">
      <VerdictChip label="Verdict" state={w} tone={tone} why={why.length ? why : undefined} />
      {r.verdict_state === "NOT_JUDGED" && (
        <span className="muted small">{r.verdict_why || "no reason recorded"}</span>
      )}
      {/* A member kept under the rule showed plain "good" here with its
          old reason (the review): its warning, as on Good wallets. */}
      {r.verdict_state === "GOOD" && <RosterWarnings warnings={r.verdict_warnings} />}
    </span>
  );
}

/** The parts of `found_as`: "holder+watch" -> ["holder", "watch"]. */
const partsOf = (r: Row) => (r.found_as ?? "holder").split("+");

/** "$ABC, $DEF +2 more": the watched tokens a /watch alert named it on. */
function watchTokens(w: WatchSide | null | undefined): string {
  if (!w?.tokens?.length) return "a watched token";
  const named = w.tokens.slice(0, 3).map((t) => (t.symbol ? `$${t.symbol}` : `${t.token.slice(0, 6)}…`));
  const more = w.token_count - named.length;
  return named.join(", ") + (more > 0 ? ` +${more} more` : "");
}

/** The "Found as" chip: holder, trader, /watch alert -- each way it was
 *  found, with the rank on each side. */
function FoundAs({ r }: { r: Row }) {
  const parts = partsOf(r);
  const holder = parts.includes("holder");
  const trader = parts.includes("trader");
  const watch = parts.includes("watch");
  const tSym = r.trader?.symbol ? `$${r.trader.symbol}` : "its token";
  return (
    <span className="stack">
      {holder && (
        <Badge tone="info" title="Kept as a top holder by a holder scan">
          holder{r.holder_rank != null ? ` #${r.holder_rank}` : ""}
        </Badge>
      )}
      {trader && (
        <Badge tone={r.trader?.strong ? "ok" : "muted"}
               title={`Top trader #${r.trader?.rank ?? "?"} of ${tSym} by ${r.trader?.pnl_basis ? "total P&L (realised + open bag)" : "realised P&L"} on that token`
                      + (r.trader?.strong ? " — a strong play" : "")
                      + ((r.trader?.tokens ?? 0) > 1 ? ` · trader on ${r.trader?.tokens} walked tokens` : "")}>
          trader{r.trader?.rank != null ? ` #${r.trader.rank}` : ""}
        </Badge>
      )}
      {watch && (
        <Badge tone="warn"
               title={`Named by ${r.watch?.alerts ?? "a"} /watch alert${r.watch?.alerts === 1 ? "" : "s"} on ${watchTokens(r.watch)}`}>
          /watch{r.watch?.alerts ? ` ×${r.watch.alerts}` : ""}
        </Badge>
      )}
    </span>
  );
}

export default function DiscoveredWallets({ chain }: { chain: string }) {
  const [, peek] = usePeek();
  // `clears: ["doff"]` because this list's pager is not spelled `offset`
  // (two lists share this URL), so the automatic reset could not see it.
  // The old `set: (by) => { setOffset(0); setOrder(by); }` was two
  // same-tick URL writes and the second computed from the params of the
  // last render, so the reset was dropped and changing the sort left you
  // on page 4 of a different ordering.
  const [order, setOrder] = useUrlState<string>(
    "dorder", "recent", ["recent", "worth", "position", "trades", "realised"],
    ["doff"]);
  // Found as: filtered on the SERVER, so the pager's total and the export
  // are the filtered set's. One write clearing `doff`, like the sort above.
  const [foundAs, setFoundAs] = useUrlState<string>(
    "dfound", "all", ["all", "holder", "trader", "watch", "tracked"], ["doff"]);
  // Verdict and Type: server-side too, one write each clearing `doff`.
  const [verdict, setVerdict] = useUrlState<string>(
    "verdict", "all", VERDICTS.map(([k]) => k), ["doff"]);
  const [group, setGroup] = useUrlState<string>(
    "group", "all", GROUPS.map(([k]) => k), ["doff"]);
  const [offset, setOffset] = useUrlNumber("doff", 0);
  const q = new URLSearchParams({ order, limit: String(PAGE), offset: String(offset), found_as: foundAs });
  if (chain) q.set("chain", chain);
  // Only a SET filter is sent, so the default view is the call every
  // version of the server answers.
  if (verdict !== "all") q.set("verdict", verdict);
  if (group !== "all") q.set("group", group);
  const live = useLive<Page>(`/discovery/wallets?${q}`, {
    interval: REFRESH.slow,
    isEmpty: (d) => !(d as Page).rows?.length,
  });
  const counts = live.data?.counts;
  // Inclusive per-way counts; an older server has only the exact combos.
  const fc = live.data?.found_counts;
  // The role chip: a count only when the server read who is tracked.
  const tc = live.data?.tracked_count;
  const vc = live.data?.verdict_counts;
  // A server that answered without verdicts cannot filter by them: the
  // options say so rather than returning an unfiltered list under a label.
  const noVerdicts = !!live.data && !vc;

  const columns: Column<Row>[] = [
    { key: "wallet", label: "Wallet", sticky: true,
      cell: (r) => (
        <span className="stack">
          <WalletLink chain={r.chain} address={r.wallet}
                      from={r.run_id != null ? `discovery:${r.run_id}`
                        : partsOf(r).includes("trader") ? "Top Traders from Plays" : "All wallets: from watches"} />
          <Chain chain={r.chain} />
        </span>
      ) },
    { key: "found_as", label: "Found as",
      hint: "How the wallet was found: a top HOLDER a scan kept, one of the top TRADERS of a token a /scan or Discovery run walked, a /WATCH alert on a watched token -- or several. Why it was found, never whether it is good.",
      cell: (r) => <FoundAs r={r} /> },
    { key: "verdict", label: "Verdict",
      hint: "Good: on the good-wallet roster (a consistent or proven trader, not marked poor, do-not-follow or not a trader). Not judged yet always says why; waiting is never not good.",
      cell: (r) => <Verdict r={r} /> },
    { key: "why", label: "Why",
      cell: (r) => r.category
        ? <Badge tone="info" title={r.because ?? ""}>{r.category.replace(/_/g, " ")}</Badge>
        : r.found_as === "watch"
          ? <span className="small" title="Named by a /watch alert; no holder scan read its wallet worth">
              {r.because ?? "named by a /watch alert"}
            </span>
        : partsOf(r)[0] === "trader"
          ? <span className="small" title="Found by the token's top-traders walk; a holder scan never read its wallet worth">
              {r.trader?.realised_usd != null
                ? <span className={r.trader.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.trader.realised_usd)}</span>
                : <span className="muted" title={noRealised(r.trader).why}>{noRealised(r.trader).word}</span>}
              <span className="muted"> realised on the token{r.trader?.return_pct != null ? ` · ${r.trader.return_pct.toFixed(0)}%` : ""}</span>
              {/* The open bag, said as unrealised -- never folded into the
                  realised figure beside it -- with what it was valued at
                  and when. */}
              {r.trader?.unrealised_usd != null ? (
                <span title={r.trader.mark_usd != null ? `valued at ${price(r.trader.mark_usd)} a token${r.trader.mark_ts ? ` (${stamp(r.trader.mark_ts)})` : ""}` : undefined}>
                  {" · "}<span className={r.trader.unrealised_usd >= 0 ? "ok" : "bad"}>{usd(r.trader.unrealised_usd)}</span>
                  <span className="muted"> unrealised (open bag)</span></span>
              ) : r.trader?.still_holding && r.trader?.unrealised_why ? (
                <span className="muted" title={r.trader.unrealised_why}> · open bag not marked</span>
              ) : null}
            </span>
          : <span className="muted small" title="under $20K, and not dormant or fresh, by today's rule">not a top wallet</span> },
    { key: "found", label: "Found on",
      cell: (r) => (
        <span>
          <TokenLink chain={r.chain} token={r.found_on.token} symbol={r.found_on.symbol} />
          <span className="muted small"
                title={[r.first_seen ? `first observed ${ago(r.first_seen)} ago` : null,
                        r.last_seen ? `last observed ${ago(r.last_seen)} ago` : null,
                        r.found_from_text ? `found from: ${r.found_from_text}` : null]
                  .filter(Boolean).join(" · ") || undefined}>
            {" "}· {r.found_at ? `${ago(r.found_at)} ago` : "—"}{r.runs > 1 ? ` · ${r.runs} scans` : ""}</span>
          {partsOf(r).includes("holder") && partsOf(r).includes("trader") && r.trader && r.trader.token !== r.found_on.token && (
            <div className="muted small">
              trader on <TokenLink chain={r.chain} token={r.trader.token} symbol={r.trader.symbol} />
            </div>
          )}
          {/* The watched tokens a /watch alert named it on, newest first. */}
          {r.watch?.tokens?.length ? (
            <div className="muted small">
              /watch on {r.watch.tokens.slice(0, 3).map((t, i) => (
                <span key={t.token}>{i ? ", " : ""}<TokenLink chain={r.chain} token={t.token} symbol={t.symbol} /></span>
              ))}{r.watch.token_count > 3 ? ` +${r.watch.token_count - 3} more` : ""}
              {r.watch.last_ts ? ` · last ${ago(r.watch.last_ts)} ago` : ""}
            </div>
          ) : null}
        </span>
      ) },
    { key: "worth", label: "Worth", align: "right", orderKey: "worth",
      cell: (r) => (r.worth_usd != null ? usd(r.worth_usd) : <span className="muted small">not read</span>) },
    { key: "position", label: "Holding", align: "right", orderKey: "position",
      cell: (r) => (r.position_usd != null ? usd(r.position_usd) : <span className="muted small">not read</span>) },
    { key: "trades", label: "Trades", align: "right", orderKey: "trades",
      cell: (r) => (r.trades ? num(r.trades) : <span className="muted small">none yet</span>) },
    { key: "realised", label: "Realised", align: "right", orderKey: "realised",
      cell: (r) => (r.realised_usd != null
        ? <span className={r.realised_usd >= 0 ? "ok" : "bad"}>{usd(r.realised_usd)}</span>
        : <span className="muted small">{r.trades ? "cost unknown" : "—"}</span>) },
    { key: "history", label: "History",
      cell: (r) => {
        const [t, tone] = HISTORY[r.history] ?? [r.history.toLowerCase(), "muted"];
        return <Badge tone={tone}>{t}</Badge>;
      } },
    { key: "actions", label: "", cell: (r) => <WalletRowActions chain={r.chain} address={r.wallet} /> },
  ];

  const both = counts?.["holder+trader"] ?? 0;
  return (
    <Panel
      title={`${num(live.data?.total)} wallets found`}
      note="Every wallet a Discovery scan kept as a top holder — freshie, dormant, whale, or $100K+ in wallet, holding or stables — the top traders of every token a /scan or Discovery run walked (a traders-only scan included), and every wallet a /watch alert named on a watched token, once each. Opening one reads its history if it has not been read."
      actions={<>
        {/* THE DEFAULT VIEW'S OWN EXPORT. The page opens here, and its
            only menu exported the OTHER view -- a file about different
            wallets from the screen it was pressed on. Same chain, order
            and found-as filter as this list, every row rather than this
            page. */}
        <ExportMenu label="Export" run={(fmt) => {
          const p = new URLSearchParams({ fmt, order, found_as: foundAs });
          if (chain) p.set("chain", chain);
          if (verdict !== "all") p.set("verdict", verdict);
          if (group !== "all") p.set("group", group);
          return download(`/discovery/wallets/export?${p}`);
        }} />
        <Pager offset={offset} limit={PAGE} total={live.data?.total ?? null} onOffset={setOffset} />
      </>}
    >
      <div className="filters wrap">
        <Segmented label="Found as" value={foundAs} onChange={setFoundAs}
                   title="How each wallet was found -- a scan's notable holder, one of a scanned token's top traders, a /watch alert -- each including the wallets also found another way; and tracked, the listed wallets somebody tracks now."
                   options={[
                     ["all", "all"],
                     ["holder", fc ? `holders · ${num(fc.holder)}` : counts ? `holders · ${num(counts.holder + both)}` : "holders"],
                     ["trader", fc ? `top traders · ${num(fc.trader)}` : counts ? `top traders · ${num(counts.trader + both)}` : "top traders"],
                     ["watch", fc ? `from watches · ${num(fc.watch)}` : "from watches",
                      live.data && !fc ? "This server does not list /watch wallets yet." : undefined],
                     // A role, not a way found: the listed wallets somebody
                     // tracks now. Every tracked wallet is on the Tracked tab.
                     ["tracked", tc != null ? `tracked · ${num(tc)}` : "tracked",
                      live.data && tc === undefined ? "This server does not filter by tracked yet." : undefined],
                   ]} />
        <Segmented label="Verdict" value={verdict} onChange={setVerdict}
                   title="Good is the Good wallets tab's rule. Not judged yet: its history is not read, or it has no trades recorded; never a bad record."
                   options={VERDICTS.map(([k, l]) => {
                     const n = k === "all" ? null : vc?.[k as keyof VerdictCounts];
                     return [k, n != null ? `${l} · ${num(n)}` : l,
                             k !== "all" && noVerdicts ? "This server does not judge this list yet." : undefined];
                   })} />
        <Segmented label="Type" value={group} onChange={setGroup}
                   title="The size or behaviour a holder was kept for at scan time. Traders have no size type."
                   options={GROUPS.map(([k, l]) => [k, l,
                     k !== "all" && noVerdicts ? "This server does not filter by type yet." : undefined])} />
      </div>
      {live.data?.error && <p className="action failed" role="alert">{live.data.error}</p>}
      <Body live={live}
            empty={live.data?.error ? live.data.error
              : verdict !== "all" || group !== "all"
              ? "No wallet matches these filters."
              : foundAs === "tracked"
              ? "None of the wallets found here is tracked yet. Every tracked wallet is on the Tracked tab."
              : foundAs === "trader"
              ? "No trader yet. Every /scan or Discovery run on a Solana token walks its top traders; they land here when the walk finishes."
              : foundAs === "watch"
              ? "No /watch alert has named a wallet yet. When a watched token's buyer trips a judge, the wallet lands here with the token."
              : "No top wallets yet. Run a Discovery scan on a contract; the wallets it keeps land here."}>
        {(d) => (
          <DataTable
            rows={d.rows} columns={columns} dense tableId="discovered-wallets"
            rowKey={(r) => `${r.chain}:${r.wallet}`}
            onRow={(r) => peek("wallet", r.chain, r.wallet)}
            serverSort={{ by: order, dir: "desc",
                          // "recent" included, so there IS a way back to
                          // the default. Clicking a sorted column used to
                          // cycle between the four value sorts only, and
                          // "newest first" was reachable solely by editing
                          // the URL or reloading the page.
                          keys: ["recent", "worth", "position", "trades", "realised"],
                          set: setOrder }}
            note="Sorted over every wallet in the list, not just this page. Newest first by default. A trader no holder scan kept has no worth or holding read — not read, never $0."
          />
        )}
      </Body>
    </Panel>
  );
}
