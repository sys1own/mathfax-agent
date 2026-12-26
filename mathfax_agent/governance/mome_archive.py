"""Off-prompt MOME CVT-MAP-Elites: 32 fixed centroids over a 5-D behaviour descriptor, Pareto depth 3.

Descriptor: (paradigm, track, certificate depth, carrier scale, syntactic size), each in [0, 1]. The archive
is never written into a prompt; it only scores novelty for action selection.
"""

from __future__ import annotations

import random
from functools import lru_cache

CELLS = 32
DIMENSIONS = 5


@lru_cache(maxsize=1)
def centroids(seed: int = 20261226, samples: int = 1024, iterations: int = 12) -> tuple[tuple[float, ...], ...]:
    """Deterministic Lloyd iterations on a fixed sample."""
    rng = random.Random(seed)
    points = [tuple(rng.random() for _ in range(DIMENSIONS)) for _ in range(samples)]
    centres = points[:CELLS]
    for _ in range(iterations):
        buckets: list[list[tuple[float, ...]]] = [[] for _ in range(CELLS)]
        for p in points:
            buckets[_nearest(centres, p)].append(p)
        centres = [tuple(round(sum(c) / len(b), 9) for c in zip(*b, strict=True)) if b else old
                   for b, old in zip(buckets, centres, strict=True)]
    return tuple(centres)


def _nearest(centres: list[tuple[float, ...]], p: tuple[float, ...]) -> int:
    return min(range(len(centres)), key=lambda i: sum((a - b) ** 2 for a, b in zip(centres[i], p, strict=True)))


def _dominates(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    return all(x >= y for x, y in zip(a, b, strict=True)) and any(x > y for x, y in zip(a, b, strict=True))


class Archive:
    def __init__(self, cells: dict[int, list[tuple[str, tuple[float, ...]]]] | None = None) -> None:
        self.centres = centroids()
        self.cells = cells or {}

    def cell_of(self, descriptor: tuple[float, ...]) -> int:
        return _nearest(self.centres, descriptor)

    def novelty(self, descriptor: tuple[float, ...]) -> float:
        return 1.0 / (1 + len(self.cells.get(self.cell_of(descriptor), [])))

    def add(self, node_id: str, descriptor: tuple[float, ...], objectives: tuple[float, ...]) -> None:
        """Objectives are maximised: (progress, -cost, -syntactic size)."""
        cell = self.cell_of(descriptor)
        front = [e for e in self.cells.get(cell, []) if e[0] != node_id]
        if any(_dominates(obj, objectives) for _, obj in front):
            self.cells[cell] = front
            return
        front = [e for e in front if not _dominates(objectives, e[1])] + [(node_id, objectives)]
        front.sort(key=lambda e: (tuple(-x for x in e[1]), e[0]))
        self.cells[cell] = front[:3]
