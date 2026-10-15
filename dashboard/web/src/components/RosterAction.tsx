// "Remove from Good Wallets" / "Add back to Good Wallets" -- the owner's
// MANUAL roster actions (master prompt 6.2, 2026-10-14).
//
// MEMBERSHIP IS PERMANENT. No sweep, rules wave, rebuild, cleanup or
// retention takes a wallet off the roster; a member whose record no longer
// meets the rule stays with a warning. The only way one leaves is this
// button, and it asks first, NAMING the wallet (CLAUDE.md: "Destructive
// buttons ask first and name what will go"). A removed wallet keeps its
// history, discovery records and trades, and is never added back by the
// rule -- only by "Add back", which asks too.
//
// Both POST the ONE service through its routes (`wallet_roster.remove` /
// `restore`, written by `data/repo.py`); a refusal is the server's own
// sentence (409), shown in the dialog, never a silent no-op.
//
// The dialog is the Track modal's shell (`tw-scrim` / `tw-modal`): mounted
// in document.body (`main` is a size container, so a fixed overlay inside a
// page would cover the page, not the screen), role="dialog" + aria-modal,
// focus in on open, Tab trapped, Escape out, focus back to the opener. It
// leaves the way it arrived (`useLeave`: `data-closing`, then `onClose`),
// as the Track modal does -- it used to vanish mid-frame.

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, ApiError } from "../lib/api";
import { Icon } from "../lib/icons";
import { useLeave } from "../lib/motion";
import { useNickname } from "../lib/nicknames";
import { useRefresh } from "../lib/refresh";
import { toast } from "../lib/toast";
import { Chain, short } from "../lib/ui";
import { verdictWords } from "../lib/words";

export type RosterMode = "remove" | "restore";

const FOCUSABLE =
  'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), ' +
  'a[href], [tabindex]:not([tabindex="-1"])';

const TITLE: Record<RosterMode, string> = {
  remove: "Remove from Good Wallets",
  restore: "Add back to Good Wallets",
};

/** The route each action posts to (a test holds them to the API's). */
export const rosterPath = (chain: string, address: string, mode: RosterMode) =>
  `/wallets/${chain}/${address}/roster/${mode}`;

export function RosterDialog({ chain, address, mode, onClose, onDone }: {
  chain: string; address: string; mode: RosterMode;
  onClose: () => void;
  /** After the server said yes. */
  onDone?: () => void;
}) {
  const nick = useNickname(address);
  const who = nick ?? short(address, 6, 4);
  // Every list on the page re-reads (the Good list, its header, the change
  // log and the Removed list ride different reads).
  const { refreshNow } = useRefresh();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const { leaving, leave } = useLeave(onClose);
  const closeRef = useRef(leave);
  closeRef.current = leave;

  // Focus in, Tab trapped, Escape out, focus back to the opener. Once.
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const t = window.setTimeout(() => {
      const first = box.current?.querySelector<HTMLElement>(FOCUSABLE);
      (first ?? box.current)?.focus();
    }, 0);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        closeRef.current();
        return;
      }
      if (e.key !== "Tab" || !box.current) return;
      const items = Array.from(box.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.clearTimeout(t);
      window.removeEventListener("keydown", onKey, true);
      opener?.focus?.();
    };
  }, []);

  const go = async () => {
    // A dialog on its way out takes no submit (the review, 2026-10-15, L3):
    // Escape then a quick Enter in the note still removed the wallet after
    // the owner had dismissed the dialog. The CSS stops the pointer.
    if (leaving) return;
    setBusy(true);
    setErr(null);
    try {
      await api.post(rosterPath(chain, address, mode),
                     { note: note.trim() || undefined });
      toast.ok(mode === "remove" ? `${who} removed from Good Wallets`
                                 : `${who} added back to Good Wallets`);
      refreshNow();
      onDone?.();
      leave();
    } catch (e) {
      // The server's own sentence: "not on the Good Wallets roster", ...
      setErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const body = (
    // React events bubble through a portal to the row that opened it --
    // a table row whose click opens the wallet -- so they stop here.
    <div className="tw-scrim" onClick={(e) => e.stopPropagation()}
         data-closing={leaving || undefined}
         onMouseDown={(e) => { if (e.target === e.currentTarget) leave(); }}>
      <div className="tw-modal roster-dialog" role="dialog" aria-modal="true"
           aria-labelledby="roster-dialog-title" ref={box} tabIndex={-1}
           data-closing={leaving || undefined}
           onClick={(e) => e.stopPropagation()}>
        <header className="tw-head">
          <h2 id="roster-dialog-title">{TITLE[mode]}</h2>
          <button className="ghost icon-btn" aria-label="Close" title="Close (Esc)"
                  onClick={leave}>
            <Icon name="close" size={16} />
          </button>
        </header>
        <p className="roster-who">
          <b>{who}</b> <Chain chain={chain} /> <code title={address}>{short(address, 8, 8)}</code>
        </p>
        {mode === "remove" ? (
          <p className="muted small">
            It leaves Good Wallets now and is <b>never added back automatically</b>,
            however its record moves. Its history, discovery records and trades
            are kept. You can add it back from its page or the "Removed by you"
            list on Good Wallets.
          </p>
        ) : (
          <p className="muted small">
            It rejoins Good Wallets now. If its record no longer meets the rule,
            it carries that warning until it does.
          </p>
        )}
        <form className="tw-form" onSubmit={(e) => { e.preventDefault(); void go(); }}>
          <label className="tw-field">
            Note (optional, kept with the action)
            <input value={note} maxLength={300} onChange={(e) => setNote(e.target.value)}
                   placeholder={mode === "remove" ? "why it is leaving" : "why it is coming back"} />
          </label>
          <div className="tw-actions">
            <button type="submit" className={mode === "remove" ? "danger" : "primary"}
                    disabled={busy || leaving}>
              {busy ? "saving…" : mode === "remove" ? `Remove ${who}` : `Add back ${who}`}
            </button>
            <button type="button" className="ghost" onClick={leave}>Cancel</button>
            {err && <span className="action failed" role="alert">{err}</span>}
          </div>
        </form>
      </div>
    </div>
  );
  return createPortal(body, document.body);
}

/** One stored warning on a member (`wallet_roster.warnings`, the server's
 *  ONE reading): its verdict no longer meets the rule (since when, and
 *  why), or its recent form is weak. A member stays a member either way. */
export interface RosterWarning {
  kind: "lapsed" | "form" | string;
  text: string;
  /** When it fell under the rule; null when that is not known -- a wallet
   *  added back already under it ("under the rule when added back"). */
  since: number | null;
  /** When it was FOUND under the rule (the pass, or the add-back). */
  at?: number | null;
  label: string | null;
  why: string | null;
}

const dayOf = (ts: number) =>
  new Date(ts * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** "Under the rule since 12 Oct: lifetime promising, under consistent" --
 *  the state and its DATE first, in bold, so a two-line clamp can only cut
 *  the reason (the wallet-pages QA, M6: at 768 the line stopped at "no
 *  longer meets the rule since…", before the date), the engine's words in
 *  plain lower case (M10), the whole sentence on hover. Nothing when there
 *  is no warning: never an empty "ok". */
export function RosterWarnings({ warnings }: { warnings?: RosterWarning[] | null }) {
  if (!warnings?.length) return null;
  return (
    <>
      {warnings.map((w) => {
        const head = w.kind === "lapsed" && w.since
          ? `Under the rule since ${dayOf(w.since)}`
          : `${w.text.charAt(0).toUpperCase()}${w.text.slice(1)}${w.since ? ` since ${dayOf(w.since)}` : ""}`;
        const why = verdictWords(w.why);
        const text = `${head}${why ? `: ${why}` : ""}`;
        return (
          <span key={w.kind} className="gw-warn"
                title={`${text}. Still on Good Wallets: membership is permanent until it is removed by hand.`}>
            <b>{head}</b>{why ? `: ${why}` : ""}
          </span>
        );
      })}
    </>
  );
}

/** The button that opens the dialog: "remove" on a Good wallets row and in
 *  a member's ••• menu, "add back" for a wallet the owner removed. */
export function RosterButton({ chain, address, mode, onDone, className, label }: {
  chain: string; address: string; mode: RosterMode;
  onDone?: () => void; className?: string; label?: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className={className ?? (mode === "remove" ? "tiny ghost danger-text" : "tiny")}
              title={TITLE[mode]} aria-haspopup="dialog"
              onClick={(e) => { e.stopPropagation(); setOpen(true); }}>
        {label ?? (mode === "remove" ? "remove" : "add back")}
      </button>
      {open && (
        <RosterDialog chain={chain} address={address} mode={mode}
                      onClose={() => setOpen(false)} onDone={onDone} />
      )}
    </>
  );
}
