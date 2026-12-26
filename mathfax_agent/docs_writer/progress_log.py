"""PROGRESS_LOG.md: one append-only line per committed cycle and per publication."""

from __future__ import annotations

import re
from pathlib import Path

from mathfax_agent.control.run_store import RunStore
from mathfax_agent.storage.state_db import StateDB

LOG_NAME = "PROGRESS_LOG.md"
_LOGGED = re.compile(r"^- cycle (\d+):", re.M)


def append(workspace: str | Path, db: StateDB) -> Path:
    path = Path(workspace) / LOG_NAME
    existing = path.read_text(encoding="utf-8") if path.is_file() else "# Progress log\n\n"
    seen = {int(n) for n in _LOGGED.findall(existing)}
    lines = [f"- cycle {r.cycle_index}: mode={meta.active_mode} scope={packet.causal_scope} "
             f"delta_p={r.delta_total:.3f}"
             for r, meta, packet in RunStore(db).cycles() if r.cycle_index not in seen]
    verdict = db.get("verdict") or {}
    lines.append(f"- published: {verdict.get('verdict')} ({verdict.get('reason_code')})")
    path.write_text(existing + "\n".join(lines) + "\n", encoding="utf-8")
    return path
