// The buttons on a wallet, and one rule: every one of them does something.
//
// §29 says not to create decorative buttons, which sounds obvious and is the
// most commonly broken rule on an admin surface — a [Track] that opens a modal
// that saves to nothing looks identical to one that works. So each control
// here posts to a route, reports what the server actually said, and refreshes
// the thing it changed.

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError } from "../lib/api";
import { exportWallet, setStatus, setWatcher, type Status } from "../lib/intel";
import { Icon } from "../lib/icons";
import { Copy, explorer, useAnchorPopover } from "../lib/ui";
import { TrackButton } from "./TrackWalletModal";

/** What each export format is for, said in the menu beside its name. */
const FORMAT_WORDS: Record<string, string> = {
  xlsx: "Excel workbook",
  csv: "spreadsheet text",
  json: "structured data",
  txt: "plain text",
};

export function ExportMenu({
  label = "Export",
  run,
}: {
  label?: string;
  run: (fmt: string) => Promise<unknown>;
}) {
  const [state, setState] = useState<"idle" | "busy" | "fail" | "cut">("idle");
  const [msg, setMsg] = useState("");
  const menu = useAnchorPopover();

  const go = async (fmt: string) => {
    menu.close();
    setState("busy");
    try {
      const got = (await run(fmt)) as { truncated?: boolean; rows?: number | null } | undefined;
      // A FILE THAT STOPPED AT A CEILING SAYS SO HERE. The Rankings export
      // stopped at 200 rows and nothing anywhere said there were more.
      if (got?.truncated) {
        setState("cut");
        setMsg(`truncated at ${got.rows ?? "the ceiling"} rows — narrow the filters`);
      } else {
        setState("idle");
      }
    } catch (e) {
      setState("fail");
      setMsg(e instanceof ApiError ? e.message : String(e));
    }
  };

  if (state === "busy") return <span className="action busy">preparing…</span>;
  return (
    <span className="export-menu" onClick={(e) => e.stopPropagation()}>
      {/* ONE control, the formats behind it (the 2026-10-25 recovery: four
          bare words beside every list were the busiest thing in its head).
          XLSX first: it is what §11 asked for and what anybody studying
          the dataset in Excel actually wants. The others stay -- a CSV
          opens anywhere and txt is readable in a terminal, and removing a
          working export to add one is not an improvement. The server
          answers 400 naming the formats it has if openpyxl is missing. */}
      <button ref={menu.anchor} className="ghost tiny export-btn" aria-haspopup="menu"
              aria-expanded={menu.open} onMouseDown={menu.mark} onClick={menu.toggle}>
        <Icon name="download" size={14} />
        <span className="export-label">{label}</span>
      </button>
      {menu.portal(
        <div className="row-menu-pop export-pop" role="menu" aria-label={`${label} as`}
             style={menu.at ?? undefined} onMouseDown={menu.mark}>
          {["xlsx", "csv", "json", "txt"].map((f) => (
            <button key={f} role="menuitem" className="ghost export-fmt" onClick={(e) => {
              e.stopPropagation();
              go(f);
            }}>
              <span>{f}</span>
              <em>{FORMAT_WORDS[f]}</em>
            </button>
          ))}
        </div>,
      )}
      {state === "fail" && <span className="action failed">{msg.slice(0, 40)}</span>}
      {state === "cut" && <span className="action failed" title={msg}>{msg}</span>}
    </span>
  );
}

/**
 * Move one wallet through the lifecycle (§20, §21).
 *
 * The reason box is not optional decoration: `wallet_status_events` stores who
 * changed it and why, and a status history of seven moves with no reasons is
 * an audit trail that answers "when" and nothing else.
 */
export function StatusControl({
  chain,
  address,
  current,
  onDone,
  compact,
}: {
  chain: string;
  address: string;
  current?: Status;
  onDone?: () => void;
  compact?: boolean;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [reason, setReason] = useState("");

  const move = async (status: Status) => {
    setBusy(status);
    setErr(null);
    try {
      await setStatus(chain, address, { status, reason: reason || undefined });
      setReason("");
      onDone?.();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  // The row gets the two moves somebody actually makes while scanning a list;
  // the full lifecycle lives on the dossier. Five buttons per row wrapped onto
  // two lines and turned a fifty-row table into a list of cards.
  const offer: Status[] = compact
    ? ["CANDIDATE", "WATCHER"]
    : ["INTERESTING", "CANDIDATE", "WATCHER", "REVIEWED", "IGNORED", "SNOOZED"];

  return (
    <span className="status-control" onClick={(e) => e.stopPropagation()}>
      {!compact && (
        <input
          className="reason"
          placeholder="why (stored with the change)"
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      )}
      {offer.map((s) => (
        <button
          key={s}
          className={current === s ? "active tiny" : "tiny"}
          disabled={busy !== null || current === s}
          title={current === s ? "already here" : `move to ${s}`}
          onClick={() => move(s)}
        >
          {busy === s ? "…" : s.toLowerCase()}
        </button>
      ))}
      {err && <span className="action failed">{err.slice(0, 48)}</span>}
    </span>
  );
}

export function WatcherControl({
  chain,
  address,
  status,
  onDone,
}: {
  chain: string;
  address: string;
  status?: string | null;
  onDone?: () => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const act = async (action: string) => {
    setBusy(action);
    setErr(null);
    try {
      await setWatcher(chain, address, { action });
      onDone?.();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  };

  const actions =
    status === "active"
      ? ["pause", "remove"]
      : status === "paused"
        ? ["resume", "remove"]
        : ["add"];

  return (
    <span onClick={(e) => e.stopPropagation()}>
      {actions.map((a) => (
        <button key={a} className="tiny" disabled={busy !== null} onClick={() => act(a)}>
          {busy === a ? "…" : a}
        </button>
      ))}
      {status && status !== "active" && (
        <em className="muted small"> ({status} — history kept)</em>
      )}
      {err && <span className="action failed">{err.slice(0, 48)}</span>}
    </span>
  );
}

/** Everything you can do to a wallet from a row. §29. */
export function WalletActions({
  chain,
  address,
  status,
  onDone,
  compare,
}: {
  chain: string;
  address: string;
  status?: Status;
  onDone?: () => void;
  compare?: { on: boolean; toggle: () => void };
}) {
  const nav = useNavigate();
  const link = explorer(chain, "addr", address);
  return (
    <span className="row-actions" onClick={(e) => e.stopPropagation()}>
      <button className="tiny" onClick={() => nav(`/admin/wallets/${chain}/${address}`)}>
        open
      </button>
      {/* Owner section 39: Track opens the small in-page modal (nickname,
          alerts, bars, room) and posts to the ONE tracking service -- it
          used to navigate to the wallet page's scheduled-digest form. */}
      <TrackButton chain={chain} address={address} onTracked={() => onDone?.()} />
      <StatusControl chain={chain} address={address} current={status}
                     onDone={onDone} compact />
      <ExportMenu label="" run={(f) => exportWallet(chain, address, f)} />
      <Copy value={address} />
      {link && (
        <a href={link} target="_blank" rel="noreferrer" className="button-link tiny ghost">
          explorer
        </a>
      )}
      {compare && (
        <button
          className={compare.on ? "tiny active" : "tiny"}
          title="add to the comparison"
          onClick={compare.toggle}
        >
          {compare.on ? "comparing" : "compare"}
        </button>
      )}
    </span>
  );
}

/**
 * OPEN + ••• (the .165 brief). A table row carried nine inline buttons --
 * open, track, candidate, watcher, txt, csv, json, copy, explorer -- which
 * was most of the row's width. Open stays; the rest sit behind one toggle.
 *
 * The menu is FIXED and portalled (`useAnchorPopover`). It was a <details>
 * with an absolute popover, which a boxed table's scroll box clipped and
 * grew a scrollbar for; and its `summary.tiny` matched no button rule, so
 * "•••" was bare text beside a real "open" button. Events from the portal
 * still bubble through React to this span, which stops them, so a press in
 * the menu never opens the row underneath.
 */
export function WalletRowActions({
  chain, address, status, onDone,
}: {
  chain: string; address: string; status?: Status; onDone?: () => void;
}) {
  const nav = useNavigate();
  const menu = useAnchorPopover();
  return (
    <span className="row-actions" onClick={(e) => e.stopPropagation()}>
      <button className="tiny" onClick={() => nav(`/admin/wallets/${chain}/${address}`)}>
        open
      </button>
      <button ref={menu.anchor} className="tiny ghost icon-only" title="More actions"
              aria-label="More actions" aria-haspopup="menu" aria-expanded={menu.open}
              onMouseDown={menu.mark} onClick={menu.toggle}>
        <Icon name="more" size={14} />
      </button>
      {menu.portal(
        <div className="row-menu-pop" role="menu" aria-label="Wallet actions"
             style={menu.at ?? undefined} onMouseDown={menu.mark}>
          <WalletActions chain={chain} address={address} status={status} onDone={onDone} />
        </div>,
      )}
    </span>
  );
}
