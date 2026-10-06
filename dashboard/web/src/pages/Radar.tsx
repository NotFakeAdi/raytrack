// DEX Radar: the scanner.
//
// §3: "Do NOT treat Radar as 'Choose a coin category.' Treat Radar as
// 'Define exact measurable conditions under which a token becomes
// interesting.'" So the page is CHAIN -> CONDITIONS -> the token universe
// being judged, and the tokens are the primary object on it.
//
// §3A: the three big summary cards (Presets / In State Seen / Last Sweep
// Saw) are gone. They were the loudest thing on a page whose subject is a
// list of tokens, and "3" in 48-point type is not worth the fold it cost.
// The same numbers are one line under the heading, where a count belongs.
//
// §3D and §3E: every token carries its VERDICT and, when it failed, the
// ONE bound that stopped it. A list of everything a token is not is not an
// explanation. "Seen" never means "qualified" -- they are different
// columns, because the first is "we looked at it" and the second is "it
// met your conditions", and conflating them is how a funnel flatters
// itself.
//
// Nothing is computed here. The verdicts come from `services/radar.py`,
// which is the same `passes()` the sweep uses -- a second implementation
// in the browser would drift from the one that actually opens watches.

import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api";
import {
  RadarFilters, condOf, bodyOf, type Cond, type Socials, type Tab,
} from "../components/RadarFilters";
import { useUrlState } from "../lib/urlstate";
import { useLive } from "../lib/refresh";
import {
  Action, Badge, Body, Chain, Freshly, Panel, Table, TokenLink, ago, num,
  usd,
} from "../lib/ui";

interface Row {
  chain: string;
  token: string;
  symbol: string | null;
  mc: number | null;
  liquidity: number | null;
  holders: number | null;
  age_sec: number | null;
  dex: string | null;
  dev_sold: boolean | null;
  passed: boolean;
  matched: string[];
  why: string;
  state: string | null;
  // Typed into "Put a token on the radar". It bypasses the filter and
  // the floor, so the row has to say that rather than showing a bare
  // tick somebody would read as "met your conditions".
  hand_picked?: boolean;
  why_here?: string | null;
}

// A preset row carries every bound column too, which is what makes it a
// saved snapshot of the whole configuration rather than a label.
interface Preset { id: number; name: string; chain: string | null;
                   enabled: number; [k: string]: unknown }
interface ChainRow { chain: string; name: string; enabled: boolean }

interface Scan {
  ok: boolean;
  considered: number;
  qualified: number;
  rejected: number;
  why: Record<string, number>;
  rows: Row[];
  filters: string[];
  unfiltered: boolean;
  unfireable: string[];
  // The bound KEYS no row in this universe can answer, so the page can
  // offer to set them aside rather than only warn about them.
  unanswerable: string[];
  // Those keys as words. The page was printing column names.
  labels: Record<string, string>;
  skipped_unanswerable: boolean;
  // Conditions the source gate makes impossible, as sentences.
  conflicts?: string[];
  // The bound keys actually applied (zero floors excluded), for counts.
  conditions?: string[];
  bands: { label: string; n: number; passed: number;
            lo: number | null; hi: number | null }[];
  floor_mc: number;
  floor_liq?: number;
  window_days: number;
  socials: Socials | null;
  presets: Preset[];
  chains: ChainRow[];
  bounds: Record<string, number | string>;
  tabs: Tab[];
  // The WHOLE row, not just its id: the band strip has to be able to
  // say "sizes above your $500k ceiling are not shown", and hiding them
  // silently is what turned a filter into a mystery.
  active: { id: number; min_mc?: number | null;
            max_mc?: number | null } | null;
  watching: {
    rows: { chain: string; token: string; symbol: string | null;
            reason: string | null; source: string;
            started_at: number | null; until: number | null;
            // Figures the watch already holds, or the newest stored
            // reading. Null stays null: a watch nobody has measured
            // has no market cap, and zero would be a different claim.
            latest_mc: number | null; liquidity: number | null;
            holders: number | null; token_age_sec: number | null }[];
    total: number; watchlist: number; radar: number;
  };
}

function hours(sec: number | null): string {
  if (sec == null) return "—";
  if (sec < 3600) return `${Math.round(sec / 60)}m`;
  if (sec < 86400) return `${Math.round(sec / 3600)}h`;
  return `${Math.round(sec / 86400)}d`;
}

// What a token IS, separately from whether it passed. A token can meet
// every condition and already be watched, and the page has to be able to
// say so rather than offering it as a discovery.
export default function Radar() {
  const [chain, setChain] = useUrlState<string>("chain", "");
  const [showRejected, setShowRejected] = useState(false);
  // Which of the one list to look at. "watching" is what the separate
  // panel used to be.
  const [view, setView] = useUrlState<string>("view", "all");
  // In the URL, so a band someone is looking at survives a refresh and
  // can be sent to somebody else.
  const [band, setBand] = useUrlState<string>("band", "");
  // Local, not in the URL: which sizes you are looking at is a glance,
  // not a place -- it should not be a Back step or survive a share.
  const [showAllBands, setShowAllBands] = useState(false);
  // Set aside the conditions this universe cannot answer. In the URL
  // like the band, so the view somebody is looking at survives a
  // refresh and can be sent to someone else.
  const [applyBlind, setApplyBlind] = useUrlState<string>("apply_blind", "");
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  // A MONTH OF LAUNCHES, NOT THE NEWEST PAGE OF THEM. 200 is the
  // SWEEP's per-pass bound, which gets through the window by running
  // every ten minutes; this page runs once and showed 200 of a
  // thirty-day universe as though that were all of it.
  const q = new URLSearchParams({ limit: "2000" });
  if (chain) q.set("chain", chain);
  // INVERTED: the server now sets blind conditions aside by default,
  // because leaving them in silently muted the whole radar. This flag
  // puts them back for somebody who wants the filter applied to the
  // letter.
  if (applyBlind) q.set("skip_unanswerable", "0");
  // PRESSING A BAND ASKS A MARKET-CAP QUESTION, so the market-cap bounds
  // step aside while one is pressed. Otherwise a filter with a $500k
  // ceiling makes the "500k-1M" chip permanently empty, and a $100k
  // floor empties "under 100k" -- which is where nineteen of every
  // twenty launches live.
  if (band) q.set("ignore_mc", "1");
  const live = useLive<Scan>(`/product/radar/scan?${q}`, { interval: 90 });

  const d = live.data;
  const picked = (d?.bands ?? []).find((b) => b.label === band);
  const notJudged = (r: Row) =>
    !!(r as unknown as { not_judged?: boolean }).not_judged;
  const inBand = (r: Row) => {
    if (!picked) return true;
    // A WATCHED TOKEN THE SWEEP NEVER JUDGED IS IN NO BAND. The server
    // counts the bands over the judged universe only, so admitting
    // these into "unpriced" made the table show more rows than the
    // chip said it had considered -- and "unpriced" means a pool
    // nothing could price, which is a different fact from a token
    // this scan never looked at.
    if (notJudged(r)) return false;
    if (picked.label === "unpriced") return r.mc == null;
    if (r.mc == null) return false;
    // `lo` of null means "no lower bound" -- the band for hand-picked
    // tokens worth less than the sweep's floor. Reading it as 0 was
    // fine; reading a MISSING lo as the floor is what made the server
    // count a row into a band the page then filtered out of it.
    return (picked.lo == null || r.mc >= picked.lo)
      && (picked.hi == null || r.mc < picked.hi);
  };
  // THE LIST ALWAYS RESPECTS THE FILTER. A band briefly overrode
  // "show what failed", so that pressing one could show the rejects it
  // had counted -- and the next report was "I have put liquidity
  // minimum 5000, yet there are some plays with liq 4k". Of course:
  // the list was contradicting the filter that produced it, which is
  // worse than the dead end it was fixing.
  //
  // One number could not serve both. Two can: the band shows how many
  // QUALIFY and, when they differ, how many were considered -- so the
  // count you press is the count you get, and the rejects are one
  // labelled click away rather than mixed in unasked.
  // ONE LIST. Reported as "so these 15 tokens are watched or these
  // bottom two? If both then merge them". Both -- `pill` and `DOGINU`
  // were in the watch panel AND in the token table, because they are
  // watched AND on the radar, and nothing on the screen said those
  // were the same two rows. Two panels that overlap without saying so
  // is worse than either on its own.
  //
  // So the watch becomes a COLUMN, and a watched token the sweep never
  // judged joins the same table rather than living in a second one.
  const watchOf = useMemo(() => {
    const m = new Map<string, Scan["watching"]["rows"][number]>();
    for (const w of d?.watching?.rows ?? []) m.set(`${w.chain}:${w.token}`, w);
    return m;
  }, [d?.watching?.rows]);

  // A watched token outside the window has no verdict and no market
  // row. It is shaped as a row so one table can hold it, with every
  // unknown left null -- inventing a market cap to fill a column is
  // the one thing that would make this merge a lie.
  const watchedOnly: Row[] = useMemo(() => {
    const judged = new Set((d?.rows ?? []).map((r) => `${r.chain}:${r.token}`));
    return (d?.watching?.rows ?? [])
      .filter((w) => !judged.has(`${w.chain}:${w.token}`))
      .map((w) => ({
        chain: w.chain, token: w.token, symbol: w.symbol,
        // WHAT THE WATCH ALREADY KNOWS. These rendered as a line of
        // dashes because the row was synthesised with every field
        // null -- "do not invent data" taken so far that it threw
        // away data the bot had been writing for days. Still null
        // where nothing was measured: unknown is not zero.
        mc: w.latest_mc ?? null,
        liquidity: w.liquidity ?? null,
        age_sec: w.token_age_sec ?? null,
        holders: w.holders ?? null,
        dev_sold: null, state: "watching", passed: false,
        matched: [], why: "", not_judged: true,
      } as unknown as Row));
  }, [d?.rows, d?.watching?.rows]);

  const isWatched = (r: Row) => watchOf.has(`${r.chain}:${r.token}`);
  // ONE PIPELINE, so every number on this page describes the list it
  // sits above. `bandSeen` and `bandHidden` used to be read off the
  // raw universe while the table read the merged, view-filtered list,
  // so the note could say "1 shown of 40 considered, 30 did not match"
  // -- three numbers over three different sets -- and "show why" moved
  // nothing, because the VIEW, not the checkbox, was removing them.
  const inView = (r: Row) =>
    view === "watching" ? isWatched(r)
      : view === "matched" ? r.passed
      : true;
  const universe = [...(d?.rows ?? []), ...watchedOnly]
    .filter(inView)
    .filter(inBand);
  // A ROW THAT FAILS THE FILTER IS NOT IN THE LIST.
  //
  // A watched token used to be exempt -- it was here because somebody
  // was watching it, not because it cleared a bar. The effect on a
  // filter that rejects almost everything was a table of nothing BUT
  // watched tokens, each with a red cross beside it, and no launch from
  // the feed anywhere: "why is still there the tokens which I searched
  // for only, No tokenz from dex" and "when the market cap is below
  // parameters, then just remove them".
  //
  // So the exemption is gone. "show what failed" still brings every
  // reject back, watched or not, and the Watching tab still lists
  // everything being watched regardless of the filter -- which is where
  // a watch belongs when it no longer matches.
  const rows = universe.filter((r) => showRejected || r.passed
    || view === "watching");
  // Both from the same pipeline the table ran, so the sentence cannot
  // describe a set the rows do not come from.
  // THE WATCHES, SPLIT BY CHAIN. Only in the watching view: everywhere
  // else the list is one judged universe and cutting it up would hide
  // the ordering that makes it readable. Chains come out in the order
  // they first appear, so the biggest is usually first and nothing is
  // invented to sort by.
  // AND INSIDE A SIZE BRACKET, SPLIT BY AGE. Asked for: "I need
  // different categories on display when I open specific market cap
  // limit to distinguish". Within one market-cap band every row is the
  // same size, so size tells you nothing and age tells you everything --
  // a $40k pool from an hour ago and one from three weeks ago are not
  // the same play. The buckets are the ones the Token age filter
  // already offers, so the page and the filter speak one vocabulary.
  const AGE_BUCKETS: [string, number, number][] = [
    ["Under an hour", 0, 3600],
    ["1–6 hours", 3600, 6 * 3600],
    ["6–24 hours", 6 * 3600, 86400],
    ["1–7 days", 86400, 7 * 86400],
    ["Over a week", 7 * 86400, Infinity],
  ];
  const groupBy = (list: Row[], key: (r: Row) => string, order?: string[]) => {
    const by = new Map<string, Row[]>();
    for (const r of list) {
      const k = key(r);
      (by.get(k) ?? by.set(k, []).get(k)!).push(r);
    }
    const out = [...by.entries()];
    if (order) out.sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
    return out as [string, Row[]][];
  };
  const groups: [string, Row[]][] = (() => {
    if (view === "watching")
      return groupBy(rows, (r) => {
        const c = r.chain || "unknown";
        return c.charAt(0).toUpperCase() + c.slice(1);
      });
    if (picked)
      return groupBy(rows, (r) => {
        if (r.age_sec == null) return "Age not known";
        const b = AGE_BUCKETS.find(([, lo, hi]) =>
          r.age_sec! >= lo && r.age_sec! < hi);
        return b ? b[0] : "Age not known";
      }, [...AGE_BUCKETS.map(([l]) => l), "Age not known"]);
    return [["", rows]];
  })();
  const bandSeen = picked ? universe.length : 0;
  // Said plainly, because a filter that quietly stops applying is worse
  // than one that finds nothing.
  const bandDropsMc = !!picked;
  const bandHidden = picked ? universe.length - rows.length : 0;
  // How many watched tokens a band is setting aside, because they have
  // no size reading to place them with. Saying nothing would just make
  // them vanish.
  const bandMuted = picked
    ? [...(d?.rows ?? []), ...watchedOnly].filter(inView)
        .filter((r) => notJudged(r) && isWatched(r)).length
    : 0;

  // A COLUMN THAT IS EMPTY ON EVERY ROW SHOULD SAY SO ONCE, not render
  // a dash per row in silence. Holders and Dev come from work this bot
  // does to a token AFTER it has a reason to -- a holder audit, and
  // trades by its deployer -- so on a page of launches nobody has
  // looked at yet they are blank by construction, and three columns of
  // dashes read as "broken" rather than "not collected".
  //
  // Only when EVERY row is empty: a column that is filled for some is
  // doing its job, and the per-cell dash already carries its reason.
  const blankCols = rows.length === 0 ? [] : [
    rows.every((r) => r.age_sec == null)
      && ["Age", "the launch feed did not date these — age is read from the deployment, not the pool"],
    rows.every((r) => r.holders == null)
      && ["Holders", "nothing has read the holder list for these — a scan does it"],
    rows.every((r) => r.dev_sold == null)
      && ["Dev", "we have seen no trade by these deployers; absent is not “still holding”"],
    // "Status" went with the merge -- the column is "Watching" now, and
    // naming a column the table does not have was the note describing a
    // page that no longer exists.
  ].filter(Boolean) as [string, string][];

  // AND DROP THEM FROM THE TABLE. Naming a dead column in a footnote
  // while still drawing it is a column of dashes with an apology under
  // it -- three of nine columns on this page were that. The footnote
  // already says which are missing and why, so the table does not have
  // to show them to make the point.
  const COLS = ["Token", "Market cap", "Liquidity", "Age", "Holders",
                "Dev", "Watching", "Meets filter", ""];
  const dropCols = new Set(
    blankCols.map(([name]) => COLS.indexOf(name)).filter((i) => i >= 0));
  const keep = <T,>(cells: T[]) => cells.filter((_, i) => !dropCols.has(i));

  // A BLANK THAT CAN BE FILLED SHOULD OFFER TO FILL ITSELF. Holders
  // genuinely needs a holder read -- `audit/market` carries no such
  // field, so no sweep can ever supply it -- which made the column a
  // permanent dash and the note a permanent apology. The scan queue
  // already exists for exactly this and drains one token at a time, so
  // the note can offer it rather than leaving somebody to find it.
  const needScan = rows.filter((r) => r.holders == null && r.token);
  const [queued, setQueued] = useState<string | null>(null);
  const queueScans = async () => {
    try {
      const out = await api.post("/discovery/queue", {
        items: needScan.slice(0, 200).map((r) => ({
          chain: r.chain, token: r.token, symbol: r.symbol,
        })),
      }) as { added?: number; eta_seconds?: number };
      // SAY WHAT IT WILL COST IN TIME. The queue runs one scan every
      // twenty seconds on purpose; a count with no wait attached is
      // what sends somebody back to refresh.
      const mins = Math.max(1, Math.round((out?.eta_seconds ?? 0) / 60));
      setQueued(`${num(out?.added ?? 0)} queued — about ${mins} min, one at a time`);
    } catch (err) {
      setQueued(err instanceof Error ? err.message : "could not queue");
    }
  };

  // AND TAKE THEM TO IT. The WATCHING panel sits between the band
  // strip and the token table, so pressing a band changed a list that
  // was off the bottom of the screen -- the filter worked and looked
  // like it had done nothing. Only on a real pick, never on clear, and
  // never on the first render: scrolling somebody somewhere they did
  // not ask to go is its own bug.
  const tokensRef = useRef<HTMLDivElement | null>(null);
  const lastBand = useRef<string>("");
  useEffect(() => {
    if (band && band !== lastBand.current) {
      tokensRef.current?.scrollIntoView({ behavior: "smooth",
                                          block: "start" });
    }
    lastBand.current = band;
  }, [band]);
  const chains = d?.chains ?? [];
  const tabs: Tab[] = d?.tabs ?? [];
  const presets = d?.presets ?? [];
  const bounds = d?.bounds ?? {};
  // The conditions APPLIED, from the server. `bounds` keeps zero floors
  // for the editor, and counting it said "5 conditions" over four.
  const setCount = d?.conditions?.length ?? Object.keys(bounds).length;

  // The filter as the controls edit it, from the bounds the scan just
  // reported -- so the modal opens showing what produced the list behind
  // it rather than a second copy that could disagree with it.
  const current: Cond = condOf(bounds as Record<string, unknown>, tabs);

  // A FAILED SAVE HAS TO SAY SO, and a save that cannot be made has to
  // say that too.
  //
  // This swallowed both. `onSavePreset` did not await it, so the dropdown
  // selected the new preset the instant the button was pressed and a 500
  // left somebody with a preset that looks saved and is not. And Apply
  // read `d.active.id` and did nothing at all when there was none --
  // closing the modal on a filter that had not been applied, which is
  // indistinguishable from having applied it.
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const save = async (patch: Record<string, unknown>) => {
    setBusy(true);
    setSaveErr(null);
    try {
      await api.post("/product/radar/preset", patch);
      live.reload();
      return true;
    } catch (err) {
      setSaveErr(err instanceof Error ? err.message : "could not save");
      return false;
    } finally {
      setBusy(false);
    }
  };

  const why = Object.entries(d?.why ?? {})
    .sort((a, b) => b[1] - a[1]).slice(0, 4);

  return (
    <>
      <div className="page-head">
        <h1>DEX Radar</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>

      {/* CHAIN -> FILTERS -> THE TOKENS. The chain picks the universe,
          the button opens the knobs, and the list under it is the
          subject of the page. */}
      <div className="scan-bar">
        <label className="scan-field">
          <span>Chain</span>
          <select value={chain} onChange={(e) => setChain(e.target.value)}>
            <option value="">every chain</option>
            {chains.map((c) => (
              <option key={c.chain} value={c.chain} disabled={!c.enabled}>
                {c.chain}{c.enabled ? "" : " (sweep off)"}
              </option>
            ))}
          </select>
        </label>
        <button type="button" onClick={() => setOpen(true)}>
          ⚙ Filters{setCount ? ` · ${setCount}` : ""}
        </button>
        {/* A MANUAL READ OF THE STORE, not of a provider. The page polls
            every 90s and a sweep lands between polls, so waiting for the
            clock to agree with what just happened is the one thing this
            button saves. */}
        <button type="button" disabled={live.state === "loading"}
                title="Re-read the launches and watches from the store. Costs no provider call."
                onClick={() => live.reload()}>
          {live.state === "loading" ? "refreshing…" : "↻ Refresh"}
        </button>
        <label className="scan-toggle">
          <input type="checkbox" checked={showRejected}
                 onChange={(e) => setShowRejected(e.target.checked)} />
          <span>show what failed</span>
        </label>
        <span className="spacer" />
        <Badge tone={d?.watching?.total ? "ok" : undefined}
               title={d?.watching
                 ? `${d.watching.watchlist} on the watchlist · `
                   + `${d.watching.radar} opened by the radar`
                 : undefined}>
          Watching {num(d?.watching?.total ?? 0)}
        </Badge>
      </div>

      <p className="muted">
        {d
          ? <>Judged <b>{num(d.considered)}</b> launches against{" "}
              <b>{setCount ? `${setCount} condition${setCount === 1 ? "" : "s"}`
                : "nothing"}</b> ·{" "}
              <b>{num(d.qualified)}</b> qualified ·{" "}
              {num(d.rejected)} did not.</>
          : <>Reads the launches RayTrack already collected.</>}
      </p>
      {/* WHAT THE UNIVERSE IS. Asked directly: "is it watching new
          tokens or all existing tokens on dex which qualify this preset
          metrics". New ones, from the launch feed, in a window -- and a
          page that does not say so lets somebody read "0 qualified" as
          a broken filter when it is a quiet two days. */}
      <p className="muted small">
        The universe is <b>pools from the last {num(d?.window_days ?? 30)} days</b>{" "}
        that the launch feed caught and that have{" "}
        <b>at least ${num(d?.floor_liq ?? 1000)} of liquidity</b> — not every
        token on the exchange. A pool with nothing in it is not read at
        all, so it is never counted as judged; nothing on a chain
        switched off in Setup is read either. Market cap is <b>your</b>{" "}
        filter's decision, not the universe's. Reading costs no provider
        call.
      </p>

      {/* NOTHING QUALIFIED: SAY WHAT STOPPED THEM, WITH NUMBERS.
          This page used to answer that with four lines of prose and a
          button offering to turn off `max_dev_pct, min_dev_pct,
          min_holders` -- database column names, at somebody who just
          wanted to see plays. The counts were already computed and
          were hidden behind a checkbox, below the table, which is
          exactly where they are no use.

          The reasons are the diagnosis: one line, ranked, so the
          condition doing the damage is obvious at a glance instead of
          being deduced from a paragraph. */}
      {/* SHOWN WHENEVER A CONDITION CANNOT FIRE, not only when the
          board is empty. Gated on "nothing qualified", this vanished
          the moment two tokens out of two hundred slipped through --
          taking the explanation AND the way out with it, while three
          conditions went on rejecting almost everything. Two survivors
          is not a working filter, it is the same problem with a
          rounding error. */}
      {/* A CONDITION THE GATE MAKES IMPOSSIBLE, named before the reason
          counts. A Meteora Launchpad under the Pump.fun-only gate showed
          as "wrong dex" on every coin, which reads as a quiet market
          rather than a filter asking for what is never let in. */}
      {(d?.conflicts ?? []).map((c) => (
        <div className="gap-note warn" key={c}>
          <b>Nothing can match.</b> <span>{c}</span>
        </div>
      ))}
      {(d?.considered ?? 0) > 0
        && ((d?.qualified ?? 0) === 0
            || (d?.unanswerable?.length ?? 0) > 0) && (
        <div className="gap-note warn">
          <div className="diag-head">
            {(d?.qualified ?? 0) === 0 ? (
              <b>Nothing matched your {num(setCount)} conditions.</b>
            ) : (
              <b>
                {num(d!.qualified)} of {num(d!.considered)} matched your{" "}
                {num(setCount)} conditions.
              </b>
            )}{" "}
            <span className="muted">
              What stopped the {num(d!.considered - (d?.qualified ?? 0))}:
            </span>
          </div>
          <div className="diag-why">
            {/* THE QUALIFIER STAYS. This stripped "(no mc in the
                listing)" off the label, so 94 launches nobody could
                price were reported as "94 market cap below floor" --
                a reading the data does not support, and the one
                sentence CLAUDE.md repeats most: a failed lookup is not
                a finding, and unknown is not zero. The server keys the
                two reasons apart already; only the chip merged them,
                and merging also added their counts together under
                whichever label came first. */}
            {why.slice(0, 5).map(([w, n]) => {
              const unread = / \(no .*?\)/.test(w);
              return (
                <span className={`diag-chip${unread ? " unread" : ""}`} key={w}
                      title={unread
                        ? "Not a measurement: the launch feed carried no "
                          + "value for this field, so the condition could "
                          + "not be judged."
                        : undefined}>
                  <b>{num(n)}</b> {w}
                </span>
              );
            })}
          </div>
        </div>
      )}

      {/* AND WHEN IT IS IN FORCE, SAY SO -- wherever that leaves the
          count. This lived inside the block above, which only renders
          when NOTHING qualified: the moment setting the conditions
          aside worked, the notice that they were set aside vanished
          along with the only way to put them back. A filter quietly
          running with less than you set is the thing this whole
          control exists not to be. */}
      {/* SET ASIDE BY DEFAULT, AND SAID OUT LOUD. The page used to
          apply these and offer a button to drop them; nobody presses a
          button they have not read, and a holder floor the launch feed
          cannot answer silently rejected EVERY launch while a $4.76M
          token went past unnoticed. A condition the data cannot answer
          is not a filter, it is a mute. So the radar applies what it
          can, states what it could not, and leaves putting them back
          as the deliberate choice it ought to be. */}
      {(d?.unanswerable?.length ?? 0) > 0 && (
        <div className="gap-note warn">
          {applyBlind ? (
            <>
              <b>Applying{" "}
                {d!.unanswerable.map((k) => d!.labels?.[k] ?? k).join(", ")}</b>
              {" "}— the launch feed cannot answer{" "}
              {d!.unanswerable.length === 1 ? "it" : "them"}, so every
              launch is being rejected on{" "}
              {d!.unanswerable.length === 1 ? "it" : "them"} alone.{" "}
              <button type="button" className="ghost tiny"
                      onClick={() => setApplyBlind("")}>
                set {d!.unanswerable.length === 1 ? "it" : "them"} aside
              </button>
            </>
          ) : (
            <>
              <b>Set aside:{" "}
                {d!.unanswerable.map((k) => d!.labels?.[k] ?? k).join(", ")}</b>
              {" "}— the launch feed carries no holder or trade counts,
              so {d!.unanswerable.length === 1 ? "that condition" : "those conditions"}{" "}
              would reject every launch. Everything else you set still
              applies, and nothing you saved has changed.{" "}
              <button type="button" className="ghost tiny"
                      onClick={() => setApplyBlind("1")}>
                apply {d!.unanswerable.length === 1 ? "it" : "them"} anyway
              </button>
            </>
          )}
        </div>
      )}

      {/* WHERE THE UNIVERSE SITS BY SIZE. Over what was CONSIDERED, not
          what qualified: the point is to show a filter pointed at an
          empty band, and a distribution of the survivors would be empty
          too. */}
      {(d?.bands?.length ?? 0) > 0 && (
        <div className="band-strip">
          {/* THE SIZES THAT HAVE SOMETHING, and the rest folded away.
              Reported four separate times, the last as "when I said only
              250k+ up to no limit then why I have so many categories" --
              and it is a fair question. Setting ONE range and being
              handed seven sub-buckets, five of them holding nothing, is
              the filter asking you to filter again.

              Folded, not deleted: a band that considered twelve and
              passed none is the most useful thing on this strip when a
              filter is pointed at an empty size, which is why it was put
              here. It is just not what you want in front of you when you
              asked for your plays. */}
          {(showAllBands
              ? d!.bands
              : d!.bands.filter((b) => b.passed > 0 || b.label === band)
            ).map((b) => (
            // A COUNT YOU CANNOT OPEN IS A DEAD END. Clicking a band
            // filters the list to it; clicking it again clears, so the
            // strip is a filter rather than a one-way trip.
            // THE BIG NUMBER IS WHAT PRESSING IT SHOWS. It used to
            // be the considered count, so a band reading 84 opened a
            // list of three -- or of none. The considered total still
            // appears, as context, and only when the two differ.
            <button key={b.label} type="button" disabled={!b.n}
                    className={`band${b.n ? "" : " empty"}`
                      + (b.n && !b.passed ? " dead" : "")
                      + (band === b.label ? " on" : "")}
                    title={b.n
                      ? `${b.passed} of the ${b.n} tokens in ${b.label}`
                        + ` match your filter`
                      : "Nothing in this band"}
                    onClick={() =>
                      setBand(band === b.label ? "" : b.label)}>
              <span className="band-n">
                <b>{num(b.passed)}</b>
                {b.passed !== b.n && (
                  <span className="band-tot">/{num(b.n)}</span>
                )}
              </span>
              <span className="band-lab">{b.label}</span>
            </button>
          ))}
          {/* YOUR OWN RANGE, SAID OUT LOUD. Sizes outside it are not
              offered -- correctly, a chip that cannot match means
              nothing -- and saying nothing about it turns "where is
              500k+?" into a bug report. Reported exactly that way. */}
          {(d?.active?.max_mc || d?.active?.min_mc) ? (
            <span className="band-range muted small">
              your range{" "}
              {d.active.min_mc ? usd(d.active.min_mc) : "any"}
              {" – "}
              {d.active.max_mc ? usd(d.active.max_mc) : "no limit"}
            </span>
          ) : null}
          {(() => {
            const hidden = d!.bands.filter(
              (b) => !(b.passed > 0 || b.label === band)).length;
            return hidden > 0 && !showAllBands ? (
              <button type="button" className="ghost tiny"
                      title="Sizes that considered tokens and passed none"
                      onClick={() => setShowAllBands(true)}>
                +{hidden} empty
              </button>
            ) : hidden > 0 ? (
              <button type="button" className="ghost tiny"
                      onClick={() => setShowAllBands(false)}>fewer</button>
            ) : null;
          })()}
          {band && (
            <button type="button" className="ghost tiny"
                    onClick={() => setBand("")}>clear</button>
          )}
        </div>
      )}

      {/* WHAT THE NUMBER YOU PRESSED IS MADE OF. The band counts
          everything considered and the list below normally shows only
          what qualified, so without this the two look like they
          disagree. */}
      {picked && (
        <div className="gap-note">
          <b>{picked.label}</b>: {num(rows.length)} shown of{" "}
          {num(bandSeen)} considered.{" "}
          {/* SAID, NOT DONE QUIETLY. A filter that stops applying
              without saying so is worse than one that finds nothing. */}
          {bandDropsMc && (
            <>Your market-cap min and max are set aside while a band is
              picked — <b>the band is the size question</b>. Everything
              else you set still applies.{" "}</>
          )}
          {bandMuted > 0 && (
            <>
              {/* NAMED, NOT VANISHED. A band is a statement about
                  market cap, and these have no reading to place them
                  with -- so picking one sets them aside. Silence there
                  would look like the watch list had shrunk. */}
              <b>{num(bandMuted)}</b> watched{" "}
              {bandMuted === 1 ? "token has" : "tokens have"} no size
              reading, so no band holds{" "}
              {bandMuted === 1 ? "it" : "them"}.{" "}
              <button type="button" className="ghost tiny"
                      onClick={() => setBand("")}>show them</button>{" "}
            </>
          )}
          {bandHidden > 0 ? (
            <>
              {/* NAMED, NOT HIDDEN. A band holding only rejects would
                  otherwise open an empty table, which is the dead end
                  this strip was fixed for in the first place. */}
              {/* THE REASON, NOT A LINK TO IT. "16 did not match your
                  filter" with the why behind a click is the thing that
                  made this read as broken: every band said zero and
                  none of them said what was rejecting them. The counts
                  are already in the response -- there was never a
                  reason to make somebody go and get them. */}
              <b>{num(bandHidden)}</b> did not match your filter
              {why.length > 0 && (
                <>
                  {" — "}
                  {why.slice(0, 2).map(([reason, n], i) => (
                    <span key={reason}>
                      {i > 0 && ", "}
                      <b>{num(n)}</b> {reason}
                    </span>
                  ))}
                </>
              )}.{" "}
              <button type="button" className="ghost tiny"
                      onClick={() => setShowRejected(true)}>
                show them
              </button>{" "}
            </>
          ) : null}
          <button type="button" className="ghost tiny"
                  onClick={() => setBand("")}>show every band</button>
        </div>
      )}

      {/* The same counts, for when SOME qualified -- the block at the
          top only appears when none did. */}
      {why.length > 0 && showRejected && (d?.qualified ?? 0) > 0 && (
        <div className="gap-note">
          Mostly rejected for:{" "}
          {why.map(([w, n], i) => (
            <span key={w}>{i ? " · " : ""}<b>{w}</b> ({num(n)})</span>
          ))}
        </div>
      )}

      <RadarFilters
        open={open} tabs={tabs} presets={presets} initial={current}
        busy={busy} socials={d?.socials ?? null}
        onClose={() => setOpen(false)}
        saveError={saveErr}
        onApply={async (c) => {
          const id = d?.active?.id;
          if (!id) {
            setSaveErr("There is no active filter to apply to yet — save "
                       + "this as a preset instead.");
            return;
          }
          if (await save({ id, ...bodyOf(c, tabs) })) setOpen(false);
        }}
        onSavePreset={(name, c) => save({ name, ...bodyOf(c, tabs) })} />

      <div ref={tokensRef} />
      <Panel
        title="TOKENS"
        note="Every launch in the window, plus everything being watched — one list, because a token can be both. Watched is not qualified: a watch outlives the window and is often opened for a reason this filter knows nothing about."
        actions={
          <div className="filters compact">
            {([["all", "All"], ["watching", `Watching ${num(d?.watching?.total ?? 0)}`],
               ["matched", `Matches filter ${num(d?.qualified ?? 0)}`]] as [string, string][])
              .map(([k, label]) => (
                <button key={k} className={view === k ? "active tiny" : "tiny"}
                        onClick={() => setView(k)}>
                  {label}
                </button>
              ))}
          </div>
        }
      >
        <Body live={live} empty="No launches in the window.">
          {() => rows.length === 0 ? (
            // NAME WHAT EMPTIED IT, not the filter every time. This
            // said "none of the 202 met your conditions, tick show
            // what failed" whatever was responsible -- so a list
            // emptied by the VIEW or the BAND blamed the filter and
            // pointed at a checkbox that could not change it.
            <p className="empty">
              {band ? (
                <>No token in <b>{band}</b>{view !== "all" && <> under{" "}
                  <b>{view === "watching" ? "Watching" : "Matches filter"}</b></>}.{" "}
                  <button type="button" className="ghost tiny"
                          onClick={() => setBand("")}>show every band</button>
                </>
              ) : view === "watching" ? (
                <>Nothing is being watched right now. A watch starts from{" "}
                  <b>Setup</b>, from a token page, or when the radar escalates
                  one.</>
              ) : view === "matched" ? (
                <>Nothing matched your conditions.{" "}
                  <button type="button" className="ghost tiny"
                          onClick={() => setView("all")}>show everything</button>
                </>
              ) : d && d.considered > 0 && !showRejected ? (
                <>None of the {num(d.considered)} launches judged met your
                  conditions. Tick <b>show what failed</b> to see which one
                  stopped them.</>
              ) : d && d.considered > 0 ? (
                <>None of the {num(d.considered)} launches judged met your
                  conditions.</>
              ) : "No launches in the window."}
            </p>
          ) : (
            // ONE TABLE PER CHAIN WHEN LOOKING AT WATCHES. Asked for:
            // "a category of overall watches, but it also is separated
            // inside with categories of chains". A watchlist spanning
            // five chains in one undivided list is a list you have to
            // read the Chain badge of every row to use.
            <>{groups.map(([label, grp]) => (
            <div key={label}>
            {label && (
              <h4 className="group-head">
                {label} <span className="muted small">{num(grp.length)}</span>
              </h4>
            )}
            <Table
              head={keep(COLS)}
              rows={grp.map((r) => keep([
                <>
                  <TokenLink chain={r.chain} token={r.token}
                             symbol={r.symbol} />{" "}
                  <Chain chain={r.chain} />
                </>,
                usd(r.mc),
                usd(r.liquidity),
                hours(r.age_sec),
                r.holders == null
                  ? <span className="muted" title="not audited yet">—</span>
                  : num(r.holders),
                r.dev_sold == null
                  ? <span className="muted" title="no trades on record">—</span>
                  : r.dev_sold
                    ? <Badge tone="bad">sold</Badge>
                    : <Badge tone="ok">holding</Badge>,
                // THE WATCH, where the second panel used to be. `source`
                // says which record holds it and the reason rides on
                // the hover, so merging the two lists lost nothing.
                (() => {
                  const w = watchOf.get(`${r.chain}:${r.token}`);
                  if (!w) {
                    // `escalated` and `dropped` are the radar's own
                    // lifecycle and still worth seeing; "qualified" is
                    // not, because the verdict column next door says
                    // it already.
                    return r.state && r.state !== "watching"
                      ? <span className="muted small">{r.state}</span>
                      : <span className="muted">—</span>;
                  }
                  const label = w.source === "both" ? "watchlist + radar"
                    : w.source === "watchlist" ? "watchlist" : "radar";
                  return (
                    <Badge tone={w.source === "both" ? "ok" : "info"}
                           title={[(w.reason || "").replace(/_/g, " ").toLowerCase(),
                                   w.started_at ? `since ${ago(w.started_at)} ago` : null]
                             .filter(Boolean).join(" · ")}>
                      {label}
                    </Badge>
                  );
                })(),
                // THE VERDICT, as a tick or a cross with the ONE thing
                // that stopped it. A list of everything a token is not
                // is not an explanation.
                (r as unknown as { not_judged?: boolean }).not_judged
                  ? <span className="muted small"
                          title="Outside the window the scanner reads, or the launch feed never caught it — so this filter has not judged it.">
                      not judged
                    </span>
                  : r.hand_picked
                  ? <span className="ok"
                          title={r.why_here
                            ?? "you put this on the radar by hand — it skips the filter"}>
                      ✓ by hand
                    </span>
                  : r.passed
                  ? <span className="ok" title="meets your conditions">✓</span>
                  : <span className="muted small" title={r.why}>
                      ✕ {r.why.split(";")[0]}
                    </span>,
                // OFF THE RADAR, asked for per row. Confirmed, because
                // it removes something -- and the confirmation says
                // what it does NOT do, since a token the launch feed
                // caught comes back on the next sweep and any watch on
                // it keeps running either way.
                <Action label="Remove" danger
                        path="/product/radar/remove"
                        body={{ chain: r.chain, token: r.token }}
                        confirm={r.hand_picked
                          ? "Take it off the radar? You added this one by hand, so it will not come back on its own."
                          : "Take it off the radar? The launch feed still carries it, so the next sweep will judge it again. Any watch on it keeps running."}
                        onDone={live.reload} />,
              ]))}
            />
            </div>))}</>
          )}
        </Body>
        {blankCols.length > 0 && (
          <p className="muted small" style={{ margin: "10px 2px 0" }}>
            Empty for every row here:{" "}
            {blankCols.map(([name, why], i) => (
              <span key={name}>
                {i ? " · " : ""}<b>{name}</b> — {why}
              </span>
            ))}
            {needScan.length > 0 && !queued && (
              <>
                {" "}
                <button type="button" className="ghost tiny"
                        onClick={queueScans}>
                  scan {num(needScan.length)} for holders
                </button>
              </>
            )}
            {queued && <> <b>{queued}</b></>}
          </p>
        )}
      </Panel>
    </>
  );
}
