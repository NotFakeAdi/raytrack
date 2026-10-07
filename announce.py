"""The public note about what changed, written for people who do not read a changelog.

The changelog is for whoever runs this: it names functions, says what was wrong
and why, and posts one entry per release to the home group. That is the wrong
register for a room of traders who only want to know what the bot does now that
it did not do last week.

So this is a separate thing, written once per batch of work, in the second
person, listing only what somebody can actually go and use. It is proposed
through the same approval gate as everything else the bot says unasked -- the
owner sees it in a DM and presses the button, or does not.
"""


def post() -> str:
    """What is new, for everyone. Kept short enough to be read in a group.

    Rewritten for the launch-alerts release. Written in the second person and
    around what somebody can go and do, not around what changed in the code --
    "Ethereum and Base now work" is the news; the chain registry underneath it
    is not, however much of the work it was.

    The limits are in here on purpose. A room that finds out on its own that
    /scan checks fewer things on Ethereum has learned two things: that, and
    that the bot did not mention it.
    """
    return "\n".join([
        "📣 <b>What's new in Phooka</b>", "",

        "<b>🛑 Two features were removed</b>",
        "DEX Radar and the launch feed are gone, with their commands: "
        "/dexradar, /deployintel and /deployerstatus no longer exist, and "
        "neither do their dashboard pages. They watched every new token on "
        "chain, which is not what this bot is for — it follows "
        "wallets. Nothing about tracked wallets, watches or alerts "
        "changed.", "",

        "<b>📋 What you can no longer ask</b>",
        "Who deployed a token, which launchpad it came from, and whether a "
        "launch was tradeable are <b>not supported</b> any more — "
        "those answers came from the feed that was removed. Tokens a "
        "tracked wallet buys are still watched, priced and alerted on "
        "exactly as before.", "",

        "<b>❓ Easier to find your way</b>",
        "/help is short again, and every command now shows up when you type "
        "<b>/</b>.", "",

        "<i>Everything is in</i> <code>/help</code><i>. /scan, /price, "
        "/walletcheck and /watch work as before. The tracked wallets are still "
        "being tested — do your own research before buying anything.</i>",
    ])

def preview_note(n: int) -> str:
    who = "one chat" if n == 1 else f"{n} chats"
    return f"public note about what's new, to {who}"
