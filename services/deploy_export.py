"""§45/§46: deployment intelligence as TXT, CSV or JSON.

Built from durable rows only, exactly like `services/wallet_export`. Nothing
here recomputes a score or re-reads a provider: an export is a view of what
was concluded and stored, so a file downloaded twice says the same thing, and
downloading one costs nothing.

The TXT form is the one §46 specifies -- a human-readable block per alert
rather than a table -- because it is what gets pasted into a chat.
"""
from __future__ import annotations

import csv
import io
import json
import time

from data import deploy_store

FORMATS = ("txt", "csv", "json")

# Every field a row can carry, in the order a reader wants them. One list, so
# CSV headers and JSON keys cannot drift apart.
FIELDS = ("sent_at", "chain", "token", "symbol", "trigger", "score", "band",
          "deployer", "deployer_worth", "funder", "funder_worth",
          "funding_usd", "funding_gap_s", "dormancy_days", "dormancy_conf",
          "prior_deploys", "quality", "deployer_via", "fdv_usd", "liq_usd",
          "source")

TRIGGER_NAMES = {
    "dormant_deploy": "RICH DORMANT DEPLOY",
    "first_deploy": "RICH FIRST DEPLOY",
    "funded_deploy": "RICH WALLET -> DEPLOY",
    "rich_deploy": "RICH DEPLOY",
    "funded_buy": "RICH WALLET -> EARLY BUY",
}


def gather(*, since: int | None = None, trigger: str | None = None,
           limit: int = 2000, **filters) -> list[dict]:
    """The rows an export holds: the page's filters, not just its window."""
    return deploy_store.recent_alerts(since=since, trigger=trigger,
                                      limit=limit, **filters)


def _stamp(ts) -> str:
    if not ts:
        return "unknown"
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(ts)))


def _usd(v) -> str:
    # A dash for unknown, and only for unknown. Zero is a reading; None is
    # not, and an export that renders them the same loses the distinction the
    # whole pipeline works to preserve.
    if v is None:
        return "-"
    v = float(v)
    if v >= 1e6:
        return f"${v / 1e6:.1f}M"
    if v >= 1e3:
        return f"${v / 1e3:.0f}K"
    return f"${v:.0f}"


def render(fmt: str, rows: list[dict]):
    """Returns (body, media_type, filename), or None for an unknown format."""
    fmt = (fmt or "txt").lower()
    if fmt not in FORMATS:
        return None
    stamp = time.strftime("%Y%m%d-%H%M", time.gmtime())
    name = f"raytrack-deployments-{stamp}.{fmt}"

    if fmt == "json":
        body = json.dumps({"generated_at": int(time.time()),
                           "count": len(rows),
                           "deployments": rows}, indent=1, default=str)
        return body, "application/json", name

    if fmt == "csv":
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in FIELDS})
        return buf.getvalue(), "text/csv", name

    out = ["RAYTRACK DEPLOYMENT INTELLIGENCE",
           "=" * 32,
           f"Generated: {_stamp(int(time.time()))} UTC",
           f"Alerts: {len(rows)}", ""]
    for r in rows:
        ev = r.get("evidence") or {}
        out += [
            "-" * 60,
            f"TOKEN:\n${r.get('symbol') or '?'}",
            f"\nCA:\n{r.get('token')}",
            f"\nCHAIN:\n{r.get('chain')}",
            f"\nALERT:\n{TRIGGER_NAMES.get(r.get('trigger'), r.get('trigger'))}",
            f"\nWHEN:\n{_stamp(r.get('sent_at'))} UTC",
            f"\nDEPLOYER:\n{r.get('deployer') or 'not resolved'}",
            f"\nDEPLOYER WORTH:\n{_usd(r.get('deployer_worth'))}",
        ]
        if r.get("dormancy_days") is not None:
            out.append(f"\nDORMANCY:\n{float(r['dormancy_days']) / 30:.0f} "
                       f"months (confidence "
                       f"{float(r.get('dormancy_conf') or 0):.0f}/100)")
        if r.get("prior_deploys") is not None:
            out.append(f"\nPRIOR DEPLOYMENTS:\n{r['prior_deploys']}")
        if r.get("funder"):
            out += [f"\nFUNDING SOURCE:\n{r['funder']}",
                    f"\nFUNDING:\n{_usd(r.get('funding_usd'))}",
                    "\nFUNDING TYPE:\nNON-CEX"]
        out.append(f"\nSIGNAL:\n{r.get('score') if r.get('score') is not None else '-'}"
                   f"  ({r.get('band') or '-'})")
        why = ev.get("why") or []
        if why:
            out.append("\nREASON:")
            out += [f"- {w}" for w in why]
        missing = ev.get("missing") or []
        if missing:
            # Carried into the export for the same reason it is on the card:
            # a reader who cannot tell an unmeasured axis from a zero one
            # cannot judge the score printed above it.
            out.append(f"\nNOT CHECKED:\n{', '.join(missing)}")
        out.append(f"\nDEPLOYER CONFIDENCE:\n{r.get('quality') or 'unknown'}"
                   f" (via {ev.get('deployer_via') or r.get('deployer_via') or '?'})")
        out.append(f"\nDETECTED VIA:\n{ev.get('source') or r.get('source') or '?'}")
        out.append("")
    return "\n".join(out), "text/plain; charset=utf-8", name
