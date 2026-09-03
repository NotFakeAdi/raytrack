"""/help, as pages rather than one wall.

The bot does two unrelated jobs — it watches tracked wallets and alerts on their
buys, and it audits any token's holders on demand — and a single /help listed
fourteen commands, an alert policy and a glossary in one message. Nobody reads
the middle of that.

One message that swaps its own contents: a short home page saying what the two
halves are, and a page each. Callbacks are prefixed "h|" to match RayTrack's
existing "p|" paging and stay clear of the audit keyboard's "a:".
"""
from audit.classify import DEFAULTS


def panel(which: str, *, is_admin: bool = False) -> str:
    if which == "audit":
        floor = f"${DEFAULTS['minNotableUsd']:,}"
        return "\n".join([
            "<b>AUDITING</b> — you ask, it looks",
            "",
            "Nothing here runs on its own. You give it a token or a wallet and it goes and "
            "digs, then tells you what it found and stops.",
            "",
            "<i>Use it when someone puts a chart in front of you and you want to know who is "
            "actually holding it, or whether the wallet behind a call has ever been right.</i>",
            "",
            "<b>/scan &lt;mint&gt;</b>",
            "Audit a token's holders.",
            "",
            "<b>/walletcheck &lt;address&gt;</b>",
            "Everything about one wallet: net worth, holdings, win rate, best and worst "
            "recent trades, and what kind of trader it is.",
            "",
            "<b>/audit</b>",
            "What a scan measures and how to read one, in detail.",
            "",
            "<b>What a scan gives you</b>",
            f"Not the top fifty. The holders worth reading — wallets worth {floor} or more, "
            "plus anything fresh or dormant at any size. For each: the market cap they got "
            "in at, what they have done since, their win rate and profit across every token "
            "they trade, and a read on how much to trust the position.",
            "",
            "<i>A scan takes one to three minutes, and only one runs at a time.</i>",
        ])

    if which == "track":
        lines = [
            "<b>TRACKING</b> — it watches, and tells you",
            "",
            "This half runs on its own. 84 wallets are watched continuously and a message "
            "arrives when they buy. You do not ask it anything; the commands below are for "
            "seeing what it is watching and tuning when it speaks up.",
            "",
            "<i>An A-tier wallet buying alerts by itself. B-tier only surfaces when several "
            "wallets pile into the same token at once.</i>",
            "",
            "<b>/status</b> — what's tracked and 24h activity",
            "<b>/list</b> [a|b] — tracked wallets",
            "<b>/top</b> [n] — best tracked wallets by realised PnL",
            "<b>/wallet &lt;address&gt;</b> — stats for a tracked wallet",
            "<b>/settings</b> — current alert thresholds",
            "<b>/id</b> — this chat's id",
        ]
        if is_admin:
            lines += [
                "",
                "<b>Manage</b> <i>(admins)</i>",
                "<b>/add &lt;address&gt;</b> [A|B] — track a wallet",
                "<b>/remove &lt;address&gt;</b> — stop tracking",
                "<b>/tier &lt;address&gt; &lt;A|B&gt;</b> — change tier",
                "<b>/set &lt;key&gt; &lt;value&gt;</b> — tune a threshold",
            ]
        lines += [
            "",
            "<b>Alert policy</b>",
            "A-tier buys alert on their own, above the size floor.",
            "B-tier is silent alone and surfaces only inside a conviction cluster — two or "
            "more wallets buying one token inside the window.",
            "",
            "<b>What the numbers mean</b>",
            "<b>profit</b> — realised SOL, buys against sells on positions already closed",
            "<b>wins</b> — share of completed trades that made money",
            "<b>trades</b> — completed round trips, bought then sold out",
            "<i>Open positions are excluded, so a wallet still holding a winner reads low.</i>",
        ]
        return "\n".join(lines)

    return "\n".join([
        "<b>Phooka Wallets</b>",
        "",
        "Two jobs, one bot.",
        "",
        "<b>📡 Tracking</b> — runs on its own. Watches 84 wallets and messages you when they buy.",
        "<b>🔍 Auditing</b> — runs when you ask. Digs into any token's holders, or any one wallet.",
        "",
        "<i>Pick a side for its commands.</i>",
    ])


def keyboard(which: str) -> dict:
    if which == "home":
        return {"inline_keyboard": [[
            {"text": "🔍 Auditing", "callback_data": "h|audit"},
            {"text": "📡 Tracking", "callback_data": "h|track"},
        ]]}
    return {"inline_keyboard": [[
        {"text": "↩ Back", "callback_data": "h|home"},
        {"text": "🔍 Auditing" if which == "track" else "📡 Tracking",
         "callback_data": "h|audit" if which == "track" else "h|track"},
    ]]}
