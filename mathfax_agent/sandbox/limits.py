"""OS resource limits and scrubbed environment for isolated worker subprocesses.

Carried over from the sister verification agent.
"""

from __future__ import annotations

import os
import resource
from dataclasses import dataclass


@dataclass(frozen=True)
class ResourceLimits:
    cpu_seconds: int = 30
    wall_seconds: float = 35.0
    memory_mb: int = 2048
    max_open_files: int = 256
    address_space_mb: int | None = None  # RLIMIT_AS; opt-in because Lean and BLAS reserve large virtual ranges


def apply_posix_limits(limits: ResourceLimits) -> None:
    """Apply RLIMIT_CPU, RLIMIT_NOFILE and (when set) RLIMIT_AS in the child's preexec_fn."""
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (limits.cpu_seconds, limits.cpu_seconds))
    except (ValueError, OSError):
        pass
    if limits.address_space_mb is not None:
        try:
            cap = int(limits.address_space_mb) * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (cap, cap))
        except (ValueError, OSError):
            pass
    try:
        _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = min(limits.max_open_files, hard) if hard > 0 else limits.max_open_files
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
    except (ValueError, OSError):
        pass


def scrubbed_env() -> dict[str, str]:
    """Minimal deterministic environment with single-thread BLAS/OMP/Rayon pins. No API keys survive."""
    env: dict[str, str] = {}
    for key in (
        "PATH", "HOME", "LANG", "LC_ALL", "VIRTUAL_ENV", "PYTHONPATH",
        "ELAN_HOME", "MATHFAX_LEAN", "MATHFAX_CORE_CLI", "CARGO_TARGET_DIR",
    ):
        if key in os.environ:
            env[key] = os.environ[key]
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    env["RAYON_NUM_THREADS"] = "1"
    env["PYTHONHASHSEED"] = "0"
    return env
