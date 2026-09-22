"""The /deployintel control centre (§21, §22, §23).

§23 is specific about the shape: a compact menu, not thirty lines of text.
So the panel is a short status block plus an inline keyboard, and every
setting is changed by tapping rather than by typing a command with
arguments -- which also means the settings can never be described in one
place and parsed in another.

The vocabulary is NOT defined here. Which triggers exist, which filters
exist and what each threshold defaults to all come from
`services/deploy_settings`, because this menu, the dashboard form and the
worker all have to agree, and three copies of "what counts as rich" is three
chances for an alert to fire on a floor nobody set.

Callback prefix is `di|`, which no existing handler claims -- checked against
every `data.startswith(...)` in commands.py before choosing it, since a
prefix collision would route deployment taps into another feature's parser.
"""
from __future__ import annotations

import html

from audit import chains
from services import deploy_settings as st

PREFIX = "di|"

# Telegram's own limit is 64 bytes of callback data. Every payload here is
# `di|` plus a short verb and key, so nothing approaches it -- but the
# threshold cycler encodes a value, which is why it cycles through a fixed
# list rather than carrying an arbitrary number.
CYCLES = {
    "min_wealth": (10_000, 25_000, 50_000, 100_000, 250_000, 1_000_000),
    "min_funding": (5_000, 10_000, 25_000, 50_000, 100_000, 500_000),
    "dormant_days": (30, 90, 180, 365),
    "min_score": (60, 70, 75, 80, 85, 90),
}


# One line per setting, saying what it actually does. They live beside the
# submenu that shows them rather than in helpmenu.py, because a checkbox whose
# meaning is a /help page away is a checkbox people guess at -- and the guesses
# here cost either silence or a firehose.
#
# Keyed by the same names `services/deploy_settings` owns, so a renamed
# trigger loses its blurb loudly (a missing key) rather than quietly
# describing the wrong switch.
TRIGGER_HELP = {
    "first_deploy": "never launched anything before",
    "rich_deploy": "a wallet past your wealth floor launched something",
    "dormant_deploy": "used to launch things, went quiet, just came back",
    "funded_deploy": "a rich wallet funded it, then it launched",
    "funded_buy": "a rich wallet funded it, then it bought in early",
}

# Triggers that are DESCRIBED but cannot fire yet, and why.
#
# `funded_buy` needs an early-buy feed that does not exist -- `_trigger_for`
# in services/deploy_intel.py has no branch that can return it, so the box
# would be a control that does nothing when tapped. CLAUDE.md names this
# exact failure ("a checkbox that cannot fire must not exist") about a
# `transfer` tracking event that was left out for the same reason.
#
# It is shown rather than hidden because it was asked for and belongs on the
# roadmap -- but shown as PENDING, and the toggle refuses instead of quietly
# storing a preference nothing reads. It becomes a real checkbox the day
# something feeds it.
PENDING_TRIGGERS = {
    "funded_buy": "needs the early-buy feed, which does not exist yet",
}

FILTER_HELP = {
    "exclude_cex": "Binance sending you money is a withdrawal, not a backer",
    "exclude_bot": "only on a stored bot score, never on being busy",
    "exclude_mm": "desks quoting both sides",
    "exclude_arb": "wallets that trade the spread, not the token",
    "exclude_infra": "launch factories, bridges, routers, system addresses",
}

THRESHOLD_HELP = {
    "min_wealth": "how rich a deployer has to be to count as rich",
    "min_funding": "how much money has to move for it to be a backer",
    "dormant_days": "the silence that counts as dormant — but a wallet's own "
                    "rhythm still overrules this",
    "min_score": "how strong the signal must be before anything is sent",
}


def _mark(key: str, on) -> str:
    """The checkbox glyph, or the pending one for a trigger that cannot fire."""
    if key in PENDING_TRIGGERS:
        return "⏳"
    return "✅" if on else "⬜"


def _money(v) -> str:
    v = float(v or 0)
    if v >= 1e6:
        return f"${v / 1e6:.0f}M"
    if v >= 1e3:
        return f"${v / 1e3:.0f}K"
    return f"${v:.0f}"


def panel(chat_id) -> tuple[str, dict]:
    """The status block and its keyboard. §23's compact form."""
    s = st.get(chat_id)
    on = s["enabled"]
    th = s["thresholds"]

    picked = [c for c in chains.ALL if c.key in s["chains"]]
    L = [f"💰 <b>DEPLOYMENT INTEL</b> · {'🟢 <b>ON</b>' if on else '🔴 <b>OFF</b>'}", ""]

    # What this is, once, at the top. The panel used to open straight into
    # four checkbox groups, which tells somebody who has never seen it what
    # the switches are called and nothing about what they do.
    if not on:
        L += ["<i>Watches every chain for new launches and tells you when a "
              "rich, dormant or freshly funded wallet is behind one. Nothing "
              "is sent until you press Enable, and only to this chat.</i>", ""]
    else:
        L += ["<i>Watching for new launches. Only this chat hears about "
              "them.</i>", ""]

    L.append("<b>Chains</b>")
    L.append(html.escape(", ".join(c.name for c in picked) or "none selected"))
    # Said once, here, rather than discovered from an empty card later: two of
    # the five chains can see a deployment and cannot read the wallet behind
    # it, so no trigger that needs wealth can ever fire there.
    blind = [c.name for c in picked if not c.can(chains.PORTFOLIO)]
    if blind:
        L.append(f"<i>{html.escape(', '.join(blind))}: deployments visible, "
                 f"wallet wealth not readable</i>")
    L.append("")

    L.append("<b>Triggers</b>")
    for key, name in st.TRIGGERS.items():
        L.append(f"{_mark(key, s['triggers'].get(key))} "
                 f"{html.escape(name)}")
    L.append("")

    L.append("<b>Thresholds</b>")
    L.append(f"Min deployer wealth <b>{_money(th['min_wealth'])}</b> · "
             f"min funding <b>{_money(th['min_funding'])}</b>")
    L.append(f"Dormant after <b>{int(th['dormant_days'])}d</b> · "
             f"min signal <b>{int(th['min_score'])}</b>")
    L.append("")

    L.append("<b>Filters</b>")
    L.append(" ".join(f"{'✅' if s['filters'].get(k) else '⬜'}"
                      f"{html.escape(n.replace('Exclude ', ''))}"
                      for k, n in st.FILTERS.items()))
    L.append("")

    # Empty and "every box ticked" are different selections, and the panel
    # has to say which: empty admits launches nothing could attribute (the
    # majority), a full selection does not.
    from intel import launchpads
    picked_p = s.get("protocols") or []
    L.append("<b>Launchpads</b>")
    muted = [k for k in st._protocol_keys() if k not in picked_p]
    if not picked_p:
        L.append("Any — including launches no platform could be "
                 "established for")
    elif st.UNATTRIBUTED in picked_p:
        # Everything except what was muted -- launches with no platform,
        # which is every EVM launch, still come through.
        L.append("Every launch except " + html.escape(", ".join(
            launchpads.display(k) for k in muted)) if muted else "Any")
        L.append("<i>launches with no platform still come through</i>")
    else:
        L.append(html.escape(", ".join(launchpads.display(k)
                                       for k in picked_p)))
        L.append("<i>only launches established to come from these</i>")

    # What actually gets SENT. The default is verified-route launches only,
    # and only Solana can be quoted -- so a chat with every chain ticked heard
    # nothing from the other four, and the setting that changes that was
    # dashboard-only. It is shown and changed here now (🔁 Change mode).
    L.append("")
    L += _mode_lines(s)
    return _sectioned(L), keyboard(chat_id, s)


_SECTION_ICON = {"Chains": "⛓", "Triggers": "🎯", "Thresholds": "🎚",
                 "Filters": "🧹", "Launchpads": "🚀", "Alert mode": "🔁"}


def _sectioned(lines: list) -> str:
    """The panel as the one card format (.190): every "<b>Title</b>" block
    becomes a quote headed by its icon and a CAPS title; the rest stays."""
    paras, cur = [], []
    for line in lines:
        if line == "":
            if cur:
                paras.append(cur)
                cur = []
        else:
            cur.append(line)
    if cur:
        paras.append(cur)
    out = []
    for para in paras:
        head = para[0]
        title = head[3:-4] if head.startswith("<b>") and head.endswith("</b>") else None
        if title in _SECTION_ICON and len(para) > 1:
            out.append("<blockquote>" + chr(10).join(
                [f"{_SECTION_ICON[title]} <b>{title.upper()}</b>", *para[1:]])
                + "</blockquote>")
        else:
            out.extend(para)
    return chr(10).join(out)


MODES = (("actionable_only", "ACTIONABLE ONLY"),
         ("actionable_and_intel", "ACTIONABLE + INTELLIGENCE ONLY"))


def _mode(s: dict) -> str:
    return (s.get("risk") or {}).get("alert_mode") or "actionable_only"


def _mode_lines(s: dict) -> list[str]:
    name = dict(MODES).get(_mode(s), "ACTIONABLE ONLY")
    if _mode(s) == "actionable_only":
        why = ("Only launches with a verified buy-and-sell route — Solana "
               "today. Other chains are recorded, not sent.")
    else:
        why = ("Ethereum, Base, BNB and Robinhood may be sent even when "
               "tradeability cannot currently be verified. Those cards say "
               "so; nothing is presented as tradeable that was not checked.")
    return ["<b>Alert mode</b>", f"✅ {name}", f"<i>{why}</i>"]


def keyboard(chat_id, s: dict | None = None) -> dict:
    s = s or st.get(chat_id)
    rows = [[
        {"text": "🔴 Disable" if s["enabled"] else "🟢 Enable",
         "callback_data": f"{PREFIX}on"},
        {"text": "📡 Recent", "callback_data": f"{PREFIX}recent"},
    ], [
        {"text": "🎯 Triggers", "callback_data": f"{PREFIX}m|trig"},
        {"text": "🎚 Thresholds", "callback_data": f"{PREFIX}m|thr"},
    ], [
        {"text": "🧹 Filters", "callback_data": f"{PREFIX}m|filt"},
        {"text": "⛓ Chains", "callback_data": f"{PREFIX}m|chain"},
    ], [
        {"text": "🚀 Launchpads", "callback_data": f"{PREFIX}m|proto"},
        {"text": "🔁 Change mode", "callback_data": f"{PREFIX}m|mode"},
    ]]
    return {"inline_keyboard": rows}


def submenu(chat_id, which: str) -> tuple[str, dict]:
    """One group of toggles, so no single screen is a wall of buttons."""
    s = st.get(chat_id)
    if which == "trig":
        # The blurb goes in the MESSAGE, not on the button. A button label is
        # truncated on a phone at roughly thirty characters, so a name plus an
        # explanation becomes a name plus an ellipsis -- which is the same
        # unlabelled checkbox with extra steps.
        head = ["🎯 <b>Triggers</b>", "<i>What is worth interrupting you for. "
                "Tap to turn one on or off.</i>", ""]
        head += [f"{_mark(k, s['triggers'].get(k))} <b>{html.escape(n)}</b>"
                 f" — {html.escape(PENDING_TRIGGERS[k] if k in PENDING_TRIGGERS else TRIGGER_HELP.get(k, ''))}"
                 for k, n in st.TRIGGERS.items()]
        if any(k in PENDING_TRIGGERS for k in st.TRIGGERS):
            head += ["", "<i>⏳ is not built yet. It is listed so you know it "
                     "is coming, and it cannot be switched on until it can "
                     "actually fire.</i>"]
        title = "\n".join(head)
        rows = [[{"text": f"{_mark(k, s['triggers'].get(k))} {n}",
                  "callback_data": f"{PREFIX}t|triggers|{k}"}]
                for k, n in st.TRIGGERS.items()]
    elif which == "filt":
        head = ["🧹 <b>Filters</b>",
                "<i>Noise to leave out. Anything filtered is still stored and "
                "still on the dashboard — hidden from alerts, never "
                "deleted.</i>", ""]
        head += [f"{'✅' if s['filters'].get(k) else '⬜'} <b>{html.escape(n)}</b>"
                 f" — {html.escape(FILTER_HELP.get(k, ''))}"
                 for k, n in st.FILTERS.items()]
        title = "\n".join(head)
        rows = [[{"text": f"{'✅' if s['filters'].get(k) else '⬜'} {n}",
                  "callback_data": f"{PREFIX}t|filters|{k}"}]
                for k, n in st.FILTERS.items()]
    elif which == "proto":
        from intel import launchpads
        picked = set(s.get("protocols") or [])
        head = ["🚀 <b>Launchpads</b>",
                "<i>Only alert on launches established to come from the "
                "platforms you tick. Tick nothing to hear about every "
                "platform — including launches nothing could attribute.</i>",
                ""]
        rows = []
        for key in st._protocol_keys():
            proto = launchpads.get(key, include_retired=False) or {}
            mark = "✅" if key in picked else "⬜"
            how = {launchpads.CONF_VERIFIED: "its own creation program",
                   launchpads.PROVIDER: "a provider's label"}.get(
                       proto.get("attribution_capability"), "unproven")
            # How it is attributed goes in the MESSAGE; a button label is
            # truncated on a phone and the name is the part that has to fit.
            head.append(f"{mark} <b>{html.escape(proto.get('display_name', key))}"
                        f"</b> — identified by {html.escape(how)}")
            rows.append([{"text": f"{mark} {proto.get('display_name', key)}",
                          "callback_data": f"{PREFIX}t|protocols|{key}"}])
        # No-platform, as a row of its own: every EVM launch lands here,
        # because platforms are only identified on Solana.
        mark = "✅" if st.UNATTRIBUTED in picked else "⬜"
        head.append(f"{mark} <b>No platform found</b> — launches nothing "
                    f"identified, including every EVM launch")
        rows.append([{"text": f"{mark} No platform found",
                      "callback_data": f"{PREFIX}t|protocols|{st.UNATTRIBUTED}"}])
        head += ["", "<i><b>All platforms</b> ticks every box, which still "
                 "leaves out launches no platform could be established for. "
                 "<b>Any</b> removes the filter.</i>"]
        title = "\n".join(head)
        rows.append([
            {"text": "✅ All platforms", "callback_data": f"{PREFIX}pa"},
            {"text": "🌐 Any", "callback_data": f"{PREFIX}pc"},
        ])
    elif which == "mode":
        cur = _mode(s)
        head = ["🔁 <b>Alert mode</b>",
                "<i>Which launches this chat is sent.</i>", "",
                "<b>ACTIONABLE ONLY</b> — a verified buy-and-sell route is "
                "required. That can be checked on Solana only today, so the "
                "other chains are recorded but not sent.", "",
                "<b>ACTIONABLE + INTELLIGENCE ONLY</b> — also sends launches "
                "where no route can be verified. Ethereum, Base, BNB and "
                "Robinhood may be sent even when tradeability cannot currently "
                "be verified; the card says so."]
        title = "\n".join(head)
        rows = [[{"text": f"{'✅' if cur == k else '⬜'} {n.title()}",
                  "callback_data": f"{PREFIX}am|{k}"}] for k, n in MODES]
    elif which == "chain":
        head = ["⛓ <b>Chains</b>",
                "<i>Which chains to watch for new launches.</i>", ""]
        rows = []
        for c in chains.ALL:
            if not c.can(chains.DEPLOY_FEED):
                continue
            mark = "✅" if c.key in s["chains"] else "⬜"
            # Said next to the checkbox rather than discovered later from a
            # card with an empty worth line: two of these can see a launch and
            # never read the wallet that made it.
            note = ("" if c.can(chains.PORTFOLIO)
                    else " — launches visible, but the wallet behind them "
                         "cannot be read at all (no explorer exists), so no "
                         "wealth-based alert can fire here")
            head.append(f"{mark} <b>{html.escape(c.name)}</b>"
                        f"{html.escape(note)}")
            rows.append([{"text": f"{mark} {c.name}"
                                  f"{'' if c.can(chains.PORTFOLIO) else ' (no wallet data)'}",
                          "callback_data": f"{PREFIX}t|chains|{c.key}"}])
        title = "\n".join(head)
    else:
        th = s["thresholds"]
        head = ["🎚 <b>Thresholds</b>",
                "<i>Where your bar sits. Tap a button to cycle it.</i>", "",
                f"<b>Wealth {_money(th['min_wealth'])}</b> — "
                f"{THRESHOLD_HELP['min_wealth']}",
                f"<b>Funding {_money(th['min_funding'])}</b> — "
                f"{THRESHOLD_HELP['min_funding']}",
                f"<b>Dormant {int(th['dormant_days'])}d</b> — "
                f"{THRESHOLD_HELP['dormant_days']}",
                f"<b>Signal {int(th['min_score'])}</b> — "
                f"{THRESHOLD_HELP['min_score']}",
                "",
                "<i>Lower these and you hear more, including more that turns "
                "out to be nothing.</i>"]
        title = "\n".join(head)
        rows = [
            [{"text": f"Wealth: {_money(th['min_wealth'])}",
              "callback_data": f"{PREFIX}c|min_wealth"}],
            [{"text": f"Funding: {_money(th['min_funding'])}",
              "callback_data": f"{PREFIX}c|min_funding"}],
            [{"text": f"Dormant: {int(th['dormant_days'])}d",
              "callback_data": f"{PREFIX}c|dormant_days"}],
            [{"text": f"Min signal: {int(th['min_score'])}",
              "callback_data": f"{PREFIX}c|min_score"}],
        ]
    rows.append([{"text": "‹ Back", "callback_data": f"{PREFIX}home"}])
    return title, {"inline_keyboard": rows}


def cycle(chat_id, key: str, *, uid=None) -> dict:
    """Step one threshold to its next allowed value, wrapping at the end."""
    if key not in CYCLES:
        return st.get(chat_id)
    cur = float(st.get(chat_id)["thresholds"].get(key) or 0)
    options = CYCLES[key]
    # Nearest rather than exact: a value set from the dashboard need not be
    # one of these, and an exact match test would silently restart the cycle
    # at the first option every time.
    nearest = min(range(len(options)), key=lambda i: abs(options[i] - cur))
    nxt = options[(nearest + 1) % len(options)]
    st.save(chat_id, updated_by=uid, thresholds={key: float(nxt)})
    return st.get(chat_id)


def handle(chat_id, data: str, *, uid=None) -> tuple[str, dict] | None:
    """Route one `di|` callback. Returns the new (text, keyboard), or None.

    Returning the whole panel rather than editing in place keeps one function
    responsible for what the screen says -- a handler that patched individual
    lines would be a second place the settings are described.
    """
    if not data.startswith(PREFIX):
        return None
    rest = data[len(PREFIX):]

    if rest in ("home", ""):
        return panel(chat_id)
    if rest == "on":
        st.toggle(chat_id, "enabled", "", updated_by=uid)
        return panel(chat_id)
    if rest.startswith("m|"):
        return submenu(chat_id, rest[2:])
    if rest.startswith("am|"):
        # One of two known values; anything else is ignored, and `save`
        # validates against ALERT_MODES as well.
        want = rest[3:]
        if want in dict(MODES):
            st.save(chat_id, updated_by=uid, risk={"alert_mode": want})
        return submenu(chat_id, "mode")
    if rest == "pa":
        st.select_all_protocols(chat_id, updated_by=uid)
        return submenu(chat_id, "proto")
    if rest == "pc":
        st.clear_protocols(chat_id, updated_by=uid)
        return submenu(chat_id, "proto")
    if rest.startswith("c|"):
        cycle(chat_id, rest[2:], uid=uid)
        return submenu(chat_id, "thr")
    if rest.startswith("t|"):
        try:
            _, group, key = rest.split("|", 2)
        except ValueError:
            return panel(chat_id)
        # A trigger with no detector does not get to store a preference.
        # Saving one would leave a chat believing it had switched something
        # on, which is worse than the button plainly not moving.
        if group == "triggers" and key in PENDING_TRIGGERS:
            return submenu(chat_id, "trig")
        st.toggle(chat_id, group, key, updated_by=uid)
        return submenu(chat_id, {"triggers": "trig", "filters": "filt",
                                 "chains": "chain",
                                 "protocols": "proto"}.get(group, "trig"))
    return None
