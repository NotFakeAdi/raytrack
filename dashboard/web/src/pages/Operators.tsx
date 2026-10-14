// Operators (master spec section 26): wallets that are probably one operator.
//
// `services/operators` links wallets on observable evidence -- a shared
// non-exchange funder, a recurring funding path, the same deployer, buys
// placed together within seconds on several tokens -- and groups them. The
// page lists the groups, biggest first, and opens one to its members and the
// links between them. Strength is POSSIBLE (one family of evidence) or LIKELY
// (independent families agree). Nothing here says "verified" or "the same
// person": that is more than the evidence can carry.
//
// Every read is a stored one. The one write is Recompute, a bounded pass over
// stored rows (no provider), which skips itself when no evidence moved.

import ChainTabs from "../components/ChainTabs";
import Pager from "../components/Pager";
import { Segmented } from "../components/Segmented";
import { ExportMenu } from "../components/WalletActions";
import { download } from "../lib/api";
import {
  OPERATOR_NOTE, STRENGTH_TONE, kindWord, type OperatorGroup,
} from "../lib/operators";
import { REFRESH, useLive } from "../lib/refresh";
import {
  Action, Badge, Body, Chain, Freshly, Panel, StaleNote, Stat, Table,
  WalletLink, ago, num, short, stamp,
} from "../lib/ui";
import { filterParams } from "../lib/intel";
import { useUrlFilters, useUrlNumber, useUrlState } from "../lib/urlstate";

const PAGE = 50;

interface ListPayload {
  ok: boolean;
  rows: OperatorGroup[];
  total: number;
  strengths: string[];
  last_pass: { ran_at?: number | null; runs?: number | null; groups?: number;
               wallets?: number; written?: number; unlinked?: number;
               refused_by_size?: number; computed_at?: number };
  note: string;
}

const empty = { chain: "", strength: "" };

export default function Operators() {
  const [f, setF] = useUrlFilters(empty);
  const [offset, setOffset] = useUrlNumber("offset", 0);
  // `view` keeps the page: opening a group must not throw the list to row 1.
  const [view, setView] = useUrlState<string>("view", "");
  const live = useLive<ListPayload>(
    `/intel/operators?${filterParams({ ...f, limit: PAGE, offset })}`,
    { interval: REFRESH.slow });
  // The path is built first because the group id is a PATH segment
  // (`/intel/operators/group/{operator_id}`). The QA parser (ops/qa.py)
  // reads a template literal up to its first `${` as the endpoint -- right
  // for `/x?${query}`, wrong here: it read `/intel/operators/group`, which
  // no route serves. A variable argument is counted as a dynamic read.
  const groupPath = "/intel/operators/group/" + encodeURIComponent(view);
  const one = useLive<{ ok: boolean; group: OperatorGroup }>(
    groupPath, { skip: !view, interval: REFRESH.slow });
  const lp = live.data?.last_pass ?? {};
  const strengths = live.data?.strengths ?? ["POSSIBLE", "LIKELY"];

  return (
    <>
      <div className="page-head">
        <h1>Operators</h1>
        <span className="sub">
          Wallets that observable evidence suggests are probably run by one operator — a shared
          funder, a recurring funding path, the same deployer, coordinated buys. A group counts
          once in Top Traders. Not proof of common ownership.
        </span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>
      <StaleNote reads={[{ what: "the operator groups", ...live },
                         ...(view ? [{ what: "the open group", ...one }] : [])]} />

      <div className="filters wrap">
        {/* "history": groups are drawn from funding edges and trades that
            history reads (and the tracked webhook) store. */}
        <ChainTabs feature="history" value={String(f.chain)}
                   onChange={(v) => setF((o) => ({ ...o, chain: v }))} />
        <Segmented label="Strength" value={String(f.strength)}
                   onChange={(v) => setF((o) => ({ ...o, strength: v }))}
                   options={[["", "All"], ...strengths.map((s) => [s, s.toLowerCase()] as [string, string])]}
                   title="POSSIBLE: one family of evidence. LIKELY: independent families agree." />
      </div>

      <div className="stats" style={{ marginBottom: 12 }}>
        <Stat label="Groups" value={num(live.data?.total ?? null)}
              hint={f.chain || f.strength ? "matching the filters" : "stored"} />
        <Stat label="Wallets linked (last pass)" value={num(lp.wallets ?? null)}
              hint={lp.groups != null ? `${num(lp.groups)} group${lp.groups === 1 ? "" : "s"}` : "no pass recorded"} />
        <Stat label="Last pass" value={lp.ran_at ? `${ago(lp.ran_at)} ago` : "never"}
              hint={lp.refused_by_size ? `${num(lp.refused_by_size)} merges refused: past the size cap a component is a crowd, not an operator` : "bounded pass over stored rows"} />
      </div>

      {view && (
        <Panel title={`Group ${view}`}
               note={one.data?.group?.note || OPERATOR_NOTE}
               actions={<button className="ghost tiny" onClick={() => setView("")}>Close</button>}>
          <Body live={one} rows={6}>
            {(d) => <GroupDetail g={d.group} />}
          </Body>
        </Panel>
      )}

      <Panel title={live.data?.total === 1 ? "1 group" : `${num(live.data?.total ?? null)} groups`}
             note={live.data?.note || OPERATOR_NOTE}
             actions={<>
               {/* Section 57: one row per member of every group the filters
                   match -- the whole set, not this page of groups. */}
               <ExportMenu label="Export" run={(fmt) => download(
                 `/intel/operators/export?${filterParams({ ...f, fmt })}`)} />
               <Action label="Recompute" path="/intel/operators/recompute" body={{}}
                       onDone={() => { live.reload(); one.reload(); }} />
               <Pager offset={offset} limit={PAGE} total={live.data?.total ?? null}
                      onOffset={setOffset} />
             </>}>
        <Body live={live} rows={8}>
          {(d) => d.rows.length ? (
            <Table
              dense
              head={["Group", "Chain", "Strength", "Wallets", "Evidence", "Derived"]}
              onRow={(i) => setView(d.rows[i].operator_id)}
              rows={d.rows.map((g) => [
                <span className="mono">{g.operator_id}</span>,
                <Chain chain={g.chain} />,
                <Badge tone={STRENGTH_TONE[g.strength] ?? "muted"}>{g.strength.toLowerCase()}</Badge>,
                num(g.size),
                g.summary ?? <span className="muted">{(g.evidence?.families ?? []).join(", ") || "linked"}</span>,
                g.computed_at ? `${ago(g.computed_at)} ago` : "—",
              ])}
            />
          ) : (
            <p className="empty">
              {f.chain || f.strength
                ? "No operator group matches these filters."
                : lp.ran_at
                  ? "The last pass found no wallets linked strongly enough to group. That is a finding over what is stored — funding edges and trades of tracked wallets — not over every wallet on chain."
                  : "The operator pass has not run yet. Recompute runs one now over stored rows."}
            </p>
          )}
        </Body>
      </Panel>
    </>
  );
}

function GroupDetail({ g }: { g: OperatorGroup }) {
  const ev = g.evidence ?? {};
  const links = g.links ?? {};
  return (
    <>
      <p>
        <Badge tone={STRENGTH_TONE[g.strength] ?? "muted"}>{g.strength.toLowerCase()}</Badge>{" "}
        <b>{g.size}</b> wallets on <Chain chain={g.chain} />, probably one operator.
        {ev.families?.length ? <> Evidence families: {ev.families.join(", ")}.</> : null}
      </p>
      {g.summary && <p className="muted small">{g.summary}</p>}
      {!!Object.keys(ev.kinds ?? {}).length && (
        <p className="small">
          {Object.entries(ev.kinds ?? {}).map(([k, n]) => (
            <Badge key={k} tone="muted" title={`${n} pair link${n === 1 ? "" : "s"}`}>
              {kindWord(k)} × {n}
            </Badge>
          ))}
        </p>
      )}
      <Table
        dense
        head={["Wallet", "Linked to", "By"]}
        rows={g.wallets.map((w) => {
          const mine = links[w] ?? [];
          return [
            <WalletLink chain={g.chain} address={w} from="Operators" />,
            mine.length
              ? <span className="stack">{mine.map((l) => (
                  <WalletLink key={l.wallet} chain={g.chain} address={l.wallet}
                              from="Operators" edit={false} />))}</span>
              : <span className="muted">no direct link stored</span>,
            mine.length
              ? <span className="stack">{mine.map((l) => (
                  <span key={l.wallet}>
                    {l.kinds.map(kindWord).join(", ")}{" "}
                    <Badge tone={STRENGTH_TONE[l.strength] ?? "muted"}>{l.strength.toLowerCase()}</Badge>
                  </span>))}</span>
              : "",
          ];
        })}
        empty="No member is stored for this group."
      />
      {!!ev.funders?.length && (
        <p className="muted small">
          Shared funder{ev.funders.length > 1 ? "s" : ""}:{" "}
          {ev.funders.map((x) => `${short(x.funder, 6, 4)}${x.fan_out != null ? ` (fan-out ${x.fan_out})` : ""}`).join(" · ")}
          {ev.coordinated_tokens ? ` · bought together on up to ${ev.coordinated_tokens} tokens` : ""}
        </p>
      )}
      {g.computed_at && <p className="muted small">Derived {stamp(g.computed_at)}.</p>}
    </>
  );
}
