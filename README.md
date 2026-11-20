# Lean verification of Alpöge's RH formalization

**Status as of 2026-11-20 19:45 UTC:** The published Lean formalization of the Riemann Hypothesis has passed a full build, a theorem-axiom audit, Lean kernel replay of every module, and replay of the complete exported proof by the independent Rust kernel `nanoda`. The canonical end-to-end `lake comparator` run was still in progress at the time of the [latest published verification record](https://math.mit.edu/~drew/grh/). This is a strong verification result for the *formal Lean theorem*; it is not a claim that the mathematical community has finished reviewing the argument.

## What was checked

The submission's `Main.lean` proves `riemannHypothesis : RiemannHypothesis`, using [Mathlib's definition](https://raw.githubusercontent.com/leanprover-community/mathlib4/v4.33.1/Mathlib/NumberTheory/LSeries/RiemannZeta.lean) of the standard Riemann Hypothesis. Four other headline theorems include corresponding claims about Dirichlet L-functions. “GRH” in this submission refers to Dirichlet L-functions, not every possible L-function. A separate local check found that the four submitted predicate statements matched independently written target statements by definitional equality; the headline `RiemannHypothesis` is Mathlib's own definition.

Andrew Sutherland's [verification record](https://math.mit.edu/~drew/grh/) reports:

| Check | Result |
| --- | --- |
| Build with Lean v4.33.1 and Mathlib v4.33.1 | All 175,187 modules compiled without errors |
| `#print axioms` for all five headline theorems | Only `propext`, `Classical.choice`, and `Quot.sound` appear in their dependencies ([audit log](https://math.mit.edu/~drew/grh/audit.log)) |
| `leanchecker` replay | All 175,187 modules accepted, with zero rejections |
| Independent `nanoda` kernel | Accepted the full 61.57 GB proof export, exit code 0 ([run log](https://math.mit.edu/~drew/grh/nanoda.log)) |
| Challenge statement export | SHA-256 matched the [Deicyde independent setup](https://github.com/Deicyde/riemann-hypothesis) |

The [original announcement and paper](https://alpo.ge/remark.pdf) describes the claim. The source archive used for this audit has SHA-256 `9631b4f020199e580ba86178cb56c6e9b09f690c2369a80dc4334aa93f49c7fc`. The exported full proof's SHA-256 is `5ea74b912147c5c93cc2b6d70cc727cf908df2f62ac6a20480a3fa02f6be244e`.

## Remaining checks and limits

At the record's last update, the full `lake comparator` run and Lean's default and paranoid kernel checks of the *export* had no final verdict. An earlier Comparator pass had already accepted the statement comparison and axiom check. Two other checkers declined because they do not support one reflexive inductive type in the proof; this was not a proof rejection. Sutherland notes that the build and export were produced without the sandbox required by Deicyde's protocol, so a sandboxed export hash comparison also remains open.

The separate local checks covered the theorem statements, source provenance, and a source scan. They did **not** complete a 175,187-module build or the independent kernel replays. Those full-run results are attributed to Sutherland's published logs. Formal kernel acceptance establishes that these precise Lean statements follow from the accepted axioms and definitions, subject to trust in the checkers and imported definitions. It does not by itself replace human mathematical review.
