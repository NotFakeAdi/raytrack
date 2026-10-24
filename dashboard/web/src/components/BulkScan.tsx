// BULK SCAN on the Discovery page (owner, 2026-10-17: "paste any number of
// contract addresses at once and have RayTrack scan them sequentially (one
// by one) in the background"). A textarea that counts the addresses as they
// are pasted, the scan mode, and ONE press that queues them all as one job
// (POST /discovery/bulk-scan). The page's job card (ScanProgress) then
// shows "Scanning 4 of 12: $TOKEN — 19 notable wallets saved so far" on the
// page's one queue read -- this component polls nothing.

import { useMemo, useState } from "react";
import { api, ApiError } from "../lib/api";
import { toast } from "../lib/toast";
import { num } from "../lib/ui";

/** The server's parser (`audit.command.extract_all_token_addresses`),
 *  mirrored ONLY for the live count: the server parses again and decides. */
const ANY_ADDRESS = /(?<![0-9A-Za-z])(0x[0-9a-fA-F]{40})(?![0-9A-Za-z])|(?<![1-9A-HJ-NP-Za-km-z])([1-9A-HJ-NP-Za-km-z]{32,44})(?![1-9A-HJ-NP-Za-km-z])/g;

export function countAddresses(text: string): number {
  const seen = new Set<string>();
  for (const m of text.matchAll(ANY_ADDRESS)) {
    const a = m[1] ?? m[2];
    seen.add(a.startsWith("0x") ? a.toLowerCase() : a);
  }
  return seen.size;
}

type Mode = "both" | "holders" | "traders";
const MODES: [Mode, string][] = [["both", "Both"], ["holders", "Notable holders"], ["traders", "Top traders"]];

interface BulkAnswer {
  batch_id: number | null; queued_count: number; skipped_count: number;
  skipped_by_reason?: Record<string, number>; mode_words?: string;
}

export default function BulkScan({ onQueued }: { onQueued: () => void }) {
  const [text, setText] = useState("");
  const [mode, setMode] = useState<Mode>("both");
  const [force, setForce] = useState(false);
  const [busy, setBusy] = useState(false);
  const [last, setLast] = useState<BulkAnswer | null>(null);
  const [stopped, setStopped] = useState<number | null>(null);
  const n = useMemo(() => countAddresses(text), [text]);

  const submit = async () => {
    setBusy(true);
    try {
      const got = await api.post<BulkAnswer>("/discovery/bulk-scan",
                                             { raw_input: text, mode, force });
      setLast(got);
      if (got.batch_id) {
        toast.ok(`Bulk scan queued: ${got.queued_count} token${got.queued_count === 1 ? "" : "s"}`
                 + (got.skipped_count ? `, ${got.skipped_count} skipped` : ""));
        setText("");
      } else {
        toast.err("Nothing new to scan in that paste");
      }
      onQueued();
    } catch (e) {
      toast.err(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  // CANCEL BATCH (owner, 2026-10-25): the waiting contracts of the paste just
  // queued are cancelled (kept, with the reason); the one being scanned
  // finishes. The same service as Telegram's /cancelscan and the job card's
  // Cancel (`discovery_queue.cancel_batch`).
  const cancelBatch = async () => {
    if (!last?.batch_id) return;
    setBusy(true);
    try {
      const got = await api.post<{ cancelled: number }>("/discovery/cancel-batch",
                                                       { batch_id: last.batch_id });
      setStopped(last.batch_id);
      toast.ok(`Bulk scan #${last.batch_id} cancelled: ${got.cancelled} waiting contract${got.cancelled === 1 ? "" : "s"} will not be scanned`);
      onQueued();
    } catch (e) {
      toast.err(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <details className="bulk-scan">
      <summary>Bulk scan — paste many contracts</summary>
      <div className="bulk-body">
        <label className="lfield bulk-input">
          <span>Contract addresses</span>
          <textarea rows={5} value={text} spellCheck={false}
                    placeholder="One per line, or separated by commas or spaces. Links from DexScreener, Birdeye, pump.fun or an explorer work too."
                    onChange={(e) => setText(e.target.value)} />
        </label>
        <div className="bulk-row">
          <span className={`pill ${n ? "on" : ""}`}>
            {num(n)} contract address{n === 1 ? "" : "es"} detected
          </span>
          <span className="tabs" role="group" aria-label="Scan mode">
            {MODES.map(([k, label]) => (
              <button key={k} type="button" className={mode === k ? "active" : ""}
                      aria-pressed={mode === k} onClick={() => setMode(k)}>{label}</button>
            ))}
          </span>
          <label className="small bulk-force"
                 title="Contracts scanned in the last 15 minutes are skipped as fresh unless this is ticked">
            <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />
            {" "}rescan fresh ones too
          </label>
          <button className="primary" disabled={busy || n === 0} onClick={() => void submit()}>
            {busy ? "Queueing…" : `Scan all (${num(n)} detected)`}
          </button>
          {last?.batch_id && stopped !== last.batch_id && (
            <button className="ghost" disabled={busy} onClick={() => void cancelBatch()}
                    title="Stop this paste: the waiting contracts are cancelled; the one being scanned finishes">
              Cancel queued scans
            </button>
          )}
        </div>
        <p className="muted small">
          Scanned one at a time in the background, a pause between each, so no
          provider is hit in a burst. Each address is scanned on its own chain:
          Solana mints on Solana, an 0x contract on the EVM chain it lives on.
          A token a Good or tracked wallet holds is flagged in Telegram as soon
          as its scan lands.
        </p>
        {last && (last.skipped_count > 0 || !last.batch_id) && (
          <p className="muted small">
            Last paste: {num(last.queued_count)} queued
            {last.skipped_count ? ` · skipped: ${Object.entries(last.skipped_by_reason ?? {})
              .map(([k, v]) => `${v} ${k}`).join(", ")}` : ""}
          </p>
        )}
      </div>
    </details>
  );
}
