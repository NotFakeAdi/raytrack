import { REFRESH, useLive } from "../lib/refresh";
import { Badge, Body, Freshly, Panel, Table, ago, num, stamp } from "../lib/ui";
import { PageHeader } from "../components/PageHeader";
import { ReadFailedBlock } from "../components/StateBlock";
import { ProgressBar } from "../components/ProgressBar";
import { SummaryRow, SummaryTile } from "../components/SummaryTile";

/** The volume, as the storage audit last measured it (`store.storage_report`).
 *  Every figure is optional: a reading that failed is absent, never zero. */
interface Disk {
  state?: "ok" | "LOW" | "FULL" | "unknown";
  free_mb?: number; total_mb?: number; used_pct?: number | null;
  wal_mb?: number; shm_mb?: number; wal_limit_mb?: number;
  wal_runaway?: boolean | null;
  free_pages_mb?: number; free_pages_pct?: number | null; auto_vacuum?: string;
  other_files?: Record<string, number>; other_total_mb?: number;
  stale_db_files?: Record<string, number>; stale_db_mb?: number;
  measured_age_s?: number;
  [file: string]: unknown;
}
interface Dup {
  table: string; key: string[]; nullable: string[];
  groups: number; extra_rows: number; capped: boolean;
}
interface Storage {
  disk?: Disk;
  biggest_rows?: Record<string, number>;
  biggest_mb_est?: Record<string, number>;
  index_mb_est?: Record<string, number>;
  unlisted_tables?: string[];
  empty_tables?: string[];
  duplicates?: Record<string, Dup | null>;
  measured_at?: number | null;
  duplicates_at?: number | null;
  error?: string;
}

interface D {
  storage?: Storage;
  ok: boolean; backend: string; schema_version: number | null;
  total_rows: number;
  tables: Record<string, number | null>;
  growth_24h: Record<string, number | null>;
  /** Which tables the figure above covers. Only a table with a named
   *  timestamp column can report growth, and the sum of those is not a
   *  statement about the database until it says how many that is. */
  growth_tables?: number;
  growth_tables_total?: number;
  growth_note?: string;
  span: Record<string, { oldest: number; newest: number }>;
  reason?: string;
}

export default function Database() {
  const live = useLive<D>("/database", { interval: REFRESH.historical });

  return (
    <>
      <PageHeader
        title="Database"
        purpose="The store's tables, how big they are, and whether each is still being written to."
        note="Growth answers whether a table is still being written to, which a row count cannot: a table frozen since Tuesday is a broken writer."
        meta={<Freshly state={live.state} updatedAt={live.updatedAt} error={live.error}
                       cause={live.cause} />}
      />

      <Body live={live} what="the database report">
        {(d) => {
          // A 200 that says ok:false is the server's refusal, in its words.
          if (!d.ok)
            return <ReadFailedBlock what="the database" refusal={d.reason ?? "the store did not answer"}
                                    onRetry={live.reload} />;
          const rows = Object.entries(d.tables ?? {})
            .sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0));
          return (
            <>
              <SummaryRow label="The store at a glance">
                <SummaryTile label="Backend" value={d.backend} />
                <SummaryTile label="Schema" value={num(d.schema_version)} />
                <SummaryTile label="Tables" value={num(rows.length)} />
                <SummaryTile label="Total rows" value={num(d.total_rows)} />
                {/* SAYS WHAT IT COUNTS. Only tables with a named
                    timestamp column can report growth -- fourteen of the
                    schema's forty-odd -- and this summed those and called
                    it "Written today", while the table below correctly
                    showed every other table as a dash. */}
                <SummaryTile label="Written today"
                             value={num(Object.values(d.growth_24h ?? {})
                               .reduce<number>((a, v) => a + (v ?? 0), 0))}
                             basis={d.growth_note
                               ?? (d.growth_tables != null
                                   ? `across ${d.growth_tables} of `
                                     + `${d.growth_tables_total} tables`
                                   : undefined)} />
              </SummaryRow>

              {d.storage && <StoragePanel s={d.storage} />}

              <Panel title="Tables"
                     note="A table frozen since Tuesday is a broken writer, and a count alone cannot show that.">
                <Table
                  dense
                  head={["Table", "Rows", "Last 24h", "Oldest", "Newest"]}
                  rows={rows.map(([t, n]) => [
                    t,
                    n === null ? <span className="muted">unreadable</span> : num(n),
                    d.growth_24h?.[t] != null
                      ? (d.growth_24h[t]
                          ? <span className="ok">+{num(d.growth_24h[t])}</span>
                          : <span className="muted">0</span>)
                      : <span className="muted">—</span>,
                    d.span?.[t] ? `${ago(d.span[t].oldest)} ago` : "—",
                    d.span?.[t] ? stamp(d.span[t].newest) : "—",
                  ])}
                />
              </Panel>
            </>
          );
        }}
      </Body>
    </>
  );
}

function mb(v: number | null | undefined): string {
  return v == null ? "—" : `${num(v, v < 10 ? 1 : 0)} MB`;
}

/** THE VOLUME, from the same /database read -- no clock of its own. A full
 *  disk spent a day presenting as "Tracking could not be saved." while the
 *  number that explained it sat in /health where nobody looked. */
function StoragePanel({ s }: { s: Storage }) {
  if (s.error) {
    return (
      <Panel title="Storage">
        <ReadFailedBlock what="the storage audit" refusal={s.error} />
      </Panel>
    );
  }
  const disk = s.disk ?? {};
  const tone = disk.state === "FULL" ? "bad" : disk.state === "LOW" ? "warn"
    : disk.state === "ok" ? "ok" : "muted";
  // The live database's own size is stored under its file name.
  const dbFile = Object.keys(disk).find(
    (k) => k.endsWith(".db_mb") && typeof disk[k] === "number");
  const dbMb = dbFile ? (disk[dbFile] as number) : null;
  const stale = Object.entries(disk.stale_db_files ?? {});
  const dups = Object.entries(s.duplicates ?? {});
  const found = dups.filter(([, v]) => v && v.groups > 0);
  const unmeasured = dups.filter(([, v]) => v == null).length;
  const bytes = Object.entries(s.biggest_mb_est ?? {});
  const notMeasured = s.measured_at == null;
  return (
    <Panel title="Storage"
           note={notMeasured
             ? "The table audit has not run in this process yet; the disk figures are live."
             : `Tables measured ${ago(s.measured_at)} ago, daily. Disk read every 30s.`}>
      <SummaryRow label="The volume" min={130}>
        {/* How full the volume is, as the real fraction (a full disk
            spent a day looking like a tracking bug); no bar when the
            reading failed, never an empty one. */}
        <SummaryTile label="Volume" value={<Badge tone={tone}>{disk.state ?? "unknown"}</Badge>}
                     basis={disk.used_pct != null
                       ? <ProgressBar value={disk.used_pct} label="Volume used" size="sm" showValue
                                      valueText={`${num(disk.used_pct, 1)}% of the volume used`}
                                      tone={tone === "bad" ? "bad" : tone === "warn" ? "warn" : "accent"} />
                       : undefined} />
        <SummaryTile label="Free" value={mb(disk.free_mb)}
                     basis={disk.total_mb != null ? `of ${mb(disk.total_mb)}` : undefined}
                     tone={tone === "ok" ? undefined : tone} />
        <SummaryTile label="Database file" value={mb(dbMb)}
                     basis={disk.free_pages_mb != null
                       ? `${mb(disk.free_pages_mb)} empty pages${disk.auto_vacuum ? ` · vacuum ${disk.auto_vacuum}` : ""}`
                       : undefined} />
        <SummaryTile label="Write-ahead log" value={mb(disk.wal_mb ?? (disk.wal_runaway === false ? 0 : null))}
                     tone={disk.wal_runaway ? "bad" : undefined}
                     basis={disk.wal_runaway
                       ? `runaway: over its ${mb(disk.wal_limit_mb)} limit`
                       : disk.wal_limit_mb != null ? `limit ${mb(disk.wal_limit_mb)}` : undefined} />
        <SummaryTile label="Stale database files" value={disk.stale_db_files ? num(stale.length) : "—"}
                     tone={stale.length ? "warn" : undefined}
                     basis={stale.length ? `${mb(disk.stale_db_mb)} nothing opens` : undefined} />
        <SummaryTile label="Duplicate keys"
                     value={notMeasured || s.duplicates_at == null ? "—" : num(found.length)}
                     tone={found.length ? "warn" : undefined}
                     basis={unmeasured ? `${unmeasured} key(s) not measured` : undefined} />
      </SummaryRow>
      {(stale.length > 0 || found.length > 0 || (s.unlisted_tables ?? []).length > 0) && (
        <Table
          dense
          head={["Finding", "Where", "Size"]}
          rows={[
            ...stale.map(([n, v]) => ["stale database file", n, mb(v)]),
            ...found.map(([k, v]) => [
              "unique key holding NULLs",
              k,
              `${num(v!.extra_rows)} duplicate row(s) in ${num(v!.groups)} group(s)${v!.capped ? " (at least)" : ""}`,
            ]),
            ...(s.unlisted_tables ?? []).map((t) => ["table the schema no longer names", t, "—"]),
          ]}
        />
      )}
      {bytes.length > 0 && (
        <Table
          dense
          head={["Biggest by bytes (estimated)", "Rows", "Data", "Indexes"]}
          rows={bytes.map(([t, v]) => [
            t,
            num(s.biggest_rows?.[t] ?? null),
            mb(v),
            mb(s.index_mb_est?.[t] ?? null),
          ])}
        />
      )}
      {(s.empty_tables ?? []).length > 0 && (
        <p className="muted" style={{ marginTop: 8 }}>
          Empty when measured ({num(s.empty_tables!.length)}): {s.empty_tables!.join(", ")}.
          Empty is not unused: each has a writer and is waiting for its first event.
        </p>
      )}
    </Panel>
  );
}
