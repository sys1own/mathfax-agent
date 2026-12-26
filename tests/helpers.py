"""Drive the Layer 2 verification core directly: gate, approve, seal, then admit candidates."""

from __future__ import annotations

from dataclasses import dataclass

import specs

from mathfax_agent.consistency.autoformalization_gate import GateReport, run_gate, seal_init_lock
from mathfax_agent.consistency.certificate_admitter import Admission, CertificateAdmitter
from mathfax_agent.frozen_core import duhem_quine
from mathfax_agent.schemas.mathir import MathProblemSpec


@dataclass
class Locked:
    report: GateReport
    admitter: CertificateAdmitter

    @property
    def cp(self):
        return self.report.compiled

    def admit_first(self, outcome) -> Admission:
        assert outcome.candidates, f"{outcome.status}: {outcome.detail}"
        return self.admitter.admit(outcome.candidates[0])


def lock(spec: dict) -> Locked:
    report = run_gate(MathProblemSpec(**spec))
    assert report.passed, [f.detail for f in report.rejections]
    _, digest = seal_init_lock(report, human_approved=True)
    return Locked(report, CertificateAdmitter(report.compiled, report.target, report.spec_seal, digest))


def certified(locked: Locked, outcome, kind: str, tier: str = "TIER_1_LEAN_KERNEL"):
    admission = locked.admit_first(outcome)
    assert admission.admitted, f"{admission.reason} {admission.lean_errors}"
    cert = admission.certificate
    assert (cert.cert_kind, cert.trust_tier.value) == (kind, tier)
    assert all(g.passed for g in admission.gates) and len(admission.gates) == 8
    ok, why = locked.admitter.replay(cert)
    assert ok, why
    return cert


__all__ = ["Locked", "certified", "duhem_quine", "lock", "specs"]
