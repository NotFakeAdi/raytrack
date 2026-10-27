// The ONE page header (the 2026-10-14 UX brief: "Every page answers, in
// this order: 1. Page title and concise purpose (one line). 2. Primary
// action or decision.").
//
// Pages wrote `<div className="page-head"><h1>..</h1>..<p className="sub">
// ..</p></div>` by hand, so each put its live pill, count and buttons
// somewhere else, and the purpose ran from a fragment ("counted from calls
// already made") to four lines. This draws the same `.page-head` with an
// `h1` (ops/qa.py reads `main h1`) in one arrangement:
//
//   [title] [meta: count · live pill]          [secondary actions] [PRIMARY]
//   one-line purpose (i)
//
// The purpose defaults to the page's `purpose` in lib/nav.ts, the registry
// the sidebar, palette and breadcrumbs already read, so the page and its
// navigation describe it in the same words. The longer explanation is one
// hover away (`note`), never a paragraph under the title.

import { useLocation } from "react-router-dom";
import { describe, pageByPath } from "../lib/nav";
import { NoteTip } from "../lib/ui";

export interface PageHeaderProps {
  /** The h1. Defaults to the registry title of the page. */
  title?: React.ReactNode;
  /**
   * ONE line: what this page is for. Defaults to the page's `purpose` in
   * lib/nav.ts; `null` draws none (a detail page names its subject in the
   * title instead).
   */
  purpose?: React.ReactNode | null;
  /** The longer explanation: an (i) at the end of the purpose line. */
  note?: React.ReactNode;
  /** The ONE primary action (a button or a link styled as one). */
  primary?: React.ReactNode;
  /** Secondary actions: saved views, export, a ghost button. */
  actions?: React.ReactNode;
  /** Beside the title: a count (`HeadCount`), the live pill (`Freshly`). */
  meta?: React.ReactNode;
  /** The registry path to default from, when the URL is not the page's
   *  own (a page rendered under another route). */
  page?: string;
  /** The landing page's solid accent band (the monid pass, 2026-10-28:
   *  the reference's Rankings header). */
  band?: boolean;
}

export function PageHeader({ title, purpose, note, primary, actions, meta, page, band }: PageHeaderProps) {
  const { pathname } = useLocation();
  // A detail URL (wallets/<chain>/<address>) describes its PARENT list; the
  // list's purpose is not the detail's, so nothing is defaulted there.
  const place = page === undefined ? describe(pathname) : null;
  const def = page !== undefined ? pageByPath(page) : place?.detail ? undefined : place?.page;
  const line = purpose === undefined ? def?.purpose : purpose;
  // The overline (the monid pass, 2026-10-28): the sidebar group the page
  // sits in -- a detail page's is its list's -- so it names a PLACE and
  // never a state the data would have to support.
  const over = (def ?? place?.page)?.group;
  return (
    <header className={band ? "page-head ph ph-band" : "page-head ph"}>
      <div className="ph-main">
        {over && <span className="ph-over">{over}</span>}
        <div className="ph-title">
          <h1>{title ?? def?.title}</h1>
          {meta && <div className="ph-meta">{meta}</div>}
        </div>
        {(line || note) && (
          <p className="sub ph-purpose">
            {line}
            {note && <>{line ? " " : ""}<NoteTip text={note} /></>}
          </p>
        )}
      </div>
      {(actions || primary) && (
        <div className="ph-actions">
          {actions}
          {primary && <span className="ph-primary">{primary}</span>}
        </div>
      )}
    </header>
  );
}

/**
 * A count beside the title: "2,214 found". Nothing at all when the count
 * is not known -- a count that could not be read is never drawn as 0.
 */
export function HeadCount({ n, label }: { n: number | null | undefined; label: string }) {
  if (n == null || Number.isNaN(n)) return null;
  return <span className="ph-count"><b>{n.toLocaleString()}</b> {label}</span>;
}

export default PageHeader;
