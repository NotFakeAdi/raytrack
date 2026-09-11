"""/help, as pages rather than one wall.

The bot does two unrelated jobs — it watches tracked wallets and alerts on their
buys, and it audits any token's holders on demand — and a single /help listed
fourteen commands, an alert policy and a glossary in one message. Nobody reads
the middle of that.

One message that swaps its own contents: a short home page saying what the two
halves are, and a page each. Callbacks are prefixed "h|" to match RayTrack's
existing "p|" paging and stay clear of the audit keyboard's "a:".
"""
import config
from audit.classify import DEFAULTS


def _how_to_type() -> list[str]:
    """Discord has two ways to run a command and Telegram has one.

    Said once, on the home page, rather than rewriting every "/scan <mint>" in
    the help: on Discord both forms work and the slash form is the one the
    client autocompletes, so nothing below has to change.
    """
    if not config.IS_DISCORD:
        return []
    p = config.DISCORD_PREFIX
    return ["",
            f"<i>Type <b>/</b> for the command list, or use <b>{p}</b> — "
            f"<code>{p}scan &lt;mint&gt;</code> and <code>/scan</code> do the "
            "same thing.</i>"]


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
            "<b>/price &lt;mint&gt;</b>",
            "The quick look, in about a second: price, market cap, liquidity "
            "and how thin it is, volume, the last hour's buys against its "
            "sells, how many hold it and how much the biggest few have, and "
            "whether mint and freeze are still live. Buttons underneath go "
            "deeper without retyping the address.",
            "",
            "<b>/holders &lt;mint&gt;</b> · <b>/holders &lt;mint&gt; 14h</b>",
            "How many wallets hold it and which way that has been going. An "
            "hour, six hours and a day come back straight away; any other "
            "window is answered from what I have recorded for that token "
            "myself, and I start recording the moment anyone asks about it.",
            "",
            "<b>/scan &lt;mint&gt;</b>",
            "Audit a token's holders. The slow half — who those holders are, "
            "when they got in and what they have done since.",
            "",
            "<b>/walletcheck &lt;address&gt;</b>",
            "Everything about one wallet: net worth, holdings, win rate, best and worst "
            "recent trades, and what kind of trader it is.",
            "",
            "<b>What a scan gives you</b>",
            f"Not the top fifty. The holders worth reading — wallets worth {floor} or more, "
            "plus anything fresh or dormant at any size. For each: the market cap they got "
            "in at, what they have done since, their win rate and profit across every token "
            "they trade, and a read on how much to trust the position.",
            "",
            "<i>A scan takes one to three minutes, and only one runs at a time.</i>",
            "",
            "<i>Scans and wallet checks are capped at 20 each per day per chat. They share one paid data allowance with the alerts, and /status shows what is left.</i>",
        ])

    if which == "watch":
        return '\n'.join([
            "<b>WATCHING</b> — you point, it keeps looking",
            "",
            "Between the other two. You give it a token and walk away; it watches "
            "that token for as long as you said and speaks up when the right kind "
            "of wallet buys in.",
            "",
            "<i>Use it on something you have just been shown and do not trust yet. "
            "A scan tells you who is holding now; this tells you who arrives next.</i>",
            "",
            "<b>Paste a contract address</b>",
            "The quickest way. Drop a mint in the chat and it offers to watch it — "
            "pick 30 minutes, a few hours, or up to three days from the buttons.",
            "",
            "<b>/watch &lt;mint&gt; [30m|6h|3d]</b>",
            "The same thing typed out. Up to 14 days. Asking again on a token "
            "already being watched extends it.",
            "",
            "<b>Solana, Ethereum and Base</b>",
            "Paste any of the three. Which chain a token is on comes from the "
            "index that prices it, not from the address — an address "
            "starting <code>0x</code> is valid on Ethereum and Base at the "
            "same time and says nothing about which.",
            "",
            "On Ethereum and Base, <code>/watch</code>, <code>/scan</code>, "
            "<code>/price</code>, <code>/holders</code> and "
            "<code>/walletcheck</code> all work, with three honest "
            "differences. Buys are <b>polled</b> rather than pushed, so an "
            "alert lands within about a minute rather than a second. A "
            "<code>/scan</code> there does <b>not</b> run the sniper, bundle "
            "or insider checks — all three are measured in Solana slots, "
            "which those chains do not have — and the card says they did "
            "not run rather than showing a green tick nobody earned. And a "
            "token there has no <b>mint or freeze authority</b> to revoke, so "
            "instead the card reports whether the contract’s code is "
            "published and whether it can be swapped out underneath you.",
            "",
            "A <b>wallet</b> on <code>0x</code> is asked about rather than "
            "guessed: the same address is live on every EVM chain, holding "
            "different things, so <code>/walletcheck</code> puts up a chain "
            "picker. <b>BNB is not supported</b> — nothing free will say "
            "what a BNB wallet has done, and two of the three signals would be "
            "permanently missing.",
            "",
            "<b>/unwatch &lt;mint&gt;</b>",
            "Stop early.",
            "",
            "<b>/watchlist</b>",
            "Tokens on watch here, what each is worth now against when you started, and how many alerts it has fired. Up to 10 at once. Each row carries a <b>set alerts</b> button, and there is an <b>Unwatch all</b> when there is more than one to stop — it asks first, and names what would go.",
            "",
            "<b>Tracking — 🔔 on an alert, or from /watchlist</b>",
            "An alert tells you once. <b>Tracking</b> is you asking it to keep looking. They are separate on purpose: watching a token means \"tell me when a wallet trips a signal here\", tracking means \"keep checking and tell me what happens after\", and a token can be watched with tracking off — which is the default.",
            "Tap <b>🔔 Track this token</b> and pick how long (1h to 7d), how often to check, which events matter — whale buys, dormant wallets, DCAs, sells, exits, price or liquidity moves — and the thresholds. Nothing recurring starts until you press <b>Save tracking</b>.",
            "A check that finds nothing <b>says nothing</b>. No \"still holding\", no \"token is +3%\". You hear from it when something you picked actually happens, and it stops by itself when the time you set runs out.",
            "",
            "<b>/dormantlist</b>",
            "Which sleepers woke up for what. Pick a watched token and it lists every dormant wallet that bought it since <b>you</b> started watching — <b>longest asleep first</b>, each with what it got in at, what its bag is worth now and its cumulative P&amp;L. The count sits on each button, so you can see which token the sleepers went for without opening anything. It reads what it needs off the chain by itself; nothing to press.",
            "",
            "<b>What sets off an alert</b>",
            "Three kinds of buyer, and nothing else:",
            "<b>Dormant</b> — silent for a week or more, then woke up for this. There is "
            "no upper limit: two years asleep counts, and counts for more. Size and trading "
            "style do not come into it.",
            "<b>Fresh</b> — the wallet is days old with barely any history.",

            "<b>Whale</b> — worth six figures across everything it holds. On its own a "
            "reason to look; alongside either of the others, what makes them loud.",
            "",
            "<i>A buyer is flagged <b>KOL</b> on top of any of these when GMGN knows them as "
            "one, so a public entry is never missed.</i>",
            "",
            "<b>What you get</b>",
            "A wallet's <b>first buy</b> of a watched token gets the full card: who bought, "
            "which kind they are, how much, at what market cap, what the wallet is worth, and "
            "its record across every token it trades.",
            "",
            "Every buy after that is a one-line top-up notice instead — the same wallet "
            "adding to a position already reported. Several inside a few minutes are added "
            "together into one line, so nothing is lost and nothing repeats.",
            "",
            "<i>Very small buys are skipped: they are not worth the lookup.</i>",
            "",
            "<i>Every watch ends by itself. Nothing here runs forever.</i>",
        ])

    if which == "deploy":
        # Built from the vocabulary rather than typed out, so a trigger or
        # filter renamed in services/deploy_settings.py cannot leave this page
        # describing a set the menu no longer has. The same reason the
        # dashboard fetches /deployments/vocabulary instead of keeping a list.
        from services import deploy_settings as _ds
        from audit import chains as _ch
        blind = [c.name for c in _ch.ALL
                 if c.can(_ch.DEPLOY_FEED) and not c.can(_ch.PORTFOLIO)]
        d = _ds.defaults()["thresholds"]
        return "\n".join([
            "<b>DEPLOYMENTS</b> — who just launched something",
            "",
            "The other three jobs start from a token or a wallet you already "
            "know about. This one starts from the whole chain: every new "
            "launch on all five, the wallet behind it, and whether that wallet "
            "is worth your attention.",
            "",
            "<i>It is OFF until you turn it on, and it only ever messages the "
            "chat that did.</i>",
            "",
            "<b>/deployintel</b> — turn it on, and set what you want",
            "<i>Also </i><b>/deploy</b><i> or </i><b>/deployments</b><i>.</i>",
            "",
            "<b>/deployerstatus</b> — is the feed actually catching "
            "launches right now",
            "<i>A different question from whether anything alerted. It shows "
            "what was seen, what got enriched and what was sent as three "
            "separate numbers, plus which launch platforms are being "
            "attributed.</i>",
            "",
            "<b>What sets off an alert</b>",
            "<b>Rich deploy</b> — a wallet worth more than your floor "
            "launched something.",
            "<b>First-ever deploy</b> — it has never launched anything "
            "before. Said two ways: <i>verified</i> when our records go back "
            "far enough to mean it, and <i>first we have seen</i> when they "
            "do not. Those are different claims and the card keeps them apart.",
            "<b>Dormant deploy</b> — it used to launch things, went quiet, "
            "and just came back. Measured against <i>its own</i> rhythm, not "
            "the calendar: a wallet that has always launched twice a year "
            "doing it again is not news, and a wallet that launched weekly "
            "then vanished for a year is.",
            "<b>Rich-funded deploy</b> — a wealthy wallet sent money to a "
            "fresh one, and that one launched something shortly after. One "
            "alert for the whole sequence, not three.",
            "",
            "<b>What it throws away</b>",
            "Exchanges, bridges, launch factories, bots, market makers and "
            "arbitrage. Money arriving from Binance is not a rich wallet "
            "backing you — it is a withdrawal, and the card says so rather "
            "than counting it as a relationship.",
            "<i>Filtered wallets are stored, never deleted. The dashboard "
            "shows what was dismissed and why.</i>",
            "",
            "<b>The numbers on the card</b>",
            "<b>SIGNAL</b> — 0-100, built from wealth, how unusual the launch "
            "is, the funding behind it, past launches and the token itself. "
            "It needs at least three of those; with fewer it says so instead "
            "of showing a number built from one thing.",
            "<b>Dormancy confidence</b> — how much the wallet's own history "
            "backs up calling it dormant. One previous launch is a low number "
            "however long the gap.",
            "<b>Not checked</b> — what could not be read. Blank is not zero, "
            "and the card would rather admit a gap than fill it in.",
            "",
            "<b>Your floors</b> <i>(all changeable in </i><b>/deployintel</b><i>)</i>",
            f"Wealth <b>${int(d['min_wealth']):,}</b> · "
            f"Funding <b>${int(d['min_funding']):,}</b> · "
            f"Dormant after <b>{int(d['dormant_days'])}d</b> · "
            f"Signal at least <b>{int(d['min_score'])}</b>",
            "",
            "<b>Buttons on the card</b>",
            "Every address is a tap-to-copy button — the contract, the "
            "deployer, the funder — and each copies the <i>whole</i> address, "
            "not the shortened one printed above it.",
            "",
            "<b>Worth knowing</b>",
            "It spots a launch when the token gets a tradeable pool, so "
            "something deployed and never listed will not appear.",
            (f"<i>{', '.join(blind)}: the launch is visible but the wallet "
             "behind it cannot be read at all — no explorer exists for those "
             "chains. Those cards show a deployer and nothing about it, and "
             "no wealth-based alert can fire there.</i>") if blind else "",
            "",
            "<i>The card is deliberately short. The dashboard's "
            "<b>Deployment intel</b> page has the rest: everything detected, "
            "everything dismissed, repeat deployers, and TXT/CSV/JSON "
            "downloads.</i>",
        ])

    if which == "track":
        lines = [
            "<b>TRACKING</b> — it watches, and tells you",
            "",
            "This half runs on its own: 84 wallets are watched continuously. Whether "
            "this chat hears about it is its own choice — a room opts in when it "
            "unlocks, and <b>/trackedwallets</b> changes its mind later.",
            "",
            "<i>An A-tier wallet buying alerts by itself. B-tier only surfaces when several "
            "wallets pile into the same token at once.</i>",
            "",
            "<b>/status</b> — what's tracked and 24h activity",
            "<b>/list</b> [a|b] — tracked wallets",
            "<b>/top</b> [n] — best tracked wallets by realised PnL",
            "<b>/wallet &lt;address&gt;</b> — stats for a tracked wallet",
            "<b>/trackedwallets</b> — what this chat follows, alerts on or off, and pausing",
            "<b>/settings</b> — this chat's alert thresholds",
            "<b>/add &lt;address&gt;</b> [A|B] — follow a wallet here",
            "<b>/remove &lt;address&gt;</b> — stop following it here",
            "<b>/set &lt;key&gt; &lt;value&gt;</b> — change a threshold for this chat",
            "",
            "<b>Flagging wallets</b>",
            "<b>/flag &lt;address&gt; &lt;what&gt;</b> — say what a wallet is, so every future "
            "alert from it says so too. <code>kol</code>, <code>smart</code>, "
            "<code>bot</code>, <code>mm</code>, <code>exchange</code>, "
            "<code>insider</code>, <code>team</code>, <code>scam</code>.",
            "<b>/unflag &lt;address&gt;</b> — take one back.",
            "<b>/flaglist</b> — the whole list: what each wallet was called, "
            "who said so and when, with a button to remove any of them and one "
            "to add another by hand.",
            "<i>Anyone here can flag; whoever set one can remove it. Flagging a "
            "wallet as a bot, market maker, exchange or scam silences its alerts "
            "— which is how you stop hearing from wallets you have already "
            "judged.</i>",
        ]
        if is_admin:
            import config as _c
            me = _c.BOT_USERNAME or "thisbot"
            lines += [
                "",
                "<b>Manage</b> <i>(admins)</i>",
                "<b>/dmuser</b> — the same list, opened on the direct-messages page",
                "<b>/lockdown</b> — stop the bot everywhere but here, and tell them; "
                "<code>/lockdown off</code> resumes",
                "<b>/terminatebot &lt;chat&gt; &lt;when&gt;</b> — schedule the "
                "bot out of any chat by name or id, from anywhere; "
                "<b>/chats</b> has a ⏳ Terminate button that does the same",
                "<b>/announce</b> — propose the public what's-new note to "
                "every chat; <b>/announce &lt;id or name&gt;</b> sends it to "
                "one. Either way it arrives in your DMs for approval first",
                "<b>/health</b> — lockdown, group reach, storage and the "
                "running release, instantly",
                "<b>/selftest</b> — probe every dependency and say what is broken",
                "<b>/usage</b> — what the Helius key has cost this month, what "
                "is spending it, and whether the pace lasts the month",
                "<b>/newcode</b> — mint an access code",
                "<b>/chats</b> — everyone with access, DMs and groups on separate pages, five at a time. Each row has <b>🚫 Revoke</b> (asks first, then ends access and tells them) and <b>⏳ Terminate</b> (schedules the bot out of the room). Goes to your DMs, never to the room you asked in",
                "<b>/lock &lt;chat id&gt;</b> — revoke a chat's access",
                "",
                # The single most reported "bug", and it is not one: Telegram
                # withholds plain commands from a privacy-mode bot that is not
                # an admin, so nothing arrives, nothing answers, and nothing
                # can be logged. Written down here because the explanation
                # only ever reached whoever asked about it.
                "<b>When a command does nothing in a group</b>",
                "<i>It almost certainly never arrived. Telegram does not show "
                "a bot plain messages in a group unless the bot is an admin "
                "there — so</i> <code>/scan &lt;mint&gt;</code> <i>is not "
                "ignored, it is never delivered, and nothing on this side can "
                "answer or even notice it.</i>",
                f"<b>Right now:</b> address it — <code>/scan@{me} "
                "&lt;mint&gt;</code>. Addressed commands always arrive.",
                "<b>Permanently, either one:</b>",
                "• make the bot an <b>admin</b> of that group — immediate, "
                "nothing else to do",
                "• BotFather → <code>/mybots</code> → this bot → Bot Settings "
                "→ <b>Group Privacy</b> → Turn off, <i>then remove and re-add "
                "the bot to each group</i> — Telegram only applies that on join",
                "<i>Admin also brings back pasting a contract address on its "
                "own, which privacy blocks entirely.</i>",
                "<b>/health</b> <i>says which state you are in:</i> "
                "<b>Group reach</b> <i>reads</i> privacy off <i>when plain "
                "commands work everywhere.</i>",
                "<b>/terminatebot &lt;5d|2h|now|cancel&gt;</b> — schedule this bot to "
                "leave the chat. Works from any group, admin of it or not.",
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
        "Four jobs, one bot.",
        "",
        "<b>📡 Tracking</b> — runs on its own. Watches 84 wallets and messages the chats "
        "that asked to hear about them.",
        "<b>🔍 Auditing</b> — runs when you ask. Digs into any token's holders, or any one wallet.",
        "<b>👀 Watching</b> — point it at one token. It tells you when a whale, a dormant "
        "wallet or a fresh one buys in.",
        "<b>🚀 Deployments</b> — watches every chain for new launches and tells you when a "
        "rich, dormant or freshly funded wallet is the one behind it. Off until you turn it on.",
        "",
        "<i>Pick one for its commands.</i>",
        "",
        "<i>Locked somewhere new? </i><code>/redeem &lt;code&gt;</code><i> unlocks the chat it is sent in.</i>",
    ] + _how_to_type())


def keyboard(which: str) -> dict:
    PAGES = (("audit", "🔍 Auditing"), ("watch", "👀 Watching"),
             ("track", "📡 Tracking"), ("deploy", "🚀 Deployments"))
    if which == "home":
        # Two rows rather than one. Four buttons on a single row squeeze each
        # label until Telegram truncates it on a phone, which is where this is
        # read -- "🔍 Audit…" beside "👀 Watch…" is a menu you have to guess at.
        return {"inline_keyboard": [
            [{"text": n, "callback_data": f"h|{k}"} for k, n in PAGES[:2]],
            [{"text": n, "callback_data": f"h|{k}"} for k, n in PAGES[2:]]]}
    # The two pages you are not on, plus the way back. A button to the page you
    # are already reading does nothing, and Telegram shows no feedback for a
    # no-op tap, so it reads as a missed press.
    others = [{"text": n, "callback_data": f"h|{k}"} for k, n in PAGES if k != which]
    return {"inline_keyboard": [others,
                                [{"text": "↩ Back", "callback_data": "h|home"}]]}
