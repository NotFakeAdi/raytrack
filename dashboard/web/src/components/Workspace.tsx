// The controls over what the operator keeps: §29 saved views, §30 pinned and
// recently viewed.
//
// Deliberately small. The brief says "do not overbuild" twice, and the failure
// mode for this kind of feature is a view manager with folders and sharing
// that nobody uses because the thing they wanted was a bookmark.

import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useWorkspace, type Entity, type EntityKind } from "../lib/workspace";

/**
 * SAVED VIEWS for a list page.
 *
 * A view is this page plus its current query string, so whatever the page
 * already puts in the URL — filters, tab, sort, direction, columns — is what
 * gets saved. Nothing here knows what a filter IS, which is why it keeps
 * working when a page gains one.
 */
// Part 46's examples, offered beside what the operator saved. Each is only a
// query string this page already understands, so a suggestion is exactly as
// real as a saved view -- and never stored, so it cannot go stale in storage.
const SUGGESTED: Record<string, { name: string; search: string }[]> = {
  deployments: [
    { name: "Solana rich deploys", search: "tab=alerts&chain=solana&trigger=rich_deploy&window=7d" },
    { name: "Actionable deploys", search: "tab=feed&actionability=ACTIONABLE&window=24h" },
    { name: "Launchpad activity, 24h", search: "tab=launchpads&window=24h" },
  ],
  dormant: [{ name: "Dormant 180D+", search: "min_gap_days=180" }],
  rankings: [{ name: "Top discovery", search: "ranking=discovery&window=all" }],
  alerts: [{ name: "Recent whale alerts", search: "type=whale&range=24h" }],
};

export function SavedViews({ page }: { page: string }) {
  const { viewsFor, saveView, deleteView } = useWorkspace();
  const loc = useLocation();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const mine = viewsFor(page);
  const search = loc.search.replace(/^\?/, "");

  return (
    <div className="ws-menu">
      <button
        type="button"
        className={mine.length ? "chip on" : "chip"}
        onClick={() => setOpen((o) => !o)}
        title="Save this set of filters, or open one you saved"
      >
        Views{mine.length > 0 && <i> · {mine.length}</i>}
      </button>
      {open && (
        <>
          <div className="col-scrim" onClick={() => setOpen(false)} />
          <div className="col-menu ws-views">
            <div className="col-menu-head"><span>Saved views</span></div>
            {(SUGGESTED[page] ?? []).length > 0 && (
              <>
                <div className="col-note">Suggested</div>
                {(SUGGESTED[page] ?? []).map((v) => (
                  <div key={`s:${v.name}`} className="ws-row">
                    <Link
                      to={{ pathname: loc.pathname, search: v.search }}
                      onClick={() => setOpen(false)}
                    >
                      {v.name}
                    </Link>
                  </div>
                ))}
                <div className="col-note">Yours</div>
              </>
            )}
            {mine.length === 0 && (
              <p className="col-note">
                Nothing saved for this page yet. Set the filters you want, then
                name them below.
              </p>
            )}
            {mine.map((v) => (
              <div key={v.id} className="ws-row">
                <Link
                  to={{ pathname: loc.pathname, search: v.search }}
                  onClick={() => setOpen(false)}
                >
                  {v.name}
                </Link>
                <button
                  type="button"
                  title="Delete this view"
                  onClick={() => deleteView(v.id)}
                >
                  ×
                </button>
              </div>
            ))}
            <form
              className="ws-save"
              onSubmit={(e) => {
                e.preventDefault();
                saveView(name, page, search);
                setName("");
              }}
            >
              <input
                value={name}
                placeholder="Name this view"
                onChange={(e) => setName(e.target.value)}
              />
              <button type="submit" disabled={!name.trim()}>Save</button>
            </form>
            {!search && (
              <p className="col-note">
                No filters are set, so this would save the default view.
              </p>
            )}
          </div>
        </>
      )}
    </div>
  );
}

/** PIN on a detail page. One control, two states, no menu. */
export function PinButton({ entity }: { entity: Omit<Entity, "at"> }) {
  const { isPinned, togglePin } = useWorkspace();
  const on = isPinned(entity.href);
  return (
    <button
      type="button"
      className={on ? "chip on" : "chip"}
      onClick={() => togglePin(entity)}
      title={on ? "Remove from pinned" : "Pin this so it is one click away"}
    >
      {on ? "★ Pinned" : "☆ Pin"}
    </button>
  );
}

const KIND_LABEL: Record<EntityKind, string> = {
  token: "Token",
  wallet: "Wallet",
  deployment: "Deployment",
  alert: "Alert",
  launchpad: "Launchpad",
};

/**
 * Pinned and recent, for the Command Centre.
 *
 * Empty states say what they mean rather than showing an empty box: §34, and
 * the difference between "nothing yet" and "something failed" is the whole
 * point of this codebase's dash convention.
 */
export function PinnedAndRecent() {
  const { pinned, recent, unpin, clearRecent } = useWorkspace();
  const row = (e: Entity, action?: React.ReactNode) => (
    <div className="ws-item" key={e.href}>
      <Link to={e.href}>
        <b>{e.label}</b>
        <span className="ws-kind">{KIND_LABEL[e.kind] ?? e.kind}</span>
        {e.sub && <i>{e.sub}</i>}
      </Link>
      {action}
    </div>
  );

  return (
    <div className="ws-panels">
      <section>
        <h3>
          Pinned
          <span className="ws-count">{pinned.length}</span>
        </h3>
        {pinned.length === 0 ? (
          <p className="empty">
            Nothing pinned. Open a token or wallet and press Pin to keep it
            here.
          </p>
        ) : (
          pinned.map((e) =>
            row(
              e,
              <button type="button" title="Unpin" onClick={() => unpin(e.href)}>
                ×
              </button>,
            ),
          )
        )}
      </section>
      <section>
        <h3>
          Recently viewed
          {recent.length > 0 && (
            <button type="button" className="ws-clear" onClick={clearRecent}>
              clear
            </button>
          )}
        </h3>
        {recent.length === 0 ? (
          <p className="empty">
            Nothing yet. Pages you open are listed here so you can get back to
            them.
          </p>
        ) : (
          recent.map((e) => row(e))
        )}
      </section>
    </div>
  );
}
