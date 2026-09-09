// The wallet database: filtered, ranked, selectable, exportable.
//
// Three things this page has to get right, and they are all the same thing.
//
// **The count is about the filter, not the page.** "42 wallets match" comes
// from a COUNT over the same WHERE the rows came from. A page-size count is
// how somebody exports 50 of 4,000 and does not find out for a month.
//
// **The export is the filter.** The download buttons send the identical
// parameters to `/intel/export`, which ends in the identical `leaderboard`
// call. §25 is satisfied structurally rather than by two functions agreeing.
//
// **Bots are hidden, not deleted.** Default on, one toggle away, and a wallet
// with no automation score is shown — unscored is not the same as clean.

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Column, DataTable, ScoreChip } from "../components/DataTable";
import { ExportMenu, WalletActions } from "../components/WalletActions";
import { ApiError, api } from "../lib/api";
import {
  Leaderboard,
  ORDERS,
  SOURCES,
  STATUSES,
  Status,
  WalletRow,
  exportWallets,
  filterParams,
} from "../lib/intel";
import { useLive } from "../lib/refresh";
import { Badge, Body, Chain, Freshly, Panel, WalletLink, ago, num, usd } from "../lib/ui";

const PAGE = 100;

const emptyFilters = {
  chain: "",
  status: "",
  source: "",
  search: "",
  min_observations: "",
  min_tokens: "",
  min_signal: "",
  min_discovery: "",
  exclude_bots: true,
  order_by: "discovery",
};

export default function Wallets() {
  const nav = useNavigate();
  const [f, setF] = useState({ ...emptyFilters });
  const [offset, setOffset] = useState(0);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [bulk, setBulk] = useState<string | null>(null);
  const [bulkMsg, setBulkMsg] = useState<string | null>(null);

  const query = { ...f, limit: PAGE, offset };
  const live = useLive<Leaderboard>(`/intel/wallets?${filterParams(query)}`, {
    interval: 60,
    isEmpty: (d) => !(d as Leaderboard).rows?.length,
  });

  const set = (k: string, v: unknown) => {
    setOffset(0);
    setF((old) => ({ ...old, [k]: v }));
  };

  const key = (w: WalletRow) => `${w.chain}:${w.address}`;
  const togglePick = (k: string, on: boolean) =>
    setPicked((s) => {
      const next = new Set(s);
      if (on) next.add(k);
      else next.delete(k);
      return next;
    });

  const runBulk = async (status: Status) => {
    setBulk(status);
    setBulkMsg(null);
    try {
      const res = await api.post<{ changed: number; failed: unknown[] }>(
        "/intel/bulk/status",
        {
          status,
          wallets: [...picked].map((k) => {
            const [chain, ...rest] = k.split(":");
            return { chain, address: rest.join(":") };
          }),
        },
      );
      // The server reports per-wallet outcomes and so does this. A bulk action
      // that half worked and says "done" is worse than one that failed.
      setBulkMsg(
        `${res.changed} moved to ${status}` +
          (res.failed.length ? ` · ${res.failed.length} could not be` : ""),
      );
      setPicked(new Set());
      live.reload();
    } catch (e) {
      setBulkMsg(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBulk(null);
    }
  };

  const columns: Column<WalletRow>[] = [
    {
      key: "address",
      label: "Wallet",
      cell: (w) => (
        <span>
          <WalletLink chain={w.chain} address={w.address} /> <Chain chain={w.chain} />
        </span>
      ),
      sort: (w) => w.address,
    },
    {
      key: "status",
      label: "Status",
      hint: "OBSERVED is the default and is not stored — absence of a row means it.",
      cell: (w) => (
        <Badge
          tone={
            w.status === "WATCHER"
              ? "ok"
              : w.status === "IGNORED"
                ? "muted"
                : w.status === "CANDIDATE"
                  ? "warn"
                  : "info"
          }
        >
          {w.status.toLowerCase()}
        </Badge>
      ),
      sort: (w) => w.status,
    },
    {
      key: "discovery_value",
      label: "Discovery",
      align: "right",
      hint: "How much this wallet has been worth to US — not how good a trader it is.",
      cell: (w) => (
        <ScoreChip
          value={w.discovery_value}
          lines={[
            `${w.discovery_count ?? 0} sightings across ${w.unique_tokens ?? 0} tokens`,
            `best signal ${w.best_signal?.toFixed(0) ?? "—"}`,
            `average signal ${w.avg_signal?.toFixed(0) ?? "—"}`,
          ]}
          absent="fewer than 3 sightings, or not scored yet"
        />
      ),
      sort: (w) => w.discovery_value,
    },
    {
      key: "signals",
      label: "Signals",
      align: "right",
      cell: (w) => (
        <span>
          {num(w.discovery_count)}
          <em className="muted small"> /{num(w.unique_tokens)}t</em>
        </span>
      ),
      sort: (w) => w.discovery_count,
    },
    {
      key: "best_signal",
      label: "Best",
      align: "right",
      cell: (w) => <ScoreChip value={w.best_signal} />,
      sort: (w) => w.best_signal,
    },
    {
      key: "smart_money_score",
      label: "Smart $",
      align: "right",
      cell: (w) => <ScoreChip value={w.smart_money_score} />,
      sort: (w) => w.smart_money_score,
    },
    {
      key: "bot_score",
      label: "Bot",
      align: "right",
      hint: "Automation. High is not bad — it means the buy says less about anyone's conviction.",
      cell: (w) => <ScoreChip value={w.bot_score} good={101} poor={-1} />,
      sort: (w) => w.bot_score,
    },
    {
      key: "worth_usd",
      label: "Worth",
      align: "right",
      cell: (w) => (
        <span title={w.worth_kind ?? "no basis recorded"}>{usd(w.worth_usd)}</span>
      ),
      sort: (w) => w.worth_usd,
    },
    {
      key: "observed_capital",
      label: "Observed $",
      align: "right",
      hint: "What we have actually watched this wallet spend.",
      cell: (w) => usd(w.observed_capital),
      sort: (w) => w.observed_capital,
    },
    {
      key: "last_observed_ts",
      label: "Last seen",
      align: "right",
      cell: (w) => (w.last_observed_ts ? `${ago(w.last_observed_ts)} ago` : "—"),
      sort: (w) => w.last_observed_ts,
    },
    {
      key: "actions",
      label: "",
      cell: (w) => (
        <WalletActions
          chain={w.chain}
          address={w.address}
          status={w.status}
          onDone={live.reload}
        />
      ),
    },
  ];

  const total = live.data?.total ?? 0;

  return (
    <>
      <div className="page-head">
        <h1>Wallets</h1>
        <span className="sub">every wallet RayTrack has discovered, kept forever</span>
        <span className="spacer" />
        <Freshly state={live.state} updatedAt={live.updatedAt} error={live.error} />
      </div>

      <div className="filters wrap">
        <label>Search</label>
        <input
          placeholder="address contains…"
          value={f.search}
          onChange={(e) => set("search", e.target.value)}
        />
        <label>Chain</label>
        <select value={f.chain} onChange={(e) => set("chain", e.target.value)}>
          <option value="">all</option>
          <option value="solana">solana</option>
          <option value="base">base</option>
          <option value="ethereum">ethereum</option>
        </select>
        <label>Status</label>
        <select value={f.status} onChange={(e) => set("status", e.target.value)}>
          <option value="">any</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {s.toLowerCase()}
            </option>
          ))}
        </select>
        <label>Found via</label>
        <select value={f.source} onChange={(e) => set("source", e.target.value)}>
          <option value="">any</option>
          {SOURCES.map((s) => (
            <option key={s} value={s}>
              {s.toLowerCase()}
            </option>
          ))}
        </select>
        <label>Sort</label>
        <select value={f.order_by} onChange={(e) => set("order_by", e.target.value)}>
          {ORDERS.map(([k, l]) => (
            <option key={k} value={k}>
              {l}
            </option>
          ))}
        </select>
      </div>

      <div className="filters wrap">
        <label title="Minimum times we have seen it">Min signals</label>
        <input
          type="number"
          min={0}
          style={{ width: 70 }}
          value={f.min_observations}
          onChange={(e) => set("min_observations", e.target.value)}
        />
        <label>Min tokens</label>
        <input
          type="number"
          min={0}
          style={{ width: 70 }}
          value={f.min_tokens}
          onChange={(e) => set("min_tokens", e.target.value)}
        />
        <label>Min best signal</label>
        <input
          type="number"
          min={0}
          max={100}
          style={{ width: 70 }}
          value={f.min_signal}
          onChange={(e) => set("min_signal", e.target.value)}
        />
        <label>Min discovery</label>
        <input
          type="number"
          min={0}
          max={100}
          style={{ width: 70 }}
          value={f.min_discovery}
          onChange={(e) => set("min_discovery", e.target.value)}
        />
        <label className="check" title={live.data?.bot_note}>
          <input
            type="checkbox"
            checked={!f.exclude_bots}
            onChange={(e) => set("exclude_bots", !e.target.checked)}
          />
          Show bots
        </label>
        <button
          className="ghost tiny"
          onClick={() => {
            setF({ ...emptyFilters });
            setOffset(0);
          }}
        >
          reset
        </button>
        <span className="spacer" />
        <ExportMenu label="Export these" run={(fmt) => exportWallets(f, fmt)} />
      </div>

      {picked.size > 0 && (
        <div className="bulk-bar">
          <b>{picked.size} selected</b>
          {(["INTERESTING", "CANDIDATE", "WATCHER", "IGNORED"] as Status[]).map((s) => (
            <button key={s} disabled={bulk !== null} onClick={() => runBulk(s)}>
              {bulk === s ? "…" : `mark ${s.toLowerCase()}`}
            </button>
          ))}
          <button
            onClick={() => nav(`/admin/compare?w=${[...picked].join(",")}`)}
            disabled={picked.size < 2 || picked.size > 5}
            title="two to five wallets"
          >
            compare {picked.size}
          </button>
          <button className="ghost tiny" onClick={() => setPicked(new Set())}>
            clear
          </button>
          {bulkMsg && <span className="note">{bulkMsg}</span>}
        </div>
      )}

      <Panel
        title={`${num(total)} wallets match`}
        note={live.data?.bot_note}
        actions={
          <span className="pager">
            <button
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - PAGE))}
            >
              ←
            </button>
            <span>
              {total ? offset + 1 : 0}–{Math.min(offset + PAGE, total)}
            </span>
            <button
              disabled={offset + PAGE >= total}
              onClick={() => setOffset(offset + PAGE)}
            >
              →
            </button>
          </span>
        }
      >
        <Body
          live={live}
          empty="No wallet has been observed yet. They arrive as alerts fire."
        >
          {(d) => (
            <DataTable
              rows={d.rows}
              columns={columns}
              dense
              rowKey={key}
              selectable
              selected={picked}
              onSelect={togglePick}
              onRow={(w) => nav(`/admin/wallets/${w.chain}/${w.address}`)}
              note="A dash is 'not enough evidence to judge' and sorts as absent, never as zero."
            />
          )}
        </Body>
      </Panel>
    </>
  );
}
