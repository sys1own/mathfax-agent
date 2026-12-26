"""Crash-resumable SQLite WAL state: the seven Layer 3/4 search tables plus kv_artifacts."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from mathfax_agent.schemas.errors import IntegrityError
from mathfax_agent.storage.hash_chain import GENESIS_HASH, HashChainEntry, chain_hash
from mathfax_agent.storage.sealing import SealTag, canonical_jcs

DB_NAME = "state.db"

SEARCH_TABLES = (
    "primal_dual_nodes", "cross_track_cuts", "mome_cvt_cells", "verified_lemma_pool",
    "progress_ledger", "epoch_snapshots", "billing_hash_chain",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS primal_dual_nodes (
    node_id TEXT PRIMARY KEY,
    track TEXT NOT NULL CHECK (track IN ('PRIMAL', 'DUAL')),
    node_kind TEXT NOT NULL CHECK (node_kind IN ('OR_STRATEGY', 'AND_OBLIGATION_SET')),
    paradigm TEXT NOT NULL,
    status TEXT NOT NULL,
    trust_tier TEXT NOT NULL,
    residual_or_gap REAL NOT NULL,
    certified_finite_n INTEGER NOT NULL DEFAULT 0,
    hierarchy_order INTEGER NOT NULL DEFAULT 0,
    ast_complexity INTEGER NOT NULL DEFAULT 1,
    descriptor_json TEXT NOT NULL,
    visits INTEGER NOT NULL DEFAULT 0,
    probe_attempts INTEGER NOT NULL DEFAULT 0,
    q_value REAL NOT NULL DEFAULT 0.0,
    certificate_blake3 TEXT,
    payload_jcs TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cross_track_cuts (
    cut_id TEXT PRIMARY KEY,
    direction TEXT NOT NULL CHECK (direction IN ('DUAL_TO_PRIMAL_OBSTRUCTION', 'PRIMAL_TO_DUAL_COUNTERMODEL')),
    source_node_id TEXT NOT NULL REFERENCES primal_dual_nodes(node_id),
    source_cert_blake3 TEXT NOT NULL,
    trust_tier TEXT NOT NULL,
    canonical_predicate_jcs TEXT NOT NULL,
    lean_statement TEXT,
    solver_constraints_json TEXT NOT NULL,
    compression_ratio REAL NOT NULL,
    created_cycle INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS mome_cvt_cells (
    cell_id INTEGER NOT NULL CHECK (cell_id BETWEEN 0 AND 31),
    pareto_rank INTEGER NOT NULL CHECK (pareto_rank BETWEEN 0 AND 2),
    node_id TEXT NOT NULL REFERENCES primal_dual_nodes(node_id),
    centroid_json TEXT NOT NULL,
    objectives_json TEXT NOT NULL,
    PRIMARY KEY (cell_id, pareto_rank)
);
CREATE TABLE IF NOT EXISTS verified_lemma_pool (
    lemma_blake3 TEXT PRIMARY KEY,
    lemma_name TEXT NOT NULL,
    lean_signature TEXT NOT NULL,
    lean_proof_body TEXT NOT NULL,
    trust_tier TEXT NOT NULL,
    proof_difficulty REAL NOT NULL DEFAULT 0.5,
    dependency_hashes_json TEXT NOT NULL,
    created_cycle INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS progress_ledger (
    cycle_index INTEGER PRIMARY KEY,
    receipt_jcs TEXT NOT NULL,
    meta_state_jcs TEXT NOT NULL,
    diagnosis_packet_jcs TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS epoch_snapshots (
    epoch_digest_blake3 TEXT PRIMARY KEY,
    rollover_cycle INTEGER NOT NULL,
    block_a_blake3 TEXT NOT NULL,
    block_b_rendered TEXT NOT NULL,
    rollover_reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS billing_hash_chain (
    seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_index INTEGER NOT NULL,
    stage TEXT NOT NULL,
    reserved_usd REAL NOT NULL,
    actual_usd REAL NOT NULL,
    input_tokens INTEGER NOT NULL,
    cached_input_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    payload_jcs TEXT NOT NULL,
    prev_hash_blake3 TEXT NOT NULL,
    entry_hash_blake3 TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS kv_artifacts (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
"""


def billing_columns(payload: dict[str, Any]) -> tuple[Any, ...]:
    """The queryable columns of a billing row, derived only from its hashed payload."""
    usage = payload.get("usage") or {}
    kind = payload.get("kind", "")
    stage = str(usage.get("stage") or kind)
    reserved = float(payload.get("amount_usd", 0.0)) if kind == "HOLD" else 0.0
    actual = float(payload.get("amount_usd", 0.0)) if payload.get("settled") else 0.0
    return (
        int(payload.get("cycle", 0)), stage, reserved, actual, int(usage.get("prompt_tokens", 0)),
        int(usage.get("cached_tokens", 0)), int(usage.get("completion_tokens", 0)),
    )


def _decode(text: str, what: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError) as exc:
        raise IntegrityError(f"state.db record {what} is corrupt") from exc


def _create(path: Path) -> None:
    """Put a new database in place with its tables already in it, so that no reader ever finds it without them."""
    handle, draft = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".new", dir=path.parent)
    os.close(handle)
    try:
        conn = sqlite3.connect(draft, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
        finally:
            conn.close()  # the last close moves the write-ahead log back into the file
        os.chmod(draft, 0o644)
        try:
            os.link(draft, path)  # unlike a rename, this never replaces a database someone else just made
        except FileExistsError:
            pass
        except OSError:  # no hard links on this filesystem
            if not path.exists():
                os.replace(draft, path)
    finally:
        for leftover in (draft, f"{draft}-wal", f"{draft}-shm"):
            Path(leftover).unlink(missing_ok=True)


class StateDB:
    """One connection per run. `read_only=True` never creates a database."""

    def __init__(self, workspace: str | Path | None, read_only: bool = False) -> None:
        if workspace is None:
            self.path = None
            self.conn = sqlite3.connect(":memory:", isolation_level=None)
        else:
            self.path = Path(workspace) / DB_NAME
            if read_only:
                if not self.path.is_file():
                    raise FileNotFoundError(f"no {DB_NAME} in {workspace}")
                self.conn = sqlite3.connect(f"file:{self.path.resolve()}?mode=ro", uri=True, isolation_level=None)
            else:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if not self.path.exists():
                    _create(self.path)
                self.conn = sqlite3.connect(self.path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        if not read_only:
            try:
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA synchronous=FULL")
                self.conn.executescript(SCHEMA)
            except sqlite3.OperationalError:  # busy or unwritable: not evidence of an edit
                raise
            except sqlite3.DatabaseError as exc:
                self.conn.close()
                raise IntegrityError(f"{DB_NAME} is not a readable database") from exc

    def close(self) -> None:
        self.conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        if self.conn.in_transaction:
            yield self.conn
            return
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    # kv_artifacts
    def put(self, key: str, value: Any) -> None:
        self.conn.execute("INSERT OR REPLACE INTO kv_artifacts(key, value_json) VALUES (?, ?)",
                          (key, json.dumps(value, sort_keys=True)))

    def get(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value_json FROM kv_artifacts WHERE key = ?", (key,)).fetchone()
        return _decode(row[0], key) if row else default

    def keys(self, prefix: str) -> list[str]:
        rows = self.conn.execute("SELECT key FROM kv_artifacts WHERE key >= ? AND key < ? ORDER BY key",
                                 (prefix, prefix + "\uffff"))
        return [r[0] for r in rows]

    # billing hash chain
    def append_billing(self, payload: dict[str, Any]) -> str:
        with self.transaction():
            row = self.conn.execute(
                "SELECT seq_id, entry_hash_blake3 FROM billing_hash_chain ORDER BY seq_id DESC LIMIT 1").fetchone()
            seq, prev = (row[0] + 1, row[1]) if row else (1, GENESIS_HASH)
            body = canonical_jcs(payload)
            entry = chain_hash(SealTag.BILLING_ENTRY, seq, prev, body)
            self.conn.execute(
                "INSERT INTO billing_hash_chain VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (seq, *billing_columns(payload), body, prev, entry))
        return entry

    def billing_rows(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM billing_hash_chain ORDER BY seq_id").fetchall()
        return [{**dict(r), "payload": _decode(r["payload_jcs"], "billing_hash_chain")} for r in rows]

    def billing_entries(self) -> list[HashChainEntry]:
        return [HashChainEntry(r["seq_id"], r["prev_hash_blake3"], int(SealTag.BILLING_ENTRY), r["payload_jcs"],
                               r["entry_hash_blake3"]) for r in self.billing_rows()]

    def billing_head(self) -> tuple[int, str]:
        row = self.conn.execute(
            "SELECT seq_id, entry_hash_blake3 FROM billing_hash_chain ORDER BY seq_id DESC LIMIT 1").fetchone()
        return (row[0], row[1]) if row else (0, GENESIS_HASH)

    def billing_total_usd(self) -> float:
        row = self.conn.execute("SELECT COALESCE(SUM(actual_usd), 0) FROM billing_hash_chain").fetchone()
        return round(float(row[0]), 8)

    def count(self, table: str) -> int:
        if table not in (*SEARCH_TABLES, "kv_artifacts"):
            raise ValueError(f"unknown table {table}")
        return int(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
