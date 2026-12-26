"""Isomorphism-invariant hashes of finite witnesses, for deduplication."""

from __future__ import annotations

import itertools

from mathfax_agent.storage.sealing import canonical_jcs_bytes, file_blake3


def magma_hash(table: list[list[int]], constants: list[int] | None = None) -> str:
    """Least relabelling of the Cayley table (exact up to order 7; an element-profile invariant above)."""
    n = len(table)
    constants = constants or []
    if n <= 7:
        best = None
        for perm in itertools.permutations(range(n)):
            inv = [0] * n
            for i, p in enumerate(perm):
                inv[p] = i
            key = ([perm[table[inv[a]][inv[b]]] for a in range(n) for b in range(n)], [perm[c] for c in constants])
            if best is None or key < best:
                best = key
        return file_blake3(canonical_jcs_bytes(["magma", n, best[0], best[1]]))
    profile = sorted(
        (sum(1 for row in table for v in row if v == e), int(table[e][e] == e), len(set(table[e])),
         len({table[a][e] for a in range(n)}))
        for e in range(n))
    return file_blake3(canonical_jcs_bytes(["magma-invariant", n, profile, len(constants)]))


def value_hash(kind: str, value: object) -> str:
    return file_blake3(canonical_jcs_bytes([kind, value]))


def coloring_hash(colors: list[int]) -> str:
    relabel: dict[int, int] = {}
    return value_hash("coloring", [relabel.setdefault(c, len(relabel)) for c in colors])
