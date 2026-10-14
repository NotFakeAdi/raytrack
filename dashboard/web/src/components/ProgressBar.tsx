// A progress bar that shows the REAL value (the 2026-10-14 UX brief:
// "determinate with the real value, a subtle sheen inside the fill ONLY
// while running, static under reduced motion, labelled for screen
// readers").
//
// The fill is the fraction actually done -- never an animation standing in
// for one -- and an unknown fraction draws NO fill rather than a guess. It
// is scaled, never resized (a transition on `width` re-lays-out the page
// every frame). While the work runs, a soft highlight sweeps inside the
// fill; `prefers-reduced-motion` stops it, and the fill alone still says
// how far. The percentage is floored, so 99.6% is never shown as done.

export interface ProgressBarProps {
  /** Work done, in the units of `max`. null/undefined: not known yet. */
  value: number | null | undefined;
  /** The whole. Defaults to 100 (so `value` is a percentage). */
  max?: number;
  /** The work is moving right now: the sheen sweeps inside the fill. */
  running?: boolean;
  /** What a screen reader hears: "Holder scan progress". */
  label: string;
  /** The value in words for a screen reader: "120 of 300 wallets". */
  valueText?: string;
  /** Status only: done is "ok", paused "warn", failed "bad". */
  tone?: "accent" | "ok" | "warn" | "bad";
  /** Draw the percentage beside the bar. */
  showValue?: boolean;
  size?: "sm" | "md";
}

export function ProgressBar({ value, max = 100, running = false, label, valueText,
                              tone = "accent", showValue = false, size = "md" }: ProgressBarProps) {
  const v = typeof value === "number" && Number.isFinite(value) && max > 0
    ? Math.min(max, Math.max(0, value)) : null;
  const f = v === null ? 0 : v / max;
  const percent = f >= 1 ? 100 : Math.floor(f * 100);
  const words = valueText ?? (v === null ? "not known yet" : `${percent}%`);
  return (
    <div className={size === "sm" ? "pbar pbar-sm" : "pbar"} data-tone={tone}
         data-running={running || undefined}>
      <div className="pbar-track" role="progressbar" aria-label={label}
           aria-valuemin={v === null ? undefined : 0}
           aria-valuemax={v === null ? undefined : max}
           aria-valuenow={v ?? undefined}
           aria-valuetext={running ? `${words}, running` : words}>
        <span className="pbar-fill" style={{ "--pbar": f } as React.CSSProperties} />
      </div>
      {showValue && (
        <span className="pbar-value" aria-hidden="true">{v === null ? "—" : `${percent}%`}</span>
      )}
    </div>
  );
}

export default ProgressBar;
