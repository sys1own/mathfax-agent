"""Bridge to the compiled exact-arithmetic runtime `mathfax_core_cli` (crates/mathfax_core_runtime)."""

from __future__ import annotations

import json
import os
import shutil
import signal
from functools import lru_cache
from pathlib import Path
from typing import Any

from mathfax_agent.sandbox.limits import ResourceLimits
from mathfax_agent.sandbox.runner import run_command
from mathfax_agent.schemas.errors import SandboxTimeoutError, ToolchainError
from mathfax_agent.storage.sealing import file_blake3

BINARY = "mathfax_core_cli"


@lru_cache(maxsize=8)
def _self_test(path: str, _mtime_ns: int, _size: int) -> bool:
    try:
        proc = run_command([path, "--version"], limits=ResourceLimits(wall_seconds=30))
    except (OSError, SandboxTimeoutError):
        return False
    return proc.returncode == 0 and proc.stdout.startswith(BINARY)


def _usable(path: str) -> bool:
    if not (Path(path).is_file() and os.access(path, os.X_OK)):
        return False
    stat = Path(path).stat()
    return _self_test(path, stat.st_mtime_ns, stat.st_size)


def find_binary() -> str:
    """MATHFAX_CORE_CLI, then the wheel's packaged binary, then a source-tree release build, then PATH.

    An explicit override is never skipped: if it does not work, that is a toolchain failure.
    """
    override = os.environ.get("MATHFAX_CORE_CLI")
    if override:
        if _usable(override):
            return override
        raise ToolchainError(f"MATHFAX_CORE_CLI is set to {override}, which is not a working {BINARY}")
    package_root = Path(__file__).resolve().parents[1]
    target = os.environ.get("CARGO_TARGET_DIR")
    candidates = [
        str(package_root / "_bin" / BINARY),
        str(Path(target) / "release" / BINARY) if target else None,
        str(package_root.parent / "target" / "release" / BINARY),
        shutil.which(BINARY),
    ]
    for c in candidates:
        if c and _usable(c):
            return c
    raise ToolchainError(f"no working {BINARY} found; build it with `cargo build --release`")


def binary_digest() -> str:
    return file_blake3(Path(find_binary()).read_bytes())


def call(command: str, request: dict[str, Any], timeout_s: float = 60.0) -> dict[str, Any]:
    """A request the runtime rejects is an ERROR answer; a runtime that fails to run is a toolchain halt."""
    binary = find_binary()
    try:
        proc = run_command([binary, command], stdin=json.dumps(request),
                           limits=ResourceLimits(cpu_seconds=int(timeout_s) + 5, wall_seconds=timeout_s))
    except SandboxTimeoutError as exc:
        return {"status": "TIMEOUT", "error": str(exc)}
    except OSError as exc:
        raise ToolchainError(f"{BINARY} could not be executed: {exc}") from exc
    if proc.returncode != 0:
        reason = (proc.stderr or proc.stdout).strip()[-400:]
        refused = proc.returncode == 1 and reason.startswith("error:")
        if refused or -proc.returncode in (signal.SIGKILL, signal.SIGXCPU):  # a bad request, or its resource limit
            return {"status": "ERROR", "error": reason}
        raise ToolchainError(f"{BINARY} {command} failed with exit {proc.returncode}: {reason}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ToolchainError(f"{BINARY} {command} returned malformed JSON") from exc
