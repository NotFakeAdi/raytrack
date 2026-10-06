// Two to five wallets, side by side, on the axes that decide a promotion.
//
// §32. Deliberately NOT scored: there is no "winner" column and there will not
// be one. The three axes already disagree by design — a wallet can be high
// trust and low discovery value, or the reverse — and computing a fourth
// number to reconcile them would be a ranking nobody asked for built from the
// three that were meant to be read together.
//
// Wallets arrive in the URL (`?w=chain:address,chain:address`), so a
// comparison is a link somebody can send.

import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ScoreChip } from "../components/DataTable";
import { ApiError, api, download } from "../lib/api";
import { ExportMenu } from "../components/WalletActions";
import { COMPARE_ROWS } from "../lib/compare-rows";
import { WINDOWS } from "../lib/intel";
import { Badge, Chain, Loading, Panel, WalletLink } from "../lib/ui";

export interface CompareRow {
  chain: string;
  address: string;
  discovery_value: number | null;
  bot_score: number | null;
  observations: number | null;
  unique_tokens: number | null;
  worth_usd: number | null;
  worth_kind: string | null;
  data_quality: string | null;
  status: string | null;
  trust: { score: number | null; band: string; why: string[]; cautions: string[] };
  wallet_quality: number | null;
  early_entry: number | null;
  exits: { median_capture: number | null; measured: number };
  consistency: number | null;
  windows: Record<string, Record<string, number | null>>;
}

export default function Compare() {
  const [params, setParams] = useSearchParams();
  const raw = params.get("w") ?? "";
  const [rows, setRows] = useState<CompareRow[] | null>(null);
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [add, setAdd] = useState("");

  const picked = raw.split(",").map((s) => s.trim()).filter(Boolean);

  useEffect(() => {
    if (picked.length < 2) {
      setRows([]);
      setNote("Pick between two and five wallets to compare.");
      return;
    }
    setErr(null);
    api
      .post<{ rows: CompareRow[]; note: string }>("/intel/compare", {
        wallets: picked.map((k) => {
          const [chain, ...rest] = k.split(":");
          return { chain, address: rest.join(":") };
        }),
        windows: WINDOWS,
      })
      .then((d) => {
        setRows(d.rows);
        setNote(d.note);
      })
      .catch((e) => setErr(e instanceof ApiError ? e.message : String(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [raw]);

  const drop = (k: string) =>
    setParams({ w: picked.filter((x) => x !== k).join(",") });

  if (err) return <p className="error">Could not load: {err}</p>;
  if (rows === null) return <Loading />;

  return (
    <>
      <div className="page-head">
        <h1>Compare</h1>
        <span className="sub">
          two to five wallets on each axis separately. There is deliberately no
          combined winner: the axes measure different things and averaging them
          would invent a number none of them supports
        </span>
      </div>

      <div className="filters">
        <label>Add wallet</label>
        <input
          placeholder="chain:address"
          value={add}
          onChange={(e) => setAdd(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && add.includes(":")) {
              setParams({ w: [...picked, add.trim()].slice(0, 5).join(",") });
              setAdd("");
            }
          }}
        />
        <span className="note">
          Pick wallets from the Wallets page with the checkboxes, or paste
          <code> chain:address</code> here.
        </span>
      </div>

      {rows.length < 2 ? (
        <p className="empty">{note}</p>
      ) : (
        <Panel
          title={`${rows.length} wallets`}
          note={note}
          /* §25: the comparison on screen, as a file. POSTed with the
             same wallet list the panel was built from, so the download
             is the thing being looked at rather than a fresh query that
             might answer differently. */
          actions={
            <ExportMenu
              run={(fmt) =>
                download(`/intel/compare/export?fmt=${fmt}`, {
                  wallets: picked.map((k) => {
                    const [chain, ...rest] = k.split(":");
                    return { chain, address: rest.join(":") };
                  }),
                  windows: WINDOWS,
                })
              }
            />
          }
        >
          <div className="table-wrap">
            <table className="compare">
              <thead>
                <tr>
                  <th>Measure</th>
                  {rows.map((r) => (
                    <th key={r.address}>
                      <WalletLink chain={r.chain} address={r.address} />
                      <Chain chain={r.chain} />
                      <Badge tone="info">{(r.status ?? "OBSERVED").toLowerCase()}</Badge>
                      <button className="ghost tiny"
                              onClick={() => drop(`${r.chain}:${r.address}`)}>
                        remove
                      </button>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {COMPARE_ROWS.map((row) => (
                  <tr key={row.label} className={row.group ? "group" : ""}>
                    <th title={row.hint}>{row.label}</th>
                    {rows.map((r) => (
                      <td key={r.address}>{row.cell(r)}</td>
                    ))}
                  </tr>
                ))}
                <tr>
                  <th title="Why the trust score is what it is">Trust reasoning</th>
                  {rows.map((r) => (
                    <td key={r.address}>
                      <ScoreChip value={r.trust?.score} band={r.trust?.band}
                                 lines={r.trust?.why} cautions={r.trust?.cautions} />
                      <ul className="tiny-list">
                        {(r.trust?.cautions ?? []).slice(0, 2).map((c) => (
                          <li key={c} className="muted">{c}</li>
                        ))}
                      </ul>
                    </td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>
        </Panel>
      )}
    </>
  );
}
