// ADD NICKNAME / EDIT NICKNAME, wherever a wallet is shown (section 38).
//
// ONE small popover for every surface: `WalletLink` mounts a pencil beside
// each address, the wallet page and the quick view mount the same one in
// their headers. The popover is portalled to <body> and positioned
// `fixed` from the pencil: inside a table it would be clipped by the
// scroller, and `main` is a container (dashboard.md), so a fixed child of
// it is placed against `main`, not the window.
//
// Keyboard: the pencil is a real button (Tab reaches it even while it is
// faded), the field takes focus on open, Enter saves, Escape closes and
// gives focus back to the pencil. Clicks inside never reach a clickable
// table row underneath -- React bubbles portal events through the React
// tree, so a row's onClick would otherwise open the wallet mid-edit.
//
// Removing a name asks first and names what will go (CLAUDE.md:
// destructive buttons ask first). Nothing else about the wallet changes.

import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { saveNickname, useNickname } from "../lib/nicknames";
import { usePresence } from "../lib/motion";
import { Icon } from "../lib/icons";

function shortAddr(a: string): string {
  return a.length > 12 ? `${a.slice(0, 6)}…${a.slice(-4)}` : a;
}

const POP_WIDTH = 280;

export function NicknameEditor({
  address,
  showLabel = false,
  className,
}: {
  address: string;
  /** Print "Add nickname" / "Edit" beside the pencil (headers); a bare
   *  pencil in lists. */
  showLabel?: boolean;
  className?: string;
}) {
  const name = useNickname(address);
  const [open, setOpen] = useState(false);
  // The box leaves the way it came, however it closes -- Save, Cancel,
  // Escape, a press elsewhere or the pencil again (the review, 2026-10-15,
  // L4: it vanished mid-frame).
  const pop = usePresence(open);
  const btn = useRef<HTMLButtonElement>(null);
  const verb = name ? "Edit nickname" : "Add nickname";
  if (!address) return null;
  return (
    <>
      <button
        type="button"
        ref={btn}
        className={`nick-edit${showLabel ? " labelled" : ""}${className ? ` ${className}` : ""}`}
        title={name ? `${verb} (now “${name}”)` : verb}
        aria-label={`${verb} for wallet ${shortAddr(address)}`}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={(e) => {
          // A pencil inside a link or a clickable row must not navigate.
          e.preventDefault();
          e.stopPropagation();
          setOpen((v) => !v);
        }}
      >
        <Icon name="pencil" size={13} />
        {showLabel && <span className="nick-edit-word">{name ? "Edit" : "Add nickname"}</span>}
      </button>
      {pop.mounted && (
        <NicknamePopover
          address={address}
          name={name}
          anchor={btn.current}
          closing={pop.closing}
          onClose={() => {
            setOpen(false);
            btn.current?.focus();
          }}
        />
      )}
    </>
  );
}

function NicknamePopover({
  address,
  name,
  anchor,
  closing = false,
  onClose,
}: {
  address: string;
  name: string | null;
  anchor: HTMLElement | null;
  /** On its way out: drawn, but it takes no save. */
  closing?: boolean;
  onClose: () => void;
}) {
  const [value, setValue] = useState(name ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const id = useId();

  // Placed under the pencil, flipped above it near the bottom of the
  // window, kept inside the window's width; and kept there while anything
  // scrolls (capture: the scroller is usually a table, not the window).
  useLayoutEffect(() => {
    const place = () => {
      if (!anchor) return;
      const r = anchor.getBoundingClientRect();
      const h = box.current?.offsetHeight ?? 160;
      const left = Math.max(8, Math.min(r.left, window.innerWidth - POP_WIDTH - 8));
      const below = r.bottom + 6;
      const top = below + h > window.innerHeight - 8
        ? Math.max(8, r.top - h - 6) : below;
      setPos({ top, left });
    };
    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
    };
  }, [anchor]);

  // Focus once the box is PLACED: on the first render it is
  // visibility:hidden (no position yet), and a hidden field refuses focus,
  // so focusing on mount left the caret on the pencil and Enter closed the
  // box instead of saving what was typed.
  const focused = useRef(false);
  useEffect(() => {
    if (!pos || focused.current) return;
    focused.current = true;
    field.current?.focus();
    field.current?.select();
  }, [pos]);

  // A press anywhere else closes it, the way a menu does.
  useEffect(() => {
    const down = (e: MouseEvent) => {
      const t = e.target as Node;
      if (box.current?.contains(t) || anchor?.contains(t)) return;
      onClose();
    };
    document.addEventListener("mousedown", down);
    return () => document.removeEventListener("mousedown", down);
  }, [anchor, onClose]);

  const save = async (next: string) => {
    if (closing) return;
    setBusy(true);
    setError(null);
    try {
      await saveNickname(address, next);
      onClose();
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : "The nickname could not be saved.");
      setBusy(false);
    }
  };

  const trimmed = value.trim();
  return createPortal(
    <div
      ref={box}
      className="nick-pop"
      data-closing={closing || undefined}
      role="dialog"
      aria-modal="false"
      aria-labelledby={`${id}-t`}
      style={pos ? { top: pos.top, left: pos.left, width: POP_WIDTH }
                 : { visibility: "hidden", width: POP_WIDTH }}
      onClick={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === "Escape") {
          e.preventDefault();
          onClose();
        }
      }}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!busy && trimmed && trimmed !== name) void save(trimmed);
        }}
      >
        <div className="nick-pop-head">
          <label id={`${id}-t`} htmlFor={`${id}-f`}>
            {name ? "Edit nickname" : "Add nickname"}
          </label>
          <span className="mono muted small" title={address}>{shortAddr(address)}</span>
        </div>
        <input
          id={`${id}-f`}
          ref={field}
          value={value}
          maxLength={32}
          placeholder="e.g. UncleWhale"
          autoComplete="off"
          spellCheck={false}
          disabled={busy}
          onChange={(e) => setValue(e.target.value)}
        />
        {asking ? (
          <div className="nick-pop-actions" role="group" aria-label="Confirm removal">
            <span className="small">Remove “{name}”?</span>
            <button type="button" className="tiny danger" disabled={busy}
                    onClick={() => void save("")}>Yes, remove</button>
            <button type="button" className="tiny ghost" disabled={busy}
                    onClick={() => setAsking(false)}>Keep</button>
          </div>
        ) : (
          <div className="nick-pop-actions">
            <button type="submit" className="tiny primary"
                    disabled={busy || !trimmed || trimmed === name}>
              {busy ? "Saving…" : "Save"}
            </button>
            {name && (
              <button type="button" className="tiny" disabled={busy}
                      onClick={() => setAsking(true)}>Remove</button>
            )}
            <button type="button" className="tiny ghost" onClick={onClose}>Cancel</button>
          </div>
        )}
        {error && <p className="bad small" role="alert">{error}</p>}
        <p className="muted small nick-pop-note">
          One name on every page, card and export. The address stays the wallet's identity.
        </p>
      </form>
    </div>,
    document.body,
  );
}
