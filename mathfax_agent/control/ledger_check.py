"""The search tables of a workspace must agree with its certificates, sealed or not."""

from __future__ import annotations

from mathfax_agent.consistency.certificate_admitter import commitment
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.schemas.errors import IntegrityError
from mathfax_agent.storage.manifest import check_seals


def check_search_tables(store: RunStore) -> None:
    """A lemma, cut or node may only cite a certificate that exists and whose content matches its commitment."""
    certs = {}
    for cert in store.certificates():
        if cert.blake3_commitment != commitment(cert):
            raise IntegrityError(f"{cert.cert_id}: certificate commitment mismatch")
        certs[cert.blake3_commitment] = cert
    for row in store.db.conn.execute("SELECT * FROM verified_lemma_pool"):
        cert = certs.get(row["lemma_blake3"])
        if cert is None:
            raise IntegrityError(f"lemma {row['lemma_name']} is not backed by a certificate")
        expected = (cert.cert_id, cert.evidence.get("goal_statement", getattr(cert, "statement", "")),
                    cert.lean.source if cert.lean else "", cert.trust_tier.value)
        if (row["lemma_name"], row["lean_signature"], row["lean_proof_body"], row["trust_tier"]) != expected:
            raise IntegrityError(f"lemma {row['lemma_name']} differs from its certificate")
    cuts = {c.cut_id: c for c in store.cuts()}
    rows = {r["cut_id"]: r for r in store.db.conn.execute("SELECT * FROM cross_track_cuts")}
    if set(cuts) != set(rows):
        raise IntegrityError("the two records of the cross-track cuts disagree")
    for cut_id, cut in cuts.items():
        cert, row = certs.get(cut.source_cert_blake3), rows[cut_id]
        if cert is None or cut.trust_tier != cert.trust_tier.value:
            raise IntegrityError(f"cut {cut_id} is not backed by a certificate")
        if (row["source_cert_blake3"], row["trust_tier"], row["canonical_predicate_jcs"], row["lean_statement"],
                row["direction"]) != (cut.source_cert_blake3, cut.trust_tier, cut.canonical_predicate_jcs,
                                      cut.lean_statement, cut.direction):
            raise IntegrityError(f"cut {cut_id} differs between its two records")
    nodes = store.nodes()
    for row in store.db.conn.execute("SELECT * FROM primal_dual_nodes"):
        node = nodes[row["node_id"]]
        if (row["track"], row["status"], row["trust_tier"], row["visits"], row["certificate_blake3"]) != (
                node.track, node.status, node.trust_tier, node.visits, node.certificate_blake3):
            raise IntegrityError(f"node {node.node_id} differs between its two records")
        if node.certificate_blake3 is not None and node.certificate_blake3 not in certs:
            raise IntegrityError(f"node {node.node_id} cites a certificate that does not exist")


def verify_ledger(store: RunStore, workspace) -> None:
    """Everything that must hold before a segment may extend a ledger."""
    check_seals(workspace, store.db)
    check_search_tables(store)
