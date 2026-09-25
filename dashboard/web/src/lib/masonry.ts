// Pack the Command Centre's cards so a short one does not reserve the height
// of the tall one beside it.
//
// Measured at 2000px before this existed: 1,174px of empty box across four
// rows of the widget grid, out of a 2,497px page. Sixty-two per cent of the
// home page was the gap under a panel that had less to say than its
// neighbour -- LIVE ALERTS at 419px next to QUEUE HEALTH at 118px, and
// three hundred pixels of nothing under the short one.
//
// CSS grid cannot do this on its own. `grid-template-rows: masonry` is
// Firefox-only, and CSS multi-column packs perfectly but renders
// COLUMN-MAJOR -- the second card in the DOM appears halfway down the left
// column -- which would make the Customize reorder meaningless.
//
// So: fine row tracks, and each card is measured and placed in the column
// where it will sit highest -- the list order preserved, the holes gone, and
// nothing about how a widget is written changed. A card is measured, never
// guessed at: it is re-placed when its content arrives, when the live read
// swaps a skeleton for a table, and when the window changes width.
//
// Everything is behind `[data-masonry="on"]`, so if this module is never
// called the grid is exactly the ragged one it was -- worse-looking and
// completely functional, which is the right way round for a layout nicety.

/** The row track. Small enough that rounding is invisible, large enough
 *  that a tall page is not thousands of tracks. */
const ROW = 4;
/** Must match `gap` on `.widget-grid`; the span has to carry it because
 *  `row-gap` is zeroed when masonry is on. */
const GAP = 16;

/** How many columns the grid resolved to, from the computed track list. */
function columnsOf(grid: HTMLElement): number {
  const tracks = getComputedStyle(grid).gridTemplateColumns;
  if (!tracks || tracks === "none") return 1;
  return Math.max(1, tracks.trim().split(/\s+/).length);
}

/** How many columns this card asks for. The two widest tables take two. */
function colSpanOf(el: HTMLElement, cols: number): number {
  // `--span-cols`, NOT `grid-column`. Which widgets are wide is the
  // stylesheet's decision and restating it here would be the "two places
  // deciding one fact" this repo keeps paying for -- but `grid-column` is
  // the wrong place to ask, because `layout` writes it. Reading it back
  // would find the placement's own "3 / span 2" on the second pass, see no
  // intrinsic span, and narrow both tables to a single column.
  const want = getComputedStyle(el).getPropertyValue("--span-cols").trim();
  const n = want ? parseInt(want, 10) : 1;
  return Math.min(cols, Math.max(1, Number.isFinite(n) ? n : 1));
}

/**
 * Place every card in the column where it will sit highest.
 *
 * NOT `grid-auto-flow: dense`. Dense packs just as tightly and reorders
 * while it does it -- with it on, PROVIDER HEALTH (sixth in the list) was
 * drawn above NEW DEPLOYMENTS (third), because dense drops each item into
 * the first hole that fits regardless of where it came from. The page has a
 * Customize control for reordering these cards, and a reorder with no
 * visible effect is worse than no reorder at all.
 *
 * Shortest-column placement keeps the list order: each card goes under the
 * cards already placed, in the column that has the most room. That is what
 * every masonry library does and what a reader expects.
 */
function layout(grid: HTMLElement) {
  const cols = columnsOf(grid);
  // Heights are kept in ROW units so the arithmetic is integer throughout;
  // a float here rounds differently per card and the bottoms go ragged by a
  // pixel or two, which is visible on a dark background.
  const filled = new Array(cols).fill(0);

  for (const child of Array.from(grid.children)) {
    const el = child as HTMLElement;
    // The PANEL's height, not the card's: the card's height is what this
    // function is about to set, so reading it back would feed the previous
    // answer into the next one and the cards would creep taller every pass.
    const inner = el.firstElementChild as HTMLElement | null;
    const h = inner ? inner.getBoundingClientRect().height : 0;
    if (!h) {
      // Not painted yet. Leave it entirely alone rather than placing it at
      // one row, which would stack every loading card on the same spot.
      el.style.removeProperty("grid-row");
      el.style.removeProperty("grid-column");
      continue;
    }
    const span = Math.max(1, Math.ceil((h + GAP) / ROW));
    const width = colSpanOf(el, cols);

    // The best start column: the one where the tallest of the columns this
    // card would cover is lowest. Ties go left, so a row of equal cards
    // reads left to right.
    let best = 0;
    let bestTop = Infinity;
    for (let c = 0; c + width <= cols; c += 1) {
      let top = 0;
      for (let k = c; k < c + width; k += 1) top = Math.max(top, filled[k]);
      if (top < bestTop) {
        bestTop = top;
        best = c;
      }
    }

    const place = `${bestTop + 1} / span ${span}`;
    const column = `${best + 1} / span ${width}`;
    if (el.style.gridRow !== place) el.style.gridRow = place;
    if (el.style.gridColumn !== column) el.style.gridColumn = column;
    for (let k = best; k < best + width; k += 1) filled[k] = bestTop + span;
  }
}

/**
 * Turn one `.widget-grid` into a packed one. Returns a teardown.
 *
 * Call it with the grid element from a callback ref. A browser without
 * ResizeObserver still gets packing -- mutations carry the common case --
 * it just will not re-pack on a window resize until something changes.
 */
export function packGrid(grid: HTMLElement): () => void {
  grid.dataset.masonry = "on";

  let timer = 0;
  const schedule = () => {
    // `setTimeout`, NOT `requestAnimationFrame`.
    //
    // rAF does not fire at all while the tab is hidden, and a dashboard left
    // open in a background tab is the normal case for this page. Hung off a
    // frame, the first pass never ran and every card kept `grid-row-end:
    // auto` against a 4px track, so all ten stacked into forty pixels. Same
    // mistake `lib/perf.ts` made with its paint callback; twice now.
    //
    // 0ms also coalesces: content arriving flips several observers in one
    // tick, and re-spanning the grid once per tick is one pass, not five.
    if (timer) return;
    timer = window.setTimeout(() => {
      timer = 0;
      layout(grid);
    }, 0);
  };

  // A MutationObserver, and not only a ResizeObserver, because a
  // ResizeObserver ALSO delivers at the end of a frame -- so in a hidden tab
  // it is silent however much the content changes. The first pass measured
  // the loading skeleton, every card came back spanning the same 196px, and
  // they overlapped until the tab was looked at again.
  //
  // Mutations are delivered on the microtask queue, which runs whether or
  // not anything is painting, so THIS is what makes a background tab
  // correct rather than merely unseen. `attributes` is deliberately absent:
  // `layout` writes `style` on these very children, and observing that
  // would be an infinite loop.
  const mo = new MutationObserver(schedule);
  mo.observe(grid, { childList: true, subtree: true, characterData: true });

  // The ResizeObserver is for what a mutation cannot see: the window
  // changing width, a font loading, a details element opening. Re-bound on
  // every child change, and pointed at the PANEL -- observing the grid item
  // would report back the height this module just gave it.
  const ro = typeof ResizeObserver === "undefined"
    ? null : new ResizeObserver(schedule);
  let watched: Element[] = [];
  const rebind = () => {
    if (!ro) return;
    const now = Array.from(grid.children)
      .map((c) => c.firstElementChild)
      .filter((c): c is Element => !!c);
    if (now.length === watched.length && now.every((c, i) => c === watched[i]))
      return;
    ro.disconnect();
    for (const el of now) ro.observe(el);
    watched = now;
  };
  const rebinder = new MutationObserver(rebind);
  rebinder.observe(grid, { childList: true });

  const onVisible = () => { if (!document.hidden) schedule(); };
  document.addEventListener("visibilitychange", onVisible);

  rebind();
  schedule();

  return () => {
    if (timer) window.clearTimeout(timer);
    document.removeEventListener("visibilitychange", onVisible);
    rebinder.disconnect();
    mo.disconnect();
    if (ro) ro.disconnect();
    delete grid.dataset.masonry;
    for (const child of Array.from(grid.children)) {
      (child as HTMLElement).style.removeProperty("grid-row");
      (child as HTMLElement).style.removeProperty("grid-column");
    }
  };
}
