# VERIFIED_MATHFAX_PRETEST_SPEC.md
**Authoritative Conflict-Resolution & Core Initialization Handoff Specification for `sys1own/mathfax-agent`**

*Generated from isolated `/tmp/mathfax_pretest_20261226T122617Z/` feasibility pre-test on 2026-12-26.*
*Attach alongside `mathfax1.txt` (Part 1 Blueprint) and `mathfax2.txt` (Part 2 Blueprint) when initializing `sys1own/mathfax-agent`. Where any schema, BLAKE3 tag, exit code, Lean version, or TCB rule conflicts between `mathfax1.txt` and `mathfax2.txt`, **Section 2 of this document is authoritative.***

---

## Section 1 — Executive Verdict & Empirical Evidence

**Overall Pre-Test Verdict: `GO` (0 blockers)**

All Layer 0–4 architectural invariants, solver-to-Lean 4.36.0 TCB bridges, anti-gaming traps (`M-AG1..M-AG6`, `C7–C10`), positive/impossibility controls (`M-PC1..M-PC6`), 10-case controller stress suite (`C1–C10`), 10-case `Clarabel.rs` vs. `CSDP 6.2.0` SOS rounding benchmark (`Gate S4`), and 4-task head-to-head ablation (`M1–M4`) passed with zero false certifications.

| Verification Suite | Result | Key Quantitative Evidence |
|---|---|---|
| Rust Verification Runtime (`cargo test --release`) | **7/7 PASS** (0.00 s) | Exact $\mathbb{Q}$ Farkas, Peyrl–Parrilo `LDL^T`, `Clarabel.rs` Putinar SOS, Nullstellensatz, outward-rounded Krawczyk, RFC 8785 UTF-16 JCS + BLAKE3 |
| Python Core + Controller Suite (`pytest -v`) | **24/24 PASS** (10.27 s) | All 12 core cases (`M-AG1..M-AG6`, `M-PC1..M-PC6`), all 10 controller cases (`C1–C10`), DAG, `FROZEN_CORE.lock`, AST isolation |
| Static Linter (`ruff check`) | **0 errors** | Zero `eval()`, `.eval()`, `exec()`, `sympify()`; zero legacy domain tokens |
| **Gate S4** (`Clarabel.rs` vs. `CSDP 6.2.0`, 10 SOS cases) | **PASS — `COMMIT_CLARABEL_RS_APACHE2`** | **Clarabel.rs**: 8/8 exact `LDL^T` certified, **0 false positives**, **0.425 ms** median, `maxRoundingDenomLog2 = 0`. **CSDP 6.2.0**: 8/8 feasible, **7.546 ms** median (**17.8× slower**), and **1 float false positive** (`exit 0` on `S4-10_C9` $x^2-2x+1-10^{-8} < 0$, proving exact `LDL^T` + Duhem–Quine Route B is mandatory). |
| **Gate S6** (Lean 4.36.0 Latency & RSS) | **PASS** | Cold fresh-process `lean` + `#print axioms`: **507.1 ms** (cap: 15,000 ms), peak RSS **481.0 MB** (cap: 2,048 MB). Stdin/warm probe: **370.3 ms** (cap: 2,000 ms). |
| **Stage 1** Offline 100-Seed Ablation (`M1–M4`) | **PASS (5/5 gates)** | Treatment B **100%** (median **3.0 cycles**, **\$0.019/verdict**) vs. Baseline A **38%** (**11.5 cycles**, **0.261×**, **+62 pp**) vs. Fair-Baseline A' **66%** (**9.0 cycles**, **0.333×**, **+34 pp**). Zero false certifications. |
| **Stage 2** Live DeepSeek API Telemetry (`deepseek-flash`) | **PASS** | 10-cycle `k=5` rollover audit: **86.31%** overall KV-cache hit rate (**95.87%** on warm cycles 2–10; `36,864 / 42,710` cached tokens), total spend **\$0.004526** (well within \$2.00 cap). Live models confirmed: `deepseek-flash`, `deepseek-v4-pro`. |

---

## Section 2 — Reconciled Authoritative Contracts (Overrides `mathfax1.txt` / `mathfax2.txt` Where Conflicting)

### 2.1 Collision-Free 1-Byte BLAKE3 Domain Tag Table (`0x01–0x85`)
Part 2 (`mathfax2.txt`) inadvertently reused `0x02` (`PrimalDualNode`) and `0x24`/`0x25` (`CrossTrackCut`), colliding with Part 1 (`LeanTargetSpec`, `DATA_PACK_LOCK`, `ARB_BALL_RECEIPT`). All Layer 3/4 control tags are permanently moved to **`0x80–0x85`**:

| Tag Range | Hex | Canonical Contract | Status |
|---|---|---|---|
| `0x01–0x07` | `0x01` | `MathProblemSpec` (`mathfax.ir.v1`) | Part 1 preserved |
| | `0x02` | `LeanTargetSpec` (raw Lean 4 source) | **Overrides Part 2** |
| | `0x03–0x06` | `VERIFICATION_RECEIPT`, `SOLVER_RESULT`, `PARITY_REPORT`, `CHECKPOINT_STATE` | Shared `-fax` core |
| | `0x07` | `INIT_LOCK` (binds `0x01`, `0x02`, `0x14`) | Part 1 preserved |
| `0x10–0x18` | `0x10–0x13` | `RUN_MANIFEST`, `BILLING_ENTRY`, `PROGRESS_LOG_ENTRY`, `PROBLEM_MAP` | Shared `-fax` core |
| | `0x14` | `AutoformalizationAudit` (5-stage gate report) | Part 1 preserved |
| | `0x15–0x18` | `CYCLE_BRIEF`, `MATH_DOSSIER`, `EXPORT_RESERVED`, `STANDALONE_PROOF_BUNDLE` | Shared `-fax` core |
| `0x24–0x26` | `0x24–0x26` | `DATA_PACK_LOCK`, `ARB_BALL_RECEIPT`, `UNSUPPORTED_MATH_WITNESS` | **Overrides Part 2** |
| `0x27–0x2F` | `0x27–0x2F` | 9 Obstruction Certs (`LeanKernelRefutation` `0x27`, `LratUnsat` `0x28`, `SmtAletheUnsat` `0x29`, `ExactFarkasVipr` `0x2A`, `PositivstellensatzSos` `0x2B`, `NullstellensatzGrobner` `0x2C`, `SuperpositionRefutation` `0x2D`, `IntervalEnclosureRefutation` `0x2E`, `PartialObstructionLemma` `0x2F`) | Part 1 preserved |
| `0x70–0x77` | `0x70–0x74`, `0x77` | 5 Primal Witness Certs (`FiniteStructure` `0x70`, `ExactAlgebraic` `0x71`, `IntervalKrawczyk` `0x72`, `ParameterizedFamily` `0x73`, `LeanConstructive` `0x74`) + `SolverTranslationReceipt` (`0x77`) | Part 1 preserved |
| **`0x80–0x85`** | **`0x80–0x85`** | **Layer 3/4 Control Contracts**: `PrimalDualNode` (`0x80`), `CrossTrackCut` (`0x81`), `BlockABPrefixLock` (`0x82`), `ProgressReceipt` (`0x83`), `EpochSnapshot` (`0x84`), `VerifiedLemmaEntry` (`0x85`) | **Reconciled block** |

*(Sister-repo ranges `0x20–0x23`, `0x30–0x34`, `0x40–0x49`, `0x50–0x56`, `0x60–0x65` remain untouched.)*

### 2.2 Unified Process Exit Codes (`0–7`)
| Code | Enum Name | Verdicts Mapped |
|---|---|---|
| `0` | `CERTIFIED_OK` | `CERTIFIED_MODEL_FOUND`, `PARETO_CONVERGED_CERTIFIED`, `FRONTIER_EXHAUSTED_CERTIFIED` |
| `1` | `RUNTIME_OR_CLI_ERROR` | Unhandled runtime/CLI errors |
| `2` | `DEFINITIVE_INFEASIBILITY_CERTIFIED` | Global certified impossibility (`covers_full_init_lock == True`) |
| `3` | `BUDGET_EXHAUSTED_CHECKPOINTED` | Hard USD cap reached (after 12.5% closing reserve) |
| `4` | `STALLED_CIRCUIT_BREAKER` | Tier-3 stall on non-open-boundary problem |
| `5` | `INCONCLUSIVE_OPEN_BOUNDARY` | Unresolved open boundary / incomplete hierarchy; also `PREFLIGHT_REFUSED` (distinguished via `reason_code` in `run_manifest.json`) |
| `6` | `FATAL_INTEGRITY_HALT` | BLAKE3 tamper, `Phi_pure` axiom smuggling, cross-kernel disagreement |
| `7` | `FATAL_TOOLCHAIN_HALT` | Missing/broken required binary or Lean toolchain |

### 2.3 Unified Lean Version & Strict `bv_decide` TCB Policy
- **Pinned Toolchain:** `leanprover/lean4:v4.36.0` (overrides Part 2's `Lean v4.29+` placeholder in `Block A`).
- **Strict 3-Tier TCB Rule (Overrides Part 2's `C6`/`M4` prose):**
  - `TIER_1_LEAN_KERNEL`: Strictly `axioms_used ⊆ {propext, Classical.choice, Quot.sound}`, zero `sorryAx`, zero `unsafe`/`partial` proofs, zero `native_decide`, zero `debug.skipKernelTC`, and zero `bv_decide` compiled-reflection (`._native.*` / `Lean.ofReduceBool` / `Lean.trustCompiler`) axioms.
  - `TIER_2_INDEPENDENT_PROOF_CHECKER`: Includes `bv_decide` compiled reflection, `cake_lpr` / independent LRAT checker, CakeML/HOL4 VIPR, pure-Rust exact $\mathbb{Q}$ Farkas/polynomial verifier, `Carcara`, `Ethos`, and Arb ball receipts (`0x25`). Must NEVER be labeled `TIER_1_LEAN_KERNEL`.
  - `TIER_3_UNVERIFIED_HEURISTIC`: Unchecked solver sat/unsat, float SDP/LP/Newton outputs, LLM prose. Prohibited from certifying existence or impossibility.

### 2.4 Unified Part 1 ↔ Part 2 Interface & SQLite WAL Schema
- `CrossTrackCut.source_cert_blake3` binds strictly to Part 1's `0x2F` (`PartialObstructionLemma`) for Dual-to-Primal cuts and `0x70–0x74` (`BaseModelWitnessCert`) for Primal-to-Dual countermodels.
- Both adversarial SDP polynomials (`M-AG3` $(x^2-1)^2 - 10^{-7}$ and `C9` $x^2 - 2x + 1 - 10^{-8}$) are mandatory offline regression tests verifying exact rational `LDL^T` rejection $\to$ Duhem–Quine Route B.
- All 7 SQLite WAL tables (`primal_dual_nodes`, `cross_track_cuts`, `mome_cvt_cells`, `verified_lemma_pool`, `progress_ledger`, `epoch_snapshots`, `billing_hash_chain`) plus `kv_artifacts` run with `PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;`.

---

## Section 3 — Verified Sister-Repo Transfer Matrix (`artifax` / `biofax` / `metafax` → `mathfax-agent`)

Audited `HEAD` commits:
- `artifax-agent`: `c31a1933faab0272b8d1e985e9a5d1289137fb37`
- `biofax-agent`: `64bd5a47a638324acaa7c8491dbfde014e176230`
- `metafax-agent`: `bbda7b29cb413ee5d0c583b110906e251a298220`

| Layer | Source (`repo:file:lines`) | Decision | Rationale & Adaptation |
|---|---|---|---|
| **L0** | `metafax-agent:metafax_agent/storage/sealing.py:1-68` | **Adapt** | Keep RFC 8785 UTF-16 JCS; extend `DomainTag` with `0x27–0x2F`, `0x70–0x77`, `0x80–0x85`. |
| **L0** | `metafax-agent:metafax_agent/storage/{state_db.py,manifest.py,hash_chain.py}` | **Adapt** | Carry over WAL + billing hash chain; add the 7 Layer 3/4 search tables. |
| **L0** | `metafax-agent:metafax_agent/hypo_verify/_native/src/his.rs:1-51` | **Reuse** | Exact UTF-16 JCS + BLAKE3 sealing verified bit-identical to Python `sealing.py`. |
| **L0** | `metafax-agent:metafax_agent/schemas/exit_codes.py:1-41` | **Adapt** | Re-map code `5` to `INCONCLUSIVE_OPEN_BOUNDARY` (with `PREFLIGHT_REFUSED` reason code). |
| **L1** | `metafax-agent:metafax_agent/sandbox/{runner.py:1-54,limits.py:1-54}` | **Reuse** | Process-group `start_new_session=True` + `os.killpg(SIGKILL)` + `RLIMIT_CPU/AS/NOFILE` + scrubbed env. |
| **L1** | `metafax-agent:metafax_agent/sandbox/scip_worker.py:37-43` | **Reuse** | **Must use `metafax-agent`'s SCIP 10 API** (`m.generateIIS()`, `iis.getSubscip().getConss()`, `iis.isSubscipIrreducible()`), NOT `biofax-agent:scip_worker.py:81-83` (`m.getIIS()` / `iis.getConss()`, which breaks on SCIP 10). |
| **L1** | `biofax-agent:biofax_agent/sandbox/{z3_worker.py,arb_worker.py}` | **Adapt** | Adapt for `smt_worker.py` (Z3 5.5 + cvc5 1.5) and `flint_arb_worker.py` (`python-flint 0.9.0`). |
| **L2** | `metafax-agent:metafax_agent/hypo_verify/` | **Replace / Build-New** | `mathfax-agent` replaces `hypo_verify/` with a fresh Lean-anchored `frozen_core/` + fresh `FROZEN_CORE.lock` (prototype Merkle: `46d1c2d72231eda02aa9138481e3e9695edecac3d4303ee2c2f99cc343c71cac`), selectively porting exact $\mathbb{Q}$ Farkas, Clarabel.rs SDP, and outward-rounded Krawczyk into `crates/mathfax_core_runtime/`. |
| **L3** | `metafax-agent:metafax_agent/governance/budget_governor.py:1-132` | **Reuse** | Hardened atomic `HOLD`/`RELEASE`/`SETTLE`/`HOLD_RECONCILED_WORST_CASE` + 12.5% Protected Closing Reserve + `usage_totals()`. |
| **L3** | `metafax-agent:metafax_agent/governance/refutation_ledger.py:1-307` | **Adapt** | Generalize MEP ledger into `CrossTrackCut` + Rung-0 pre-filter + Gate-2 Z3 semantic non-entailment. |
| **L4** | `metafax-agent:metafax_agent/control/deepseek_provider.py:1-406` | **Reuse** | Cleaner/more compact than `biofax-agent`'s 813-line version while preserving `finish_reason != "length"` guard, `prompt_cache_hit_tokens` telemetry, and `importlib.resources` `pricing.json` loading. |
| **L4** | `metafax-agent:metafax_agent/control/{context_compiler.py,llm_two_stage.py}` | **Adapt** | Adapt `Block A || B || C` to `k=5` epoch rollover, top-12 global walls, top-5 `Rel >= 0.25` local MEPs, and `LocalProbeProposal` JSON ladder. |
| **CI** | `metafax-agent:tests/{test_import_dag.py,test_frozen_core.py,test_domain_isolation.py}` | **Reuse** | Enforce strict 6-layer DAG, fresh `FROZEN_CORE.lock`, zero `eval/.eval/exec/sympify`, and hard-exclude all legacy domain packs (`biofax`, `metafax`, `artifax`, `shbt`, `ecoli`, `sbml`, `tmm_affine`, `redheffer`). |

---

## Section 4 — Host Toolchain Setup & Verified Fallback Matrix

### Reproducible Environment Commands (Linux x86_64)
1. **Lean 4.36.0 (`elan`):**
   ```bash
   curl -sSf https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | sh -s -- -y --default-toolchain leanprover/lean4:v4.36.0
   ```
2. **Python Solver Stack (all verified MIT / Apache-2.0 / BSD / dynamic LGPL-2.1+):**
   ```bash
   pip install pydantic blake3 pytest ruff httpx numpy scipy z3-solver cvc5 python-flint highspy clarabel python-sat pyscipopt
   ```
3. **Native Binaries:**
   - `cadical` (MIT): `apt-get install cadical` (or build CaDiCaL 3.1.0 from source for streaming LRAT).
   - `Clarabel.rs` (Apache-2.0, primary SDP engine): requires `libblas-dev`, `liblapack-dev`, `liblapacke-dev`, and `libgfortran5` when building with `features = ["sdp-netlib"]` + `netlib-src = { version = "0.8", default-features = false, features = ["system"] }`.
   - `CSDP 6.2.0` (EPL-1.0): **not required** for core (keep opt-in subprocess only).
4. **Fail-Closed Fallback Matrix for Optional Heavy Checkers:**
   - If `SafeVerify` / `Comparator` / `nanoda` / `lean4export` are absent: run cold fresh-process `lean` + `#print axioms` + static TCB construct ban (`debug.skipKernelTC`, `implemented_by`, `unsafe`), and record `verified_kernels: ("lean4-cpp",)` transparently in `LeanKernelRefutationCert` (never claim `nanoda` verified it).
   - If `cake_lpr` is absent: verify every CaDiCaL LRAT proof via the independent pure-Python/Rust RUP/LRAT checker (`verify_lrat_text`) for `TIER_2_INDEPENDENT_PROOF_CHECKER`, or reconstruct in cold Lean 4 for `TIER_1_LEAN_KERNEL`.
   - If CakeML/HOL4 VIPR is absent: use pure-Rust exact $\mathbb{Q}$ Farkas (`farkas_exact.rs`) + SCIP 10.01 IIS (`iis.getSubscip().getConss()`) + Lean `omega`/`linarith`. **Never** fall back to unverified C++ `viprchk`.

---

## Section 5 — Technical Gotchas Discovered in `/tmp`

1. **`clarabel 0.11.1` Rust Crate Build Quirks (3 separate traps solved):**
   - `clarabel 0.11.1` has NO `sdp-faer` feature; the Linux SDP features are `sdp-netlib` or `sdp-openblas`.
   - `clarabel = { version = "0.11", default-features = false, features = ["sdp-netlib"] }` fails to compile inside `clarabel` itself (`cannot find module or crate serde_json`) — **always keep default features enabled** (`clarabel = { version = "0.11", features = ["sdp-netlib"] }`).
   - `netlib-src 0.8.0` tries to compile LAPACK from Fortran with CMake unless overridden with `netlib-src = { version = "0.8", default-features = false, features = ["system"] }` AND system `libblas.a`, `libcblas.a`, `liblapack.a`, `liblapacke.a`, `libtmglib.a` + `libgfortran.so` are on the linker search path.
   - `clarabel 0.11.1`'s `DefaultSolver::new(...)` returns `Result<DefaultSolver, SolverError>` (breaking change from 0.9/0.10).
2. **CSDP 6.2.0 Float False Positive Confirmed Live:**
   - On `S4-10_C9` ($p_\varepsilon(x) = x^2 - 2x + (1 - 10^{-8})$), `CSDP 6.2.0` returned `exit 0` (apparent primal-dual feasibility), whereas `Clarabel.rs` returned `NumericalError` and exact rational `LDL^T` rejected both. Never trust any float SDP solver without exact rational affine projection + `LDL^T`.
3. **Lean 4.36.0 Core `Init` Tactic & Backtracking Pitfalls:**
   - `Rat.neg_pos` is not in Lean 4.36.0 core `Init` (it lives in Mathlib); prove `0 ≤ -a` from `¬ (0 ≤ a)` via `by grind` directly.
   - `first | exact foo (by rw [h1, h2])` does **not** backtrack in Lean 4 because `exact` matches the return type before evaluating `(by ...)`; use `refine foo ?_ ?_; · rw [h1, h2]` so `first` backtracks properly.
   - `by decide` rejects goals containing unused free variables (`x * 0 = 2`); simplify to ground `0 = 2` via `grind` first.
   - `Int.mul_emod` is needed before `omega`/`decide` on modular square invariants (`(n * n) % 4`) because `grind` alone does not expand `(n * n) % 4` from `n % 4 = r`.
4. **SCIP 10.01 (`pyscipopt 6.4.0`) IIS API:**
   - `m.getIIS()` / `iis.getConss()` fails on SCIP 10. Always use `iis = m.generateIIS()`, `iis.getSubscip().getConss()`, and `iis.isSubscipIrreducible()`.
5. **DeepSeek Live KV-Cache Activation Threshold:**
   - DeepSeek prefix caching requires a shared prefix $\ge 1024$ tokens to activate reliably; keeping `Block A || Block B` cleanly above 1,500 tokens with zero volatile fields before Breakpoint #2 achieved **86.31%** overall and **95.87%** warm-cycle cache hit rates across a real `k=5` epoch rollover.

---

## Section 6 — Sequenced Core Initialization Plan for `sys1own/mathfax-agent` (Milestones M1–M4, Core + CLI First; Web UI Deferred)

- **Milestone M1 — Layer 0–1 Foundation & Rust Exact Runtime (`crates/mathfax_core_runtime/`):**
  - Scaffold `mathfax_agent/{schemas,storage,sandbox}/`, reconciled BLAKE3 tags `0x01–0x85`, 7-table SQLite WAL `StateDB`, `pricing.json` (`deepseek-v4-pro` + `deepseek-flash`), and `crates/mathfax_core_runtime/` (`his.rs`, `farkas_exact.rs`, `sos_rational.rs`, `clarabel_sdp.rs`, `krawczyk.rs`).
  - Gate: `test_import_dag.py`, `test_domain_isolation.py`, `cargo test --release`, Rust-vs-Python JCS/BLAKE3 parity.
- **Milestone M2 — Layer 2 Frozen Verification Core & 5-Stage Autoformalization Gate:**
  - Implement `mathfax_agent/{frozen_core,consistency}/`, Lean 4.36.0 cold verifier + warm REPL pool, CaDiCaL LRAT + Z3/cvc5 + SCIP 10 + FLINT/Arb workers, seal `FROZEN_CORE.lock`, and pass all 12 core cases (`M-AG1..M-AG6`, `M-PC1..M-PC6`) + `S1–S8`.
- **Milestone M3 — Layers 3–4 Primal–Dual Search, Context Compiler & Two-Stage DeepSeek Controller:**
  - Implement `governance/{primal_dual_engine.py,feedback_transducer.py,progress_functional.py,budget_governor.py}` and `control/{context_compiler.py,meta_controller.py,deepseek_provider.py,llm_two_stage.py}`.
  - Gate: 100% pass on `C1–C10`, SQLite WAL crash-resume bit-equivalence, Gate-2 Z3 semantic non-entailment, and `Block A || B` byte-exact prefix invariance.
- **Milestone M4 — CLI Entrypoint, `MATH_DOSSIER.md` (`0x16`) + `EXPLORATION_SPEC.md` Writer, and Live L5 Verification:**
  - Implement `cli.py` and `docs_writer/` (Two-Document Trust Wall + offline `audit` command verifying 1-byte tamper exit `6`), run bounded live DeepSeek `M1–M4` certification (`<= $2.00`), and defer Layer 5 Web UI / FastAPI / SSE to a dedicated follow-up milestone.
