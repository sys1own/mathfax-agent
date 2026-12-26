"""FROZEN_CORE.lock: per-file BLAKE3 digests of the verification core and its Merkle root.

The lock covers `mathfax_agent/frozen_core/` and, in a source checkout, the Rust exact runtime sources.
"""

from __future__ import annotations

import json
from pathlib import Path

from mathfax_agent.schemas.errors import IntegrityError
from mathfax_agent.storage.sealing import file_blake3

PACKAGE = Path(__file__).resolve().parents[1]
CORE = PACKAGE / "frozen_core"
LOCK_PATH = CORE / "FROZEN_CORE.lock"
CRATE = PACKAGE.parent / "crates" / "mathfax_core_runtime"


def _digests(root: Path, base: Path, patterns: tuple[str, ...]) -> dict[str, str]:
    files = sorted({p for pattern in patterns for p in root.rglob(pattern)})
    return {p.relative_to(base).as_posix(): file_blake3(p.read_bytes()) for p in files}


def core_digests() -> dict[str, str]:
    return _digests(CORE, PACKAGE, ("*.py", "*.lean"))


def runtime_digests() -> dict[str, str]:
    if not CRATE.is_dir():
        return {}
    return _digests(CRATE, CRATE.parents[1], ("*.rs", "Cargo.toml"))


def merkle_root(core: dict[str, str], runtime: dict[str, str]) -> str:
    leaves = "".join(f"{k}:{v}\n" for k, v in sorted({**core, **runtime}.items()))
    return file_blake3(leaves.encode("utf-8"))


def write_lock() -> str:
    core, runtime = core_digests(), runtime_digests()
    if not runtime:
        raise IntegrityError("sealing needs a source checkout with the runtime crate")
    root = merkle_root(core, runtime)
    LOCK_PATH.write_text(json.dumps(
        {"schema_version": "mathfax.frozen_core.v1", "files": core, "runtime_sources": runtime,
         "merkle_blake3": root}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return root


def verify_lock() -> str:
    """Return the Merkle root, or raise IntegrityError when any covered file differs from the lock."""
    try:
        lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        files, runtime, root = lock["files"], lock["runtime_sources"], lock["merkle_blake3"]
    except (OSError, ValueError, KeyError) as exc:
        raise IntegrityError(f"FROZEN_CORE.lock unreadable: {exc}") from exc
    if merkle_root(files, runtime) != root:
        raise IntegrityError("FROZEN_CORE.lock Merkle root does not match its entries")
    if core_digests() != files:
        changed = sorted(k for k in {*files, *core_digests()} if files.get(k) != core_digests().get(k))
        raise IntegrityError(f"frozen core differs from the lock: {changed}")
    present = runtime_digests()
    if present and present != runtime:
        changed = sorted(k for k in {*runtime, *present} if runtime.get(k) != present.get(k))
        raise IntegrityError(f"runtime sources differ from the lock: {changed}")
    return root
