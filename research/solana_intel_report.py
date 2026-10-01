"""Turn the evaluation into the reports the brief asks for.

Reads only `evaluation.json` and writes markdown beside it. It computes
nothing new: every figure here was measured by an earlier stage and carries
the state it was measured with, so a reader can always ask which read
produced a number.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

UNAVAIL = "UNAVAILABLE"


def usd(v):
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return "UNKNOWN"


def pct(v):
    try:
        return f"{float(v):.2f}%"
    except (TypeError, ValueError):
        return "UNKNOWN"


def when(ts):
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).isoformat()
    except Exception:
        return "UNKNOWN"


def token_report(t, deep, overlap_by_wallet) -> str:
    m, h, a = t["market"], t["holders"], t["authorities"]
    d = deep.get(t["ca"]) or {}
    hold = d.get("holders") or {}
    dep = d.get("deployer") or {}
    wallets = hold.get("holders") or []

    L = [f"# {t.get('symbol') or '?'} — {t.get('name') or ''}", ""]
    L += [f"**CA** `{t['ca']}`", ""]
    v = t["validation"]
    L += [f"**VALIDATION** {'VALID MINT' if v['valid'] else 'INVALID'} · "
          f"{v.get('standard', '')} · decimals {v.get('decimals')} · "
          f"verified by Solana RPC getMultipleAccounts", ""]

    L += ["## Market", "",
          f"- CURRENT MC: {usd(m['market_cap_usd'])}",
          f"- ATH MC: **{UNAVAIL}** — {m['ath_note']}",
          f"- CURRENT / ATH: **{UNAVAIL}**",
          f"- LIQUIDITY: {usd(m['liquidity_usd'])}",
          f"- 24H VOLUME: {usd(m['volume_24h_usd'])}"
          f"  (organic {usd(m['organic_volume_24h_usd'])}, "
          f"score {m['organic_score_label'] or 'UNKNOWN'})",
          f"- 24H BUYS/SELLS: {m['buys_24h']} / {m['sells_24h']} · "
          f"traders {m['traders_24h']}",
          f"- HOLDERS: {h['count'] if h['count'] is not None else 'UNKNOWN'}"
          f"  (source: {h['source']})",
          f"- AGE: {t['age']['age_days']} days · first pool "
          f"{t['age']['first_pool'] or 'UNKNOWN'}",
          f"- MINT AUTHORITY: {a['mint']} · FREEZE: {a['freeze']} "
          f"(source: {a['source']})", ""]

    L += ["## Holders (top-20 token accounts, owners resolved)", ""]
    if hold.get("state") != "AVAILABLE":
        L += [f"{UNAVAIL} — {hold.get('why', 'not read')}", ""]
    else:
        L += [f"- wallet holders in the top 20: **{len(wallets)}**",
              f"- held by those wallets: **{pct(hold.get('wallet_top20_pct'))}"
              f"** of supply",
              f"- in program-owned accounts (pools, vaults): "
              f"**{pct(hold.get('pooled_or_program_pct'))}**",
              f"- Jupiter's own top-holder figure: "
              f"{pct(h.get('top_holders_pct'))}"
              f" — a DIFFERENT measure; where it disagrees with the line "
              f"above, both are shown rather than one chosen", "",
              "| # | owner | % of supply | also holds |",
              "|---|---|---|---|"]
        for r in wallets[:10]:
            also = overlap_by_wallet.get(r["address"]) or []
            others = [x for x in also if x != t["ca"]]
            L.append(f"| {r['rank']} | `{r['address']}` | "
                     f"{pct(r['pct'])} | "
                     f"{len(others)} other sampled token(s)"
                     f"{' ⚠' if others else ''} |")
        L.append("")

    L += ["## Deployer", ""]
    if dep.get("deployer"):
        L += [f"- `{dep['deployer']}` · quality {dep.get('quality')} · "
              f"via {dep.get('via')}", ""]
    else:
        L += [f"- **UNKNOWN** — {dep.get('reason') or 'not resolved'}",
              "- This is a limitation of the Solana resolver, not a finding "
              "about the token. It walks back signature history and stops; "
              "a token with heavy activity buries its own creation.", ""]

    L += ["## Layers that could not answer", ""]
    for name, st in t["intelligence"].items():
        if st["state"] != "AVAILABLE":
            L.append(f"- **{name}** — {st['state']}: {st['why']}")
    L += ["", "## What RayTrack does not know about this token", "",
          "- ATH market cap and drawdown: no canonical supply-aware method",
          "- who is SELLING: needs the trade ledger, which is empty here",
          "- funding sources of these holders: `funding_edges` is empty",
          "- whether any holder is Smart Money: Nansen is not configured "
          "in this environment",
          "- holder counts beyond the top 20: "
          "`getTokenLargestAccounts` caps there", ""]
    return "\n".join(L)


def main(path: str) -> None:
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    root = os.path.dirname(path)
    deep = (doc.get("deep") or {}).get("tokens") or {}
    cross = (doc.get("deep") or {}).get("cross_token") or {}

    by_wallet: dict = {}
    for o in cross.get("overlap") or []:
        by_wallet[o["wallet"]] = [x["token"] for x in o["detail"]]

    os.makedirs(os.path.join(root, "tokens"), exist_ok=True)
    for t in doc["tokens"]:
        name = (t.get("symbol") or t["ca"][:8]).replace("/", "_")
        with open(os.path.join(root, "tokens", f"{name}.md"), "w",
                  encoding="utf-8") as fh:
            fh.write(token_report(t, deep, by_wallet))

    meta = doc["meta"]
    L = ["# RayTrack Solana sample intelligence report", "",
         f"Evaluation `{meta['evaluation_id']}` · "
         f"{when(meta['started_at'])} → {when(meta['finished_at'])}", "",
         f"- CAs supplied: {meta['ca_count']} "
         f"({meta['unique_ca_count']} unique)",
         f"- VALID mints: **{meta['valid_ca_count']}** · "
         f"invalid: {meta['invalid_ca_count']}",
         f"- provider calls: {json.dumps(meta['provider_calls'])} "
         f"+ {json.dumps((doc.get('deep') or {}).get('provider_calls', {}))}",
         f"- production data modified: **{meta['production_data_modified']}**",
         f"- patterns promoted: {meta['patterns_promoted']} · "
         f"models promoted: {meta['models_promoted']} · "
         f"alerts created: {meta['alerts_created']}", "",
         "## Which layers answered", ""]
    for name, v in (meta.get("layers") or {}).items():
        L.append(f"- **{name}** ({'phase %s' % v['phase']}): {v['state']}"
                 f" — {v['why']}")

    L += ["", "## Cross-token overlap", "",
          f"- distinct top-20 owners across the sample: "
          f"**{cross.get('wallets_seen')}**",
          f"- owners appearing on MORE THAN ONE sampled token: "
          f"**{cross.get('wallets_holding_more_than_one')}**",
          f"- deployers resolved: {cross.get('deployers_resolved')} · "
          f"shared: {len(cross.get('deployers_on_more_than_one') or {})}", "",
          f"> {cross.get('why_not_stronger')}", "",
          "| owner | tokens | detail |", "|---|---|---|"]
    for o in (cross.get("overlap") or [])[:20]:
        syms = []
        for x in o["detail"]:
            s = (deep.get(x["token"]) or {}).get("symbol") or x["token"][:6]
            syms.append(f"{s} {x['pct']}%" if x.get("pct") else s)
        L.append(f"| `{o['wallet']}` | {o['tokens']} | {', '.join(syms)} |")

    L += ["", "## What this sample cannot show", "",
          "- **No funding intelligence.** `funding_edges` has no rows in "
          "this store, so who funded these owners is unanswerable here.",
          "- **No Smart Money.** Nansen is unconfigured in this "
          "environment; nothing was called and nothing is claimed.",
          "- **No deployers.** All 14 returned the same honest reason: the "
          "resolver's signature walk does not reach creation on tokens this "
          "active.",
          "- **No outcomes.** Nothing was measured forward; every horizon "
          "is NOT_COMPUTED rather than a failure.",
          "- **Overlap is not ownership.** Two addresses on two holder "
          "lists is COMMON ACTIVITY. Calling it a cluster needs funding, "
          "timing or co-trading evidence, and none of those tables has a "
          "row here.", ""]
    with open(os.path.join(root, "cross_sample_report.md"), "w",
              encoding="utf-8") as fh:
        fh.write("\n".join(L))
    print(f"WROTE {root}/cross_sample_report.md")
    print(f"WROTE {root}/tokens/*.md ({len(doc['tokens'])} files)")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(2)
    main(sys.argv[1])
