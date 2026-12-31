from __future__ import annotations

from collections import Counter, defaultdict

import networkx as nx
import numpy as np

from .snn import nt_sign


def degree_preserving_rewire(g: nx.DiGraph, nswap_factor: int = 5, seed: int = 42) -> nx.DiGraph:
    """Create a topology control.

    NetworkX's directed_edge_swap availability differs by version, so we use a
    conservative custom endpoint swap that rejects self-loops/duplicate edges.
    Edge weights are then carried over in random order; record the seed.
    """
    rng = np.random.default_rng(seed)
    h = nx.DiGraph()
    h.add_nodes_from(g.nodes(data=True))
    edges = list(g.edges(data=True))
    pairs = [(u, v) for u, v, _ in edges]
    target_swaps = max(1, nswap_factor * len(pairs))
    attempts = 0
    swaps = 0
    edge_set = set(pairs)
    while len(pairs) >= 2 and swaps < target_swaps and attempts < target_swaps * 50:
        attempts += 1
        i, j = rng.choice(len(pairs), size=2, replace=False)
        a, b = pairs[i]
        c, d = pairs[j]
        if len({a, b, c, d}) < 4:
            continue
        x, y = (a, d), (c, b)
        if x[0] == x[1] or y[0] == y[1] or x in edge_set or y in edge_set:
            continue
        edge_set.remove((a, b)); edge_set.remove((c, d))
        edge_set.add(x); edge_set.add(y)
        pairs[i] = x; pairs[j] = y
        swaps += 1
    attrs = [data.copy() for _, _, data in edges]
    rng.shuffle(attrs)
    for (u, v), data in zip(pairs, attrs):
        h.add_edge(u, v, **data)
    h.graph.update(successful_swaps=swaps, attempted_swaps=attempts, requested_swaps=target_swaps)
    return h


def stratified_rewire(edges, nodes, seed, *, attempts_per_edge=16, uncertain_sign=1.):
    """Swap targets within pre-hop/sign and post-hop strata, keeping weights with their source.

    Every target keeps its number of input edges from each pre-hop/sign stratum.
    A source keeps its weighted outgoing multiset within every target hop.
    Propose a fixed number of reversible swaps, including rejected proposals.
    This avoids fixing the parity of the accepted swaps in small strata.
    """
    from .malecns import validate_edges

    validate_edges(edges)
    if type(attempts_per_edge) is not int or attempts_per_edge < 1:
        raise ValueError("Need at least one attempted swap per edge group")
    hop = nodes.set_index("bodyId").hop.to_dict()
    nt = nodes.set_index("bodyId").consensusNt.dropna().to_dict()
    sign = {body: nt_sign(nt.get(body), uncertain_sign) for body in hop}
    old = [(int(a), int(b), int(w)) for a, b, w in
           edges[["bodyId_pre", "bodyId_post", "weight"]].itertuples(index=False, name=None)]
    wanted = {(a, b) for a, b, _ in old}
    live = set(wanted)
    tails, heads = [a for a, _, _ in old], [b for _, b, _ in old]
    groups = defaultdict(list)
    for i, (a, b, _) in enumerate(old):
        if a != b:
            groups[(hop[a], sign[a], hop[b])].append(i)
    rng = np.random.default_rng(seed)
    details = []
    for key, group in sorted(groups.items()):
        n = len(group)
        attempts = n * attempts_per_edge if n >= 2 else 0
        accepted = 0
        for _ in range(attempts):
            first, second = rng.integers(0, n, size=2)
            if first == second:
                continue
            i, j = group[first], group[second]
            a, b, c, d = tails[i], heads[i], tails[j], heads[j]
            if len({a, b, c, d}) < 4 or (a, d) in live or (c, b) in live:
                continue
            live.remove((a, b))
            live.remove((c, d))
            live.add((a, d))
            live.add((c, b))
            heads[i], heads[j] = d, b
            accepted += 1
        changed = sum((tails[i], heads[i]) not in wanted for i in group)
        details.append(dict(pre_hop=int(key[0]), sign=float(key[1]), post_hop=int(key[2]), edges=n,
                            attempted=attempts, accepted=accepted, changed=changed))
    new = [(a, b, old[i][2]) for i, (a, b) in enumerate(zip(tails, heads))]
    out_profile = lambda items: Counter((a, hop[b], weight) for a, b, weight in items)
    in_profile = lambda items: Counter((b, hop[a], sign[a]) for a, b, _ in items)
    if (len(new) != len(live) or out_profile(new) != out_profile(old) or in_profile(new) != in_profile(old)
            or {a for a, b, _ in old if a == b} != {a for a, b, _ in new if a == b}):
        raise RuntimeError("Stratified control violated its invariants")
    changed = len(live - wanted)
    result = edges[["bodyId_pre", "bodyId_post", "weight"]].copy()
    result["bodyId_post"] = heads
    return result, dict(method="stratified_target_swap", attempts_per_edge=attempts_per_edge,
                        total_edges=len(old), changed_edges=changed,
                        original_endpoint_overlap=float(1 - changed / len(old)) if old else 1.,
                        successful_swaps=sum(d["accepted"] for d in details), groups=details,
                        invariants=["node in/out degrees", "outgoing weights per source and target hop",
                                    "incoming counts per target by source hop and sign", "self-loops unchanged"])
