// One broken page must not take the whole terminal down with it.
//
// Without a boundary, a single render error anywhere -- an unexpected null in
// one panel -- unmounts the entire React tree: sidebar, status bar and all,
// leaving a blank window and no way to navigate away. The boundary sits around
// the routed page only, so the shell survives and the operator can move on.
//
// What went wrong is said in a sentence. The exception itself is available,
// behind a disclosure, for whoever is fixing it -- it is not the headline.

import { Component, type ErrorInfo, type ReactNode } from "react";
import { isRouteErrorResponse, Link, useRouteError } from "react-router-dom";

interface Props {
  children: ReactNode;
  /** Changing this resets the boundary -- the route key, so navigating clears it. */
  resetKey?: string;
  title?: string;
}

interface State {
  error: Error | null;
}

const RELOAD_KEY = "raytrack.chunk-reload";

/** A page chunk the server no longer has: the tab was opened before a
 *  deploy, and every deploy content-hashes the bundle and deletes the old
 *  one (`admin_spa` answers a missing asset with a 404, on purpose). */
export function isStaleChunk(e: unknown): boolean {
  const m = e instanceof Error ? `${e.name} ${e.message}` : String(e);
  return /dynamically imported module|Importing a module script failed|error loading dynamically imported|ChunkLoadError|Unable to preload CSS/i
    .test(m);
}

/** Reload once to pick up the new build. Never twice inside a minute: a
 *  chunk that is genuinely missing must show its error, not loop. */
export function reloadForNewBuild(): boolean {
  try {
    const last = Number(sessionStorage.getItem(RELOAD_KEY) || 0);
    if (Date.now() - last < 60_000) return false;
    sessionStorage.setItem(RELOAD_KEY, String(Date.now()));
  } catch {
    return false;
  }
  window.location.reload();
  return true;
}

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Kept in the console for whoever opens dev tools; never sent anywhere.
    console.error("[raytrack] page failed to render", error, info.componentStack);
    // Code splitting's one new failure: a page from the previous deploy.
    if (isStaleChunk(error)) reloadForNewBuild();
  }

  componentDidUpdate(prev: Props) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <Failure
        title={this.props.title ?? "This page could not be drawn"}
        detail={`${this.state.error.name}: ${this.state.error.message}`}
        onRetry={() => this.setState({ error: null })}
      />
    );
  }
}

export function Failure({
  title,
  detail,
  onRetry,
}: {
  title: string;
  detail?: string;
  onRetry?: () => void;
}) {
  return (
    <div className="failure" role="alert">
      <div className="failure-head">
        <span className="failure-mark">!</span>
        <div>
          <h2>{title}</h2>
          <p className="muted">
            The rest of RayTrack is still working. Retry, or pick another page.
          </p>
        </div>
      </div>
      <div className="failure-actions">
        {onRetry && (
          <button className="primary" onClick={onRetry}>
            Retry
          </button>
        )}
        <Link to="/admin/">Command centre</Link>
      </div>
      {detail && (
        <details className="tech">
          <summary>Technical details</summary>
          <pre>{detail}</pre>
        </details>
      )}
    </div>
  );
}

/** For the router: a loader/route error rendered inside the shell's style. */
export function RouteError() {
  const err = useRouteError();
  const detail = isRouteErrorResponse(err)
    ? `${err.status} ${err.statusText}`
    : err instanceof Error
      ? `${err.name}: ${err.message}`
      : String(err);
  return (
    <div className="page">
      <Failure title="Something went wrong opening this page" detail={detail} />
    </div>
  );
}
