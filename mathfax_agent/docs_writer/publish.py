"""Write the certificates, the sealed dossier, the run manifest and the progress log for a workspace."""

from __future__ import annotations

from pathlib import Path

from mathfax_agent.control.live_pipeline import RunResult
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.docs_writer import math_dossier, progress_log
from mathfax_agent.schemas.exit_codes import VERDICT_EXIT
from mathfax_agent.storage.manifest import RunManifest, budget_text, ledger_seals
from mathfax_agent.storage.sealing import canonical_jcs, file_blake3
from mathfax_agent.storage.state_db import StateDB

CERT_DIR = "certificates"


def certificate_files(store: RunStore) -> dict[str, bytes]:
    """Relative path -> exact bytes, so that writing and auditing agree."""
    out: dict[str, bytes] = {}
    for cert in store.certificates():
        out[f"{CERT_DIR}/{cert.cert_id}.json"] = (canonical_jcs(cert) + "\n").encode("utf-8")
        if cert.lean:
            out[f"{CERT_DIR}/{cert.cert_id}.lean"] = cert.lean.source.encode("utf-8")
    return out


def publish(workspace: str | Path, result: RunResult) -> RunManifest:
    workspace = Path(workspace)
    db = StateDB(workspace)
    try:
        store = RunStore(db)
        files = certificate_files(store)
        files[math_dossier.DOSSIER_NAME] = math_dossier.render(db).encode("utf-8")
        (workspace / CERT_DIR).mkdir(exist_ok=True)
        for name, data in files.items():
            (workspace / name).write_bytes(data)
        head_seq, head = db.billing_head()
        verdict = db.get("verdict")
        manifest = RunManifest(
            run_id=(db.get("init_lock_seal") or "unlocked")[:32], verdict=verdict["verdict"],
            exit_code=int(VERDICT_EXIT[verdict["verdict"]]), reason_code=verdict["reason_code"],
            init_lock_seal=db.get("init_lock_seal") or "", frozen_core_merkle=db.get("frozen_core_merkle") or "",
            artifact_seals={name: file_blake3(data) for name, data in sorted(files.items())},
            certificates=tuple(sorted(c.cert_id for c in store.certificates())), cycles=result.cycles,
            billing_rows=head_seq, billing_head_hash=head, settled_usd=f"{db.billing_total_usd():.8f}",
            ledger_seals=ledger_seals(db), budget_cap_usd=budget_text(db),
            directive_text=(db.get("spec") or {}).get("directive_text", ""))
        manifest.write(workspace)
        progress_log.append(workspace, db)
        return manifest
    finally:
        db.close()
