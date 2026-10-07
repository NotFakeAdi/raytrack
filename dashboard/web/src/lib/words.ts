// UPPER_SNAKE as a sentence, for any server word a page has no table for.
//
// It lived in `pages/AutonomousCommon.tsx` and three surviving pages
// imported it from there; that file went with the autonomous engine, so the
// one helper they shared moved here. A status the server sends that nothing
// here knows still RENDERS -- as the raw word, lower-cased -- because a row
// must never vanish for want of a translation.
export const words = (v: string | null | undefined, fallback = "—"): string =>
  v === null || v === undefined || v === ""
    ? fallback
    : String(v).replace(/_/g, " ").toLowerCase();
