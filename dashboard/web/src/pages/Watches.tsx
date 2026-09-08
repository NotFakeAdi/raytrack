import { useState } from "react";
import { Confirm, Loading, Panel, Table, ago, num, useApi } from "../lib/ui";
import { api } from "../lib/api";

interface W {
  mint: string; symbol: string | null; chain: string; until: number;
  seconds_left: number; alerts: number; rooms: number | null;
  missing_signals: string[];
}

export default function Watches() {
  const [scope, setScope] = useState<"active" | "history">("active");
  const { data, error, loading } = useApi<{ watches: W[] }>(`/watches?scope=${scope}`, [scope]);

  async function stop(mint: string) {
    // The same service function /unwatch calls. There is no second code path.
    await api.post("/watches/stop", { mint, chat_id: null });
  }

  if (loading || error || !data) return <Loading error={error} />;
  return (
    <>
      <h1>Watches</h1>
      <div className="tabs">
        <button className={scope === "active" ? "active" : ""} onClick={() => setScope("active")}>Active</button>
        <button className={scope === "history" ? "active" : ""} onClick={() => setScope("history")}>History</button>
      </div>
      <Panel
        title={scope === "active" ? "Running now" : "Every watch ever started"}
        note="Buttons here call the same service functions the Telegram commands do."
      >
        <Table
          head={["Token", "Chain", "Rooms", "Alerts", "Ends in", "Cannot look for", ""]}
          rows={(data.watches ?? []).map((w) => [
            <span className="mono small">{w.symbol ?? w.mint?.slice(0, 10)}</span>,
            w.chain,
            num(w.rooms),
            num(w.alerts),
            w.seconds_left ? ago(Math.floor(Date.now() / 1000) - w.seconds_left) : "—",
            w.missing_signals?.length ? <span className="warn">{w.missing_signals.join(", ")}</span> : <span className="ok">—</span>,
            <Confirm label="Stop" onConfirm={() => stop(w.mint)} />,
          ])}
          empty={scope === "active" ? "No watches running." : "No watch history yet."}
        />
      </Panel>
    </>
  );
}
