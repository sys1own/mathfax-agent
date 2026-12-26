"""The Python and Rust implementations must agree byte for byte on sealing and exactly on rationals."""

from __future__ import annotations

import random
from fractions import Fraction

import pytest

from mathfax_agent.sandbox import rust_worker
from mathfax_agent.storage.sealing import SealTag, canonical_jcs, seal_jcs


def _random_value(rng: random.Random, depth: int = 0):
    leaf = [
        None, True, False, rng.randint(-10**12, 10**12), rng.random() * 10 ** rng.randint(-9, 25), -0.0, 1e21, 1e-7,
        "".join(rng.choice('aZ09 _"\\/\n\té€\U0001F600\ufb33') for _ in range(rng.randint(0, 6))),
    ]
    if depth > 2 or rng.random() < 0.5:
        return rng.choice(leaf)
    if rng.random() < 0.5:
        return [_random_value(rng, depth + 1) for _ in range(rng.randint(0, 4))]
    return {f"{rng.choice(['k', 'é', chr(0x1F600), chr(0xFB33), 'Z'])}{i}": _random_value(rng, depth + 1)
            for i in range(rng.randint(0, 4))}


def test_jcs_and_blake3_parity() -> None:
    rng = random.Random(7)
    for _ in range(150):
        value = _random_value(rng)
        tag = rng.choice(list(SealTag))
        out = rust_worker.call("seal", {"tag": int(tag), "value": value})
        assert out["jcs"] == canonical_jcs(value)
        assert out["digest"] == seal_jcs(tag, value)


def test_tag_table_is_collision_free_and_matches_spec() -> None:
    values = [int(t) for t in SealTag]
    assert len(values) == len(set(values))
    assert (SealTag.INIT_LOCK, SealTag.AUTOFORMALIZATION_AUDIT, SealTag.MATH_DOSSIER) == (0x07, 0x14, 0x16)
    assert [int(t) for t in SealTag if 0x80 <= t] == list(range(0x80, 0x86))
    assert [int(t) for t in SealTag if 0x27 <= t <= 0x2F] == list(range(0x27, 0x30))


@pytest.mark.parametrize("seed", range(8))
def test_exact_farkas_parity(seed: int) -> None:
    rng = random.Random(seed)
    a = [[Fraction(rng.randint(-5, 5), rng.randint(1, 4)) for _ in range(3)] for _ in range(4)]
    y = [Fraction(rng.randint(0, 5), rng.randint(1, 3)) for _ in range(4)]
    if seed % 2 == 0:  # force a valid certificate: last row cancels the combination of the others
        y[3] = Fraction(1)
        a[3] = [-sum(y[i] * a[i][j] for i in range(3)) for j in range(3)]
    b = [Fraction(rng.randint(-9, 2), rng.randint(1, 3)) for _ in range(4)]
    combo = [sum(y[i] * a[i][j] for i in range(4)) for j in range(3)]
    expected = all(c == 0 for c in combo) and sum(yi * bi for yi, bi in zip(y, b, strict=True)) < 0
    out = rust_worker.call("farkas_verify", {
        "a": [[str(v) for v in row] for row in a], "b": [str(v) for v in b], "y": [str(v) for v in y]})
    assert out["verified"] is expected


def test_float_feasible_false_sos_is_rejected() -> None:
    # (x^2-1)^2 - 1e-7 is negative at x = 1: a float SDP accepts it, exact rounding must not.
    target = [[[4], "1"], [[2], "-2"], [[0], "9999999/10000000"]]
    out = rust_worker.call("sos_solve", {"nvars": 1, "target": target, "inequalities": [], "equalities": [],
                                         "degree": 4, "zeros": []})
    assert out["status"] != "CERTIFIED"
