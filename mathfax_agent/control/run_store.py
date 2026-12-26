"""Search state in the workspace ledger. Each cycle is committed in one transaction by the pipeline."""

from __future__ import annotations

import functools
from typing import Any

from mathfax_agent.schemas.certificates import CERT_KINDS, Certificate
from mathfax_agent.schemas.control_contracts import (
    CrossTrackCut,
    EpochSnapshot,
    MathDiagnosisPacket,
    MetaControllerState,
    PrimalDualNode,
    ProgressReceipt,
)
from mathfax_agent.schemas.errors import IntegrityError
from mathfax_agent.storage.sealing import canonical_jcs
from mathfax_agent.storage.state_db import StateDB


def _readable(method):
    """A stored row that no longer parses is an integrity failure, whoever reads it."""
    @functools.wraps(method)
    def read(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except (ValueError, KeyError, TypeError) as exc:
            raise IntegrityError(f"state.db holds a corrupt record ({method.__name__}: {type(exc).__name__})") from exc
    return read


class RunStore:
    def __init__(self, db: StateDB) -> None:
        self.db = db

    # nodes and cuts
    def save_node(self, node: PrimalDualNode) -> None:
        self.db.conn.execute(
            "INSERT OR REPLACE INTO primal_dual_nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (node.node_id, node.track, node.node_kind, node.paradigm, node.status, node.trust_tier,
             node.residual_or_gap, node.certified_finite_n, node.hierarchy_order, node.ast_complexity,
             canonical_jcs(node.behavior_descriptor), node.visits, node.probe_attempts, node.q_value,
             node.certificate_blake3, canonical_jcs(node)))

    @_readable
    def nodes(self) -> dict[str, PrimalDualNode]:
        rows = self.db.conn.execute("SELECT node_id, payload_jcs FROM primal_dual_nodes ORDER BY node_id")
        return {r[0]: PrimalDualNode.model_validate_json(r[1]) for r in rows}

    def save_cut(self, cut: CrossTrackCut, cycle: int) -> None:
        self.db.conn.execute(
            "INSERT OR REPLACE INTO cross_track_cuts VALUES (?,?,?,?,?,?,?,?,?,?)",
            (cut.cut_id, cut.direction, cut.source_node_id, cut.source_cert_blake3, cut.trust_tier,
             cut.canonical_predicate_jcs, cut.lean_statement, canonical_jcs(cut.solver_constraints_compiled),
             cut.estimated_compression_ratio, cycle))
        self.db.put(f"cut:{cut.cut_id}", cut.model_dump(mode="json"))

    @_readable
    def cuts(self) -> list[CrossTrackCut]:
        return [CrossTrackCut.model_validate(self.db.get(k)) for k in self.db.keys("cut:")]

    def save_archive(self, archive) -> None:
        self.db.conn.execute("DELETE FROM mome_cvt_cells")
        for cell, front in sorted(archive.cells.items()):
            for rank, (node_id, objectives) in enumerate(front):
                self.db.conn.execute("INSERT INTO mome_cvt_cells VALUES (?,?,?,?,?)",
                                     (cell, rank, node_id, canonical_jcs(archive.centres[cell]),
                                      canonical_jcs(objectives)))

    @_readable
    def archive_cells(self) -> dict[int, list]:
        cells: dict[int, list] = {}
        rows = self.db.conn.execute(
            "SELECT cell_id, node_id, objectives_json FROM mome_cvt_cells ORDER BY cell_id, pareto_rank")
        for cell, node_id, objectives in rows:
            cells.setdefault(cell, []).append((node_id, tuple(_loads(objectives))))
        return cells

    # certificates and lemmas
    def save_certificate(self, cert: Certificate, cycle: int) -> None:
        self.db.put(f"cert:{cycle:04d}:{cert.cert_id}", {"kind": cert.cert_kind, "data": cert.model_dump(mode="json")})

    @_readable
    def certificates(self) -> list[Certificate]:
        out = []
        for key in self.db.keys("cert:"):
            item = self.db.get(key)
            out.append(CERT_KINDS[item["kind"]].model_validate(item["data"]))
        return out

    def save_lemma(self, cert: Certificate, cycle: int, signature: str) -> None:
        self.db.conn.execute(
            "INSERT OR REPLACE INTO verified_lemma_pool VALUES (?,?,?,?,?,?,?,?)",
            (cert.blake3_commitment, cert.cert_id, signature, cert.lean.source if cert.lean else "",
             cert.trust_tier.value, 0.5, "[]", cycle))

    # ledgers
    def save_cycle(self, receipt: ProgressReceipt, meta: MetaControllerState,
                   diagnosis: MathDiagnosisPacket) -> None:
        self.db.conn.execute("INSERT OR REPLACE INTO progress_ledger VALUES (?,?,?,?)",
                             (receipt.cycle_index, canonical_jcs(receipt), canonical_jcs(meta),
                              canonical_jcs(diagnosis)))

    @_readable
    def cycles(self) -> list[tuple[ProgressReceipt, MetaControllerState, MathDiagnosisPacket]]:
        rows = self.db.conn.execute("SELECT receipt_jcs, meta_state_jcs, diagnosis_packet_jcs FROM progress_ledger "
                                    "ORDER BY cycle_index")
        return [(ProgressReceipt.model_validate_json(a), MetaControllerState.model_validate_json(b),
                 MathDiagnosisPacket.model_validate_json(c)) for a, b, c in rows]

    def save_epoch(self, epoch: EpochSnapshot) -> None:
        self.db.conn.execute("INSERT OR REPLACE INTO epoch_snapshots VALUES (?,?,?,?,?)",
                             (epoch.epoch_digest_blake3, epoch.rollover_cycle, epoch.block_a_blake3,
                              epoch.block_b_rendered, epoch.rollover_reason))

    @_readable
    def last_epoch(self) -> EpochSnapshot | None:
        row = self.db.conn.execute(
            "SELECT * FROM epoch_snapshots ORDER BY rollover_cycle DESC LIMIT 1").fetchone()
        return EpochSnapshot(**dict(row)) if row else None

    def get(self, key: str, default: Any = None) -> Any:
        return self.db.get(key, default)

    def put(self, key: str, value: Any) -> None:
        self.db.put(key, value)


def _loads(text: str):
    import json

    return json.loads(text)
