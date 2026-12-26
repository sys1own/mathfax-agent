# Plain-English formalization: measurement and changes

Measured on 2026-12-26 with `deepseek-flash`, three runs per request. Reproduce with
`python tests/formalization_bench.py dev` and `python tests/formalization_bench.py holdout`.

## Method

27 plain-English requests, each with a hand-written reference specification: finite algebra, integer systems, real
and polynomial systems, graph colouring, a functional equation and root location. 15 are a development set that
guided the changes. The other 12 are held out: only their outcome counts were read until the changes were finished.

A run is **correct** when the gate accepts the specification and it agrees with the reference on enumerated
structures, finite models and sample points, constraint by constraint. A difference found this way is real;
agreement is evidence, not a proof.

## Results

The baseline is commit `17d5504`, scored with the same judge.

| Set | Outcome | Before | After |
|---|---|---|---|
| Development (45 runs) | correct | 28 | 45 |
| | correct specification rejected | 5 | 0 |
| | wrong specification rejected | 4 | 0 |
| | no usable specification | 8 | 0 |
| | wrong specification accepted | 0 | 0 |
| Held out (36 runs) | correct | 17 | 33 |
| | correct specification rejected | 11 | 2 |
| | no usable specification | 6 | 1 |
| | wrong specification accepted | 2 | 0 |

Cost per request stayed about the same, roughly 0.001 USD.

The three held-out misses: the model built an example by hand that does not satisfy the conditions; it labelled a
true solution of a functional equation as failing; and once it could not produce a well-formed object in three tries.

## What was wrong, and what changed

| Cause | Change |
|---|---|
| The model offered a hand-built example that does not satisfy the conditions, and the gate rejected the request. | The gate's findings, with exact evaluation of each mislabelled case, go back to the model for up to two revisions. |
| "Not commutative" was written as "every pair differs", which nothing satisfies. | A new gate finding, `SELF_DEFEATING_QUANTIFIER`, and a prompt rule. |
| The prompt did not say how to write "and", colouring structures, or fixed elements. | It does now. |
| `&&`, a variable both declared and quantified, an ID with punctuation. | Repaired by code, only where there is one reading. |
| "Show there is no solution" was written as the negation of the conditions. | A prompt rule. |

## What a revision is allowed to do

The model that revises a draft could reach a passing object by weakening its own examples. Therefore:

- A revised specification is never approved in advance. `--approve-spec` pauses, and the message says why.
- The audit records each rejected draft as `REVISED_AFTER_REJECTION`, and the review shows it.
- Revisions are limited to two; after that the rejection stands.

## Limits

- **Sanity cases are a weak check of over-constrained statements.** About two thirds of accepted specifications, before
  and after, had no example that they are meant to accept. The gate now says so with `NO_ACCEPTING_EXAMPLE`. Reading
  the Lean statement remains the real check.
- The benchmark is small, its requests and references were written by the same author as the changes, and they use
  textbook phrasing. Expect lower success on long or unusual requests.
- One model was measured. Outcomes vary from run to run.
- The benchmark calls the formalizer directly. Preflight, which runs before it, gained a few phrasings for problems
  stated wholly in words ("two numbers whose sum is 10") and can still refuse others.
