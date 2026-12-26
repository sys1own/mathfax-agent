"""Sealed run manifest (tag 0x10) binding the locked inputs, the whole ledger and the published artifacts."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from mathfax_agent.schemas.errors import IntegrityError
from mathfax_agent.storage.sealing import SealTag, file_blake3, seal_jcs
from mathfax_agent.storage.state_db import SEARCH_TABLES, StateDB

MANIFEST_NAME = "run_manifest.json"
CERTIFYING_VERDICTS = ("CERTIFIED_MODEL_FOUND", "DEFINITIVE_INFEASIBILITY_CERTIFIED")


class RunManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    verdict: str
    exit_code: int
    reason_code: str
    init_lock_seal: str
    frozen_core_merkle: str
    artifact_seals: dict[str, str] = Field(default_factory=dict)
    certificates: tuple[str, ...] = ()
    cycles: int = 0
    billing_rows: int = 0
    billing_head_hash: str = "0" * 64
    settled_usd: str = "0"
    ledger_seals: dict[str, str] = Field(default_factory=dict)
    budget_cap_usd: str = ""
    directive_text: str = ""

    def write(self, workspace: str | Path) -> str:
        data = self.model_dump(mode="json")
        seal = seal_jcs(SealTag.RUN_MANIFEST, data)
        data["manifest_seal"] = seal
        Path(workspace, MANIFEST_NAME).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return seal

    @classmethod
    def read(cls, workspace: str | Path) -> RunManifest:
        path = Path(workspace, MANIFEST_NAME)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            seal = data.pop("manifest_seal")
            if "verdict" in data and "ledger_seals" not in data:  # still refused, but not called tampering
                raise IntegrityError("run_manifest.json was sealed by an earlier build; this build cannot verify "
                                     "it (audit it with the build that sealed it, or run the request again)")
            manifest = cls.model_validate(data)
        except (OSError, ValueError, KeyError, AttributeError) as exc:
            raise IntegrityError(f"run_manifest.json unreadable: {exc}") from exc
        if seal_jcs(SealTag.RUN_MANIFEST, manifest.model_dump(mode="json")) != seal:
            raise IntegrityError("run_manifest.json seal mismatch")
        return manifest


def ledger_seals(db: StateDB) -> dict[str, str]:
    """One digest per state.db table, over its rows in a canonical order. The billing table has its own chain.

    `pricing_path` is left out of the configuration so that an exported ledger, which drops it, still matches.
    """
    seals = {}
    for table in (*SEARCH_TABLES, "kv_artifacts"):
        if table == "billing_hash_chain":
            continue
        rows = []
        for row in db.conn.execute(f"SELECT * FROM {table}"):
            values = list(row)
            if table == "kv_artifacts" and values[0] == "config":
                config = json.loads(values[1])
                config.pop("pricing_path", None)
                values[1] = json.dumps(config, sort_keys=True)
            rows.append(json.dumps(values))
        seals[table] = file_blake3("\n".join(sorted(rows)).encode("utf-8"))
    return seals


def budget_text(db: StateDB) -> str:
    cap = (db.get("config") or {}).get("budget_usd")
    return "" if cap is None else f"{float(cap):.8f}"


def claims_evidence(db: StateDB) -> bool:
    """Whether the ledger states a result that only a sealed manifest may vouch for."""
    verdict = db.get("verdict")
    if verdict is None:
        return False
    return (verdict.get("verdict") in CERTIFYING_VERDICTS or db.get("spec") is not None
            or db.get("init_lock") is not None or bool(db.keys("cert:")))


def check_seals(workspace: str | Path, db: StateDB) -> RunManifest | None:
    """Compare the workspace with what its manifest sealed. None means nothing has been published to vouch for."""
    workspace = Path(workspace)
    if not (workspace / MANIFEST_NAME).is_file():
        if claims_evidence(db):
            raise IntegrityError("a verdict is recorded but run_manifest.json is missing")
        return None
    manifest = RunManifest.read(workspace)
    current = ledger_seals(db)
    for table in sorted(set(current) | set(manifest.ledger_seals)):
        if current.get(table) != manifest.ledger_seals.get(table):
            raise IntegrityError(f"state.db table {table} differs from what was sealed")
    if (manifest.billing_rows, manifest.billing_head_hash) != db.billing_head():
        raise IntegrityError("billing head differs")
    for name, seal in manifest.artifact_seals.items():
        path = workspace / name
        if not path.is_file():
            raise IntegrityError(f"{name} is missing")
        if file_blake3(path.read_bytes()) != seal:
            raise IntegrityError(f"{name} was modified")
    return manifest


def unseal(workspace: str | Path, db: StateDB) -> None:
    """Withdraw the published verdict before a segment changes the ledger, so that no stale seal survives it."""
    Path(workspace, MANIFEST_NAME).unlink(missing_ok=True)
    db.conn.execute("DELETE FROM kv_artifacts WHERE key = 'verdict'")
