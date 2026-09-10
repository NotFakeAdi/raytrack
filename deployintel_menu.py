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
    L = ["💰 <b>DEPLOYMENT INTEL</b>",
         f"Status: {'🟢 ON' if on else '🔴 OFF'}", ""]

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
        L.append(f"{'✅' if s['triggers'].get(key) else '⬜'} "
                 f"{html.escape(name)}")
    L.append("")

    L.append("<b>Thresholds</b>")
    L.append(f"Wealth: {_money(th['min_wealth'])} · "
             f"Funding: {_money(th['min_funding'])}")
    L.append(f"Dormant: {int(th['dormant_days'])}d · "
             f"Signal: {int(th['min_score'])}")
    L.append("")

    L.append("<b>Filters</b>")
    L.append(" ".join(f"{'✅' if s['filters'].get(k) else '⬜'}"
                      f"{html.escape(n.replace('Exclude ', ''))}"
                      for k, n in st.FILTERS.items()))
    return "\n".join(L), keyboard(chat_id, s)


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
    ]]
    return {"inline_keyboard": rows}


def submenu(chat_id, which: str) -> tuple[str, dict]:
    """One group of toggles, so no single screen is a wall of buttons."""
    s = st.get(chat_id)
    if which == "trig":
        title = "🎯 <b>Triggers</b>\nTap to turn one on or off."
        rows = [[{"text": f"{'✅' if s['triggers'].get(k) else '⬜'} {n}",
                  "callback_data": f"{PREFIX}t|triggers|{k}"}]
                for k, n in st.TRIGGERS.items()]
    elif which == "filt":
        title = ("🧹 <b>Filters</b>\nExcluded wallets are still stored — "
                 "they are hidden from alerts, not deleted.")
        rows = [[{"text": f"{'✅' if s['filters'].get(k) else '⬜'} {n}",
                  "callback_data": f"{PREFIX}t|filters|{k}"}]
                for k, n in st.FILTERS.items()]
    elif which == "chain":
        title = "⛓ <b>Chains</b>\nWhich chains to watch for deployments."
        rows = []
        for c in chains.ALL:
            if not c.can(chains.DEPLOY_FEED):
                continue
            mark = "✅" if c.key in s["chains"] else "⬜"
            note = "" if c.can(chains.PORTFOLIO) else "  (no wallet data)"
            rows.append([{"text": f"{mark} {c.name}{note}",
                          "callback_data": f"{PREFIX}t|chains|{c.key}"}])
    else:
        th = s["thresholds"]
        title = "🎚 <b>Thresholds</b>\nTap to cycle through the options."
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
    if rest.startswith("c|"):
        cycle(chat_id, rest[2:], uid=uid)
        return submenu(chat_id, "thr")
    if rest.startswith("t|"):
        try:
            _, group, key = rest.split("|", 2)
        except ValueError:
            return panel(chat_id)
        st.toggle(chat_id, group, key, updated_by=uid)
        return submenu(chat_id, {"triggers": "trig", "filters": "filt",
                                 "chains": "chain"}.get(group, "trig"))
    return None
