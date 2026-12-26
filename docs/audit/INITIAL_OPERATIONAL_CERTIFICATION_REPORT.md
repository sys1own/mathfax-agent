# Initial operational certification report

Date: 2026-12-26 (UTC). This report follows a read-only audit of commit `0642fb93` that found 31 issues
(MFX-01 to MFX-31), five of them P0.

Verification core (FROZEN_CORE.lock Merkle BLAKE3):
`d7839391688984db87a9c91d6ff270655a6c57499e8de3f21cc75a9c9609abd1`
(was `028acc2f6e1938614eb96edc29b7aa6a76ec3a244771df69bfcf0dc205fbc06b`).

## Verdict

**Certified for initial operation.** No P0 or P1 issue is known to remain. The limits listed at the end apply.

The live runs used the real DeepSeek API. The host's network proxy injects the credential, so `DEEPSEEK_API_KEY`
held a placeholder value.

## Offline gates

| Gate | Result |
|---|---|
| `cargo test --release` | 8 passed, 0 warnings |
| Frozen core, import DAG, domain isolation | 7 passed |
| `pytest -m "not live"` | 303 passed, 11 live deselected |
| `ruff check mathfax_agent tests` | clean |
| `node --check` on the page scripts and the browser spec | clean |
| Non-editable wheel, served from outside the repository without `--pricing` | used for the live matrix below |

## Live matrix

Run on the installed wheel. "Calls" counts billed model calls.

| Case | Surface | Verdict | Exit | Tier | Cycles | Calls | USD |
|---|---|---|---|---|---|---|---|
| `x + (0 - 5) < 5` over Nat | CLI | rejected before lock (NAT_SUB_TRUNCATION) | 5 | none | 0 | 0 | 0 |
| Real unknown in an integer system; Int unknown in a real system | CLI | PREFLIGHT_REFUSED | 5 | none | 0 | 0 | 0 |
| Semialgebraic bounds 1 <= x <= 2 | CLI | bounds present in the locked Lean statement | 3 | none | 0 | 0 | 0 |
| "for every integer n, n^2 > n + 5" | web, browser | claim refuted, counterexample n = -1 | 0 | 1 | 0 | 1 | 0.0004 |
| "x^2 >= 0 for all reals" | web, browser | claim proved | 2 | 1 | 0 | 1 | 0.0004 |
| `2*x == 8` | web, CLI | x = 4 | 0 | 1 | 0 | 1 | 0.0004 |
| x^2 + y^2 + z^2 = 8k + 7 | web, CLI | impossible (modulo 8) | 2 | 1 | 0 | 1 | 0.0006 |
| 2x + 4y = 3 | web, CLI | impossible | 2 | 1 | 0 | 1 | 0.0004 |
| Idempotent non-commutative quasigroup, plain English | web | model of order 4 | 0 | 1 and 2 | 0 | 2 | 0.0019 |
| Diophantine descent variant | CLI | model found | 0 | 1 | 0 | 0 | 0 |
| x^2 - 61y^2 = 1, positive integers | web | x = 1766319049, y = 226153980 | 0 | 1 | 2 | 5 | 0.0236 |
| Same, from the browser with Pause, then Resume | browser | paused (exit 5), then certified | 0 | 1 | 3 | 7 | 0.0731 |
| x^3 + y^3 + z^3 = 114 (open), cap 0.08 | CLI | checkpoint after the closing reserve | 3 | 1 | 2 | 5 | 0.0451 |
| Same, cap 0.20, process killed mid-call, then resumed | CLI | checkpoint; cost column sums to 0.179524 | 3 | 1 | 3 | 7 | 0.1795 |
| `MATHFAX_CORE_CLI` set to `/bin/false` or a missing file | CLI | FATAL_TOOLCHAIN_HALT | 7 | none | 0 | 0 | 0 |
| Missing API key, then the same command with one | CLI | ERRORED_UNSEALED, then certified | 1 then 0 | 1 | 0 | 1 | 0.0007 |

- Tamper matrix on the live server: dossier, manifest edit, manifest deletion, verdict, lemma, search node, cut,
  budget cap, corrupted progress ledger, stored specification and stored Lean statement. All eleven showed
  TAMPERED, returned 409 on probe, ask and all three exports, and exit 6 from `status` and `audit`. Restoring the
  files restored VERIFIED.
- Browser at 1440x900 and 1280x800: a log line and the glow appeared within 57 ms of Run, Approve and Resume;
  progress lines arrived during reasoning; a reload kept 22 rows for 22 server events; no console errors, page
  errors, external requests or HTTP 500s in the final pass. The tampered view showed no certified element for that
  project.
- Reasoning calls in this matrix: 0 of 12 truncated (the audit saw 3 of 6 and 2 of 7). Across this matrix and both
  live suite runs: 2 of 30.
- Prompt cache: 61.5 % of all prompt tokens across these runs (52,992 of 86,205).
- Spend: about 0.37 USD on this matrix, counting the killed call at its reconciled worst case, and 0.78 USD with
  the live suite runs. Cap: 3.00 USD.

## Repository live suite

`tests/test_live_mathfax_deepseek.py`, run from the source tree. First run: 10 of 11 passed in 9 min 14 s. The
failure was `test_l5_budget_checkpoint_resume_and_cache_telemetry`, whose "no completed call is bought again" check
also counted calls cut off at their token limit. There were two such calls:

- one under the 0.05 USD cap, where the reasoning limit is shrunk to what the budget can pay for (8,466 tokens), and
  the step was bought again after resuming with a larger cap;
- one at the full 16,384 tokens, after which the closing reserve paid for a second attempt.

Both were billed, discarded and then bought again, which is the intended handling. The check now counts completed
calls only. The corrected test was rerun live and passed: exit 3 both times, 7 cycles, 14 calls, 0 truncated,
77.9 % prompt cache hits.

| Run (first suite run) | Verdict | Exit | Cycles | Calls | Cache hits | USD |
|---|---|---|---|---|---|---|
| L0b Nat subtraction drift | rejected before lock | 5 | 0 | 0 | none | 0 |
| L1 quasigroup family | model and family | 0 | 1 | 2 | 30 % | 0.0226 |
| L2 Diophantine system | model, search cut from 24,502,500 to 18,270 | 0 | 0 | 0 | none | 0 |
| L3 quartic infeasibility | proof (Tier 1) | 2 | 2 | 4 | 35 % | 0.0305 |
| L4 Grötzsch 3-colouring | proof (Tier 1) | 2 | 1 | 2 | 35 % | 0.0089 |
| L5 open problem, checkpoint then resume | checkpoint | 3 | 3 | 8 | 65 % | 0.1648 |
| L5 pause then approve | proof (Tier 1) | 2 | 1 | 2 | 95 % | 0.0043 |
| L5 plain-language request | awaiting approval | 5 | 0 | 1 | 84 % | 0.0004 |

The L0 preflight refusals and the one-byte tamper check also passed and record no figures.

## Scorecard

| Id | Fix | Main files | Regression tests |
|---|---|---|---|
| MFX-01 | Literal Nat subtraction is typed from context and rejected; approval cannot lift it; an oracle and Lean divergence is refused | `consistency/lean_hazard_linter.py`, `autoformalization_gate.py` | `test_soundness_fixes.py` |
| MFX-02 | A declared sort is emitted as declared or refused | `frozen_core/mathir_compiler.py`, `lean_emitter.py` | `test_soundness_fixes.py` |
| MFX-03 | Claim shapes; universal claims are searched as counterexamples and reported in claim terms | `schemas/claims.py`, `consistency/claim_check.py`, `control/formalizer.py` | `test_soundness_fixes.py` |
| MFX-04 | Every read, probe and export goes through the integrity check | `service/`, `cli.py`, `static/` | `test_integrity.py`, browser test |
| MFX-05 | Fully determined linear systems no longer crash | `composition/engines/integer.py` | `test_reliability.py` |
| MFX-06 | Ledger tables, budget cap and request text are sealed and checked | `storage/manifest.py`, `docs_writer/audit.py`, `control/ledger_check.py` | `test_integrity.py` |
| MFX-07 | A necessary condition no longer argues for impossibility; primal keeps a share; pruned box search | `governance/primal_dual_engine.py`, `control/live_pipeline.py`, `integer.py` | `test_solving_power.py` |
| MFX-08 | Congruences are proved by residue enumeration for composite moduli | `integer.py`, `composition/probe_executor.py` | `test_solving_power.py` |
| MFX-09 | Residue proofs replay, with an `omega` route alongside | `integer.py`, `probe_executor.py` | `test_solving_power.py` |
| MFX-10 | A broken or missing checker halts with exit 7 | `sandbox/` | `test_reliability.py` |
| MFX-11 | ERRORED_UNSEALED is distinct from tampering and can be rerun | `live_pipeline.py`, `plan_service.py`, `run_manager.py` | `test_reliability.py` |
| MFX-12 | A single point is not described as a family | `live_pipeline.py`, `static/inspector.js` | `test_solving_power.py` |
| MFX-13 | Corrupt ledger rows are an integrity error, not a 500 | `storage/state_db.py` | `test_integrity.py` |
| MFX-14 | `decide +native` and compiled reflection are refused | `sandbox/lean_worker.py`, `consistency/certificate_admitter.py` | `test_reliability.py` |
| MFX-15 | Variable bounds are hypotheses of the locked statement | `frozen_core/lean_emitter.py` | `test_soundness_fixes.py` |
| MFX-16 | The unsealed project file cannot rename or fail a sealed result | `service/project_service.py` | `test_integrity.py` |
| MFX-17 | A plan that returns after an edit cannot be approved | `static/app.js` | browser test |
| MFX-18 | "New project" resets every composer field | `static/app.js` | browser test |
| MFX-19 | `liblapacke-dev` listed | `README.md`, `scripts/setup_linux_toolchain.sh` | none (documentation) |
| MFX-20 | Reconciled holds are a row of the cost table | `docs_writer/math_dossier.py` | `test_solving_power.py` |
| MFX-21 | Reasoning call limit 16,384 tokens (retry 32,768), held in full against the cap | `control/deepseek_provider.py` | `test_solving_power.py` |
| MFX-22 | Targeted repair text for quantifier mistakes | `control/formalizer.py` | `test_formalizer.py` |
| MFX-23, 24 | One strict point validator for CLI and web; unknown keys refused | `control/probe.py`, `service/probe_service.py` | `test_live_activity.py` |
| MFX-25 | Immediate, announced and periodic log lines; spend updates per billed call | `service/activity.py`, `run_manager.py`, `static/app.js` | `test_live_activity.py`, browser test |
| MFX-26 | Formula placeholders carry a random tag | `static/inspector.js` | browser test |
| MFX-27 | An unknown `@project` tag is 404 | `web/app.py` | `test_live_activity.py` |
| MFX-28 | A mistyped specification file is refused | `control/preflight_scope.py` | `test_live_activity.py` |
| MFX-29 | The closing reserve funds one more cycle | `control/live_pipeline.py` | `test_solving_power.py` |
| MFX-30 | An empty budget does not resume with 0 | `static/app.js` | browser test |
| MFX-31 | The error code is printed once | `schemas/errors.py` | `test_live_activity.py` |
| Glow | Violet perimeter pulse on the deck while work is in flight, static with reduced motion | `static/` | browser test |

## Found and fixed during certification

1. The formaliser judged universal examples by the claim while the check expected counterexamples, so the first
   live universal claim was rejected. The model now states `conclusion_holds` and the program derives the rest.
2. A universal conclusion quantified over its own unknowns was refused.
3. The claim line left out quantifiers and variable bounds.
4. Listing projects could return 500 while a run was creating its database.
5. `status` called a run that failed at start "running or interrupted".
6. The page replayed a tampered project's recorded verdict lines in the log.
7. A `REAL_ROOT` specification could state something other than an equation; it now requires `==`.

## Limits

- A call truncated at the full reasoning limit can be retried from the closing reserve with that same limit. It
  worked in the one live case, but it can be truncated again and be billed for nothing.
- **Older workspaces.** A workspace sealed by an earlier build does not verify on this one (exit 6). The core was
  re-sealed and the manifest gained fields. `audit` also rebuilds the dossier, so a later change to report wording
  will have the same effect.
- The core lock was generated twice while the first milestone was written; the history holds one change.
- SafeVerify, Comparator, nanoda, lean4export and cake_lpr were not installed; Vampire and cakeml_vipr are not
  detected. Only the Lean C++ kernel checks proofs.
- The Duhem-Quine router, SCIP and cvc5 are not called by runs. Iterate carries no certificates to the child.
- Web refusals return 200 with `refused: true`. Seals are unkeyed hashes, not signatures.
- Plain-language formalization depends on the model and can still fail closed.
- Not every infeasible system is refuted without a model: 1 <= x <= 2 with x^2 < 1/2 stops at a checkpoint.
- Piping `mathfax status` into a command that exits early prints a broken-pipe error.
- The Diophantine variant is now decided before any model call, so primal routing was exercised live on the Pell
  equation and, for that variant, by offline tests.
