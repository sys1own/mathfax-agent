<h2 align="left">
  <picture>
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/mathfax-emblem-light.svg">
    <img src="mathfax_agent/static/mathfax-emblem.svg" width="72" valign="middle" alt="Mathfax-Agent Emblem">
  </picture>&nbsp;&nbsp;Mathfax-Agent
</h2>

Mathfax-Agent is a local workspace, on the command line and in the browser, for deciding precisely stated mathematical questions: it looks for an object that satisfies them and, at the same time, for a proof that none exists. A language model may propose moves. It never decides whether something is true: that is done by the Lean 4 kernel, independent proof checkers and exact rational arithmetic.

---

## 1. What it is, in plain English

A request such as "find a non-commutative operation with x*x = x and (x*y)*x = y, in infinitely many sizes" or "show that x<sup>4</sup> + y<sup>4</sup> = 1 and x<sup>2</sup>y<sup>2</sup> ≥ 3/4 have no common real point" is turned into a formal specification and a Lean statement. You approve that statement. The search then works from two sides.

- **Both directions at once.** One track builds witnesses (finite models, integer points, parametric families). The other builds obstructions (checked UNSAT proofs, modular lemmas, sum-of-squares identities). A certified obstruction prunes the witness search, and a certified countermodel retracts a false conjecture.
- **Free work first.** Cycle 0 runs solvers only. Some problems are settled there with no model call at all.
- **Hard spending limit.** Every model call reserves its worst-case cost against the cap you set before it is sent. One eighth of the cap is held back as a closing reserve: when the rest can no longer pay for a search step, the reserve pays for one final closing step, and the run then checkpoints.
- **Crash-resumable.** Progress is kept in a local SQLite database. Completed calls are not bought again.
- **Tamper-evident result.** The dossier is sealed with BLAKE3, and `mathfax audit` re-checks the whole workspace offline, replaying every proof.

---

## 2. Verdicts and what a certificate means

Mathfax reports one of three epistemic outcomes and does not blur them.

| Outcome | Meaning |
|---|---|
| `CERTIFIED_MODEL_FOUND` | A witness or parametric family was verified against every locked constraint. |
| `DEFINITIVE_INFEASIBILITY_CERTIFIED` | A checked proof covers the whole locked problem and shows that no object exists. |
| `INCONCLUSIVE_OPEN_BOUNDARY` | Neither was established. Excluding some sizes or a bounded box is not a refutation. |

### Trust tiers

| Tier | What earns it |
|---|---|
| `TIER_1_LEAN_KERNEL` | A cold Lean 4.36.0 process accepts the proof, `#print axioms` shows only `propext`, `Classical.choice` and `Quot.sound`, and the source contains no `sorry`, `native_decide`, `unsafe`, `partial` or kernel bypass. |
| `TIER_2_INDEPENDENT_PROOF_CHECKER` | Checked by something other than the Lean kernel: the built-in RUP/LRAT checker, exact rational identity checks, interval or Arb ball enclosures. |
| `TIER_3_UNVERIFIED_HEURISTIC` | Solver answers without a checked proof, floating-point output and model prose. Never certifies anything and never enters the dossier. |

Each Lean certificate records which kernels actually checked it. In this release that is the official C++ kernel only. `SafeVerify`, `Comparator`, `nanoda` and `lean4export` are detected and listed by `mathfax capabilities`, but are not yet invoked.

### Limits

- A certificate is about the locked formal statement. The five-stage gate catches common formalization mistakes (truncated natural-number subtraction, unguarded division, vacuous hypotheses, sanity cases that disagree), but it cannot prove that the statement is what you meant. Read it before approving.
- Lean proofs use the core library only. There is no Mathlib.
- No superposition prover is bundled, so the equational engine is not implemented. SMT `unsat` answers are not replayed as proofs. There is no ODE engine.
- The SCIP and cvc5 wrappers, the Duhem–Quine failure router (`frozen_core/duhem_quine.py`) and the run state machine (`frozen_core/total_fsm.py`) are present and unit-tested, but the run loop does not call them. It enforces its own repair limit and only checked certificates can produce a verdict.
- `REAL_ROOT` locates a root in a given interval and has no impossibility statement. Use `REAL_SEMIALGEBRAIC` to decide whether real solutions exist.
- Real-number problems have their impossibility goal stated over every ordered commutative ring, which includes the reals; a witness is rational.
- Sum-of-squares search is bounded in degree; integer and finite-model search are bounded in size. A problem outside those bounds ends as open.
- The seals detect modification of a workspace. They are not signatures and do not identify who produced it.

---

## 3. How it works

### Before anything is locked

A deterministic preflight refuses empty, control-character and non-mathematical requests before a workspace exists. A plain-language request is formalized by the model; a MathIR JSON specification is used as given. Both then pass the autoformalization gate. Without `--approve-spec` the run pauses and prints the Lean statement for approval.

If the gate rejects the model's draft, its findings go back to the model, with exact evaluation of every mislabelled sanity case, for up to two revisions. Because a model could pass by weakening its own examples, a revised statement is never approved in advance: the run pauses even with `--approve-spec`, and the audit records what was rejected. The warning `NO_ACCEPTING_EXAMPLE` means no sanity case satisfies the statement, so check that it does not ask for too much. Measured success rates are in [docs/audit/FORMALIZATION_REPORT.md](docs/audit/FORMALIZATION_REPORT.md).

A formalization also states what the request claims. For "there is" and "there is no" the locked system describes the object in question. For "for every ..." claims the run searches for a counterexample: a model found means the claim is refuted, and a certified proof that none exists means it is proved. The review card, the result banner and the dossier say which, with every bound and quantifier.

### Engines

| Engine | What certifies |
|---|---|
| Finite models and colouring (CaDiCaL) | Witness tables checked in Lean; UNSAT with an LRAT proof |
| Integer systems | Residue lemmas, bounded enumeration witnesses, `omega` refutations |
| Sum of squares (Clarabel) | Exact rational LDL<sup>T</sup> rounding, then a Lean identity. A floating-point solution alone is rejected |
| Polynomial ideals | Exact Nullstellensatz certificates |
| Linear systems | Exact Farkas certificates |
| Real roots | Krawczyk and Arb enclosures (Tier 2) |
| Parametric families | A general Lean theorem for every parameter value from a stated start |
| Functional equations | A candidate function proved in Lean for all arguments; SMT answers are only hints |

### Search

Strategies on both tracks compete under discounted Thompson sampling, a bounded log-odds estimate of impossibility and an information-gain bonus. Progress counts only certified facts that were not already implied by earlier ones. A stall detector pivots to another paradigm and, when every strategy is spent, ends the run as open.

Each probe is two model calls: a reasoning model writes an analysis and a fast model turns it into one constrained JSON proposal. Proposals that are already refuted are rejected without running a solver. The prompt is built from three blocks whose prefix stays byte-identical for up to five cycles, so provider prompt caching can apply.

### Documents in a workspace

| File | Sealed | Contents |
|---|---|---|
| `MATH_DOSSIER.md` | Yes (0x16) | Locked problem, gate findings, verified certificates with their tier, cost ledger. Rebuilt from the database during audit. |
| `EXPLORATION_SPEC.md` | No | Open boundaries, refuted conjectures, informal next steps. Not evidence. |
| `PROGRESS_LOG.md` | No | Append-only line per cycle. |
| `run_manifest.json` | Yes | Verdict, exit code and reason code, artifact hashes, ledger head. |
| `certificates/` | Hashed | One JSON record per certificate and its Lean source. |
| `state.db` | Ledger hash-chained | Search state and spend. |

---

## 4. Install

Requirements, on Linux (tested) or macOS (not tested):

- Python 3.11 or newer
- Rust and Cargo
- Lean 4.36.0 through `elan` (`leanprover/lean4:v4.36.0`)
- CaDiCaL on the `PATH`
- On Linux, system BLAS and LAPACK static libraries and the Fortran runtime (for Clarabel's semidefinite cone)

Optional, through the `solvers` extra: `python-flint` (Arb, needed for real-root certificates) and `pyscipopt` (SCIP).

On Ubuntu or Debian the Clarabel build also expects a static `libcblas.a`, which the distribution does not ship; its `libblas.a` already contains those symbols:

```bash
sudo apt-get install libblas-dev liblapack-dev liblapacke-dev gfortran
```

```bash
sudo ln -s /usr/lib/x86_64-linux-gnu/libblas.a /usr/local/lib/libcblas.a
```

From a source checkout:

```bash
cargo build --release --manifest-path crates/mathfax_core_runtime/Cargo.toml
```

```bash
pip install -e ".[solvers,dev]"
```

A non-editable `pip install .` builds the Rust binary and ships it inside the wheel.

The live provider reads `DEEPSEEK_API_KEY`. Prices are in `mathfax_agent/pricing.json` (worst-case rates); override with `--pricing`.

---

## 5. Command line

```bash
mathfax capabilities
```

```bash
mathfax run --spec problem.json --workspace runs/demo --budget-usd 0.60
```

```bash
mathfax resume --workspace runs/demo --approve-spec
```

```bash
mathfax status --workspace runs/demo
```

```bash
mathfax audit --workspace runs/demo
```

```bash
mathfax probe --workspace runs/demo --point '{"x": "3", "y": "27", "z": "7", "w": "14", "u": "35"}'
```

```bash
mathfax spec --workspace runs/demo
```

`--spec` accepts a file, inline JSON or plain text. `--provider scripted` runs offline with a fixed stand-in proposer, which is useful for tests and for problems that solvers settle alone. `probe` is a zero-cost check of a point or a small order after a clean audit; it is not a certificate. `status`, `audit` and `probe` never create a workspace.

A small specification:

```json
{
  "spec_id": "quartic_circle",
  "problem_class": "REAL_SEMIALGEBRAIC",
  "symbols": [{"name": "x", "sort": "Real"}, {"name": "y", "sort": "Real"}],
  "constraints": [
    {"axiom_id": "curve", "expr": "x^4 + y^4 - 1 == 0"},
    {"axiom_id": "product", "expr": "x^2*y^2 - 3/4 >= 0"}
  ],
  "sanity_cases": [
    {"case_id": "p0", "expected_satisfies": false, "assignment": {"x": 1, "y": 0}},
    {"case_id": "p1", "expected_satisfies": false, "assignment": {"x": 1, "y": 1}},
    {"case_id": "p2", "expected_satisfies": false, "assignment": {"x": 0, "y": 0}}
  ]
}
```

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Certified model found (also a clean `audit` and other successful commands) |
| 1 | Runtime or usage error |
| 2 | Definitive infeasibility certified |
| 3 | Budget exhausted, checkpointed |
| 4 | Circuit breaker: the model repeatedly returned unusable proposals |
| 5 | Open boundary, preflight refusal or pause for approval; see `reason_code` |
| 6 | Integrity failure |
| 7 | Toolchain failure |

---

## 6. Web workspace

```bash
mathfax serve --projects-dir runs/web --open
```

The server listens on `127.0.0.1:8000`. Everything the page needs is served from the package, with no build step, no external font or script, and a Content Security Policy that allows only its own origin. It reads `DEEPSEEK_API_KEY` from the environment of the server process; the key is never sent to the browser.

| Option | Meaning |
|---|---|
| `--projects-dir` | Where projects are kept (required). Each project holds an ordinary workspace that `mathfax audit` accepts. |
| `--provider` | `deepseek` (default) or `scripted` for offline use. |
| `--pricing` | Price table to use instead of the packaged one. |
| `--host`, `--port` | Default `127.0.0.1` and `8000`. There is no authentication, so keep it on the local machine. |
| `--open` | Open the page in a browser. |

`MATHFAX_WEB_MAX_RUN_USD` caps the budget of any one run (default 1.00 USD). The budget field in the page can only lower it. One verification runs at a time.

### Plan, approve, run

1. Write the problem in plain English, as MathIR JSON or as a Lean-style proposition. Optional hints set the task mode, paradigm, carrier, reconnaissance depth and budget.
2. **Plan with Flash** drafts the specification and runs the five-stage autoformalization audit. It never searches. A MathIR specification needs no model call; plain English does.
3. The review card shows the Lean statement, the gate findings, the sanity cases and the assumptions. Editing any field voids the approval.
4. **Approve Formal Spec & Run** starts the search. The server refuses a run whose digest does not match the reviewed plan.

**Run Verification** goes through the same review and also stops for approval. A plain-language formalization can still be rejected after its revisions; plan again, or give MathIR JSON.

### While it runs

The telemetry deck shows the controller's mode, a primal/dual belief meter, the progress increment, prompt-cache hit rate, time and spend, above a live log that survives a reload. A log line appears as soon as you press a button, each slow step is announced before it starts, a model call reports progress every few seconds, and spend updates after every billed call. A violet glow around the deck means work is in flight. **Pause** finishes the cycle in flight and then stops at a checkpoint. **Stop** also cancels the model call in flight. Both can be resumed. The belief meter only steers the search; it certifies nothing.

### Inspector

| Tab | Contents |
|---|---|
| Math Dossier | The sealed `MATH_DOSSIER.md`, one card per certificate with its trust tier and axiom list, and the Lean source or witness. |
| Exploration Spec | The unsealed `EXPLORATION_SPEC.md`, marked as not evidence. Model commentary is optional and billed outside the project ledger. |
| Primal–Dual & Lemmas | Search frontier, verified lemmas, obstruction and countermodel cuts, progress log and billing. |
| Probe & Countermodels | Test a finite size or an exact point against the locked constraints, without any model call. |
| Audit & Export | Full `mathfax audit` with proof replay, and downloads of the audit bundle, the MathIR JSON and the Lean statement. |

### Projects and slash commands

The left rail lists projects with search, a verdict filter, trash and undo (Ctrl+B hides it). The `@project` link mode decides what choosing a project does: **Auto** opens it, **Resume** continues from its checkpoint, **Iterate** copies its request into a new draft (no certificate carries over) and **Ask** prints a summary from its ledger.

The command bar answers without a model: `/status`, `/audit`, `/dossier`, `/spec`, `/log`, `/probe n=7`, `/probe x=3 y=27` and `/export`.

---

## 7. Repository layout

Imports only point downwards through these layers, which a test enforces.

```text
mathfax_agent/
  schemas/        frozen data contracts, exit codes                      (layer 0)
  storage/        canonical JSON, BLAKE3 seals, SQLite, manifest         (layer 0)
  sandbox/        isolated Lean, SAT, SMT, SCIP, Arb and Rust workers    (layer 1)
  frozen_core/    parser, compiler, Lean emitter, axiom audit, gates     (layer 2, sealed)
  composition/    candidate builders, one module per engine family       (layer 2)
  sim/            exact rational evaluation and parity                   (layer 2)
  consistency/    autoformalization gate, certificate admission          (layer 2)
  governance/     budget, search engine, progress, feedback              (layer 3)
  control/        preflight, prompts, provider, run loop                 (layer 4)
  docs_writer/    dossier, notes, publication, audit                     (layer 5)
  service/        projects, plan, runs, probe, export, event stream      (layer 5)
  web/            FastAPI application and security headers               (layer 5)
  static/         the browser workspace; vendored KaTeX and marked
  cli.py
crates/mathfax_core_runtime/   exact Farkas, rational SOS, Krawczyk, Clarabel, sealing
docs/                          specifications, blueprints, verification report
tests/
```

`mathfax_agent/frozen_core/FROZEN_CORE.lock` pins the hashes of the verification core and the Rust sources. A run records the Merkle root and refuses to audit under a different one. `scripts/seal_frozen_core.py` reseals after a deliberate change. A workspace sealed by an earlier build fails the audit of a later one (exit 6); audit it with the build that sealed it, or run the request again.

---

## 8. Tests

```bash
cargo test --release --manifest-path crates/mathfax_core_runtime/Cargo.toml
```

```bash
pytest -m "not live"
```

```bash
ruff check mathfax_agent tests
```

```bash
for f in mathfax_agent/static/*.js; do node --check "$f"; done
```

The offline suite includes twelve core verification cases, ten search controller cases, tamper and wheel-install tests, web API, event-stream and static-asset checks, and a 100-seed ablation of the search controller. The ablation uses a simulated proposer, so it measures the controller's mechanics and says nothing about how good a particular model is.

The live tests call the DeepSeek API and spend money, each run under its own cap:

```bash
pytest -m live tests/test_live_mathfax_deepseek.py
```

Observed results are in [docs/audit/INITIAL_OPERATIONAL_CERTIFICATION_REPORT.md](docs/audit/INITIAL_OPERATIONAL_CERTIFICATION_REPORT.md); the earlier base verification is in [docs/audit/LIVE_BASE_VERIFICATION_REPORT.md](docs/audit/LIVE_BASE_VERIFICATION_REPORT.md).

## License

MIT. The exact-arithmetic crate is MIT or Apache-2.0. `python-flint` (LGPL) is optional and loaded dynamically. No GPL component is bundled.
