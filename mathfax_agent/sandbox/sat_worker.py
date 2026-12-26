"""CaDiCaL with LRAT proof logging, checked by an independent RUP/LRAT verifier (and cake_lpr if present)."""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from mathfax_agent.sandbox.limits import ResourceLimits
from mathfax_agent.sandbox.runner import run_command
from mathfax_agent.schemas.errors import SandboxTimeoutError, ToolchainError
from mathfax_agent.storage.sealing import file_blake3

Clause = list[int]
LratStep = tuple[int, tuple[int, ...], tuple[int, ...]]


def dimacs(nvars: int, clauses: list[Clause]) -> str:
    return f"p cnf {nvars} {len(clauses)}\n" + "".join(" ".join(map(str, c)) + " 0\n" for c in clauses)


def parse_lrat(text: str) -> list[LratStep]:
    steps: list[LratStep] = []
    for line in text.splitlines():
        toks = line.split()
        if not toks or toks[0] == "c" or (len(toks) > 1 and toks[1] == "d"):
            continue
        nums = [int(t) for t in toks]
        z = nums.index(0, 1)
        if nums[-1] != 0:
            raise ValueError("unterminated LRAT line")
        steps.append((nums[0], tuple(nums[1:z]), tuple(nums[z + 1:-1])))
    return steps


def verify_lrat_text(clauses: list[Clause], lrat_text: str) -> bool:
    """Independent reverse-unit-propagation check. RAT steps (negative hints) are rejected, fail-closed."""
    try:
        steps = parse_lrat(lrat_text)
    except (ValueError, IndexError):
        return False
    db: dict[int, tuple[int, ...]] = {i: tuple(c) for i, c in enumerate(clauses, 1)}
    for cid, lits, hints in steps:
        if cid in db or 0 in lits:
            return False
        false_lits = set(lits)
        conflict = False
        for h in hints:
            clause = db.get(h)
            if h <= 0 or clause is None:
                return False
            open_lits = {x for x in clause if x not in false_lits}
            if not open_lits:
                conflict = True
                break
            if len(open_lits) != 1:
                return False
            false_lits.add(-next(iter(open_lits)))
        if not conflict:
            return False
        if not lits:
            return True
        db[cid] = lits
    return False


@dataclass(frozen=True)
class SatResult:
    status: str  # SAT | UNSAT | UNKNOWN
    model: tuple[int, ...] = ()
    lrat: str = ""
    lrat_verified: bool = False
    checker: str = ""
    duration_ms: float = 0.0


def find_cadical() -> str | None:
    return shutil.which("cadical")


def solve(nvars: int, clauses: list[Clause], timeout_s: float = 30.0) -> SatResult:
    """Solve; a model is checked clause by clause and an UNSAT answer must carry a verified proof."""
    binary = find_cadical()
    if binary is None:
        raise ToolchainError("cadical not found on PATH")
    with tempfile.TemporaryDirectory(prefix="mathfax_sat_") as tmp:
        cnf, proof = Path(tmp, "in.cnf"), Path(tmp, "out.lrat")
        cnf.write_text(dimacs(nvars, clauses), encoding="ascii")
        try:
            proc = run_command([binary, "--lrat=true", "--binary=false", "-q", str(cnf), str(proof)],
                               limits=ResourceLimits(cpu_seconds=int(timeout_s) + 5, wall_seconds=timeout_s))
        except SandboxTimeoutError:
            return SatResult("UNKNOWN", duration_ms=timeout_s * 1000)
        if proc.returncode == 10:
            model = tuple(int(t) for line in proc.stdout.splitlines() if line.startswith("v ")
                          for t in line[2:].split() if t != "0")
            true = set(model)
            if not all(any(x in true for x in c) for c in clauses):
                return SatResult("UNKNOWN", duration_ms=proc.duration_ms)
            return SatResult("SAT", model=model, duration_ms=proc.duration_ms)
        if proc.returncode != 20:
            return SatResult("UNKNOWN", duration_ms=proc.duration_ms)
        text = proof.read_text(encoding="ascii") if proof.is_file() else ""
        verified, checker = verify_lrat_text(clauses, text), "mathfax_rup_checker"
        cake = shutil.which("cake_lpr")
        if verified and cake:
            out = run_command([cake, str(cnf), str(proof)], limits=ResourceLimits(wall_seconds=timeout_s))
            verified, checker = "s VERIFIED UNSAT" in out.stdout, "cake_lpr"
        return SatResult("UNSAT", lrat=text, lrat_verified=verified, checker=checker, duration_ms=proc.duration_ms)


def file_digest(nvars: int, clauses: list[Clause]) -> str:
    return file_blake3(dimacs(nvars, clauses).encode("ascii"))
