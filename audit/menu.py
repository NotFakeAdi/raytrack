"""/audit — what the scanner does, and the rules it does it by.

One message that swaps its own contents, with a Back button on each panel.
RayTrack's /help is already long and covers tracking; folding four screens of
audit detail into it would bury both. This is the audit half, behind a command
of its own.

Copy, not handlers. It takes facts rather than a context object, and the floor
is read from the classifier so the text and the actual threshold cannot drift.
"""
from .classify import DEFAULTS


def panel(which: str, *, is_group: bool = False) -> str:
    if which == "tracks":
        floor = f"${DEFAULTS['minNotableUsd']:,}"
        rich = f"${DEFAULTS['richUsd'] / 1000:.0f}k"
        whale = f"${DEFAULTS['whaleUsd'] / 1000:.0f}k"
        exch = f"${DEFAULTS['exchangeMinUsd'] / 1e6:.0f}M"
        return "\n".join([
            "<b>WHAT A SCAN TRACKS</b>",
            "",
            "<b>Who gets listed</b>",
            f"Wallets worth <b>{floor}</b> or more across everything they hold, plus any wallet "
            "that is fresh or dormant at any size. The rest are still scanned and still counted "
            "in the percentages — they just do not take up a row. On a typical token that is "
            "about twenty wallets of fifty.",
            "",
            "<b>Size, measured across the whole wallet</b>",
            f"<b>Rich</b> — {rich} to {whale}",
            f"<b>Whale</b> — {whale} and up",
            f"<b>Exchange</b> — {exch} and up, possibly custodial",
            "<i>Share of one token says nothing about who is holding it: 3% of a $40k launch "
            "is $1,200.</i>",
            "",
            "<b>Timing</b>",
            "<b>Fresh</b> — wallet created just before it bought",
            "<b>Dormant</b> — silent a week or more, then woke up for this token",
            "",
            "<b>Also flagged, from the chain</b>",
            "Team, bundled, sniper and insider wallets, traced through the funding graph.",
            "",
            "<b>Also flagged, from GMGN</b>",
            "KOLs and top-followed accounts, with handle and follower count. Smart money. "
            "Arbitrage and MEV bots, whose balance is inventory rather than a position.",
            "",
            "<b>For each wallet</b>",
            "· the market cap it entered at, and the move since",
            "· every buy and sell, and the cost basis they add up to",
            "· floating profit right now, against what it paid for what it still holds",
            "· win rate and profit across <i>every</i> token it trades, last 30 days",
            "· a read on how much to trust the position, with the reasons",
            "",
            "<b>Order</b>",
            "By holder rank — position size in the token being scanned. The buttons under a "
            "scan filter to one group and page through it.",
        ])

    if which == "scanning":
        return "\n".join([
            "<b>HOW TO SCAN</b>",
            "",
            "Send <b>/scan</b> followed by a Solana mint address:",
            "",
            "<code>/scan A13oRB9FFaiUjfi6LdCg6p9ka1u8SfGkUFs4SKvPpump</code>",
            "",
            "It takes one to three minutes. You get a summary of the token, then buttons to "
            "page through the wallets worth reading, grouped by what they are.",
            "",
            "One scan at a time for the whole bot — they queue. The first scan of a session is "
            "the slow one; wallets seen before are cached and come back much faster.",
            "",
            "<i>Pasting an address on its own does not start a scan"
            + (", and tagging the bot does not either" if is_group else "")
            + ". A scan is slow and spends a shared API quota, so it only ever runs when asked "
            "for by name.</i>",
        ])

    if which == "reading":
        return "\n".join([
            "<b>READING A WALLET CARD</b>",
            "",
            "<b>Holds</b> — what the position is worth now, and how much of that wallet it is. "
            "A wallet that is 100% one token is a bet; one at 3% is a position.",
            "",
            "<b>Entry</b> — the market cap when they first received it, and how far price has "
            "moved since. Priced from candles, so treat it as the right order of magnitude "
            "rather than the exact print.",
            "",
            "<b>Floating</b> — profit on paper right now, measured against what they paid for "
            "the tokens they <i>still hold</i>. A wallet that bought $100k, sold $90k and kept "
            "the rest is judged on the rest, not the original $100k.",
            "",
            "<b>Trader record</b> — across <i>all</i> tokens they trade, last 30 days. This has "
            "nothing to do with the token being scanned. A 13% win rate over 439 tokens and a "
            "73% win rate over 737 are very different holders, whatever this one position says.",
            "",
            "<b>The verdict</b> — three bands, never a score out of a hundred, because the "
            "inputs are heuristics and a number would claim a precision they cannot support. "
            "Every line under it is one reason, signed, so it can be argued with.",
            "",
            "<i>Calibrate before trusting it. Run tokens whose outcome you already know and "
            "see whether the labels agree.</i>",
        ])

    return "\n".join([
        "<b>Token audit</b>",
        "",
        "Paste a mint and it tells you who actually holds it: the wallets worth reading, what "
        "market cap each got in at, what they have done since, and how they trade everything "
        "else.",
        "",
        "<code>/scan &lt;mint address&gt;</code>",
        "",
        "<i>Tracking commands are under /help.</i>",
    ])


def keyboard(which: str) -> dict:
    if which == "home":
        return {"inline_keyboard": [
            [{"text": "📊 How to scan", "callback_data": "a:m:scanning"},
             {"text": "🔎 What it tracks", "callback_data": "a:m:tracks"}],
            [{"text": "📖 Reading a card", "callback_data": "a:m:reading"}],
        ]}
    return {"inline_keyboard": [[{"text": "↩ Back", "callback_data": "a:m:home"}]]}
