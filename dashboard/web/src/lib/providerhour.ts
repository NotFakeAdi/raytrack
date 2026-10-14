// How a provider did over the last hour, in ONE word, from calls the bot
// already made (`data.usage.summary(hours=1)`: /command's `providers` and
// /health's `providers_1h` are the same read).
//
// The Command Centre decided this word inline, and the Providers page
// decided "answering" on its own -- from the registry alone, whose keyless
// rows are always "ok". In one QA session geckoterminal answered 5 of 5
// calls with a 429: the Command Centre said RATE LIMITED and Providers
// said, in green, "All configured providers answering" (the 2026-10-14 UX
// brief's review, M2). Two places deciding one fact drift; both read this.

export interface HourUsage {
  calls?: number | null;
  failures?: number | null;
  rate_limited?: number | null;
}

export type HourWord = "RATE LIMITED" | "FAILING" | "DEGRADED" | "OK";

/** Any 429 is RATE LIMITED; over half the calls failing is FAILING, over a
 *  tenth DEGRADED. Call it only for a provider that WAS called: no calls is
 *  not OK, it is nothing measured. */
export function hourWord(p: HourUsage): HourWord {
  const calls = p.calls ?? 0;
  const bad = calls ? (p.failures ?? 0) / calls : 0;
  return (p.rate_limited ?? 0) > 0 ? "RATE LIMITED"
    : bad > 0.5 ? "FAILING" : bad > 0.1 ? "DEGRADED" : "OK";
}
