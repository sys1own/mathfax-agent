"""The verification core must match FROZEN_CORE.lock byte for byte."""

from __future__ import annotations

import json
import shutil

import pytest

from mathfax_agent.schemas.errors import IntegrityError
from mathfax_agent.storage import frozen_lock


def test_lock_matches_tree() -> None:
    root = frozen_lock.verify_lock()
    lock = json.loads(frozen_lock.LOCK_PATH.read_text())
    assert root == lock["merkle_blake3"] and len(root) == 64
    assert {"frozen_core/lean/Lrat.lean", "frozen_core/epistemic_gates.py"} <= set(lock["files"])
    assert any(k.endswith("src/sos_rational.rs") for k in lock["runtime_sources"])


def test_one_byte_change_is_fatal(tmp_path, monkeypatch) -> None:
    core = tmp_path / "frozen_core"
    shutil.copytree(frozen_lock.CORE, core)
    monkeypatch.setattr(frozen_lock, "PACKAGE", tmp_path)
    monkeypatch.setattr(frozen_lock, "CORE", core)
    monkeypatch.setattr(frozen_lock, "LOCK_PATH", core / "FROZEN_CORE.lock")
    frozen_lock.verify_lock()
    target = core / "axiom_auditor.py"
    target.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(IntegrityError, match="axiom_auditor"):
        frozen_lock.verify_lock()
