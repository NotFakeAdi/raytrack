// The radar's controls: what applies to everything, which presets are on,
// and the conditions behind each one.
//
// Radar setup: which chains are swept, and tokens put on by hand.
//
// THE CONDITIONS ARE NOT HERE ANY MORE. Four designs tried to make this
// page the radar's controls -- a card per preset, then a curated dozen,
// then a universal gate above a per-preset editor -- and the report that
// ended it named why none of them worked: "The Radar page is the token
// scanner; Filters is a compact modal/panel controlling that scanner."
//
// Knobs belong beside the thing they turn. They are in `RadarFilters`,
// opened from the DEX Radar page, over the list of tokens they judge.
// What is left here is genuinely separate: a chain switched off is not
// a filter, it is a sweep that does not run, and a token typed in by
// hand skips the filter entirely.

import { useState } from "react";
import { useLive } from "../lib/refresh";
import { Action, Badge, Body, Chain, Freshly, Panel, Table } from "../lib/ui";

interface ChainRow { chain: string; name: string; enabled: boolean }

const CHAINS = ["solana", "ethereum", "base", "bnb", "robinhood"];

export default function RadarSettings() {
  const live = useLive<{ ok: boolean; chains: ChainRow[] }>(
    "/product/radar?state=SEEN&limit=1", { interval: 120 });
  const chains = live.data?.chains ?? [];

  return (
    <>
      <div className="page-head">
        <h1>Radar Setup</h1>
        <Freshly state={live.state} updatedAt={live.updatedAt}
                 error={live.error} />
      </div>
      <p className="muted">
        What the radar sweeps, and the tokens you put on it yourself. The
        conditions themselves live behind <b>Filters</b> on the{" "}
        <a href="/admin/radar">DEX Radar</a> page, beside the tokens they
        are judging.
      </p>

      <Panel title="CHAINS"
             note="Outranks the filter. A chain switched off is not read at all, so nothing on it is counted as considered — rather than counted and rejected.">
        <Body live={live} empty="No chains.">
          {() => (
            <Table
              head={["Chain", "Sweeping", ""]}
              rows={chains.map((c) => [
                <Chain chain={c.chain} />,
                c.enabled ? <Badge tone="ok">on</Badge> : <Badge>off</Badge>,
                <Action label={c.enabled ? "Turn off" : "Turn on"}
                        path="/product/radar/chain"
                        body={{ chain: c.chain, on: !c.enabled }}
                        onDone={live.reload} />,
              ])}
            />
          )}
        </Body>
      </Panel>

      <Panel title="PUT A TOKEN ON THE RADAR"
             note="It lands as a candidate, not as a watch. Escalation is still the only way onto the watchlist and it still records a reason.">
        <ManualAdd onDone={live.reload} />
      </Panel>

      <Panel title="LINK THE WATCHLIST"
             note="A mirror, not a move. The watch stays the authority on its own token, and these arrive under their own category so the radar is never credited with finding them.">
        <div className="inline-form">
          <Action label="Link open watches"
                  path="/product/radar/link-watchlist" body={{ limit: 100 }}
                  onDone={live.reload} />
        </div>
      </Panel>
    </>
  );
}

function ManualAdd({ onDone }: { onDone: () => void }) {
  const [chain, setChain] = useState("solana");
  const [token, setToken] = useState("");
  return (
    <div className="inline-form">
      <select value={chain} aria-label="chain"
              onChange={(e) => setChain(e.target.value)}>
        {CHAINS.map((c) => <option key={c} value={c}>{c}</option>)}
      </select>
      <input value={token} placeholder="contract address"
             aria-label="contract address"
             onChange={(e) => setToken(e.target.value)} />
      <Action label="Add" path="/product/radar/candidate"
              body={{ chain, token, why: "added by hand" }}
              onDone={() => { setToken(""); onDone(); }} />
    </div>
  );
}
