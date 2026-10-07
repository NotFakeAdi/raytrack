# RayTrack: what runs itself, and what needs you

One page. If you read nothing else here, read the last two sections: they
are the list of things the system will never do without you, and the list
of things it will do while you are asleep.

---

## Where alerts go

**Dashboard → Settings → Notifications**, or `/notifications` in Telegram
(admins only).

A *destination* is a room the bot is already in. It is **discovered**, not
typed: the chat ids in `TELEGRAM_CHAT_IDS`, the admins in
`TELEGRAM_ADMIN_IDS`, and any room that redeemed an access code. There is
nowhere in the product to enter a chat id, and the server refuses one.

A *route* is a destination, a family of signals, and a mode:

| Mode | What it means |
|---|---|
| `IMMEDIATE` | sent as it happens |
| `DIGEST` | held and sent in one periodic summary |
| `CRITICAL_ONLY` | only P0, and only from that family |
| `OFF` | not delivered here. Still recorded, still on the dashboard |

Nothing in between. A family with **no rule at all** is `NOT_CONFIGURED`,
which is not the same as `OFF` — the system will not broadcast to a room
it was never told to broadcast to, and the screen says so rather than
leaving the line out.

Start from a **preset** (Trading, Intelligence, System & ops, All high
value) and adjust. A family the contract marks default-off is never switched
on by a preset, including the widest one (Learning was the only one, and it
went with the learning layer).

### Which kinds of alert can actually fire

Settings → Notifications shows every category as **live** or **no producer
yet**, and the Advanced view names the module each one comes from.

**24 of the 31 categories have a producer today.** The other 7 are
configurable and will not fire, and the screen says so rather than offering
a switch that does nothing. Among them, two are deliberate refusals rather
than gaps:

- **Verified bundle** — the bundle detector never claims one, because no
  same-block proof source is read. A producer here would be the claim the
  code refuses to make.
- **Smart-money-like activity** — nothing emits it, and Nansen is off. A
  label is not a verdict.

The rest are honest gaps: funding lineage has no change detector; alpha
candidate is a filtered read of events other categories already carry; and
the tracked-wallet buy and the mid/long-term signals have no producer yet.
(The categories only the retired autonomous engine and learning layer could
emit -- clusters forming, unusual funding, liquidity anomalies, behaviour
changes, favourable evidence, model and dataset events -- left with them.)

### "Why did that not arrive?"

Settings → Notifications → **Where would this go?** Pick a category; the
table names every destination and the rule that answered. Asking sends
nothing. The **Ledger** below it is the same answer after the fact: every
routed signal, whether it went, and why it did not.

### Fewer, richer messages

Three whale buys on one token inside three minutes are **one card** that
says `×3`. The two that did not send are still rows in the ledger pointing
at the one that carried them, so the count is checkable. A different
token, a different kind of finding, or a later window is a different card:
nothing materially different is ever suppressed.

---

## What repairs itself

Only from this list, only when `OPS_REPAIR_ENABLED=1`, and only with a
check afterwards that reads the new state back:

| Problem | Action | Proven by |
|---|---|---|
| a worker task is not running | restart it | the task is running again |
| engine leases held by a dead worker | expire them | no stale lease remains |
| a QA job claimed by a runner that vanished | requeue it | nothing is abandoned |
| delivery rows claimed and never settled | settle them | nothing is stranded |
| a scan open since a previous process | close it | none open over an hour |
| the command menu drifted from the router | republish | Telegram reports them |
| the Helius webhook lost its addresses | resync | the webhook carries them |
| the durable cache is holding expired rows | sweep | the cache answers |
| the store stopped answering | close the pool so the next query reconnects | it answers |

Two more are **observation only** and never claim a repair: a provider
cooling down after a 429 (the provider layer already backs off — retrying
is the opposite of the fix) and the Nansen credit gate refusing requests
(the gate *is* the control).

**Repaired ≠ verified.** The Operations page shows both columns. An action
that ran without a check confirming it reads *degraded*, not *self-healed*,
and a repair that changed no state is not counted as a repair however
cleanly it ran.

---

## What it cannot repair

Anything without a playbook above. When the supervisor meets one it:

1. records an **incident**, deduplicated on a fingerprint so one broken
   thing is one row with a count;
2. writes a **repair packet** — symptom, timestamps, the worker or route,
   the likely module, a suggested test, the last healthy release;
3. sends it to whichever destination takes the System family;
4. lists it under **Needs you** on the Command Centre.

The packet is meant to be copied straight into the next Claude Code
session. It carries evidence and never a patch, because nothing in this
system may write source.

---

## Dashboard QA

**Semantic** (free, runs on the server, every 6h and after every release):
every navigation entry has a route, every route a page, every page reads
an endpoint that still exists, the sidebar is within budget, no two pages
share a name.

**Browser** (needs a real browser): overflow, blank panels, console
errors, failed requests, broken images, missing headings — at **375, 768
and 1280**.

If no browser ran, the result is `BROWSER_QA_UNAVAILABLE`. It is never
rounded up to a pass, and the semantic result is never offered as a
substitute.

### Running the browser audit from your PC

```
pip install playwright
playwright install chromium
set OPS_QA_URL=https://web-production-ce923.up.railway.app
set ADMIN_API_TOKEN=...          (in the environment, never on the command line)
python -m ops.qa_agent
```

It polls, claims a job, drives the browser, and posts findings back. No
inbound port, no tunnel — it only makes outbound requests. Screenshots stay
on your machine; the server is told the filename. With the PC off, jobs sit
`PENDING` and say so.

`/qa` in Telegram runs the semantic audit and reports it in one card.

---

## The switches

All default OFF. Set on the host; the dashboard reads them and cannot
change one.

| Variable | What it does |
|---|---|
| `OPS_ENABLED` | the master switch. Off, nothing below runs |
| `OPS_SUPERVISOR_ENABLED` | watch and record. Changes nothing |
| `OPS_REPAIR_ENABLED` | act on what was observed, playbooks only |
| `OPS_ROUTING_ENABLED` | actually deliver. Off = route and record only |
| `OPS_QA_ENABLED` | audit the dashboard on a schedule |
| `OPS_QA_BROWSER_ENABLED` | allow a browser audit. Never implies one exists |

Watching and acting are separate switches because they fail differently:
watching costs nothing and tells you what is wrong; acting changes the
running system, and you should be able to have the first without the
second while you decide whether you trust it.

Suggested order on a live deploy: `OPS_ENABLED=1` alone, read the
Operations page for a day. Then `OPS_SUPERVISOR_ENABLED=1`. Then configure
routing and turn on `OPS_ROUTING_ENABLED=1`. Then `OPS_REPAIR_ENABLED=1`
last.

---

## A warning worth reading before you turn routing on

Wallet alerts **already reach Telegram** through the gate
they have always used. Turning `OPS_ROUTING_ENABLED=1` with the Wallet or
Deployments family set to IMMEDIATE means a room gets both: the card it
has always had, and a second one from the routing layer.

That is a deliberate consequence of not changing existing alert semantics.
Until you decide which path a room should use, either leave
`OPS_ROUTING_ENABLED` off — the ledger still shows what would have gone
where — or route those families to a room that is not already on the
existing alert list, such as the admin DM.

## What the system does without you

- restarts a worker whose loop died, and proves it is running again
- returns abandoned investigations and QA jobs to their queues
- closes scans a crashed process left open
- republishes the Telegram command menu when it drifts
- resyncs the Helius webhook when it loses its addresses
- reconnects to the store after a transient failure
- sweeps expired cache rows
- folds repeated signals into one card, and holds low-value ones for a digest
- audits its own dashboard and records what broke
- reports all of the above once, not once per retry

## What the system will never do without you

- promote a model, or make one active in production
- execute a trade — there is no trade path in this repository
- run a shell command, execute generated code, or install a dependency
- modify its own source, commit, or push
- write or change a secret
- delete data, or perform any destructive database operation
- message a room it was not already authorised for
- turn a signal on that you switched off

These are not discouraged. `ops/contract.py` lists them, `needs_human()`
defaults to refusing anything it does not recognise, and a test parses
every file in the package to check none of them is reachable.
