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
import html


def post() -> str:
    """What is new, for everyone. Kept short enough to be read in a group."""
    return "\n".join([
        "📣 <b>What's new in Phooka</b>", "",

        "<b>💰 /price &lt;ca&gt;</b>",
        "The quick look at any token, in about two seconds: market cap and the "
        "day's move up top, then liquidity, volume, the last hour's buys "
        "against its sells, how many hold it and how much the biggest few "
        "have, and whether mint and freeze are still live.",
        "<b>It draws the chart too</b> — candles and volume, priced in market "
        "cap. Buttons take you to a full scan, a watch, or a refresh without "
        "retyping the address.", "",

        "<b>👥 /holders &lt;ca&gt;</b> · <b>/holders &lt;ca&gt; 14h</b>",
        "How many wallets hold it and which way that is going — arrivals and "
        "departures as counts, not just percentages. An hour, six hours and a "
        "day come back straight away. Any other window is answered from what "
        "the bot has recorded for that token itself, and it starts recording "
        "the moment anyone asks.", "",

        "<b>🏷 /flag &lt;wallet&gt; &lt;what&gt;</b>",
        "The bot cannot tell a named caller from any other whale. You can. "
        "Flag one as <code>kol</code>, <code>smart</code>, <code>bot</code>, "
        "<code>mm</code>, <code>exchange</code>, <code>insider</code>, "
        "<code>team</code> or <code>scam</code> and every alert from that "
        "wallet says so afterwards. Flagging one as a bot, market maker, "
        "exchange or scam silences it entirely — which is how you stop hearing "
        "from wallets you have already judged. <b>/flaglist</b> shows them all "
        "with a button to take any back.", "",

        "<b>👀 Watching</b>",
        "Setting a watch now tells you the market cap it starts from, and "
        "every alert leads with the cap and how far it has moved since. "
        "Watching something already being watched asks what you want rather "
        "than quietly resetting the clock — add time, stop it, or leave it.", "",

        "<b>⚡ Faster</b>",
        "<b>/price</b> 4.5s → 2.2s · <b>/walletcheck</b> 13s → 5s · "
        "<b>/watch</b> setup 1.3s → 0.1s · <b>/scan</b> 75s → 69s. Mostly work "
        "that was being done twice, or waited on in turn when it could run at "
        "once.", "",

        "<b>🎯 Straighter answers</b>",
        "Cards used to print a failed lookup as a finding: <i>no trading "
        "record found</i> for a wallet whose record simply had not loaded, "
        "<i>could not be priced</i> for a wallet that holds nothing. Those are "
        "different facts and now read differently. What the bot could not "
        "read, it goes back for on its own and has ready by the next alert.",
        "",
        "<i>Everything is in</i> <code>/help</code><i>. The tracked wallets "
        "are still being tested — do your own research before buying "
        "anything.</i>",
    ])


def preview_note(n: int) -> str:
    who = "one chat" if n == 1 else f"{n} chats"
    return f"public note about what's new, to {who}"
