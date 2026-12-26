"""Domain-separated BLAKE3 sealing over RFC 8785 (JCS) canonical JSON.

A sealed digest is BLAKE3(tag_byte || JCS(value)). The tag table is the authoritative one of
VERIFIED_MATHFAX_PRETEST_SPEC.md section 2.1; `crates/mathfax_core_runtime/src/his.rs` is bit-identical.
Carried over from the sister verification agent.
"""

from __future__ import annotations

import json
import math
from enum import IntEnum
from typing import Any

import blake3


class SealTag(IntEnum):
    MATH_PROBLEM_SPEC = 0x01
    LEAN_TARGET_SPEC = 0x02
    VERIFICATION_RECEIPT = 0x03
    SOLVER_RESULT = 0x04
    PARITY_REPORT = 0x05
    CHECKPOINT_STATE = 0x06
    INIT_LOCK = 0x07

    RUN_MANIFEST = 0x10
    BILLING_ENTRY = 0x11
    PROGRESS_LOG_ENTRY = 0x12
    PROBLEM_MAP = 0x13
    AUTOFORMALIZATION_AUDIT = 0x14
    CYCLE_BRIEF = 0x15
    MATH_DOSSIER = 0x16
    EXPORT_RESERVED = 0x17
    STANDALONE_PROOF_BUNDLE = 0x18

    DATA_PACK_LOCK = 0x24
    ARB_BALL_RECEIPT = 0x25
    UNSUPPORTED_MATH_WITNESS = 0x26

    CERT_LEAN_KERNEL_REFUTATION = 0x27
    CERT_LRAT_UNSAT = 0x28
    CERT_SMT_ALETHE_UNSAT = 0x29
    CERT_EXACT_FARKAS_VIPR = 0x2A
    CERT_POSITIVSTELLENSATZ_SOS = 0x2B
    CERT_NULLSTELLENSATZ_GROBNER = 0x2C
    CERT_SUPERPOSITION_REFUTATION = 0x2D
    CERT_INTERVAL_REFUTATION = 0x2E
    CERT_PARTIAL_OBSTRUCTION_LEMMA = 0x2F

    WITNESS_FINITE_STRUCTURE = 0x70
    WITNESS_EXACT_ALGEBRAIC = 0x71
    WITNESS_INTERVAL_KRAWCZYK = 0x72
    WITNESS_PARAMETERIZED_FAMILY = 0x73
    WITNESS_LEAN_CONSTRUCTIVE = 0x74
    SOLVER_TRANSLATION_RECEIPT = 0x77

    PRIMAL_DUAL_NODE = 0x80
    CROSS_TRACK_CUT = 0x81
    BLOCK_AB_PREFIX_LOCK = 0x82
    PROGRESS_RECEIPT = 0x83
    EPOCH_SNAPSHOT = 0x84
    VERIFIED_LEMMA_ENTRY = 0x85


def _es_number(x: float) -> str:
    """ECMAScript Number.prototype.toString, as RFC 8785 section 3.2.2.3 requires."""
    if not math.isfinite(x):
        raise ValueError("JCS cannot encode NaN or Infinity")
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    mantissa, _, exp = repr(abs(x)).partition("e")
    int_part, _, frac = mantissa.partition(".")
    digits = (int_part + frac).lstrip("0")
    point = len(int_part) + int(exp or 0) - (len(int_part + frac) - len((int_part + frac).lstrip("0")))
    digits = digits.rstrip("0") or "0"
    k, n = len(digits), point
    if k <= n <= 21:
        return sign + digits + "0" * (n - k)
    if 0 < n <= 21:
        return sign + digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return sign + "0." + "0" * (-n) + digits
    e = n - 1
    body = digits[0] + ("." + digits[1:] if k > 1 else "")
    return f"{sign}{body}e{'+' if e >= 0 else '-'}{abs(e)}"


def _jcs(obj: Any, out: list[str]) -> None:
    if hasattr(obj, "model_dump"):
        obj = obj.model_dump(mode="json")
    if obj is None:
        out.append("null")
    elif obj is True:
        out.append("true")
    elif obj is False:
        out.append("false")
    elif isinstance(obj, str):
        out.append(json.dumps(obj, ensure_ascii=False))
    elif isinstance(obj, int):
        out.append(str(int(obj)))
    elif isinstance(obj, float):
        out.append(_es_number(obj))
    elif isinstance(obj, dict):
        out.append("{")
        for i, (k, v) in enumerate(sorted(obj.items(), key=lambda kv: str(kv[0]).encode("utf-16-be"))):
            if i:
                out.append(",")
            out.append(json.dumps(str(k), ensure_ascii=False))
            out.append(":")
            _jcs(v, out)
        out.append("}")
    elif isinstance(obj, (list, tuple)):
        out.append("[")
        for i, v in enumerate(obj):
            if i:
                out.append(",")
            _jcs(v, out)
        out.append("]")
    elif isinstance(obj, (set, frozenset)):
        _jcs(sorted(obj), out)
    else:
        raise TypeError(f"JCS cannot encode {type(obj).__name__}")


def canonical_jcs_bytes(obj: Any) -> bytes:
    out: list[str] = []
    _jcs(obj, out)
    return "".join(out).encode("utf-8")


def canonical_jcs(obj: Any) -> str:
    return canonical_jcs_bytes(obj).decode("utf-8")


def seal_bytes(tag: SealTag | int, payload: bytes) -> str:
    t = int(tag)
    if not 0 <= t <= 255:
        raise ValueError(f"Invalid seal tag: {t}")
    h = blake3.blake3()
    h.update(bytes([t]))
    h.update(payload)
    return h.hexdigest()


def seal_jcs(tag: SealTag | int, obj: Any) -> str:
    return seal_bytes(tag, canonical_jcs_bytes(obj))


def verify_seal(tag: SealTag | int, payload: bytes, expected_hex: str) -> bool:
    return seal_bytes(tag, payload) == expected_hex.lower()


def file_blake3(data: bytes) -> str:
    return blake3.blake3(data).hexdigest()
