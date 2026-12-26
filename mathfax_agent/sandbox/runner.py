"""Process-group isolated execution of solver binaries and Python workers.

The process-group kill discipline is carried over from the sister verification agent.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Any

from mathfax_agent.sandbox.limits import ResourceLimits, apply_posix_limits, scrubbed_env
from mathfax_agent.schemas.errors import SandboxTimeoutError


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str
    duration_ms: float
    max_rss_kb: int


def run_command(
    cmd: list[str], *, cwd: str | None = None, stdin: str = "", limits: ResourceLimits | None = None
) -> CommandResult:
    """Run `cmd` as its own process group under OS limits; SIGKILL the whole group on wall-clock timeout."""
    lim = limits or ResourceLimits()
    with tempfile.TemporaryFile() as fin, tempfile.TemporaryFile() as fout, tempfile.TemporaryFile() as ferr:
        fin.write(stdin.encode("utf-8"))
        fin.seek(0)
        started = time.monotonic()
        child = subprocess.Popen(
            cmd, stdin=fin, stdout=fout, stderr=ferr, cwd=cwd, env=scrubbed_env(),
            preexec_fn=lambda: apply_posix_limits(lim), start_new_session=True,
        )
        delay = 0.002
        while True:
            pid, status, usage = os.wait4(child.pid, os.WNOHANG)
            if pid:
                break
            if time.monotonic() - started > lim.wall_seconds:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    child.kill()
                os.wait4(child.pid, 0)
                child.returncode = -signal.SIGKILL
                raise SandboxTimeoutError(f"{os.path.basename(cmd[0])} exceeded {lim.wall_seconds}s")
            time.sleep(delay)
            delay = min(delay * 2, 0.02)
        child.returncode = os.waitstatus_to_exitcode(status)
        duration = (time.monotonic() - started) * 1000.0
        fout.seek(0)
        ferr.seek(0)
        return CommandResult(
            child.returncode, fout.read().decode("utf-8", errors="replace"),
            ferr.read().decode("utf-8", errors="replace"), duration, int(usage.ru_maxrss),
        )


def run_isolated_worker(
    module_name: str, payload: dict[str, Any], limits: ResourceLimits | None = None
) -> dict[str, Any]:
    """Execute `python -m <module_name>` with JSON stdin/stdout under OS limits."""
    proc = run_command([sys.executable, "-m", module_name], stdin=json.dumps(payload), limits=limits)
    if proc.returncode != 0:
        err = proc.stderr.strip().splitlines()
        return {"status": "ERROR", "error": err[-1] if err else f"exit code {proc.returncode}"}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"status": "ERROR", "error": f"Malformed worker JSON: {exc}"}
