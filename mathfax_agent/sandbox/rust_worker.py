"""Bridge to the compiled exact-arithmetic runtime `mathfax_core_cli` (crates/mathfax_core_runtime)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from mathfax_agent.sandbox.limits import ResourceLimits
from mathfax_agent.sandbox.runner import run_command
from mathfax_agent.schemas.errors import SandboxTimeoutError, ToolchainError
from mathfax_agent.storage.sealing import file_blake3

BINARY = "mathfax_core_cli"


def find_binary() -> str:
    """MATHFAX_CORE_CLI, then the wheel's packaged binary, then a source-tree release build, then PATH."""
    package_root = Path(__file__).resolve().parents[1]
    target = os.environ.get("CARGO_TARGET_DIR")
    candidates = [
        os.environ.get("MATHFAX_CORE_CLI"),
        str(package_root / "_bin" / BINARY),
        str(Path(target) / "release" / BINARY) if target else None,
        str(package_root.parent / "target" / "release" / BINARY),
        shutil.which(BINARY),
    ]
    for c in candidates:
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return c
    raise ToolchainError(f"{BINARY} not found; build it with `cargo build --release`")


def binary_digest() -> str:
    return file_blake3(Path(find_binary()).read_bytes())


def call(command: str, request: dict[str, Any], timeout_s: float = 60.0) -> dict[str, Any]:
    binary = find_binary()
    try:
        proc = run_command([binary, command], stdin=json.dumps(request),
                           limits=ResourceLimits(cpu_seconds=int(timeout_s) + 5, wall_seconds=timeout_s))
    except SandboxTimeoutError as exc:
        return {"status": "TIMEOUT", "error": str(exc)}
    if proc.returncode != 0:
        return {"status": "ERROR", "error": (proc.stderr or proc.stdout).strip()[-400:]}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"status": "ERROR", "error": f"malformed runtime JSON: {exc}"}
