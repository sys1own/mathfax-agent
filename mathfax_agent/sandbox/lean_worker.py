"""Lean 4.36.0 verification: fresh-process kernel replay, `#print axioms`, and a static TCB construct ban.

`verified_kernels` records exactly the checkers that ran. SafeVerify / Comparator / nanoda are detected and
reported as available, but this build does not invoke them, so they are never listed as having verified.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from mathfax_agent.sandbox.limits import ResourceLimits
from mathfax_agent.sandbox.runner import run_command
from mathfax_agent.schemas.errors import SandboxTimeoutError, ToolchainError
from mathfax_agent.schemas.mathir import LEAN_TOOLCHAIN_PIN

PINNED_VERSION = LEAN_TOOLCHAIN_PIN.rsplit(":v", 1)[1]
VERIFIED_KERNELS = ("lean4-cpp",)
OPTIONAL_CHECKERS = ("safe_verify", "comparator", "nanoda_bin", "lean4export", "cake_lpr")

BANNED_WORDS = (
    "sorry", "sorryAx", "admit", "native_decide", "bv_decide", "implemented_by", "unsafe", "partial", "axiom",
    "extern", "set_option", "macro", "macro_rules", "syntax", "notation", "elab", "elab_rules", "run_cmd",
    "run_elab", "run_meta", "run_tac", "initialize", "builtin_initialize", "import", "ofReduceBool",
    "ofReduceNat", "trustCompiler", "skipKernelTC", "opaque", "addDecl", "mkSorry",
)
# compiled evaluation reached through an option rather than a keyword, however it is spaced or quoted
BANNED_PATTERNS = {
    "+native": re.compile(r"\+\s*«?native(?![A-Za-z0-9_'])"),
    "native := ": re.compile(r"(?<![A-Za-z0-9_'])«?native»?\s*:="),
}
BANNED_PREFIXES = ("#eval", "#exit", "#reduce", "#print", "#check_failure", "#guard_msgs")


def strip_comments_and_strings(source: str) -> str:
    """Blank out comments and string literals so the static ban inspects code only."""
    out: list[str] = []
    i, n, depth = 0, len(source), 0
    while i < n:
        two = source[i:i + 2]
        if two == "/-":
            depth += 1
            i += 2
        elif depth and two == "-/":
            depth -= 1
            i += 2
        elif depth:
            out.append("\n" if source[i] == "\n" else " ")
            i += 1
        elif two == "--":
            while i < n and source[i] != "\n":
                i += 1
        elif source[i] == '"':
            i += 1
            while i < n and source[i] != '"':
                i += 2 if source[i] == "\\" else 1
            i += 1
            out.append('""')
        elif source[i] == "'" and i + 2 < n and source[i + 2] == "'" and (i == 0 or not source[i - 1].isalnum()):
            out.append("' '")
            i += 3
        else:
            out.append(source[i])
            i += 1
    return "".join(out)


def banned_constructs(source: str) -> tuple[str, ...]:
    code = strip_comments_and_strings(source)
    found = [w for w in BANNED_WORDS if re.search(rf"(?<![A-Za-z0-9_']){w}(?![A-Za-z0-9_'])", code)]
    found += [p for p in BANNED_PREFIXES if p in code]
    found += [name for name, pattern in BANNED_PATTERNS.items() if pattern.search(code)]
    return tuple(found)


@dataclass(frozen=True)
class LeanResult:
    ok: bool
    errors: tuple[str, ...]
    axioms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    banned: tuple[str, ...] = ()
    duration_ms: float = 0.0
    max_rss_mb: float = 0.0
    lean_version: str = ""
    verified_kernels: tuple[str, ...] = ()


def _candidate_binaries() -> list[str]:
    override = os.environ.get("MATHFAX_LEAN")
    if override:  # an explicit override is never skipped in favour of another binary
        return [override] if Path(override).is_file() else []
    home = Path(os.environ.get("ELAN_HOME", Path.home() / ".elan"))
    pinned = home / "toolchains" / f"leanprover--lean4---v{PINNED_VERSION}" / "bin" / "lean"
    return [c for c in (str(pinned), shutil.which("lean"), str(home / "bin" / "lean")) if c and Path(c).is_file()]


@lru_cache(maxsize=4)
def _version_of(binary: str) -> str:
    try:
        return run_command([binary, "--version"], limits=ResourceLimits(wall_seconds=60)).stdout.strip()
    except (OSError, SandboxTimeoutError):
        return ""


def find_lean() -> tuple[str, str]:
    """Return (binary, version line) of a Lean matching the pin, or raise ToolchainError."""
    seen = []
    for binary in _candidate_binaries():
        version = _version_of(binary)
        if re.search(rf"version {re.escape(PINNED_VERSION)}\b", version):
            return binary, version
        seen.append(version or binary)
    raise ToolchainError(f"Lean {PINNED_VERSION} not found (saw: {seen or 'no lean binary'})")


def optional_checkers() -> dict[str, str | None]:
    return {name: shutil.which(name) for name in OPTIONAL_CHECKERS}


def _parse_messages(stdout: str) -> tuple[list[str], dict[str, tuple[str, ...]]]:
    errors: list[str] = []
    axioms: dict[str, tuple[str, ...]] = {}
    for line in stdout.splitlines():
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            if line.strip():
                errors.append(line.strip())
            continue
        data = str(msg.get("data", ""))
        if msg.get("severity") == "error":
            pos = msg.get("pos") or {}
            errors.append(f"{pos.get('line', '?')}:{pos.get('column', '?')}: {data}")
            continue
        m = re.match(r"^'([^']+)' depends on axioms: \[(.*)\]", data, re.DOTALL)
        if m:
            axioms[m.group(1)] = tuple(a.strip() for a in m.group(2).split(",") if a.strip())
        m = re.match(r"^'([^']+)' does not depend on any axioms", data)
        if m:
            axioms[m.group(1)] = ()
    return errors, axioms


def verify(source: str, theorems: tuple[str, ...], timeout_s: float = 60.0) -> LeanResult:
    """Cold fresh-process check of `source`; every name in `theorems` must be reported by `#print axioms`."""
    banned = banned_constructs(source)
    if banned:
        return LeanResult(False, (f"banned constructs: {', '.join(banned)}",), banned=banned)
    binary, version = find_lean()
    full = source.rstrip() + "\n\n" + "".join(f"#print axioms {t}\n" for t in theorems)
    with tempfile.TemporaryDirectory(prefix="mathfax_lean_") as tmp:
        Path(tmp, "Check.lean").write_text(full, encoding="utf-8")
        try:
            proc = run_command([binary, "--json", "Check.lean"], cwd=tmp,
                               limits=ResourceLimits(cpu_seconds=int(timeout_s) + 5, wall_seconds=timeout_s))
        except SandboxTimeoutError as exc:
            return LeanResult(False, (str(exc),), lean_version=version)
    errors, axioms = _parse_messages(proc.stdout)
    if proc.returncode != 0 and not errors:
        errors.append(proc.stderr.strip()[-500:] or f"lean exit {proc.returncode}")
    missing = [t for t in theorems if t not in axioms]
    if missing:
        errors.append(f"no axiom report for: {', '.join(missing)}")
    ok = not errors and proc.returncode == 0
    return LeanResult(ok, tuple(errors[:12]), axioms, (), proc.duration_ms, proc.max_rss_kb / 1024.0, version,
                      VERIFIED_KERNELS if ok else ())


def probe(source: str, timeout_s: float = 20.0) -> tuple[bool, tuple[str, ...], float]:
    """Fast elaboration check over stdin (no axiom report). Never the basis of a certificate."""
    banned = banned_constructs(source)
    if banned:
        return False, (f"banned constructs: {', '.join(banned)}",), 0.0
    binary, _ = find_lean()
    try:
        proc = run_command([binary, "--stdin", "--json"], stdin=source,
                           limits=ResourceLimits(cpu_seconds=int(timeout_s) + 5, wall_seconds=timeout_s))
    except SandboxTimeoutError as exc:
        return False, (str(exc),), timeout_s * 1000
    errors, _ = _parse_messages(proc.stdout)
    return proc.returncode == 0 and not errors, tuple(errors[:12]), proc.duration_ms
