// Start a watch from the dashboard, in a room the bot actually serves.
//
// `/watches/start` is the same function `/watch` runs, and it needs a room:
// the dashboard has none of its own, which is why no page offered a Watch
// button before. The rooms come from `/rooms` (the access list and the
// configured alert rooms), never from a typed id. Starting a watch reads the
// token's market once -- the same cost as /watch in Telegram -- so it is a
// button somebody presses, not something a page does on open.

import { useState } from "react";
import { ApiError, api } from "../lib/api";
import { useLive, REFRESH } from "../lib/refresh";

const DURATIONS: [string, number][] = [
  ["1 hour", 3600], ["6 hours", 21600], ["24 hours", 86400], ["3 days", 259200],
];

interface Room { id: string; title: string | null; role?: string | null }

export default function WatchButton({ mint, onDone }: { mint: string; onDone?: () => void }) {
  const [open, setOpen] = useState(false);
  const rooms = useLive<{ rooms: Room[] }>("/rooms", { interval: REFRESH.fixed, skip: !open });
  const [room, setRoom] = useState("");
  const [secs, setSecs] = useState(86400);
  const [state, setState] = useState<"idle" | "busy" | "ok" | "fail">("idle");
  const [msg, setMsg] = useState("");
  const [noBuys, setNoBuys] = useState<string | null>(null);

  const list = rooms.data?.rooms ?? [];
  const chosen = room || list[0]?.id || "";

  const run = async () => {
    setState("busy");
    setMsg("");
    setNoBuys(null);
    try {
      const r = await api.post<{ ok?: boolean; reason?: string; extended?: boolean;
                                 sweepable?: boolean; no_buys?: string | null }>(
        "/watches/start", { mint, chat_id: Number(chosen), seconds: secs });
      if (r?.ok === false) {
        setState("fail");
        setMsg(r.reason ?? "refused");
      } else {
        setState("ok");
        setMsg(r?.extended ? "extended" : "watching");
        onDone?.();
        // THE SERVICE'S ANSWER, SAID (`watch_service.start`'s `no_buys`).
        // A watch placed on BNB or Robinhood is stored, listed and priced
        // and can never alert; a plain "watching" that closed itself in
        // 1.5s let silence read as a quiet market. It stays open until
        // dismissed when there is something to say.
        if (r?.sweepable === false) {
          setNoBuys(r.no_buys || "nothing sweeps this chain for buys, so this watch cannot alert on a wallet");
        } else {
          window.setTimeout(() => { setOpen(false); setState("idle"); }, 1500);
        }
      }
    } catch (e) {
      setState("fail");
      setMsg(e instanceof ApiError ? e.message : String(e));
    }
  };

  if (!open) return <button className="primary" onClick={() => setOpen(true)}>Watch</button>;
  return (
    <span className="confirm" style={{ color: "var(--text)" }}>
      <select value={chosen} onChange={(e) => setRoom(e.target.value)} aria-label="Room"
              disabled={!list.length}>
        {!list.length && <option value="">{rooms.state === "loading" ? "loading rooms…" : "no rooms known"}</option>}
        {list.map((r) => (
          <option key={r.id} value={r.id}>
            {(r.title ?? `Group ${r.id}`) + (r.role && r.title && r.title !== r.role ? ` · ${r.role}` : "")}
          </option>
        ))}
      </select>
      <select value={secs} onChange={(e) => setSecs(Number(e.target.value))} aria-label="Duration">
        {DURATIONS.map(([l, v]) => <option key={v} value={v}>{l}</option>)}
      </select>
      <button className="primary" disabled={!chosen || state === "busy"} onClick={run}>
        {state === "busy" ? "starting…" : "Start watch"}
      </button>
      <button className="ghost" onClick={() => { setOpen(false); setState("idle"); setNoBuys(null); }}>
        {state === "ok" ? "Close" : "Cancel"}
      </button>
      {state === "ok" && !noBuys && <span className="ok">{msg}</span>}
      {state === "ok" && noBuys && (
        <span className="warn" title={noBuys}>{msg} · cannot alert — {noBuys}</span>
      )}
      {state === "fail" && <span className="bad" title={msg}>failed — {msg.slice(0, 60)}</span>}
    </span>
  );
}
