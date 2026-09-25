// Which column each card goes in, so the columns end level.
//
// Split out of `masonry.ts` because it is pure arithmetic over numbers and
// wants testing as such -- no DOM, no measuring, no side effects.
//
// SHORTEST-COLUMN PLACEMENT IS NOT GOOD ENOUGH, and that is the whole
// reason this file exists. It is what every masonry library does: walk the
// cards in order, drop each into whichever column currently has the most
// room. It is optimal at every individual step and can still finish badly,
// because the choice it makes for card three is made without knowing that
// card ten is the tallest one on the page.
//
// Measured on the Command Centre at 2000px, ten cards over three columns:
//
//   shortest-column   tallest column 1180px   -> 430px of empty column
//   balanced          tallest column  929px   ->  ~0, and the perfect
//                                                 three-way split is 935
//
// That 430px was the gap the owner kept pointing at, at the foot of the
// page, after the mid-page holes had already been closed.
//
// So: search the assignments instead of guessing one. Depth-first over
// which column each card starts in, pruning any branch that is already
// taller than the best complete answer so far, and seeded with the greedy
// answer so the very first bound is a good one. Ten cards over three
// columns settles in well under a millisecond.
//
// Two things it deliberately does NOT do:
//
//   * REORDER. A card is only ever placed at the BOTTOM of a column, and
//     the cards are considered in DOM order, so within any column the
//     reading order is the order the operator set under Customize. Only
//     which column a card lands in is chosen -- which is a choice masonry
//     is making anyway.
//   * RUN AWAY. `STEPS` caps the search. Past it the best answer found so
//     far is used, and the greedy seed means that is never worse than the
//     library behaviour it replaces.

/** One card, as the placer needs it: how tall, and how many columns wide. */
export interface Card {
  /** Height in row tracks, gap included. */
  rows: number;
  /** Columns spanned; 1 for everything except the widest tables. */
  width: number;
}

/**
 * The search ceiling.
 *
 * Ten cards over three columns is 3^10 and finishes instantly; the bound
 * makes the real number far smaller. This exists for the day somebody adds
 * a twentieth widget, so the page gets a slightly less even bottom rather
 * than a frozen tab.
 */
const STEPS = 200_000;

/** Greedy shortest-column. The starting bound, and the fallback. */
function greedy(cards: Card[], cols: number): number[] {
  const filled = new Array(cols).fill(0);
  return cards.map((card) => {
    let best = 0;
    let bestTop = Infinity;
    for (let c = 0; c + card.width <= cols; c += 1) {
      let top = 0;
      for (let k = c; k < c + card.width; k += 1) top = Math.max(top, filled[k]);
      // `<` and not `<=`: ties go to the LEFTMOST column, so a row of
      // equal cards reads left to right like a row of equal cards should.
      if (top < bestTop) {
        bestTop = top;
        best = c;
      }
    }
    for (let k = best; k < best + card.width; k += 1) filled[k] = bestTop + card.rows;
    return best;
  });
}

function tallest(cards: Card[], cols: number, starts: number[]): number {
  const filled = new Array(cols).fill(0);
  cards.forEach((card, i) => {
    const s = starts[i];
    let top = 0;
    for (let k = s; k < s + card.width; k += 1) top = Math.max(top, filled[k]);
    for (let k = s; k < s + card.width; k += 1) filled[k] = top + card.rows;
  });
  return Math.max(...filled);
}

/**
 * The start column for each card, chosen so the tallest column is as short
 * as it can be. Returns one entry per card, in the order given.
 */
export function place(cards: Card[], cols: number): number[] {
  if (cols <= 1 || cards.length === 0) return cards.map(() => 0);

  let best = greedy(cards, cols);
  let bestMax = tallest(cards, cols, best);

  // The floor: even a perfect split cannot beat the total area over the
  // columns. Reaching it means there is nothing left to look for.
  const floor = Math.ceil(
    cards.reduce((n, c) => n + c.rows * c.width, 0) / cols);

  const starts = new Array(cards.length).fill(0);
  let steps = 0;
  let stop = false;

  const walk = (i: number, filled: number[]) => {
    if (stop) return;
    if (steps++ > STEPS) {
      stop = true;
      return;
    }
    if (i === cards.length) {
      const max = Math.max(...filled);
      if (max < bestMax) {
        bestMax = max;
        best = starts.slice();
        if (bestMax <= floor) stop = true;
      }
      return;
    }
    // Prune: a branch already as tall as the best complete answer cannot
    // improve on it, because cards only ever make a column taller.
    if (Math.max(...filled) >= bestMax) return;

    const card = cards[i];
    for (let s = 0; s + card.width <= cols; s += 1) {
      let top = 0;
      for (let k = s; k < s + card.width; k += 1) top = Math.max(top, filled[k]);
      const next = filled.slice();
      for (let k = s; k < s + card.width; k += 1) next[k] = top + card.rows;
      starts[i] = s;
      walk(i + 1, next);
      if (stop) return;
    }
  };

  walk(0, new Array(cols).fill(0));
  return best;
}
