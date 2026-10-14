// The only way this app reaches data.
//
// Every call goes to FastAPI. There is no database driver in this project's
// dependencies and no connection string anywhere in it -- the browser cannot
// reach Postgres even by mistake, which is the point of the boundary rather
// than a convention to remember.
//
// The admin token lives in sessionStorage rather than localStorage: it is
// cleared when the tab closes, which is the right lifetime for a credential
// that grants access to bot controls.

const TOKEN_KEY = "raytrack.admin.token";

export function getToken(): string {
  try {
    return sessionStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setToken(value: string): void {
  try {
    if (value) sessionStorage.setItem(TOKEN_KEY, value);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* private mode; the app still works, it just asks again next load */
  }
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    /** The whole JSON error body, when the route sent more than `detail`
     *  (Discovery's refused scan: its outcome, its one sentence and the
     *  saved result it left in place). Undefined for a bare error. */
    readonly body?: Record<string, unknown>,
  ) {
    super(message);
  }
}

// A 401 from ANY authenticated call means the token this tab holds is no
// longer the server's: rotated in Railway, mistyped earlier, or from an older
// session. Every call used to surface it as its own panel error, so a stale
// token produced a dashboard of dozens of "unauthorised" boxes. Now the token
// is dropped once and the app is told, and the shell goes back to the gate.
type Listener = () => void;
const unauthorisedListeners = new Set<Listener>();

export function onUnauthorised(fn: Listener): () => void {
  unauthorisedListeners.add(fn);
  return () => unauthorisedListeners.delete(fn);
}

function unauthorised(): void {
  setToken("");
  unauthorisedListeners.forEach((fn) => fn());
}

export type TokenCheck = "ok" | "invalid" | "unconfigured" | "unreachable";

/**
 * Ask the server whether `candidate` is the admin token, WITHOUT storing it.
 *
 * Success is a 200 whose body is `{"ok": true}` -- not merely a 200. An API
 * path an older deploy does not have used to come back as the app's own
 * index.html with a 200, and a status-only check would have let any string in.
 */
export async function checkToken(candidate: string): Promise<TokenCheck> {
  let res: Response;
  try {
    res = await fetch("/admin/api/auth/check", {
      headers: { Authorization: `Bearer ${candidate}` },
      cache: "no-store",
    });
  } catch {
    return "unreachable";
  }
  if (res.status === 401) return "invalid";
  if (res.status === 503) return "unconfigured";
  if (!res.ok) return "unreachable";
  try {
    const body = await res.json();
    return body?.ok === true ? "ok" : "unreachable";
  } catch {
    return "unreachable";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  // `init.signal` lets the refresh store cancel a read nobody is waiting for
  // any more (a filter changed, the page was left) instead of letting it run
  // to completion and hold a connection.
  const token = getToken();
  const res = await fetch(`/admin/api${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (res.status === 401 && token) unauthorised();
  if (!res.ok) {
    let detail = res.statusText;
    let body: Record<string, unknown> | undefined;
    try {
      const got = await res.json();
      if (got && typeof got === "object") body = got as Record<string, unknown>;
      detail = (body?.detail as string | undefined) ?? detail;
    } catch {
      /* a non-JSON error body is still an error */
    }
    throw new ApiError(detail, res.status, body);
  }
  return (await res.json()) as T;
}

/**
 * Download a file from an authenticated endpoint.
 *
 * A plain `<a href>` cannot do this. The admin token lives in sessionStorage
 * and is sent as a bearer header -- there is no cookie -- so a link opens the
 * URL with no credential and the server correctly returns 401. The file has to
 * be fetched with the header and handed to the browser as a blob.
 *
 * The filename comes from the server's Content-Disposition, so the name in the
 * downloads folder is the one `wallet_export.render` chose. Guessing it here
 * would be a second naming scheme that drifts from the first.
 */
/** What a download says about itself. `truncated` comes from the server's
 *  `X-RayTrack-Truncated` header -- a file that stopped at a ceiling must
 *  say so where the person who pressed the button can see it, not only in
 *  a header row they may never open. */
export interface DownloadResult {
  filename: string;
  rows: number | null;
  truncated: boolean;
}

export async function download(path: string, body?: unknown): Promise<DownloadResult> {
  const token = getToken();
  // A BODY MAKES IT A POST. The comparison export takes a list of wallet
  // addresses, and `/intel/compare` is already a POST for the reason that
  // a GET would put those addresses in an access log. The download had to
  // be able to do the same or the export would have been the one route
  // leaking what the page deliberately does not.
  const res = await fetch(`/admin/api${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  if (res.status === 401 && token) unauthorised();
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json())?.detail ?? detail;
    } catch {
      /* a non-JSON error body is still an error */
    }
    throw new ApiError(detail, res.status);
  }
  const blob = await res.blob();
  const cd = res.headers.get("content-disposition") ?? "";
  const named = /filename="?([^"]+)"?/.exec(cd)?.[1];
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = named ?? "raytrack-export";
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Revoked on the next tick rather than immediately: Safari cancels a
  // download whose blob URL is freed before it has started reading it.
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
  const rows = res.headers.get("x-raytrack-rows");
  return {
    filename: a.download,
    rows: rows === null || rows === "" ? null : Number(rows),
    truncated: res.headers.get("x-raytrack-truncated") === "1",
  };
}

export const api = {
  get: <T,>(path: string, signal?: AbortSignal) =>
    request<T>(path, signal ? { signal } : undefined),
  post: <T,>(path: string, body: unknown) =>
    request<T>(path, { method: "POST", body: JSON.stringify(body) }),
  // An idempotent write of one value (a wallet's nickname): pressing Save
  // twice stores the same thing once.
  put: <T,>(path: string, body: unknown) =>
    request<T>(path, { method: "PUT", body: JSON.stringify(body) }),
  // DELETE carries no body here on purpose: every route that takes one
  // reads its arguments from the query string, and a body on DELETE is
  // the kind of thing one proxy forwards and the next drops.
  del: <T,>(path: string) => request<T>(path, { method: "DELETE" }),
};

// ---------------------------------------------------------------- shapes --
// Loose on purpose. The API is the source of truth for these and pinning every
// field here would mean two definitions of one response that can drift -- the
// same failure `services/` exists to prevent, one language further out.

export interface Overview {
  ok: boolean;
  hours: number;
  wallets: number;
  tokens: number;
  trades: number;
  alerts_total: number;
  alerts_window: number;
  commands_window: number;
  users: number;
  scans_window: number;
  uptime_seconds: number;
  watches: { active: number; by_chain: Record<string, number> };
  api: Record<string, ProviderUsage>;
  alerts_by_type: { alert_type: string; n: number }[];
  providers: { explorers: unknown; market: string };
  store: { backend: string; connected: boolean; schema_version?: number };
  claude: { configured: boolean; note: string };
  chains: ChainInfo[];
}

export interface ChainInfo {
  key: string;
  name: string;
  family: string;
  capabilities: string[];
  missing_signals: string[];
}

export interface ProviderUsage {
  calls: number;
  cache_hits: number;
  live: number;
  failures: number;
  rate_limited: number;
  avg_ms: number | null;
  est_cost: number | null;
}

export interface Signal {
  signal: string;
  samples: number;
  meaningful: boolean;
  median_roi: number;
  avg_roi: number;
  positive_rate: number;
  x2_rate: number;
  x5_rate: number;
  x10_rate: number;
  best: number;
  worst: number;
}

export interface Alert {
  id: number;
  chain: string;
  token: string;
  symbol: string | null;
  alert_type: string;
  triggered_at: number;
  trigger_mcap: number | null;
  wallets_involved: number;
  dormant_count: number;
  freshie_count: number;
  whale_count: number;
  peak_roi_pct: number | null;
  max_drawdown_pct: number | null;
  performance: Record<string, number | null>;
}
