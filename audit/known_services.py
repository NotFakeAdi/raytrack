"""Addresses that belong to SERVICES, not to people: exchanges, bridges,
instant-exchange and swap services.

One list for the whole bot. It lived in intel/funding.py, which audit/ may
not import, so the scan's cluster check would have needed a second copy --
and two lists of "who is an exchange" drift. intel/ imports this one.

Evidence-based only. An address goes here because it is publicly identified
as the service, never because it is busy: "funds hundreds of wallets" is
also exactly what a bot fleet's funder looks like, and treating volume as
identity would hide the relationships worth finding. Unknown addresses are
treated as ordinary wallets, and a funder that should be here gets added by
hand with the source in its comment.

Instant-exchange services (ChangeNOW, SplitNOW and similar) belong here too;
none is listed yet because no address has been verified for them, and a
guessed address would silently exclude a real wallet from every cluster.
"""
from __future__ import annotations

KNOWN_EXCHANGES: dict[str, set[str]] = {
    "ethereum": {
        "0x28c6c06298d514db089934071355e5743bf21d60",   # Binance 14
        "0x21a31ee1afc51d94c2efccaa2092ad1028285549",   # Binance 15
        "0xdfd5293d8e347dfe59e90efd55b2956a1343963d",   # Binance 16
        "0x56eddb7aa87536c09ccc2793473599fd21a8b17f",   # Binance 17
        "0x9696f59e4d72e237be84ffd425dcad154bf96976",   # Binance 18
        "0x4976a4a02f38326660d17bf34b431dc6e2eb2327",   # Binance 20
        "0xd551234ae421e3bcba99a0da6d736074f22192ff",   # Binance 2
        "0x46340b20830761efd32832a74d7169b29feb9758",   # Crypto.com
        "0xa9d1e08c7793af67e9d92fe308d5697fb81d3e43",   # Coinbase 10
        "0x71660c4005ba85c37ccec55d0c4493e66fe775d3",   # Coinbase 1
        "0x503828976d22510aad0201ac7ec88293211d23da",   # Coinbase 2
    },
    "base": {
        "0x4200000000000000000000000000000000000010",   # Base bridge
    },
    "bnb": set(),
    "robinhood": set(),
    "solana": {
        "5tzFkiKscXHK5ZXCGbXZxdw7gTjjD1mBwuoFbhUvuAi9",  # Binance
        "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM",  # Coinbase
    },
}


def is_service(chain: str, address: str) -> bool:
    """Is this a known service address on this chain? Case folded for EVM
    only -- Solana's base58 is case-sensitive."""
    a = address or ""
    known = KNOWN_EXCHANGES.get(chain, set())
    if chain == "solana":
        return a in known
    return a.lower() in {k.lower() for k in known}


def is_known_funding_service(chain: str, address: str) -> bool:
    """THE canonical question, under the name that says what it decides.

    One meaning, everywhere, and it is about ONE END of an edge:

        this address is a NAMED exchange, custodian, bridge or swap service
        that appears on the allowlist above.

    It does NOT mean the transaction touched a service, that the RECIPIENT is
    one, or that the address is busy. `funding_edges.is_exchange` answers this
    question about `src` and nothing else -- the schema comment has always
    said so ("is_exchange marks the funder"), and `data/repo.py` was the one
    writer that stamped it when EITHER end matched. On a webhook-written row
    that meant a wallet cashing OUT to Binance looked like a wallet FUNDED by
    Binance, and every reader -- relationship derivation, clustering, the
    funding watcher -- dropped a real edge as service noise.

    Same list, same folding rule, same function body as `is_service`: this is
    a name, not a second implementation, because a second implementation is
    how the two answers start to differ.
    """
    return is_service(chain, address)
