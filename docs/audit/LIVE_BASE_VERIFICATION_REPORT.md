# Live base verification report

Date: 2026-12-26 (UTC). Verification core (FROZEN_CORE.lock Merkle BLAKE3):
`028acc2f6e1938614eb96edc29b7aa6a76ec3a244771df69bfcf0dc205fbc06b`.

The live runs used the real DeepSeek API with no mocked responses. The host's network proxy injects the
credential, so `DEEPSEEK_API_KEY` held a placeholder value in the test process.

## Host toolchain

| Component | Version |
|---|---|
| Python | 3.12.3 |
| Rust | 1.100.1 |
| Lean | 4.36.0 (commit 611c117bfaf7b7ae1cfcf246ce6fba31e8f509e9) |
| CaDiCaL | 1.7.3 |
| Z3 / cvc5 | 5.5.0 / 1.5.0 |
| pyscipopt / python-flint | 6.4.0 / 0.9.0 |
| Clarabel.rs | 0.11.1 (sdp-netlib, system BLAS and LAPACK) |
| SafeVerify, Comparator, nanoda, lean4export, cake_lpr | not installed |

Every Lean certificate therefore records one kernel, `lean4-cpp`.

## Live matrix

One run of `tests/test_live_mathfax_deepseek.py` on the sealed code: 11 of 11 tests passed in 14 min 45 s.

| Run | Verdict | Exit | Certificate tiers | Probe cycles | Model calls | Prompt / cached tokens | Settled USD |
|---|---|---|---|---|---|---|---|
| L0a preflight refusals | PREFLIGHT_REFUSED, no workspace | 5 | none | 0 | 0 | 0 / 0 | 0 |
| L0b Nat subtraction drift | AUTOFORMALIZATION_REJECTED | 5 | none | 0 | 0 | 0 / 0 | 0 |
| L1 quasigroup family | CERTIFIED_MODEL_FOUND | 0 | family and witnesses Tier 1; order exclusions Tier 2 | 1 | 2 | 4251 / 3840 | 0.0287 |
| L2 Diophantine system | CERTIFIED_MODEL_FOUND | 0 | Tier 1 | 0 | 0 | 0 / 0 | 0 |
| L3 quartic infeasibility | DEFINITIVE_INFEASIBILITY_CERTIFIED | 2 | SOS certificate Tier 1 | 2 | 4 | 7352 / 6656 | 0.0250 |
| L4 Grötzsch 3-colouring | DEFINITIVE_INFEASIBILITY_CERTIFIED | 2 | LRAT certificate Tier 1 | 1 | 2 | 3647 / 3328 | 0.0076 |
| L5 open problem, checkpoint then resume | BUDGET_EXHAUSTED_CHECKPOINTED | 3 | residue lemmas Tier 1 | 4 | 9 | 17585 / 11136 | 0.1380 |
| L5 pause then approve | DEFINITIVE_INFEASIBILITY_CERTIFIED | 2 | Tier 1 | 1 | 2 | 3646 / 3328 | 0.0080 |
| L5 plain-language request | PAUSED_AWAITING_SPEC_APPROVAL | 5 | none | 0 | 1 | 507 / 256 | 0.0003 |

Every run that produced a workspace passed `mathfax audit`. `spec` and `probe` added no ledger rows. A one-byte
change to a copy of the L1 dossier made `audit` and `probe` exit 6.

### What each task did and did not show

- **L1.** The model proposed `op(x,y) = k*x + (1-k)*y mod (k^2 - k + 1)`, and Lean proved it for every k >= 3.
  This is an infinite family of orders. It is not the statement "every prime p = 1 mod 6" that the task
  description anticipated. Orders 2 and 3 were excluded and witnesses of orders 4 and 7 found before any model call.
- **L2.** Solved in cycle 0 by solvers alone, so it exercises no model. Ten residue lemmas and eleven cuts reduced
  the ordered search space from 24,502,500 to 18,270 points (1341 times). Witness (3, 27, 7, 14, u = 35).
- **L3.** The first probe was unproductive; the second proposed a degree-4 ansatz that rounded to an exact
  certificate.
- **L4.** The colouring node's SAT engine decided it. There was no earlier paradigm to pivot away from.
- **L5 open problem.** x^3 + y^3 + z^3 = 114, whose answer is not known. Nothing was claimed. The resumed ledger
  begins with the checkpointed rows unchanged and no completed call was bought again.
- **L5 plain language.** "Decide whether there is a real number x with x^2 + 1 = 0." After the matrix, that
  workspace was approved with `mathfax resume --approve-spec` and reached DEFINITIVE_INFEASIBILITY_CERTIFIED
  with no further model call.

## Prompt cache

The pre-test target of 78 percent cache hits was **not met** as an overall figure on the multi-cycle run.

| L5 open problem, 9 calls | Hit ratio |
|---|---|
| All calls | 63.3 % |
| Excluding the first call of each model | 71.2 % |
| From the third call of each model on | 85.3 % |
| Reasoning model alone | 53.8 % |
| Fast model alone | 80.1 % |

The Block A and B seals were identical across cycles. The reasoning model's first two calls reported no cached
tokens, which looks like provider-side cache warm-up; that explanation is inferred, not confirmed. The pre-test
figure (86.3 %) came from a ten-cycle run of the fast model only.

The 90 % ratios of L1, L3, L4 and the pause run are not representative: identical prompts had been sent shortly
before. The first time each was sent, the ratios were 35 to 37 %.

## Spend

| Item | USD |
|---|---|
| Final matrix | 0.208 |
| All live calls in this verification, including earlier matrices and debugging | about 0.49 |
| Upper bound including one call interrupted when a run was stopped | 0.53 |

The ceiling was 2.50 USD. The reasoning model twice used its whole 8,000-token limit on a first attempt
(finish_reason = length). That output was billed, discarded and retried with a larger limit, at about 0.035 USD each.

## Defects found by live testing and fixed

1. Every plain-language request failed: the formalization prompt offered `EXISTENCE` and `REQUIREMENT`, which the
   schema rejects. The prompt now takes its values from the schema.
2. The `REAL_ROOT` statement offered "no rational root" as its impossibility goal. No engine could certify it, but
   it was shown for approval. It was removed.
3. Two live tests asserted the wrong thing: the witness's field layout, and that a bounded Pell problem would stay
   open. The model recalled the known fundamental solution (1766319049, 226153980), which is not in the prompt,
   and Lean verified it.

Offline work also fixed a family-lifting bug that ignored a modulus written `mod p for p == ...`, and Click usage
errors exiting 2, the code reserved for certified infeasibility.

## Offline verification

| Gate | Result |
|---|---|
| `cargo test --release` | 8 passed, 0 warnings |
| Frozen core, import DAG, domain isolation | 6 passed |
| `pytest -m "not live"` | 97 passed, 11 live deselected (4 min 7 s) |
| `ruff check mathfax_agent tests` | clean |

This covers the twelve core cases, the ten controller cases, the S checks, tamper tests and a non-editable wheel
install run from outside the source tree.
The same four gates also passed from a fresh clone with a new virtual environment on Python 3.13.18.

### Ablation (100 seeds, four tasks, simulated proposer)

The proposer is scripted: it offers each task's decisive move with a fixed probability (0.45; 0.05 for a blind
witness guess) and a wrong move otherwise. The figures measure controller mechanics, not any model. The
probabilities were chosen for this harness, so they are not comparable with the pre-test's.

| Arm | Solve rate | Median cycles (solved) | Modelled USD per verdict | False certifications |
|---|---|---|---|---|
| A, linear forward-only CEGIS | 36.75 % | 2 | 0.0521 | 0 |
| A', all engines, no recon, cuts, filter or bandit | 83.25 % | 2 | 0.0106 | 0 |
| B, production pipeline | 99.25 % | 1 | 0.0053 | 0 |

The gates against A hold: +62.5 points, cycle ratio 0.50 on the 147 jointly solved runs, cost ratio 0.10. Against
the fairer A' the margin is only +16 points, well short of the pre-test's +34.

### Latency and memory

| Measure | This build | Pre-test |
|---|---|---|
| Cold Lean verification (median) | 1798 ms on an LRAT replay | 507 ms on a different proof |
| Stdin probe (median) | 277 ms | 370 ms |
| Peak RSS of a Lean child | 558 MB | 481 MB |

The proofs differ, so the first and last rows are not like for like. Both are inside the caps (15 s, 2048 MB).

## Not wired, not implemented, not verified

- `frozen_core/duhem_quine.py` and `frozen_core/total_fsm.py` are unit-tested but the run loop does not call them.
- The SCIP and cvc5 workers are unit-tested but no run calls them.
- SafeVerify, Comparator and nanoda are detected and never invoked.
- No equational superposition engine, no Alethe replay, no ODE engine.
- The warm probe starts a new `lean --stdin` process; there is no REPL pool.
- The pre-test's Clarabel against CSDP benchmark was not repeated (CSDP is not installed); the suite checks two
  true and two false SOS targets.
- macOS and aarch64 were not tested.
- No build was tried in a fresh container; the BLAS link prerequisite in the README was set up by hand on this host.

## Interface notes for the web workspace

- Entry points: `control.live_pipeline.start_run` and `resume_run`, both taking `on_event` and `provider_factory`.
- Events: `autoformalization_audit`, `locked`, `cycle_started`, `provider`, `certificate`, `cycle_completed`,
  `finished`. Each is a dict with a `type` key.
- Reads: `StateDB(workspace, read_only=True)` with `control.run_store.RunStore`.
- Publication and audit: `docs_writer.publish.publish` and `docs_writer.audit.audit`. The command line calls
  `publish` after a run; a service must do the same.
- To add: the provider accepts `should_cancel`, but `start_run` does not expose it yet.
