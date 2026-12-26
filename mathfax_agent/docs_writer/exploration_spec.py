"""EXPLORATION_SPEC.md: the unsealed half of the Trust Wall. Nothing here is evidence."""

from __future__ import annotations

from pathlib import Path

from mathfax_agent.control.run_store import RunStore
from mathfax_agent.docs_writer.math_dossier import fenced
from mathfax_agent.storage.state_db import StateDB

SPEC_NAME = "EXPLORATION_SPEC.md"


def render(db: StateDB) -> str:
    store = RunStore(db)
    cycles = store.cycles()
    verdict = db.get("verdict") or {"verdict": "UNKNOWN", "message": ""}
    refuted, moves = db.get("refuted", []), db.get("meps", [])
    last = cycles[-1][2] if cycles else None
    parts = [
        "# Exploration notes (UNSEALED, not evidence)",
        "",
        "This file is regenerated freely and is outside every seal. Only `MATH_DOSSIER.md` records verified claims.",
        "",
        "## Where the run stands",
        "",
        f"- Verdict: {verdict['verdict']}",
        "- Note:", "", fenced(verdict.get("message", "") or "none"), "",
        "## Open boundaries",
        "",
    ]
    bounded = [c for c in store.certificates()
               if c.evidence.get("predicate", {}).get("kind") == "order_excluded"]
    parts += [f"- Carrier order {c.evidence['predicate']['order']} is excluded; larger orders are not."
              for c in bounded]
    if not bounded:
        parts.append("- No bounded exclusion was certified.")
    parts += ["", "## Conjectures that were refuted", ""]
    parts += [f"- {r}" for r in refuted] or ["- none"]
    parts += ["", "## Moves that did not certify anything", ""]
    parts += [fenced("\n".join(m["text"] for m in moves[-15:]))] if moves else ["- none"]
    parts += ["", "## Informal next steps", ""]
    if verdict["verdict"] in ("CERTIFIED_MODEL_FOUND", "DEFINITIVE_INFEASIBILITY_CERTIFIED"):
        parts.append("- The locked question is decided; see the dossier.")
    elif last:
        parts += [f"- Last diagnosis scope: {last.causal_scope}",
                  f"- Suggested moves: {', '.join(last.recommended_next_actions) or 'none'}"]
    else:
        parts.append("- The search has not run yet.")
    return "\n".join(parts) + "\n"


def write(workspace: str | Path, db: StateDB) -> Path:
    path = Path(workspace) / SPEC_NAME
    path.write_text(render(db), encoding="utf-8")
    return path
