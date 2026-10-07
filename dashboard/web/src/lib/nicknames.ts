// A wallet's ONE nickname, for every place the dashboard shows a wallet
// (section 38: "Anywhere a wallet is shown, provide ADD NICKNAME / EDIT
// NICKNAME").
//
// The whole map is fetched ONCE per session and kept here, with
// subscribers -- not a `useLive`. `WalletLink` renders on ~76 surfaces and
// a page can hold hundreds of them: a request per link would be a storm,
// and a polling clock would be a new clock on every page that shows a
// wallet, the Command Centre included (dashboard.md: "a new useLive is a
// new clock"). Names change only when somebody edits one, so the map is
// read again only after an edit (or `/nick` in Telegram, which the next
// session or the next edit picks up).
//
// The address stays the identity everywhere; a name is only a label.

import { useEffect, useSyncExternalStore } from "react";
import { api } from "./api";

type NickMap = Record<string, string>;

let names: NickMap = {};
let loaded = false;
let inflight: Promise<void> | null = null;
// A failed read is retried, but not on every render of every link: a store
// that is down must not turn 200 wallet links into 200 requests.
let retryAt = 0;
const RETRY_MS = 60_000;
const subscribers = new Set<() => void>();

const EVM = /^0x[0-9a-fA-F]{40}$/;

/** EVM is case-insensitive (one wallet in any casing); Solana base58 is
 *  case-SENSITIVE and must never be folded. The server keys the same way
 *  (`data/nicknames.norm`). */
export function nickKey(address: string): string {
  const a = (address ?? "").trim();
  return EVM.test(a) ? a.toLowerCase() : a;
}

function emit(): void {
  for (const fn of subscribers) fn();
}

function adopt(map: NickMap | null | undefined): void {
  const next: NickMap = {};
  for (const [a, n] of Object.entries(map ?? {})) {
    if (a && n) next[nickKey(a)] = n;
  }
  names = next;
  loaded = true;
  emit();
}

/** Read the map from the server: once, or again when `force` (after an
 *  edit). Concurrent callers share one request. */
export function loadNicknames(force = false): Promise<void> {
  if (inflight) return inflight;
  if (loaded && !force) return Promise.resolve();
  if (!force && Date.now() < retryAt) return Promise.resolve();
  inflight = api
    .get<{ nicknames: NickMap }>("/nicknames")
    .then((r) => adopt(r?.nicknames))
    .catch(() => {
      // Keep whatever map we had. A failed read shows addresses, which is
      // the truth without a name -- never a stale name guessed at.
      retryAt = Date.now() + RETRY_MS;
    })
    .finally(() => {
      inflight = null;
    });
  return inflight;
}

function subscribe(fn: () => void): () => void {
  subscribers.add(fn);
  return () => {
    subscribers.delete(fn);
  };
}

/** The nickname now, or null. Synchronous; for code outside React. */
export function nicknameOf(address: string | null | undefined): string | null {
  if (!address) return null;
  return names[nickKey(address)] ?? null;
}

/** The wallet's nickname, re-rendering when it changes. The first reader
 *  in a session triggers the one fetch. */
export function useNickname(address: string | null | undefined): string | null {
  useEffect(() => {
    void loadNicknames();
  }, []);
  return useSyncExternalStore(
    subscribe,
    () => nicknameOf(address),
    () => null,
  );
}

/** Name, rename or (with an empty name) clear a wallet's nickname. The
 *  server answers with what it STORED (trimmed, capped at 32), and that is
 *  what every link shows at once; the map is then re-read in the
 *  background, so a name set in Telegram meanwhile is picked up too. */
export async function saveNickname(
  address: string,
  nickname: string,
): Promise<string | null> {
  const name = nickname.trim();
  const r = name
    ? await api.put<{ address: string; nickname: string | null }>(
        `/nicknames/${encodeURIComponent(address)}`, { nickname: name })
    : await api.del<{ address: string; nickname: null }>(
        `/nicknames/${encodeURIComponent(address)}`);
  const key = nickKey(address);
  const next = { ...names };
  if (r?.nickname) next[key] = r.nickname;
  else delete next[key];
  names = next;
  emit();
  void loadNicknames(true);
  return r?.nickname ?? null;
}
