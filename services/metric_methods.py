"""How every wallet figure is computed, one sentence each.

Section 59 (provenance): a figure on the dashboard carries its value, its
source, when it was read and how it was calculated -- one hover away, never
a label on every cell. The sentences live HERE, once, and travel with the
data (the Top Traders payload, the wallet terminal's quality section and the
Wallets overview), so a column hint on one page and a figure on a wallet
page cannot describe one number two ways.

Each sentence describes the arithmetic `services/wallet_ledger`
(`_position_stats`, `horizons`), `services/wallet_quality` and
`services/forward_returns` actually run. It documents them; it computes
nothing. `test_every_wallet_figure_says_where_it_came_from` holds it to
covering every key Top Traders can sort by, so a new sort cannot ship
without saying what it measures.

The evidence rungs are NOT typed here: `rung()` reads the floors from
`wallet_quality.EVIDENCE_GATES`, so raising a threshold there changes the
sentence the overview prints instead of leaving a stale copy behind.
"""
from __future__ import annotations

#: The one source every ledger figure names. Never a provider: the ledger is
#: RayTrack's own record of the trades it saw or backfilled.
SOURCE = "RayTrack ledger"

METHODS: dict[str, str] = {
    # ---------------------------------------------------- money, per period
    "total_pnl_usd": (
        "Realised P&L of the sells in the period plus unrealised P&L on what "
        "is still held, at the newest stored price under 24h old; unknown when "
        "neither half can be priced, never zero."),
    "realised_usd": (
        "Proceeds minus weighted-average cost for each sell in the period, "
        "over the priced share of the bag only; a sell from a bag whose cost "
        "was never known realises unknown, not zero."),
    "unrealised_usd": (
        "The open bag at the newest stored price under 24h old, minus the "
        "cost still in it, over the priced share of the bag."),
    "roi_pct": (
        "Total P&L over the capital of the priced buys in the period (for "
        "Last 100: the realised result of those positions over their cost)."),
    "capital_usd": "The sum of the priced buys in the period.",
    "volume_usd": (
        "The dollar value of every priced buy and sell in the period, added "
        "together."),
    "trades": "Buys plus sells the ledger recorded in the period.",
    "tokens": "Distinct tokens the wallet traded in the period.",
    "open_positions": (
        "Tokens the ledger still holds a bag of: bought and not yet sold to "
        "zero."),
    "win_rate": (
        "Sells that realised a gain over the sells whose cost was known."),
    "graded_sells": (
        "Sells whose result is fully known: cost basis and proceeds both "
        "priced."),
    # ------------------------------------------------- per completed position
    "closed_positions": (
        "Round trips completed in the period: the bag was sold to zero."),
    "graded_positions": (
        "Completed positions whose result is fully known. Every per-position "
        "figure is computed over these only; the rest are counted, never "
        "folded in as zero."),
    "position_win_rate": (
        "Graded positions closed at a profit over all graded positions."),
    "profit_factor": (
        "Gross profit of the winning graded positions divided by the gross "
        "loss of the losing ones; undefined (not infinite) with no losing "
        "position."),
    "expectancy_usd": (
        "The mean realised result per graded position: their P&L summed and "
        "divided by how many there are."),
    "expectancy_pct": (
        "The mean return per graded position, each one's result over its own "
        "cost."),
    "median_return_pct": (
        "The median return across graded positions, each on its own cost."),
    "max_gain_pct": "The best return on one winning graded position.",
    "max_loss_pct": "The worst return on one losing graded position.",
    "max_drawdown_usd": (
        "The largest fall of the cumulative realised P&L from its running "
        "peak, positions taken in the order they closed, starting from zero."),
    "max_drawdown_pct_of_capital": (
        "The largest fall of the cumulative realised P&L from its running "
        "peak, as a share of the capital those graded positions put in (the "
        "ledger holds trades, not a balance history)."),
    "lowest_drawdown": (
        "Orders by max drawdown as a share of capital, smallest first; a "
        "wallet with no graded position has none and sorts last."),
    "median_hold_seconds": (
        "The median time from a position's first buy to the sell that closed "
        "it."),
    "profitable_tokens_pct": (
        "Tokens whose graded positions netted a profit over every token with "
        "a graded position."),
    "outlier_share_pct": (
        "The best graded position's profit as a share of the total realised "
        "P&L, only while both are profits; high means the record leans on "
        "one trade."),
    "pnl_excl_best_usd": (
        "Realised P&L of the graded positions minus the single best one; "
        "undefined with fewer than two."),
    "pnl_excl_top3_usd": (
        "Realised P&L of the graded positions minus the three best; undefined "
        "with fewer than four."),
    "form_90d_usd": (
        "Realised P&L of positions closed in the last 90 days, only when the "
        "ledger covers all 90 days; a refused 90D is unknown, never answered "
        "from a shorter window."),
    "form_90d": (
        "POSITIVE when the last 90 days realised a profit with positive "
        "expectancy over 3+ graded positions, NEGATIVE on a realised loss, "
        "QUIET under 3 positions, UNKNOWN when the ledger cannot cover 90 "
        "days."),
    # ---------------------------------------------------- verdict orderings
    "consistency": (
        "Orders by trader quality (UNPROVEN to EXCEPTIONAL), then by evidence "
        "state, then by graded positions -- a verdict order, never a blended "
        "score."),
    "evidence_state": (
        "The evidence ladder: fixed floors on graded positions, distinct "
        "tokens, days visible and data confidence, plus positive expectancy, "
        "a profit-factor floor and an outlier ceiling on the upper rungs."),
    "trader_quality": (
        "UNPROVEN to EXCEPTIONAL: each rung needs its evidence rung, positive "
        "expectancy, a profit-factor floor, a share of profitable tokens, an "
        "outlier and drawdown ceiling, and a 90-day form that is not "
        "negative."),
    "signal_quality": (
        "How the bot's own alerts on this wallet turned out -- one outcome "
        "per watch event at its longest measured horizon -- and what its own "
        "buys did 24h later, each with a floor on its sample before any "
        "rung."),
    "data_confidence": (
        "The share of trades carrying a price and of completed positions "
        "with a fully known result: MEASURED from 70%, VERIFIED from 90%."),
    "characteristics": (
        "DORMANT against the wallet's own trading rhythm, FRESHIE from its "
        "first transaction, WHALE ($100K+) or RICH ($20K+) from the largest "
        "known figure -- what the wallet is, not how good it is."),
    "behaviour": (
        "How it trades, from the hold times of its completed positions and "
        "the balance of its buys and sells; UNKNOWN below the evidence "
        "floor, never guessed from one trade."),
    "concerns": (
        "Findings that need a sample first (5+ graded positions): poor "
        "expectancy, a long losing run, a record leaning on one trade, a "
        "deep drawdown, a worsening recent form, low confidence."),
    "observations": (
        "Times RayTrack saw the wallet: alerts, scans and discovery "
        "sightings."),
    # ------------------------------------------- after the wallet's own buys
    "fwd_hit_rate_24h": (
        "Buy episodes (buys of one token within an hour count once) after "
        "which the token was higher 24h later, over the episodes with a +24h "
        "snapshot; one without a snapshot is left out, not counted as a "
        "loss."),
    "fwd_median_24h_pct": (
        "The median token return 24h after each buy episode, over the "
        "episodes with a +24h snapshot."),
    "fwd_hit_rate_1h": (
        "Buy episodes after which the token was higher 1h later, over the "
        "episodes with a +1h snapshot."),
    "fwd_median_mfe_pct": (
        "The median best sampled price within 24h of each buy episode, as a "
        "gain on the entry (maximum favourable excursion)."),
    "fwd_median_mae_pct": (
        "The median worst sampled price within 24h of each buy episode, as a "
        "fall from the entry (maximum adverse excursion)."),
    "fwd_median_peak_capture": (
        "Peak capture: (exit price minus entry) over (highest sampled price "
        "while held minus entry), both from the wallet's own entry, over "
        "closed positions with a priced exit and a sampled peak; the median "
        "across them."),
    "fwd_follow_5m": (
        "The median share of the wallet's sampled move still ahead of "
        "somebody buying 5 minutes after it; snapshots are about 30 minutes "
        "apart, so it is often unknown."),
}


def rung(state: str) -> str | None:
    """One evidence rung's floors, read from the engine's own gates."""
    try:
        from services import wallet_quality as wq
        gate = wq.EVIDENCE_GATES.get(state)
    except Exception:                                        # noqa: BLE001
        return None
    if not gate:
        return None
    bits = []
    for key, word in (("positions", "graded positions"),
                      ("tokens", "tokens"), ("days", "days visible")):
        if gate.get(key):
            bits.append(f"{gate[key]}+ {word}")
    if gate.get("confidence"):
        bits.append(f"{gate['confidence']} confidence or better")
    if gate.get("expectancy_positive"):
        bits.append("positive expectancy")
    if gate.get("profit_factor"):
        bits.append(f"profit factor {gate['profit_factor']}+")
    if gate.get("outlier_max") is not None:
        bits.append(f"best trade under {gate['outlier_max']:.0f}% of P&L")
    if gate.get("profitable_tokens_pct"):
        bits.append(f"{gate['profitable_tokens_pct']:.0f}%+ profitable tokens")
    return (f"Evidence {state} or above, by the ledger's lifetime record: "
            + ", ".join(bits) + ".")


def methods() -> dict:
    """METHODS plus one sentence per evidence rung (`evidence_<rung>`)."""
    out = dict(METHODS)
    try:
        from services import wallet_quality as wq
        for st in wq.EVIDENCE_GATES:
            got = rung(st)
            if got:
                out[f"evidence_{st.lower()}"] = got
    except Exception:                                        # noqa: BLE001
        pass
    return out
