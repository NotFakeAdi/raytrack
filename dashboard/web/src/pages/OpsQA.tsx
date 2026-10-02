// Dashboard QA: the audit this dashboard runs on itself.
//
// §19-§26, §45, §54. Two audits reported separately and never merged:
//
//   SEMANTIC   structure. Every navigation entry has a route, every route
//              a page, every page an endpoint that still exists. Costs
//              nothing and runs on the server.
//   BROWSER    rendering. Overflow, blank panels, console errors, failed
//              requests, at 375, 768 and 1280. Needs a real browser.
//
// The rule this page exists to enforce: **unavailable is not PASS.** If no
// browser ran, that is what it says, in the same size type as a result.
// A page that quietly showed only the semantic score would let a broken
// layout sit there for a month behind a green number.

import { REFRESH, useLive } from "../lib/refresh";
import { Action, Badge, Body, Panel, Stat, Table, ago } from "../lib/ui";
import { API, State, words } from "./OpsCommon";

interface Finding {
  id: number; route: string; viewport: number | null; kind: string;
  severity: string; problem: string; state: string; occurrences: number;
  first_seen_at: number; last_seen_at: number; screenshot: string | null;
  evidence: Record<string, unknown>;
}

interface Run {
  id: number; kind: string; release: string | null; trigger: string;
  state: string; routes_total: number | null; routes_checked: number | null;
  passed: number | null; warned: number | null; failed: number | null;
  created_at: number; finished_at: number | null; why: string | null;
  runner: string | null;
}

interface Doc {
  enabled: boolean;
  state: string;
  last_run: Run | null;
  open_findings: number;
  pending_browser_jobs: number;
  browser: { available: boolean; state: string; why: string };
  routes_known: number;
  targets: number;
  viewports: number[];
  runs: Run[];
  findings: Finding[];
  consistency: {
    pages: number; routes: number; in_nav_not_routed: string[];
    routed_not_in_nav: string[]; detail_views: string[];
    duplicate_titles: string[]; ok: boolean;
  };
}

export default function OpsQA() {
  const live = useLive<Doc>(`${API}/qa`, { interval: REFRESH.slow });

  return (
    <div className="page">
      <header className="page-head">
        <h1>Dashboard QA</h1>
        <p className="sub">
          The route list comes from the dashboard's own registry, so a page
          added this week is audited this week.
        </p>
      </header>

      <Panel
        title="Last audit"
        live={live}
        actions={
          <>
            {/* `/qa/run` refuses with a 409 when OPS_QA_ENABLED is not
                1, so these were buttons that could only ever return an
                error -- beside a sentence saying they still worked. */}
            <Action label="Run semantic" path={`${API}/qa/run`}
                    body={{}} onDone={live.reload}
                    disabledWhy={live.data?.enabled === false
                      ? "OPS_QA_ENABLED is not 1, so this is refused"
                      : undefined} />
            <Action label="Queue browser audit" path={`${API}/qa/run`}
                    body={{ browser: true }} onDone={live.reload}
                    disabledWhy={live.data?.enabled === false
                      ? "OPS_QA_ENABLED is not 1, so this is refused"
                      : undefined} />
          </>
        }
      >
        <Body live={live}>
          {(d) => (
            <>
              <div className="kpis">
                <Stat label="Semantic" big
                      value={<State value={d.last_run?.state ?? "UNKNOWN"} />}
                      hint={d.last_run
                        ? `${d.last_run.trigger} · ${ago(d.last_run.created_at)}`
                        : "no audit has run"} />
                <Stat label="Browser" big
                      value={<State value={d.browser.state} />}
                      hint={d.browser.why} />
                <Stat label="Routes known" value={d.routes_known}
                      hint={`${d.targets} targets including tabs`} />
                <Stat label="Open findings" value={d.open_findings}
                      tone={d.open_findings ? "warn" : "ok"} />
                <Stat label="Queued browser jobs"
                      value={d.pending_browser_jobs}
                      tone={d.pending_browser_jobs ? "warn" : undefined}
                      hint="waiting for a runner to claim them" />
              </div>
              {!d.browser.available && (
                <p className="empty">
                  <b>{words(d.browser.state)}.</b> {d.browser.why}. The
                  semantic result above stands on its own and is not a
                  substitute: nothing has looked at how these pages render.
                  Start a runner with{" "}
                  <code>python -m ops.qa_agent</code> on a machine that has
                  Playwright, with <code>OPS_QA_URL</code> pointing here.
                </p>
              )}
              {/* "The buttons above still work" was FALSE. `/qa/run`
                  refuses with a 409 when `OPS_QA_ENABLED` is not 1 -- the
                  same flag -- so the sentence sent somebody to press a
                  button that could only ever return an error, which is
                  worse than saying nothing. */}
              {!d.enabled && (
                <p className="empty">
                  <code>OPS_QA_ENABLED</code> is not 1, so nothing is audited
                  on a schedule — and the buttons above are refused too:
                  they run the same audit behind the same flag. Set it to 1
                  to use either.
                </p>
              )}
            </>
          )}
        </Body>
      </Panel>

      <Panel title="Open findings"
             note="One row per route, width and problem. The same overflow every six hours is one finding, not forty">
        <Body live={live} empty="Nothing is open.">
          {(d) => (
            <Table
              head={["Severity", "Route", "Width", "Class", "Problem",
                     "Seen", "Since", "Evidence"]}
              empty="Nothing is open."
              rows={d.findings.map((f) => [
                <State value={f.severity} />,
                <code>{f.route}</code>,
                f.viewport ? `${f.viewport}px` : <span className="muted">—</span>,
                <Badge tone="muted">{words(f.kind)}</Badge>,
                f.problem,
                `${f.occurrences}×`,
                ago(f.first_seen_at),
                <span className="muted">
                  {(f.evidence?.elements as string[] | undefined)?.join(", ") ??
                   (f.screenshot ?? "—")}
                </span>,
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="Navigation and routing"
             note="Where the page registry and the router disagree">
        <Body live={live}>
          {(d) => {
            const c = d.consistency;
            const rows: [string, string[]][] = [
              ["In the navigation, not routed", c.in_nav_not_routed],
              ["Routed, not in the navigation", c.routed_not_in_nav],
              ["Two pages with one title", c.duplicate_titles],
            ];
            return (
              <>
                <div className="kpis">
                  <Stat label="Pages" value={c.pages} />
                  <Stat label="Routes" value={c.routes} />
                  <Stat label="Detail views" value={c.detail_views.length}
                        hint="reached from a parent, not from the sidebar" />
                  <Stat label="Agree" big
                        value={<State value={c.ok ? "PASS" : "FAIL"} />} />
                </div>
                {rows.map(([label, list]) => (
                  <div className="ops-row" key={label}>
                    <b>{label}</b>
                    <span className="spacer" />
                    {list.length
                      ? <span className="bad">{list.join(", ")}</span>
                      : <span className="muted">none</span>}
                  </div>
                ))}
              </>
            );
          }}
        </Body>
      </Panel>

      <Panel title="Runs">
        <Body live={live} empty="No QA run yet.">
          {(d) => (
            <Table
              head={["When", "Kind", "Trigger", "Release", "State",
                     "Checked", "Pass", "Warn", "Fail", "Runner"]}
              empty="No QA run yet."
              rows={d.runs.map((r) => [
                ago(r.created_at),
                <Badge tone="muted">{words(r.kind)}</Badge>,
                <span className="muted">{r.trigger}</span>,
                r.release ?? <span className="muted">—</span>,
                <State value={r.state} title={r.why ?? undefined} />,
                r.routes_checked ?? <span className="muted">—</span>,
                r.passed ?? <span className="muted">—</span>,
                r.warned ?? <span className="muted">—</span>,
                r.failed ?? <span className="muted">—</span>,
                r.runner ?? <span className="muted">—</span>,
              ])}
            />
          )}
        </Body>
      </Panel>
    </div>
  );
}
