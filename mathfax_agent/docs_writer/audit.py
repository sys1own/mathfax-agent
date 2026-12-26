"""Offline audit of a workspace. Read-only; any inconsistency is a FATAL_INTEGRITY_HALT."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from mathfax_agent.consistency.certificate_admitter import CertificateAdmitter
from mathfax_agent.control.ledger_check import check_search_tables
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.docs_writer import math_dossier
from mathfax_agent.docs_writer.publish import certificate_files
from mathfax_agent.frozen_core.mathir_compiler import compile_problem
from mathfax_agent.schemas.certificates import (
    AutoformalizationAudit,
    BaseModelWitnessCert,
    PartialObstructionLemma,
)
from mathfax_agent.schemas.errors import IntegrityError, MathfaxError, SpecError
from mathfax_agent.schemas.lean_spec import InitLock, LeanTargetSpec
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.storage.frozen_lock import verify_lock
from mathfax_agent.storage.hash_chain import verify_entries
from mathfax_agent.storage.manifest import RunManifest, budget_text, check_seals
from mathfax_agent.storage.sealing import SealTag, file_blake3, seal_bytes, seal_jcs
from mathfax_agent.storage.state_db import DB_NAME, StateDB, billing_columns

BILLING_COLUMNS = ("cycle_index", "stage", "reserved_usd", "actual_usd", "input_tokens", "cached_input_tokens",
                   "output_tokens")


def _check(condition: bool, what: str) -> None:
    if not condition:
        raise IntegrityError(what)


def audit(workspace: str | Path, replay_proofs: bool = True) -> list[str]:
    """Return the list of checks that passed, or raise IntegrityError. A missing or unsealed run is a plain error."""
    workspace = Path(workspace)
    if not (workspace / DB_NAME).is_file():
        raise SpecError(f"no run in {workspace}")

    def run(db: StateDB) -> list[str]:
        if check_seals(workspace, db) is None:
            raise SpecError("nothing has been sealed: the run stopped before publishing a verdict",
                            reason_code="ERRORED_UNSEALED")
        return _audit(workspace, db, replay_proofs)

    return _reading(workspace, run)


def verify_state(workspace: str | Path) -> str:
    """The one integrity answer behind every read: VERIFIED or UNSEALED, else IntegrityError."""
    workspace = Path(workspace)

    def run(db: StateDB) -> str:
        if check_seals(workspace, db) is not None:
            _audit(workspace, db, replay_proofs=False)
            return "VERIFIED"
        check_search_tables(RunStore(db))
        if db.get("init_lock") is not None:
            _check_lock(db)
        return "UNSEALED"

    return _reading(workspace, run)


def _reading(workspace: Path, work):
    """Run `work` on a read-only ledger; a record that cannot even be read is an integrity failure."""
    try:
        db = StateDB(workspace, read_only=True)
        try:
            return work(db)
        finally:
            db.close()
    except MathfaxError:
        raise
    except (sqlite3.DatabaseError, ValueError, KeyError, TypeError, AttributeError, OSError,
            UnicodeDecodeError) as exc:
        raise IntegrityError(f"workspace records are corrupt: {type(exc).__name__}: {exc}") from exc


def _check_lock(db: StateDB) -> tuple[InitLock, str]:
    lock = InitLock.model_validate(db.get("init_lock"))
    digest = seal_jcs(SealTag.INIT_LOCK, lock)
    _check(digest == db.get("init_lock_seal"), "INIT_LOCK seal mismatch")
    spec = MathProblemSpec.model_validate(db.get("spec"))
    _check(seal_jcs(SealTag.MATH_PROBLEM_SPEC, spec) == lock.spec_seal, "specification differs from INIT_LOCK")
    target = LeanTargetSpec.model_validate(db.get("target"))
    _check(seal_jcs(SealTag.LEAN_TARGET_SPEC, target) == lock.lean_target_seal, "Lean target differs from INIT_LOCK")
    return lock, digest


def _audit(workspace: Path, db: StateDB, replay_proofs: bool) -> list[str]:
    passed: list[str] = []
    merkle = verify_lock()
    passed.append(f"FROZEN_CORE.lock matches the installed verification core ({merkle[:16]})")

    manifest = RunManifest.read(workspace)
    passed.append("run_manifest.json seal")

    rows = db.billing_rows()
    ok, why = verify_entries(db.billing_entries())
    _check(ok, f"billing_hash_chain: {why}")
    for row in rows:
        _check(tuple(row[c] for c in BILLING_COLUMNS) == billing_columns(row["payload"]),
               f"billing columns differ from their hashed payload at seq {row['seq_id']}")
    head_seq, head = db.billing_head()
    _check((manifest.billing_rows, manifest.billing_head_hash) == (head_seq, head), "billing head differs")
    _check(manifest.settled_usd == f"{db.billing_total_usd():.8f}", "settled spend differs from the manifest")
    passed.append(f"billing_hash_chain ({head_seq} rows, {db.billing_total_usd():.6f} USD)")

    verdict = db.get("verdict")
    _check((manifest.verdict, manifest.reason_code) == (verdict["verdict"], verdict["reason_code"]),
           "verdict differs from the manifest")

    spec = MathProblemSpec.model_validate(db.get("spec"))
    target = LeanTargetSpec.model_validate(db.get("target"))
    store = RunStore(db)
    certs = store.certificates()
    _check(manifest.directive_text == spec.directive_text, "the sealed request differs from the specification")
    _check(manifest.budget_cap_usd == budget_text(db), "budget cap differs from the manifest")
    check_search_tables(store)
    passed.append("lemmas, cuts, search nodes and budget cap match the sealed ledger")
    if db.get("init_lock"):
        lock, digest = _check_lock(db)
        _check(digest == manifest.init_lock_seal, "INIT_LOCK seal mismatch")
        audit_record = db.get("audit")
        _check(seal_jcs(SealTag.AUTOFORMALIZATION_AUDIT, AutoformalizationAudit.model_validate(audit_record))
               == lock.audit_seal, "autoformalization audit differs from INIT_LOCK")
        _check(manifest.frozen_core_merkle == merkle == db.get("frozen_core_merkle"),
               "the run was locked under a different verification core")
        passed.append(f"INIT_LOCK {digest[:16]}")
    else:
        _check(not certs and not manifest.init_lock_seal, "certificates exist without an INIT_LOCK")

    expected = certificate_files(store)
    expected[math_dossier.DOSSIER_NAME] = math_dossier.render(db).encode("utf-8")
    _check(set(manifest.artifact_seals) == set(expected), "the manifest lists a different set of artifacts")
    for name, data in expected.items():
        path = workspace / name
        _check(path.is_file(), f"{name} is missing")
        on_disk = path.read_bytes()
        _check(file_blake3(on_disk) == manifest.artifact_seals[name], f"{name} was modified")
        _check(on_disk == data, f"{name} does not match the ledger")
    stray = {p.relative_to(workspace).as_posix() for p in (workspace / "certificates").glob("*")} - set(expected)
    _check(not stray, f"unlisted files in certificates/: {sorted(stray)}")
    split = math_dossier.split_seal((workspace / math_dossier.DOSSIER_NAME).read_text(encoding="utf-8"))
    _check(split is not None and seal_bytes(SealTag.MATH_DOSSIER, split[0].encode("utf-8")) == split[1],
           "MATH_DOSSIER.md seal (0x16) mismatch")
    passed.append("MATH_DOSSIER.md seal (0x16) and regeneration from the ledger")

    _check(sorted(manifest.certificates) == sorted(c.cert_id for c in certs), "certificate list differs")
    if certs:
        admitter = CertificateAdmitter(compile_problem(spec), target, lock.spec_seal, digest)
        for cert in certs:
            if replay_proofs:
                ok, why = admitter.replay(cert)
                _check(ok, f"{cert.cert_id}: {why}")
        passed.append(f"{len(certs)} certificates replayed" if replay_proofs else "certificate files")

    if verdict["verdict"] == "CERTIFIED_MODEL_FOUND":
        _check(any(isinstance(c, BaseModelWitnessCert) for c in certs), "verdict claims a witness that is absent")
    if verdict["verdict"] == "DEFINITIVE_INFEASIBILITY_CERTIFIED":
        _check(any(not isinstance(c, (BaseModelWitnessCert, PartialObstructionLemma))
                   and c.scope_binding.covers_full_init_lock for c in certs),
               "verdict claims a full refutation that is absent")
    passed.append(f"verdict {verdict['verdict']} is backed by the certificates")
    return passed

