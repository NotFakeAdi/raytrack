"""How far each wallet sits from the deployer on the funding graph.

A breadth-first walk outward from the deployer through "who funded whom". One
hop means the deployer sent them their first SOL, which is as close to proof of
a team wallet as an audit gets without insider knowledge. Three hops is a chain
long enough that it might be coincidence, which is why the depth is a parameter
rather than a constant.

The map runs wallet -> its funder, so reaching outward means inverting it once
rather than searching it per wallet.
"""


def deployer_hops(deployer: str | None, funder_map: dict[str, str | None],
                  max_hops: int = 3) -> dict[str, int]:
    if not deployer:
        return {}

    children: dict[str, list[str]] = {}
    for wallet, funder in funder_map.items():
        if funder:
            children.setdefault(funder, []).append(wallet)

    hops: dict[str, int] = {}
    frontier = [deployer]
    depth = 0

    while frontier and depth < max_hops:
        depth += 1
        nxt: list[str] = []
        for parent in frontier:
            for child in children.get(parent, []):
                # First arrival wins: BFS reaches every wallet by its shortest
                # chain, and a later, longer path to the same wallet is not news.
                if child in hops or child == deployer:
                    continue
                hops[child] = depth
                nxt.append(child)
        frontier = nxt

    return hops
