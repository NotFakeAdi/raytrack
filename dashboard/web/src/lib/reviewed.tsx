// "I have already looked at that one."
//
// §20. A high-signal feed is only useful if the operator can tell what is new
// since they last read it. Without that, a feed that fires four times a day is
// re-read from the top four times a day.
//
// Deliberately a WATERMARK rather than a set of ids. Two reasons, and the
// second is the one that decided it:
//
//   - the feed is ordered by time, so "everything up to here" is exactly what
//     a reader means when they say they have caught up; and
//   - alpha rows have no stable id. They are derived on each read from
//     observations and alerts, so a set of ids would drift under the feature
//     the moment the derivation changed, and rows already read would silently
//     come back unread.
//
// Per viewer, per browser, and every accessor wrapped: a browser that blocks
// storage throws on access, and an unread count is not worth a blank page.

import { useCallback, useEffect, useState } from "react";

const PREFIX = "raytrack.reviewed.";

function load(feed: string): number {
  try {
    const n = Number(localStorage.getItem(PREFIX + feed));
    return Number.isFinite(n) && n > 0 ? n : 0;
  } catch {
    return 0;
  }
}

function save(feed: string, ts: number) {
  try {
    localStorage.setItem(PREFIX + feed, String(ts));
  } catch {
    /* still true for this session */
  }
}

export interface Reviewed {
  /** Unix seconds. Anything at or before this has been read. */
  mark: number;
  /** Is this row newer than the watermark? */
  isNew: (ts: number) => boolean;
  /** How many of the rows passed in are unread. */
  unread: number;
  /** Called with the rows currently on screen. */
  observe: (timestamps: number[]) => void;
  markAll: () => void;
}

export function useReviewed(feed: string): Reviewed {
  const [mark, setMark] = useState<number>(() => load(feed));
  const [newest, setNewest] = useState(0);
  const [unread, setUnread] = useState(0);

  const observe = useCallback((timestamps: number[]) => {
    let top = 0;
    let count = 0;
    for (const t of timestamps) {
      if (t > top) top = t;
      if (t > mark) count += 1;
    }
    // Set rather than accumulated: `observe` is called on every render with
    // the rows currently on screen, so adding would count the same row again
    // on every poll.
    setNewest(top);
    setUnread(count);
  }, [mark]);

  const markAll = useCallback(() => {
    // The newest row SEEN, not "now". Marking to the current clock would also
    // mark as read anything that arrives in the second after the click.
    if (!newest) return;
    setMark(newest);
    setUnread(0);
    save(feed, newest);
  }, [feed, newest]);

  const isNew = useCallback((ts: number) => ts > mark, [mark]);

  return { mark, isNew, unread, observe, markAll };
}

/** Feed the rows on screen to a watermark without writing an effect per page. */
export function useObserved(reviewed: Reviewed, timestamps: number[]) {
  const key = timestamps.length ? `${timestamps.length}:${Math.max(...timestamps)}` : "";
  useEffect(() => {
    reviewed.observe(timestamps);
    // `timestamps` is a fresh array every render; keying on its length and its
    // maximum is what actually changes when the feed does.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, reviewed.mark]);
}
