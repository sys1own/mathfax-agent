"""MATH_DOSSIER.md: the sealed (0x16) half of the Trust Wall. Only verified claims appear here.

The text is a pure function of the workspace ledger (no clocks, no model prose), so the audit can rebuild
it byte for byte.
"""

from __future__ import annotations

import json
import re

from mathfax_agent.control.run_store import RunStore
from mathfax_agent.schemas.certificates import BaseModelWitnessCert, Certificate, PartialObstructionLemma
from mathfax_agent.schemas.claims import claim_outcome, claim_statement
from mathfax_agent.schemas.trust_tiers import TrustTier
from mathfax_agent.storage.sealing import SealTag, seal_bytes
from mathfax_agent.storage.state_db import StateDB

DOSSIER_NAME = "MATH_DOSSIER.md"
SEAL_PREFIX = "<!-- MATH_DOSSIER_SEAL 0x16 "
BADGES = {
    TrustTier.TIER_1_LEAN_KERNEL.value: "TIER_1_LEAN_KERNEL",
    TrustTier.TIER_2_INDEPENDENT_PROOF_CHECKER.value: "TIER_2_INDEPENDENT_PROOF_CHECKER",
}


def fenced(text: str, info: str = "text") -> str:
    """Quote untrusted or code text so that it cannot escape its block or add structure."""
    clean = "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and ord(c) != 127))
    longest = max((len(m) for m in re.findall(r"`+", clean)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{info}\n{clean.rstrip()}\n{fence}"


def _certificate(cert: Certificate) -> str:
    lines = [f"### {cert.cert_id}", "", f"- Class: `{cert.cert_kind}` (tag 0x{int(cert.TAG):02x})",
             f"- TCB: **{BADGES[cert.trust_tier.value]}**", f"- Commitment: `{cert.blake3_commitment}`",
             f"- Checker: {cert.checker_binary_id}"]
    if cert.lean:
        lines += [f"- Kernels that checked it: {', '.join(cert.lean.verified_kernels)}",
                  f"- Axioms used: {', '.join(cert.lean.axioms_used) or 'none'}",
                  f"- Lean source: `certificates/{cert.cert_id}.lean`"]
    if isinstance(cert, BaseModelWitnessCert):
        lines += ["", fenced(json.dumps(cert.witness, sort_keys=True), "json")]
    else:
        scope = cert.scope_binding
        lines += [f"- Scope: {scope.scope_kind}"
                  + (f" ({scope.bounded_domain_spec})" if scope.bounded_domain_spec else ""),
                  f"- Covers the full INIT_LOCK: {'yes' if scope.covers_full_init_lock else 'no'}"]
        statement = cert.evidence.get("goal_statement") or cert.statement
        lines += ["", fenced(statement, "lean")]
    return "\n".join(lines)


def _claim(spec: dict, verdict: dict, witnesses: list) -> list[str]:
    """What the verdict means for what was asked; nothing when the specification states no claim shape."""
    statement = claim_statement(spec)
    if statement is None:
        return []
    outcome = claim_outcome(spec, verdict["verdict"], witnesses[0].witness if witnesses else None)
    return ["## Claim", "", fenced(statement), "", f"**{outcome}**", ""]


def _audit_table(db: StateDB) -> str:
    cycles: dict[int, list[float]] = {}
    held = [0, 0.0]  # settled amounts with no token usage: worst-case holds of interrupted calls
    for row in db.billing_rows():
        usage = row["payload"].get("usage")
        if not row["payload"].get("settled"):
            continue
        if not usage:
            held = [held[0] + 1, held[1] + float(row["payload"]["amount_usd"])]
            continue
        acc = cycles.setdefault(int(row["payload"].get("cycle", 0)), [0, 0, 0, 0, 0.0])
        acc[0] += 1
        acc[1] += int(usage.get("prompt_tokens", 0))
        acc[2] += int(usage.get("cached_tokens", 0))
        acc[3] += int(usage.get("completion_tokens", 0))
        acc[4] += float(row["payload"]["amount_usd"])
    head_seq, head = db.billing_head()
    lines = ["| Cycle | Model calls | Prompt tokens | Cached | Completion | USD |", "|---|---|---|---|---|---|"]
    rows = [(str(c), [str(int(v[i])) for i in range(4)], v[4]) for c, v in sorted(cycles.items())]
    if held[0]:
        rows.append(("Reconciled worst-case holds", [str(held[0]), "-", "-", "-"], held[1]))
    running, shown = 0.0, 0.0
    for name, counts, amount in rows:  # round the running total, so that the column adds up to the settled total
        running += amount
        value, shown = round(running, 6) - shown, round(running, 6)
        lines.append(f"| {name} | {' | '.join(counts)} | {value:.6f} |")
    lines += ["", f"Settled total: {db.billing_total_usd():.6f} USD. Ledger rows: {head_seq}. Head: `{head}`."]
    return "\n".join(lines)


def render(db: StateDB) -> str:
    """The sealed dossier, seal line included."""
    store = RunStore(db)
    verdict = db.get("verdict")
    spec, audit = db.get("spec"), db.get("audit")
    certs = sorted(store.certificates(), key=lambda c: (c.cert_kind, c.cert_id))
    certs = [c for c in certs if c.trust_tier.value in BADGES]
    witnesses = [c for c in certs if isinstance(c, BaseModelWitnessCert)]
    lemmas = [c for c in certs if isinstance(c, PartialObstructionLemma)]
    refutations = [c for c in certs if c not in witnesses and c not in lemmas]
    cycles = store.cycles()
    parts = [
        "# Mathematical dossier",
        "",
        "Sealed record of what was verified. Conjectures and next steps live in `EXPLORATION_SPEC.md`, which is "
        "not sealed and is not evidence.",
        "",
        "## Verdict",
        "",
        f"- Verdict: **{verdict['verdict']}**",
        f"- Reason code: `{verdict['reason_code']}`",
        f"- Probe cycles: {cycles[-1][0].cycle_index if cycles else 0}",
        "",
        *_claim(spec, verdict, witnesses),
        "## Locked problem",
        "",
        f"- INIT_LOCK (0x07): `{db.get('init_lock_seal') or 'not sealed'}`",
        f"- Verification core (Merkle): `{db.get('frozen_core_merkle') or 'not recorded'}`",
    ]
    lock = db.get("init_lock")
    if lock:
        parts += [f"- Specification (0x01): `{lock['spec_seal']}`",
                  f"- Lean target (0x02): `{lock['lean_target_seal']}`",
                  f"- Autoformalization audit (0x14): `{lock['audit_seal']}`",
                  f"- Toolchain: `{lock['lean_toolchain']}`",
                  f"- Formal statement approved by the operator: {'yes' if lock['human_approved'] else 'no'}"]
    parts += ["", "Directive as given (untrusted text):", "", fenced(spec["directive_text"]), "",
              "Formal specification:", "",
              fenced(json.dumps(spec, indent=1, sort_keys=True), "json"), "",
              "Lean target:", "", fenced(db.get("target")["source"], "lean"), "",
              "## Autoformalization audit", "", f"Passed: {'yes' if audit['passed'] else 'no'}", ""]
    parts += [f"- [{f['severity']}] {f['stage']} {f['code']}: {' '.join(f['detail'].split())}"
              for f in audit["findings"]] or ["- no findings"]
    for title, group, empty in (
        ("Verified witnesses", witnesses, "None."),
        ("Verified refutations", refutations, "None."),
        ("Verified necessary conditions (partial; not a refutation)", lemmas, "None."),
    ):
        parts += ["", f"## {title}", ""]
        parts += ["\n\n".join(_certificate(c) for c in group) if group else empty]
    parts += ["", "## Cycle and cost audit (from the hash-chained ledger)", "", _audit_table(db), ""]
    body = "\n".join(parts)
    return f"{body}\n{SEAL_PREFIX}{seal_bytes(SealTag.MATH_DOSSIER, body.encode('utf-8'))} -->\n"


def split_seal(text: str) -> tuple[str, str] | None:
    """(body, seal) when the file ends with a well-formed seal line."""
    at = text.rfind(f"\n{SEAL_PREFIX}")
    if at < 0 or not text.endswith(" -->\n"):
        return None
    return text[:at], text[at + 1 + len(SEAL_PREFIX): -len(" -->\n")]
