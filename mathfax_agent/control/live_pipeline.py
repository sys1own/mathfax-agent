"""The run loop: preflight, gate, approval, Cycle 0 reconnaissance, then metered probe cycles.

State lives only in the workspace ledger, so a run stopped by a crash, a budget checkpoint or an approval
pause continues where it stopped, without buying any completed model call twice.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from mathfax_agent.composition import probe_executor
from mathfax_agent.composition.candidate import Candidate, EngineOutcome
from mathfax_agent.composition.engines import integer
from mathfax_agent.consistency.autoformalization_gate import annotate, run_gate, seal_init_lock
from mathfax_agent.consistency.certificate_admitter import CertificateAdmitter
from mathfax_agent.control import context_compiler as cc
from mathfax_agent.control.deepseek_provider import LazyDeepSeek, load_pricing
from mathfax_agent.control.formalizer import formalise
from mathfax_agent.control.ledger_check import verify_ledger
from mathfax_agent.control.llm_two_stage import ProbeRequest, Provider, ScriptedProvider
from mathfax_agent.control.meta_controller import MAX_UNUSABLE, next_mode, node_exhausted, stall_level
from mathfax_agent.control.preflight_scope import preflight
from mathfax_agent.control.run_store import RunStore
from mathfax_agent.frozen_core.mathir_compiler import CompiledProblem, compile_problem
from mathfax_agent.governance import primal_dual_engine as search
from mathfax_agent.governance.budget_governor import (
    ROLE_CERTIFY,
    ROLE_SEARCH,
    BudgetGovernor,
    usage_totals,
)
from mathfax_agent.governance.feedback_transducer import AdmissionSummary, transduce
from mathfax_agent.governance.mome_archive import Archive
from mathfax_agent.governance.progress_functional import ProgressInputs, entailed, score
from mathfax_agent.governance.refutation_ledger import move_key, rung0
from mathfax_agent.sandbox.toolchain import check_overrides
from mathfax_agent.schemas.certificates import (
    AutoformalizationAudit,
    BaseModelWitnessCert,
    Certificate,
    PartialObstructionLemma,
)
from mathfax_agent.schemas.control_contracts import (
    CrossTrackCut,
    EpochSnapshot,
    LocalProbeProposal,
    MetaControllerState,
    ProgressReceipt,
)
from mathfax_agent.schemas.errors import BudgetExhausted, IntegrityError, MathfaxError, ProviderError, SpecError
from mathfax_agent.schemas.exit_codes import VERDICT_EXIT
from mathfax_agent.schemas.lean_spec import InitLock, LeanTargetSpec
from mathfax_agent.schemas.mathir import MathProblemSpec
from mathfax_agent.storage.frozen_lock import verify_lock
from mathfax_agent.storage.manifest import MANIFEST_NAME, claims_evidence, unseal
from mathfax_agent.storage.sealing import SealTag, canonical_jcs, seal_jcs
from mathfax_agent.storage.state_db import DB_NAME, StateDB

MAX_CYCLES = 12
MAX_SYNTAX_REPAIRS = 2
DUAL_ACTIONS = ("OBSTRUCTION_CONJECTURE_PROBE", "EXHAUSTIVE_INFEASIBILITY_CERT")
TERMINAL = {"CERTIFIED_MODEL_FOUND", "DEFINITIVE_INFEASIBILITY_CERTIFIED", "STALLED_CIRCUIT_BREAKER"}
Event = Callable[[dict[str, Any]], None]
Control = Callable[[], str | None]  # "PAUSE" or "STOP" once the operator has asked for it
_STOPPED = {"PAUSE": ("OPERATOR_PAUSED", "paused"), "STOP": ("OPERATOR_STOPPED", "stopped")}


@dataclass
class RunResult:
    verdict: str
    reason_code: str
    message: str
    workspace: str
    cycles: int = 0
    settled_usd: float = 0.0
    certificates: list[Certificate] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return int(VERDICT_EXIT[self.verdict])


@dataclass(frozen=True)
class RunOptions:
    budget_usd: float = 0.0
    provider: str = "deepseek"
    pricing_path: str | None = None
    max_cycles: int = MAX_CYCLES
    task_mode: str = ""  # overrides the specification's task mode when set
    paradigm_hint: str = ""  # a small preference among strategies of the chosen track
    carrier_hint: str = ""  # told to the formaliser of a plain-language request
    recon_max_n: int = 0  # largest finite carrier swept in cycle 0 (0 keeps the default)


ProviderFactory = Callable[[BudgetGovernor, RunOptions, Event], Provider]


def make_provider(budget: BudgetGovernor, options: RunOptions, emit: Event) -> Provider:
    if options.provider == "scripted":
        return ScriptedProvider(budget, load_pricing(options.pricing_path))
    return LazyDeepSeek(budget, options.pricing_path, progress=lambda m: emit({"type": "provider", "message": m}))


# ---------------------------------------------------------------------------------------------- proposal decoding
def decode_proposal(raw: str) -> tuple[LocalProbeProposal | None, str]:
    """Tiers 1-3 of the decoding ladder: strict JSON, extracted object, then unknown keys and nulls removed."""
    text = raw.strip()
    match = re.search(r"\{.*\}", text, re.S)
    for candidate in (text, match.group(0) if match else ""):
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        data = {k: v for k, v in data.items() if k in LocalProbeProposal.model_fields and v is not None}
        for key in ("candidate_witness", "smt_instantiations"):
            if isinstance(data.get(key), dict):
                data[key] = {str(k): v if isinstance(v, str) else json.dumps(v, separators=(",", ":"))
                             for k, v in data[key].items()}
        if isinstance(data.get("falsifiable_prediction"), str):
            data["falsifiable_prediction"] = data["falsifiable_prediction"][:240]
        try:
            return LocalProbeProposal.model_validate(data), ""
        except ValidationError as exc:
            errors = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:4])
            return None, errors
    return None, "the answer is not a JSON object"


# ------------------------------------------------------------------------------------------------------- the loop
class Pipeline:
    def __init__(self, store: RunStore, spec: MathProblemSpec, target: LeanTargetSpec, lock_digest: str,
                 spec_seal: str, budget: BudgetGovernor, provider: Provider, emit: Event, options: RunOptions,
                 control: Control | None = None) -> None:
        self.store, self.spec, self.target, self.digest = store, spec, target, lock_digest
        self.cp: CompiledProblem = compile_problem(spec)
        self.admitter = CertificateAdmitter(self.cp, target, spec_seal, lock_digest)
        self.budget, self.provider, self.emit, self.options = budget, provider, emit, options
        self.control = control or (lambda: None)
        self.closing = False  # set once the search budget is spent: one cycle from the protected reserve
        self.table = search.strategies(self.cp)
        self.parametric = spec.task_mode == "PARAMETRIC_FAMILY_SYNTHESIS"
        with store.db.transaction():
            existing = store.nodes()
            for strategy in self.table:
                if strategy.node_id not in existing:
                    store.save_node(search.new_node(strategy))

    # ------------------------------------------------------------------ derived knowledge
    def knowledge(self, certs: list[Certificate]) -> probe_executor.Knowledge:
        known = probe_executor.Knowledge()
        for cert in certs:
            pred = cert.evidence.get("predicate", {})
            if pred.get("kind") == "residue":
                known.facts.append(integer.Fact(pred["var"], int(pred["p"]), bool(pred["zero"])))
            elif pred.get("kind") == "order_excluded":
                known.excluded_orders.append(int(pred["order"]))
            if isinstance(cert, BaseModelWitnessCert) and "order" in cert.witness:
                known.model_orders.append(int(cert.witness["order"]))
        return known

    @staticmethod
    def records(certs: list[Certificate], refuted: list[str]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {"walls": [], "witnesses": [], "refuted": list(refuted), "lemmas": []}
        for cert in certs:
            tier = "T1" if cert.trust_tier.value == "TIER_1_LEAN_KERNEL" else "T2"
            if isinstance(cert, BaseModelWitnessCert):
                shown = canonical_jcs(cert.witness)
                out["witnesses"].append(f"[{tier}] {cert.cert_kind}: {shown[:300]}")
            elif isinstance(cert, PartialObstructionLemma):
                out["walls"].append(f"[{tier}] {cert.statement[:200]}")
                if cert.lean:
                    out["lemmas"].append(f"{cert.cert_id}: {cert.evidence['goal_statement'][:160]}")
            else:
                out["walls"].append(f"[{tier}] {cert.cert_kind}: {cert.statement[:200]}")
        return out

    def terminal_verdict(self, certs: list[Certificate]) -> str | None:
        for cert in certs:
            if isinstance(cert, BaseModelWitnessCert):
                if not self.parametric or cert.cert_kind == "ParameterizedFamilyWitnessCert":
                    return "CERTIFIED_MODEL_FOUND"
            elif not isinstance(cert, PartialObstructionLemma) and cert.scope_binding.covers_full_init_lock:
                if cert.evidence.get("goal") == "dual":
                    return "DEFINITIVE_INFEASIBILITY_CERTIFIED"
        return None

    # ------------------------------------------------------------------ one model exchange
    def _epoch(self, cycle: int, records: dict[str, list[str]], n_cuts: int) -> tuple[str, EpochSnapshot]:
        a = cc.block_a(self.cp, self.target, self.digest)
        epoch = self.store.last_epoch()
        reason = None
        if epoch is None:
            reason = "first probe cycle"
        elif cycle - epoch.rollover_cycle >= cc.ROLLOVER_K:
            reason = f"k={cc.ROLLOVER_K} rollover"
        elif n_cuts > self.store.get("epoch_cuts", 0):
            reason = "new certified cross-track cut"
        if reason:
            rendered = cc.block_b(records)
            lock = cc.prefix_lock(a, rendered)
            digest = seal_jcs(SealTag.EPOCH_SNAPSHOT, [cycle, lock.block_a_blake3, lock.block_b_blake3])
            epoch = EpochSnapshot(epoch_digest_blake3=digest, rollover_cycle=cycle, block_a_blake3=lock.block_a_blake3,
                                  block_b_rendered=rendered, rollover_reason=reason)
            with self.store.db.transaction():
                self.store.save_epoch(epoch)
                self.store.put("epoch_cuts", n_cuts)
                self.store.put("epoch_records", records)
        return a, epoch

    def _ask(self, request: ProbeRequest) -> tuple[LocalProbeProposal | None, str, int]:
        try:
            response = self.provider.propose(request)
        except ProviderError as exc:
            if exc.code not in ("PROVIDER_TRUNCATED", "PROVIDER_EMPTY_OUTPUT"):
                raise
            return None, str(exc), 0
        raw = response.raw_proposal
        proposal, error = decode_proposal(raw)
        repairs = 0
        while proposal is None and repairs < MAX_SYNTAX_REPAIRS:
            repairs += 1
            try:
                raw = self.provider.repair(request, raw, error, attempt=repairs).raw_proposal
            except ProviderError as exc:
                if exc.code not in ("PROVIDER_TRUNCATED", "PROVIDER_EMPTY_OUTPUT"):
                    raise
                error = str(exc)
                continue
            proposal, error = decode_proposal(raw)
        return proposal, error, repairs

    # ------------------------------------------------------------------ one cycle
    def step(self, cycle: int) -> tuple[str, str] | None:
        """Run and commit one cycle. Returns (verdict, reason) when the run is over."""
        store = self.store
        history = store.cycles()
        meta = history[-1][1] if history else MetaControllerState()
        diagnosis = history[-1][2] if history else None
        certs = store.certificates()
        known = self.knowledge(certs)
        nodes = store.nodes()
        archive = Archive(store.archive_cells())
        tried: list[str] = store.get("rung0_tried", [])
        refuted: list[str] = store.get("refuted", [])
        meps: list[dict] = store.get("meps", [])
        predicates = [c.evidence["predicate"] for c in certs if c.evidence.get("predicate")]

        lifted = any(c.cert_kind == "ParameterizedFamilyWitnessCert" for c in certs)
        unlifted = (self.parametric and bool(known.model_orders) and not lifted
                    and nodes.get("P.family") is not None and nodes["P.family"].status == "OPEN")
        mode = next_mode(meta, cycle=cycle, unlifted_models=unlifted, pending_certificate=False)
        meta = meta.model_copy(update={"cycle_index": cycle, "active_mode": mode,
                                       "closing_reserve_active": self.closing
                                       or (cycle > 0 and self.budget.available_usd() <= 0)})
        rng = search.cycle_rng(self.digest, cycle)
        strategy, proposal, key, repairs, rung_hit, unusable = None, None, None, 0, False, False

        if cycle == 0:
            self.emit({"type": "cycle_started", "cycle": cycle, "mode": mode, "node": "recon"})
            self.emit(_phase("RECON", "RECON", "Running Cycle-0 deterministic reconnaissance "
                             "(SAT / SMT / SOS / modular)"))
            execution = probe_executor.recon(self.cp, known, self.options.recon_max_n)
        else:
            recommended = diagnosis.recommended_next_actions if diagnosis else ()
            strategy = search.select_node(nodes, self.table, meta, archive, rng, recommended,
                                          preferred=self.options.paradigm_hint)
            if strategy is None:
                return "INCONCLUSIVE_OPEN_BOUNDARY", "ALL_STRATEGIES_EXHAUSTED"
            if mode in ("MODE_PRIMAL_SYNTHESIS", "MODE_DUAL_OBSTRUCTION"):  # name the track actually drawn
                mode = "MODE_PRIMAL_SYNTHESIS" if strategy.track == "PRIMAL" else "MODE_DUAL_OBSTRUCTION"
                meta = meta.model_copy(update={"active_mode": mode})
            node = nodes[strategy.node_id]
            focus = {"node_id": strategy.node_id, "track": strategy.track, "engine": strategy.engine,
                     "actions": list(strategy.actions), "paradigm": strategy.paradigm,
                     "probe_attempts": node.probe_attempts, "problem_class": self.cp.problem_class.value,
                     "symbols": [s.name for s in self.cp.spec.symbols]}
            records = self.records(certs, refuted)
            a, epoch = self._epoch(cycle, records, len(store.cuts()))
            seen = store.get("epoch_records", {})
            fresh = [r for k, items in sorted(records.items()) for r in items if r not in seen.get(k, [])]
            block_c = cc.block_c(
                cycle=cycle, mode=mode, focus=focus, new_records=fresh, meps=meps,
                diagnosis=diagnosis.block_c_rendered_text if diagnosis else "",
                p_impossible=search.p_impossible(meta.log_odds_imp))
            request = ProbeRequest(
                system_a=a + "\n\n" + epoch.block_b_rendered, block_c=block_c, system_b=cc.stage_b_system(),
                stage_b_suffix=cc.stage_b_suffix(focus), cycle=cycle, focus=focus,
                role=ROLE_CERTIFY if self.closing else ROLE_SEARCH)
            store.put(f"prefix:{cycle:04d}", cc.prefix_lock(a, epoch.block_b_rendered).model_dump())
            self.emit({"type": "cycle_started", "cycle": cycle, "mode": mode, "node": strategy.node_id})
            self.emit(_phase("PROPOSE", "PROPOSING",
                             f"Cycle {cycle} · asking for a {strategy.track.lower()} proposal ({strategy.node_id})"))
            proposal, error, repairs = self._ask(request)
            if proposal is None:
                unusable = True
                execution = probe_executor.Execution((EngineOutcome(
                    "UNKNOWN", strategy.engine, detail=f"no usable proposal after {repairs} repairs: {error}"[:400]),))
            else:
                proposal = proposal.model_copy(update={"target_node_id": strategy.node_id, "track": strategy.track})
                reason = rung0(proposal, set(tried), predicates)
                if reason:
                    rung_hit = True
                    execution = probe_executor.Execution((EngineOutcome(
                        "REJECTED", strategy.engine, detail=f"rung-0 pre-filter: {reason}"),))
                else:
                    key = move_key(proposal)
                    self.emit(_phase("SOLVE", "SOLVING", f"Cycle {cycle} · running exact engines on the proposal"))
                    execution = probe_executor.execute(self.cp, proposal, known)
        return self._absorb(cycle, meta, strategy, proposal, execution, certs, known, nodes, archive, predicates,
                            tried + ([key] if key else []), refuted, meps, repairs, rung_hit, unusable)

    def _identity(self, cand: Candidate) -> str:
        if cand.isomorphism_hash:
            return f"{cand.cert_kind}:{cand.isomorphism_hash}"
        return f"{cand.cert_kind}:{canonical_jcs(cand.predicate)}:{canonical_jcs(cand.scope)}"

    def _dual_node(self, strategy: search.Strategy | None) -> str:
        if strategy and strategy.track == "DUAL":
            return strategy.node_id
        return next((s.node_id for s in self.table if s.track == "DUAL"), self.table[0].node_id)

    def _absorb(self, cycle, meta, strategy, proposal, execution, certs, known, nodes, archive, predicates, tried,
                refuted, meps, repairs, rung_hit, unusable) -> tuple[str, str] | None:
        """Admit candidates, update cuts, beliefs, progress and nodes, commit, and test for termination."""
        store = self.store
        candidates = sum(len(o.candidates) for o in execution.outcomes)
        if candidates:
            self.emit(_phase("VERIFY", "LEAN VERIFICATION",
                             f"Cycle {cycle} · checking {candidates} candidate(s) with the exact checkers and Lean"))
        seen_keys: list[str] = store.get("cert_keys", [])
        seen_hashes = frozenset(c.canonical_isomorphism_hash for c in certs if isinstance(c, BaseModelWitnessCert))
        admissions: list[AdmissionSummary] = []
        new_certs: list[Certificate] = []
        for outcome in execution.outcomes:
            for cand in outcome.candidates:
                identity = self._identity(cand)
                if identity in seen_keys:
                    continue
                adm = self.admitter.admit(cand, seen_hashes)
                cert = adm.certificate
                seen_keys.append(identity)
                admissions.append(AdmissionSummary(
                    admitted=adm.admitted, cert_kind=cand.cert_kind, goal=cand.goal, describes=cand.describes[:160],
                    reason=adm.reason if not adm.admitted else "", lean_errors=adm.lean_errors[:2],
                    certificate_blake3=cert.blake3_commitment if cert else None,
                    trust_tier=cert.trust_tier.value if cert else "TIER_3_UNVERIFIED_HEURISTIC",
                    global_scope=cand.scope.covers_full_init_lock))
                if cert:
                    new_certs.append(cert)
                    self.emit({"type": "certificate", "cycle": cycle, "kind": cert.cert_kind,
                               "tier": cert.trust_tier.value, "id": cert.cert_id})

        # cuts and obstruction credit
        cuts: list[CrossTrackCut] = []
        facts = list(known.facts)
        credited = sum(1 for c in certs if isinstance(c, PartialObstructionLemma))
        history = store.cycles()
        cumulative_obs = history[-1][0].cumulative_obs_credit if history else 0.0
        obs_total, obs_checked, zero_reason = 0.0, False, None
        bound_gain = 0.0
        known_predicates = list(predicates)
        for cert in new_certs:
            pred = cert.evidence.get("predicate", {})
            if isinstance(cert, PartialObstructionLemma):
                ratio = 1.15
                if pred.get("kind") == "residue":
                    before = integer.ordered_size(self.cp, integer.search_space(self.cp, facts))
                    facts.append(integer.Fact(pred["var"], int(pred["p"]), bool(pred["zero"])))
                    after = integer.ordered_size(self.cp, integer.search_space(self.cp, facts))
                    ratio = max(1.0, before / max(1, after))
                    bound_gain = max(bound_gain, 1 - after / max(1, before))
                known_as = entailed(known_predicates, pred)
                credit = score(ProgressInputs(
                    cycle_index=cycle, obstruction_compression=ratio, obstruction_is_new_hash=True,
                    obstruction_entailed=known_as, obstructions_credited=credited,
                    cumulative_obs=cumulative_obs + obs_total))
                obs_total += credit.delta_obs
                obs_checked |= known_as is not None
                zero_reason = credit.zero_credit_reason or zero_reason
                credited += credit.delta_obs > 0
                known_predicates.append(pred)
                cuts.append(CrossTrackCut(
                    cut_id=f"cut-{cert.blake3_commitment[:16]}", direction="DUAL_TO_PRIMAL_OBSTRUCTION",
                    source_node_id=self._dual_node(strategy), source_cert_blake3=cert.blake3_commitment,
                    source_cert_tag=int(cert.TAG), trust_tier=cert.trust_tier.value,
                    canonical_predicate_jcs=canonical_jcs(pred), lean_statement=cert.evidence.get("goal_statement"),
                    estimated_compression_ratio=round(ratio, 4)))
            elif isinstance(cert, BaseModelWitnessCert):
                cuts.append(CrossTrackCut(
                    cut_id=f"cut-{cert.blake3_commitment[:16]}", direction="PRIMAL_TO_DUAL_COUNTERMODEL",
                    source_node_id=next((s.node_id for s in self.table if s.track == "PRIMAL"), "P.model"),
                    source_cert_blake3=cert.blake3_commitment, source_cert_tag=int(cert.TAG),
                    trust_tier=cert.trust_tier.value,
                    canonical_predicate_jcs=canonical_jcs({"kind": "model_exists", "order": cert.witness.get("order"),
                                                           "witness_kind": _witness_kind(cert)}),
                    estimated_compression_ratio=1.0))

        all_certs = certs + new_certs
        verdict = self.terminal_verdict(all_certs)
        orders = [int(c.witness["order"]) for c in new_certs
                  if isinstance(c, BaseModelWitnessCert) and "order" in c.witness]
        witnessed = any(isinstance(c, BaseModelWitnessCert) for c in new_certs)
        status = [o.status for o in execution.outcomes]
        friction = unusable or (not new_certs and any(s in ("UNKNOWN", "ROUNDING_FAILED") for s in status))

        # beliefs
        events = []
        if cycle == 0 and orders:
            events.append("recon_small_models")
        elif witnessed:
            events.append("primal_progress")
        excluded = set(known.excluded_orders) | {
            int(c.evidence["predicate"]["order"]) for c in new_certs
            if c.evidence.get("predicate", {}).get("kind") == "order_excluded"}
        if cycle == 0 and not orders and excluded >= {2, 3, 4}:
            events.append("all_small_orders_unsat")
        if execution.falsified_conjecture:
            events.append("countermodel_cut")
            refuted = [*refuted, execution.falsified_conjecture]
        dual_move = proposal is not None and proposal.action_type in DUAL_ACTIONS
        if strategy and strategy.track == "PRIMAL" and not dual_move and not new_certs and not friction \
                and not rung_hit:
            events.append("primal_rejection")
        meta = search.shift(meta, *events)

        # progress
        previous_n = max(known.model_orders, default=0)
        base = score(ProgressInputs(
            cycle_index=cycle, residual_before=1.0, residual_after=0.0 if verdict else (0.5 if witnessed else 1.0),
            finite_n_before=previous_n, finite_n_after=max([previous_n, *orders]), bound_improvement=bound_gain,
            terminal_certificate=bool(verdict)))
        receipt = ProgressReceipt(
            **{**base.model_dump(), "delta_obs": round(obs_total, 6),
               "delta_total": round(base.delta_total + obs_total, 6), "non_entailment_checked": obs_checked,
               "cumulative_obs_credit": round(min(0.45, cumulative_obs + obs_total), 6),
               "zero_credit_reason": zero_reason if not obs_total else None})
        if strategy:
            if not unusable and not rung_hit:
                meta = search.reward(meta, strategy.track, receipt.delta_total)
            node = nodes[strategy.node_id]
            attempts = 0 if receipt.delta_total > 0 else node.probe_attempts + 1
            r = min(1.0, receipt.delta_total / 0.08)
            q = (node.q_value * node.visits + r) / (node.visits + 1)
            state = "CERTIFIED" if verdict else ("EXHAUSTED" if node_exhausted(attempts) else "OPEN")
            nodes[strategy.node_id] = node.model_copy(update={
                "visits": node.visits + 1, "probe_attempts": attempts, "q_value": round(q, 6), "status": state,
                "certified_finite_n": max([node.certified_finite_n, *orders])})
            archive.add(node.node_id, node.behavior_descriptor,
                        (round(receipt.delta_total, 6), -strategy.cost, -float(node.ast_complexity)))
            if not new_certs:
                detail = execution.outcomes[0].detail if execution.outcomes else "nothing was certified"
                move = canonical_jcs(proposal.model_dump(mode="json", include={
                    "action_type", "symbolic_family_expr", "conjectured_obstruction",
                    "ansatz_monomial_basis_or_multiplier", "finite_domain_bounds"}, exclude_none=True)) \
                    if proposal else "unparsable proposal"
                meps = [*meps, {"paradigm": strategy.paradigm, "engine": strategy.engine,
                                "symbols": [s.name for s in self.cp.spec.symbols],
                                "problem_class": self.cp.problem_class.value,
                                "text": f"{move[:220]} -> {detail[:160]}"}][-40:]

        dups = meta.rung0_consec_dups + 1 if rung_hit else 0
        unusable_run = store.get("unusable_run", 0) + 1 if unusable else 0
        meta = meta.model_copy(update={
            "rung0_consec_dups": dups, "rolling_8_progress": (*meta.rolling_8_progress, receipt.delta_total)[-8:],
            "cycles_since_epoch_rollover": cycle - (store.last_epoch().rollover_cycle if store.last_epoch() else 0),
            "lyapunov_counters": (meta.lyapunov_counters[0], min(2, repairs), meta.lyapunov_counters[2])})
        if stall_level(meta) == "PIVOT" and strategy:
            node = nodes[strategy.node_id]
            nodes[strategy.node_id] = node.model_copy(update={"q_value": round(node.q_value - 1.0, 6)})

        outcome = max(execution.outcomes, key=lambda o: (bool(o.candidates), bool(o.detail)))
        packet = transduce(cycle, outcome, admissions, execution.falsified_conjecture)

        with store.db.transaction():
            for node in nodes.values():
                store.save_node(node)
            for cert in new_certs:
                store.save_certificate(cert, cycle)
                if isinstance(cert, PartialObstructionLemma):
                    store.save_lemma(cert, cycle, cert.evidence.get("goal_statement", cert.statement))
            for cut in cuts:
                store.save_cut(cut, cycle)
            store.save_archive(archive)
            store.save_cycle(receipt, meta, packet)
            store.put("rung0_tried", tried)
            store.put("cert_keys", seen_keys)
            store.put("refuted", refuted)
            store.put("meps", meps)
            store.put("unusable_run", unusable_run)
        self.emit({"type": "cycle_completed", "cycle": cycle, "delta_p": receipt.delta_total,
                   "diagnosis": packet.causal_scope, "certificates": len(all_certs),
                   "spent_usd": self.budget.spent_usd, "mode": meta.active_mode,
                   "p_impossible": round(search.p_impossible(meta.log_odds_imp), 6)})

        if verdict:
            return verdict, verdict
        if unusable_run >= MAX_UNUSABLE:
            return "STALLED_CIRCUIT_BREAKER", "UNUSABLE_PROPOSALS"
        if stall_level(meta) == "CLOSE":
            return "INCONCLUSIVE_OPEN_BOUNDARY", "OPEN_BOUNDARY_STALL"
        return None

    @staticmethod
    def _interrupted(signal: str, cycle: int) -> tuple[str, str, str]:
        reason, word = _STOPPED[signal]
        return ("INCONCLUSIVE_OPEN_BOUNDARY", reason,
                f"{word} by the operator before cycle {cycle} was committed; resume continues from the last checkpoint")

    def run(self) -> tuple[str, str, str]:
        """Search until a verdict or a stop. When the search budget can no longer pay for a probe, one closing
        cycle is paid from the protected reserve (`ROLE_CERTIFY`) and the run then checkpoints."""
        while True:
            done = self.store.cycles()
            cycle = done[-1][0].cycle_index + 1 if done else 0
            verdict = self.terminal_verdict(self.store.certificates())
            if verdict:
                return verdict, verdict, "certified"
            if cycle > self.options.max_cycles:
                return ("INCONCLUSIVE_OPEN_BOUNDARY", "CYCLE_LIMIT",
                        f"no terminal certificate within {self.options.max_cycles} probe cycles")
            signal = self.control()
            if signal:
                return self._interrupted(signal, cycle)
            try:
                finished = self.step(cycle)
            except BudgetExhausted as exc:
                if not self.closing and self.budget.available_usd(ROLE_CERTIFY) > self.budget.available_usd():
                    self.closing = True
                    self.emit({"type": "closing_reserve", "cycle": cycle,
                               "available_usd": round(self.budget.available_usd(ROLE_CERTIFY), 6)})
                    continue
                return "BUDGET_EXHAUSTED_CHECKPOINTED", "BUDGET_EXHAUSTED_CHECKPOINTED", str(exc)
            except ProviderError as exc:
                if exc.code != "PROVIDER_CANCELLED":
                    raise
                return self._interrupted("STOP", cycle)
            if finished:
                return finished[0], finished[1], "certified" if finished[0] in TERMINAL else "open boundary"
            if self.closing:
                return ("BUDGET_EXHAUSTED_CHECKPOINTED", "BUDGET_EXHAUSTED_CHECKPOINTED",
                        "the search budget is spent; the protected closing reserve paid for one final cycle")


# ------------------------------------------------------------------------------------------------------ entrypoints
def _phase(stage: str, label: str, text: str) -> dict[str, str]:
    """An announcement, made before a step that can take long. It reports; it decides nothing."""
    return {"type": "phase", "stage": stage, "phase": label, "text": text}


def _witness_kind(cert: BaseModelWitnessCert) -> str:
    """What the certified object is, so that no surface has to guess it from a missing order."""
    if cert.cert_kind == "ExactAlgebraicWitnessCert":
        values = cert.witness.get("assignment", {}).values()
        return "integer_point" if all(str(v).lstrip("-").isdigit() for v in values) else "rational_point"
    return {"ParameterizedFamilyWitnessCert": "infinite_family", "FiniteStructureWitnessCert": "finite_model",
            "IntervalKrawczykWitnessCert": "root_enclosure"}.get(cert.cert_kind, "construction")


def _result(db: StateDB, workspace: str | Path, verdict: str, reason: str, message: str) -> RunResult:
    store = RunStore(db)
    cycles = store.cycles()
    result = RunResult(verdict, reason, message, str(workspace), cycles[-1][0].cycle_index if cycles else 0,
                       db.billing_total_usd(), store.certificates())
    db.put("verdict", {"verdict": verdict, "reason_code": reason, "message": message})
    return result


def start_run(source: str, workspace: str | Path, options: RunOptions, approve: bool = False,
              on_event: Event | None = None, provider_factory: ProviderFactory = make_provider,
              control: Control | None = None, allow_file: bool = True) -> RunResult:
    """Refusals raised by preflight happen before the workspace is created."""
    emit = on_event or (lambda _e: None)
    pre = preflight(source, allow_file)
    check_overrides()
    again = (Path(workspace) / DB_NAME).is_file()
    if again and not _reusable(workspace):
        raise SpecError(f"{workspace} already holds a run; use `mathfax resume`")
    db = StateDB(workspace)
    try:
        store = RunStore(db)
        if again:
            unseal(workspace, db)
            db.put("start_error", None)
        db.put("config", asdict(options))
        revised = False
        if pre.spec is None:
            budget = BudgetGovernor(db, options.budget_usd)
            try:
                emit(_phase("PLANNER", "PLANNING WITH FLASH", "Formalising the request"))
                draft = formalise(provider_factory(budget, options, emit), pre.directive, options.carrier_hint,
                                  options.task_mode)
            except BudgetExhausted as exc:
                return _result(db, workspace, "BUDGET_EXHAUSTED_CHECKPOINTED", "BUDGET_EXHAUSTED_CHECKPOINTED",
                               str(exc))
            db.put("clarifications", draft.questions)
            report, revised = draft.report, bool(draft.revisions)
        else:
            spec = pre.spec
            if options.task_mode:
                spec = MathProblemSpec.model_validate({**spec.model_dump(mode="json"), "task_mode": options.task_mode})
            emit(_phase("AUDIT", "AUTOFORMALIZATION AUDIT", "Auditing the formal statement (Lean elaboration "
                        "and probes)"))
            report = run_gate(spec)
        store.put("spec", report.spec.model_dump(mode="json"))
        store.put("target", report.target.model_dump(mode="json"))
        store.put("audit", report.audit.model_dump(mode="json"))
        emit({"type": "autoformalization_audit", "passed": report.passed,
              "findings": [f.model_dump() for f in report.audit.findings]})
        if not report.passed:
            why = "; ".join(f"{f.code}: {f.detail}" for f in report.rejections)
            return _result(db, workspace, "INCONCLUSIVE_OPEN_BOUNDARY", "AUTOFORMALIZATION_REJECTED", why[:900])
        if not approve or revised:  # a rewritten specification was not what anyone approved in advance
            return _result(db, workspace, "PAUSED_AWAITING_SPEC_APPROVAL", "PAUSED_AWAITING_SPEC_APPROVAL",
                           ("the first draft failed the gate and the model rewrote it; " if revised else "")
                           + "review the formal specification, then run `mathfax resume --approve-spec`")
        return _locked_run(db, workspace, options, emit, provider_factory, approve, control)
    except MathfaxError as exc:
        if db.get("init_lock") is None:  # it failed before anything was locked: say so, not "still running"
            db.put("start_error", {"code": exc.reason_code, "message": str(exc)[:900]})
        raise
    finally:
        db.close()


def _reusable(workspace: str | Path) -> bool:
    """A run that stopped before anything was locked or published (say, on a missing API key) may start over.

    Its billing chain stays, so what was already spent still counts against the cap.
    """
    db = StateDB(workspace, read_only=True)
    try:
        published = (Path(workspace) / MANIFEST_NAME).is_file() or claims_evidence(db)
        return not published and db.get("init_lock") is None and not db.keys("cert:")
    finally:
        db.close()


def resume_run(workspace: str | Path, approve: bool = False, budget_usd: float | None = None,
               max_cycles: int | None = None, on_event: Event | None = None,
               provider_factory: ProviderFactory = make_provider, control: Control | None = None) -> RunResult:
    emit = on_event or (lambda _e: None)
    if not (Path(workspace) / DB_NAME).is_file():
        raise SpecError(f"no run to resume in {workspace}")
    db = StateDB(workspace)
    try:
        config = db.get("config")
        if db.get("audit") is None:
            raise SpecError("the run stopped before a specification was formalised; start it again")
        check_overrides()
        previous = db.get("verdict") or {}
        verify_ledger(RunStore(db), workspace)  # never extend, or re-seal, a ledger that was edited
        unseal(workspace, db)
        if budget_usd is not None:
            config["budget_usd"] = budget_usd
        if max_cycles is not None:
            config["max_cycles"] = max_cycles
        db.put("config", config)
        options = RunOptions(**{f.name: config[f.name] for f in fields(RunOptions) if f.name in config})
        if not db.get("audit")["passed"]:
            return _result(db, workspace, "INCONCLUSIVE_OPEN_BOUNDARY", "AUTOFORMALIZATION_REJECTED",
                           previous.get("message", "rejected"))
        if previous.get("verdict") in TERMINAL or previous.get("reason_code") in (
                "OPEN_BOUNDARY_STALL", "ALL_STRATEGIES_EXHAUSTED"):
            return _result(db, workspace, previous["verdict"], previous["reason_code"], previous["message"])
        if db.get("init_lock") is None and not approve:
            return _result(db, workspace, "PAUSED_AWAITING_SPEC_APPROVAL", "PAUSED_AWAITING_SPEC_APPROVAL",
                           "approval is still required: `mathfax resume --approve-spec`")
        return _locked_run(db, workspace, options, emit, provider_factory, approve, control)
    finally:
        db.close()


def _locked_run(db: StateDB, workspace: str | Path, options: RunOptions, emit: Event,
                provider_factory: ProviderFactory, approve: bool, control: Control | None = None) -> RunResult:
    store = RunStore(db)
    spec = MathProblemSpec.model_validate(db.get("spec"))
    target = LeanTargetSpec.model_validate(db.get("target"))
    merkle = verify_lock()
    if db.get("init_lock") is None:
        drafted = AutoformalizationAudit.model_validate(db.get("audit"))
        report = annotate(run_gate(spec), tuple(f for f in drafted.findings if f.stage == "E_SIGNOFF"))
        if report.target_seal != seal_jcs(SealTag.LEAN_TARGET_SPEC, target):
            raise IntegrityError("the stored Lean target differs from the one the specification produces")
        lock, digest = seal_init_lock(report, human_approved=approve)
        with db.transaction():
            db.put("audit", report.audit.model_dump(mode="json"))
            db.put("init_lock", lock.model_dump(mode="json"))
            db.put("init_lock_seal", digest)
            db.put("frozen_core_merkle", merkle)
    lock = InitLock.model_validate(db.get("init_lock"))
    digest = db.get("init_lock_seal")
    if seal_jcs(SealTag.INIT_LOCK, lock) != digest or seal_jcs(SealTag.MATH_PROBLEM_SPEC, spec) != lock.spec_seal:
        raise IntegrityError("the stored specification no longer matches INIT_LOCK")
    if db.get("frozen_core_merkle") != merkle:
        raise IntegrityError("the verification core changed since this run was locked")
    budget = BudgetGovernor(db, options.budget_usd)
    pipeline = Pipeline(store, spec, target, digest, lock.spec_seal, budget,
                        provider_factory(budget, options, emit), emit, options, control)
    emit({"type": "locked", "init_lock": digest})
    verdict, reason, message = pipeline.run()
    # reported before it is recorded: a listener that fails here must not leave a verdict that nothing sealed
    emit({"type": "finished", "verdict": verdict, "exit_code": int(VERDICT_EXIT[verdict]), "usage": usage_totals(db)})
    return _result(db, workspace, verdict, reason, message)
