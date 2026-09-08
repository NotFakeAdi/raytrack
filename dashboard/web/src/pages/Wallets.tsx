import { Loading, Panel, Table, ago, num, usd, useApi } from "../lib/ui";

interface W {
  chain: string; address: string; worth_usd: number | null; worth_kind: string | null;
  tx_count: number | null; trade_count: number; quality: string | null;
  scores: Record<string, { score: number | null; confidence: string }> | null;
}

function score(w: W, name: string) {
  const s = w.scores?.[name];
  if (!s || s.score === null || s.score === undefined) {
    // Null means "not enough evidence to judge", never "no". Rendered as a
    // dash so it cannot be read as a low score.
    return <span className="muted" title="not enough evidence to judge">—</span>;
  }
  return <span className={s.score >= 70 ? "ok" : ""}>{s.score.toFixed(0)}</span>;
}

export default function Wallets() {
  const { data, error, loading } = useApi<{ wallets: W[] }>("/wallets?limit=80&order_by=worth");
  if (loading || error || !data) return <Loading error={error} />;
  return (
    <>
      <h1>Wallets</h1>
      <Panel
        title="Wallet intelligence"
        note="A dash means there was not enough evidence to judge — not a score of zero."
      >
        <Table
          head={["Wallet", "Chain", "Worth", "Basis", "Trades", "Smart money", "Bot", "Trader", "Whale", "KOL-like", "Data"]}
          rows={(data.wallets ?? []).map((w) => [
            <span className="mono small">{w.address.slice(0, 10)}…</span>,
            w.chain,
            usd(w.worth_usd),
            w.worth_kind ?? "—",
            num(w.trade_count),
            score(w, "smart_money"),
            score(w, "bot"),
            score(w, "trader"),
            score(w, "whale"),
            score(w, "kol_like"),
            w.quality ?? <span className="muted">no profile</span>,
          ])}
        />
      </Panel>
    </>
  );
}
