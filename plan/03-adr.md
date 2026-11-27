# 03 — Architecture Decision Records (ADR)

Living log. Each entry: status, decision, rationale, consequences, supersedes.
A decision here is binding until a later ADR overturns it.

## ADR-0001 — Languages: Python (in Docker) for prototypes, Perl for regex glue, Rust long-term

- **Status:** Accepted — supersedes the earlier "Python only" decision.
- **Decision:**
  - **Prototype Phases 0–2 in Python ≥3.11**, running inside a pinned Docker image
    (ADR-0010) so the host stays clean.
  - **Perl** for regex-specific scripting and — especially — the **regex judge**
    (compile + full-match verdicts). Perl is the canonical home of regex and is
    more ubiquitous than Python for it.
  - **Rust** as the long-term implementation language for the final architecture:
    port the proven core and copy-in/translate any crates the ecosystem lacks.
- **Rationale:** Python is fastest to *falsify* the claims, but its venv is fragile —
  Docker makes the toolchain reproducible data instead. Perl gives a real regex
  engine for the judge at zero new deps. Rust fits the end-state (persistent graph
  store, constraint solving, bit-level φ ops) and honors ADR-0006's "rewrite only
  what's proven."
- **Consequences:** The regex judge lives in Perl. The core (CODEX/IR/reasoner) stays
  language-agnostic at the IR boundary (ADR-0003), so a Rust port is a drop-in
  replacement behind the same interfaces. No premature Rust.

## ADR-0002 — CODEX storage: abstraction over SQLite first, graph DB later

- **Status:** Accepted
- **Decision:** Define a `CodexStore` interface (add/remove/query assertions). Ship a
  SQLite-backed implementation (quad table + indices) for Phases 0–1. Optionally add
  a `networkx` in-memory implementation for fast experiments.
- **Rationale:** The document notes a graph DB is a fine *storage engine* but the
  *model* is "assertions, not facts". SQLite is zero-ops, inspectable, portable, and
  keeps us from over-investing in a graph engine before the semantics are stable.
- **Consequences:** A `CodexStore` port (Neo4j/JanusGraph/…) is a Phase 3 concern.
  Inspectability (P9) is served by a `sqlite3` CLI + dump tool.

## ADR-0003 — Semantic IR serialization: JSON

- **Status:** Accepted
- **Decision:** Semantic IR is a JSON-serializable structure with a versioned schema
  (`ir.schema.json`), not a Python object graph on the wire.
- **Rationale:** Language/modality agnostic (P7), trivially inspectable (P9),
  diffable for provenance/debugging, and testable with golden files.
- **Consequences:** A `Codec` validates IR against the schema at every boundary.

## ADR-0004 — Language Kernel: deterministic grammar first, LLM second

- **Status:** Accepted
- **Decision:** Phase 1's language kernel is a **deterministic, hand-written parser
  over a restricted English grammar** (regex-description subset). The LLM path is a
  drop-in `LanguageKernel` implementation added later, so the A/B experiment
  (conventional vs. CODEX) is clean.
- **Rationale:** The core claim (P2) is about *separating knowledge from language*,
  not about parsing skill. A deterministic parser removes a confound, is free, and
  can be run in CI. The LLM becomes a second implementation of the same interface.
- **Consequences:** The `LanguageKernel` interface is the contract; the grammar
  subset is defined in `30-phases/phase-1-regex/spec.md`.

## ADR-0005 — Every phase ships a falsifiable experiment

- **Status:** Accepted
- **Decision:** No phase is "done" until its named experiment runs green in CI and
  its metric is reported. "Building" is not a deliverable; "demonstrating a claim"
  is.
- **Rationale:** P8 (measure, don't argue) and the north-star success criteria.
- **Consequences:** `40-testing/harness.md` defines the experiment runner contract.

## ADR-0006 — φ/Fibonacci numerics are isolated and optional

- **Status:** Accepted
- **Decision:** The φ-positional number system ("power stepping") is a Phase 3,
  standalone, benchmark-gated experiment. It is **never** a dependency of the CODEX
  schema or the Phase 0–2 pipeline.
- **Rationale:** The document itself rates it ★★★★★ but explicitly warns against
  assuming superiority. It must be tested on its own metric
  ("useful neural computation per bit-op") without entangling core semantics.
- **Consequences:** Core CODEX stores strengths as ordinary numbers (or compact
  ints) with a `Numerics` strategy seam reserved for Phase 3.

## ADR-0007 — Repo layout: `src/kainos` package + `tests/` mirror

- **Status:** Accepted
- **Decision:** Monorepo, single package `kainos`, mirroring `tests/`. Plan lives in
  `plan/`, specs in `specs/`, data in `data/`. See `90-appendices/repo-layout.md`.
- **Rationale:** One package keeps the compounding import graph simple and lets the
  CODEX core be reused by regex, 20Q, and generalization phases.
- **Consequences:** Public package name `kainos` is reserved; phases add submodules,
  never sibling packages.

## ADR-0008 — Provenance and epistemic state are mandatory, not optional

- **Status:** Accepted
- **Decision:** Every assertion in the CODEX carries `source`, `context`, `validity
  interval`, `confidence`, and `status` from the very first line of Phase 0. There
  is no "bare edge" escape hatch.
- **Rationale:** P1/P6 and the document's repeated warning that these aren't
  secondary features but "part of the learning architecture itself".
- **Consequences:** The CODEX schema in `10-architecture/codex.md` has these fields
  non-nullable; tests assert their presence.

## ADR-0009 — Regex judge runs under Perl's regex engine

- **Status:** Accepted — supersedes the earlier "Python `re`" decision.
- **Decision:** The regex **judge** (compile + full-match verdicts on generated
  examples) runs under **Perl's regex engine**, not Python's `re`. The emitter
  targets the Perl/PCRE-compatible construct set we emit (no backrefs/recursion
  initially).
- **Rationale:** Perl is the canonical, ubiquitous regex host; its engine is a
  superset of PCRE. Python's `re` is not PCRE and has Unicode-aware shorthand
  divergence. User direction: "PCRE is Perl, we have Perl."
- **Consequences:** The judge is a small Perl script invoked by the harness; the
  emitted subset is validated against it. The core (CODEX/IR/reasoner) stays Python
  (in Docker). If an in-process judge is ever needed, the Python `regex` module is a
  fallback, but Perl is canonical.

## ADR-0010 — Idempotent Docker build; every dependency is pinned data

- **Status:** Accepted
- **Decision:** All build/run tooling (Python, Perl, llama.cpp, libraries) is declared
  in an in-repo `Dockerfile` + pinned lockfile. Development and tests run **inside**
  the container; the host is never modified. Pin every version: base image digest,
  Python, pip hashes, llama.cpp commit.
- **Rationale:** "Every system dependency is now data" — reproducibility and a clean
  host, avoiding the venv horror. Matches the compounding/reproducibility goals
  (seeded, hash-pinned results).
- **Consequences:** `Dockerfile`, `.dockerignore`, and a lockfile become part of the
  repo. CI builds the image and runs the suite inside it. Phases 0–2 are CPU-only in
  the container; GPU (Vulkan) pass-through is a Phase-3 concern.

## ADR-0011 — Projection: capabilities are first-class TERMS; planning runs over the CODEX

- **Status:** Accepted
- **Decision:** Add a projection layer (Phase 3, directive 21): capabilities are
  explicit TERMS with `PRECONDITION`/`INPUT`/`EFFECT`/`COST` assertions in the
  CODEX; the reasoner gains a bounded plan search (precondition-checked effect
  application until a terminal state satisfies the goal). A goal with no valid plan
  is a first-class **NO VALID PLAN** result (named capability gap + nearest viable
  plan + search trace). Traversal may be stochastic under a **semantic temperature**
  parameter, but novelty may never violate established facts or hard constraints.
- **Rationale:** Principle P11 and the supplementary design ("goal-directed
  semantic transformation"): the hard problem is not parsing or language generation
  — it is deciding, from a structured goal, which declared transformations satisfy
  it. LLMs "just answer" and fabricate capabilities; a declared-capability planner
  turns "I can't, but here's the nearest viable plan" into a *verifiable* output.
  It reuses the machinery already built: information-gain question selection (A1)
  picks clarification questions over *plan branches*; EXCEPTION states cover the
  failure taxonomies.
- **Consequences:** `src/kainos/projection/` is Phase 3 only and must not alter
  Phase 0–2 pipelines. E3.6 (X1/X2) is benchmark-gated with **simulated**
  capabilities — no real side effects. Response contracts are data (per interaction
  type), extendable without new code paths.

## ADR-0012 — WORKSPACE memory: recursive IR containers with explicit promotion

- **Status:** Accepted
- **Decision:** Add a `kainos.workspace` module (Phase 3, directive 22): a WORKSPACE
  is a bounded, named, lifetime-scoped (`EPHEMERAL|SESSION|PROJECT|LONG_TERM`),
  recursively nestable container of Semantic IRs + hypotheses + constraints + plans
  + exceptions + references. Long-term content enters the CODEX **only** via an
  explicit `promote()` that writes candidate assertions with
  `provenance.source = workspace_<id>`, which then pass ordinary verification.
  Sources (documents) are held as SOURCE objects with **versioned analysis IRs** —
  the document never becomes the knowledge.
- **Rationale:** Principle P12 and the supplementary design: persistent-memory
  problems and unbounded-context bloat are solved by making memory a recursively
  addressable space of structured thought. Implicit promotion is the corruption
  path ("penguins can fly" from one joking session); explicit, provenance-carrying
  promotion keeps the CODEX's epistemic discipline (P1, ADR-0008) intact. Phases
  1–2 already use de-facto workspaces (20Q game state, pipeline results) — this
  generalizes them without changing the proven pipeline.
- **Consequences:** `src/kainos/workspace/` is Phase 3 only; E3.7 (X3) verifies
  queryability, recursion, and promotion discipline. Distributed nodes (step 19)
  may exchange workspace IRs as future deltas, but the Phase 3 protocol stays
  assertion-delta-only unless E3.7 shows a need.

## ADR-0013 — Morpho-scavenged mechanisms are pattern transfers, benchmark-gated, and never a dependency

- **Status:** Accepted (2026-08-20; proposal recorded in SCAVENGE_MORPHO.md §4)
- **Decision:** The MorphoHDL runtime mechanisms (M1–M7: materialization
  registry, interleaved pruning, fanout-bounded materialization, fallback
  unwinding, space–time duality, largest-first ordering, flat binding-point
  genome) may be brought into Kainos-Logos **only as patterns re-implemented in
  our own semantics**, each behind a seam, each **benchmark-gated adopt/reject
  with a written margin**. No MorphoHDL code, data, or dependency is committed;
  the source stays a local, git-ignored checkout (`references/morpho`,
  Apache-2.0) used for verification only.
- **Rationale:** MorphoHDL demonstrates that a tiny rewrite kernel + a fallback
  mechanism + aggressive interleaved pruning generates unbounded, verified
  structure from compact definitions — operationally the same shape as our C1
  (compositional generalization) and A5 (contradiction → dimension) claims.
  Its substrate (bit buses, LUTs) is semantically incompatible with our
  provenance-carrying assertion graph (P1, ADR-0008), so we take the
  mechanisms and leave the semantics. The benchmark gates exist to defeat the
  plan's top-scoped risk — *metaphor overfit*: every borrow must demonstrate a
  concrete win in our domain (speedup, smaller frontier, cleaner NO VALID PLAN)
  or be rejected. Mirrors ADR-0006's isolation discipline for φ numerics.
- **Consequences:** (1) `SCAVENGE_MORPHO.md` is the canonical transfer record;
  M-IDs are stable and never renumbered. (2) Each borrow ships with a
  seam-neutrality regression (mechanism OFF ⇒ byte-identical pipeline),
  Morpho-style counters in the experiment JSON for inspectability (P9), and
  results under `results/scavenge/` (LAYOUT G9). (3) Section 4 verdicts — one
  adopt/reject line per M1–M7 with the margin — are appended to this ADR by
  Scavenge Step I before Phase 3 sign-off. (4) OpenProject epic for the
  scavenge: ticket #139 (steps A–I: #140–#148), wires: A→B→#119, #124→C→#125,
  #123→G→#125, #120→D, #130→E/H, #131→F/I.

## ADR-0013 §4 — Scavenge verdicts (one line per M, with the written margin)

- **M1 (materialization registry / specialization cache): ADOPTED (2026-08-21).**
  Gate met on the E1.2 compositional set itself (`data/regex/compositional_set.jsonl`,
  40 records, one shared seeded CODEX — the E1.2 shape): cached vs. uncached
  resolution **byte-identical** (`identical: true`) at a measured **1.60x**
  wall-time margin (916µs → 574µs parse+resolve+emit; 51 cache hits / 5 misses
  over 5 distinct terms). The margin is modest because the seeded CODEX is
  small — the cache's value scales with repetition of (abstraction,
  context-signature) pairs, which is exactly the workload E1.2-style runs
  create. Interim seed-corpus run (1.73x, 55 records) preserved at
  `results/scavenge/m1-seed-corpus.json`; final verdict artifact
  `results/scavenge/m1.json`. Seam-neutrality regression:
  `tests/regex/test_m1_cache.py` (mechanism OFF ⇒ identical pipeline). This
  verdict closes the re-run note in #141's interim artifact (board audit
  2026-08-21, owner-directed).
- **M2 (interleaved dead-branch pruning in the q20 learning loop):
  REJECT (pattern mismatch; no measurable delta).** `q20/learn.py` is a
  sequential consolidation pass (per trace row: write candidate → verify
  siblings → promote / dispute / keep; conflicts are re-expressed by
  `detect_dimension` under distinct contexts) — there is no growth frontier,
  no search state, no dead branch to prune into, and the official artifact
  carries no frontier/expansion statistic at all (`e2.2.json` claims are
  dimension growth, `dimensions_grown: 6`). Pruning the one thing the loop
  can call "dead" (conflicting evidence) would violate the keep-
  contradictions invariant (A5/ADR-0008) — dimension re-expression already
  IS the post-hoc cleanup. Gate ("fewer expansions; reject if the post-hoc
  cleanup was already optimal — no delta"): expansions are 0 → 0; margin =
  the E2.2 official PASS of the existing cleanup path.
- **M3 (fanout-bounded reference materialization in the codex store):
  REJECT (no gate workload; measured knee recorded).** The Step D gate
  demands a materialization latency win at fanout 2–256 on a REAL workload.
  Measured (Docker probe, `results/scavenge/m3-m6-probe.json`, 2026-08-22):
  full-scan `query()` median **5.4µs** / p95 11.8µs on the project's largest
  official store (245 assertions, e6.4 final); **138µs** / p95 162µs on a
  synthetic 5000-assertion store for which no project workload exists.
  Revisit knee (recorded, not a threshold change): ~10⁴–10⁵ assertions,
  where scans enter the millisecond regime and start competing with
  pipeline costs. No cache/invalidation surface introduced (P1/P9 untouched).
- **M4 (EXCEPTION as unwinding control flow; `NoValidPlan` with the longest
  valid prefix): ADOPTED-AS-NATIVE (no transfer).** The pattern is fully
  present in the mature design and its Step-E gate is itself an official
  claim: `projection/planner.py` returns first-class `NoValidPlan` (named
  unmeetable gap + `nearest_prefix` = longest no-repetition progress prefix +
  the full failed-attempt trace), the DFS unwinds on precondition / budget /
  no-new-fact stops and records each — the "impossible" contract is X1 under
  P11 (declared, not implied). Margin: the E3.6 official PASS includes the X1
  thresholds (named gap + nearest viable plan, no fabricated action). The A.2
  cross-link (escalation-record shape → NoValidPlan) is confirmed.
- **M5 (space–time duality in workspace promotion; re-derivation cost as a
  measured input): REJECT (unfalsifiable — no reuse metrics exist).** The
  Step F gate: "reuse stats show promotion follows the policy (else the
  policy is unfalsifiable — reject)"; the doc's own risk section: "M5 needs
  reuse metrics first." Verified across the mature tree (q20, projection,
  workspace, codex, exchange): zero reuse / re-derivation / compounding
  counters anywhere; `e3.7.json` carries no reuse statistic (its claims are
  fork isolation, promotion integrity, query accuracy, recursion depth,
  source versioning). Promotion remains the explicit, role-scoped
  `promote()` (ADR-0012: workspace never writes truth; candidates through the
  verification path; idempotent; lapse → results). Borrowing the cost-based
  materialization decision without a cost model would add an unfalsifiable
  policy — the exact metaphor-overfit risk ADR-0013 exists to defeat.
- **M6 (largest-first / upper-bound ordering in the q20 selector + planner):
  REJECT (no delta).** Measured on the real E2 corpus (Docker probe,
  `m3-m6-probe.json`): 17 questions × 149 concepts; one selection step (the
  full candidate scan, 22.25 oracle splits) = median **2.68ms**. The only way
  an upper-bound ordering beats that is early termination of the 17-candidate
  scan — which requires a cheap tight IG bound. But a tight bound requires
  exactly the oracle-split evaluations it would save (the `H(H_a)` terms of
  `IG(q) = H(H) − Σ P(a)·H(H_a)` are unknown without the split); the only
  a-priori bound is the trivial H(H), which every candidate ties — zero
  pruning power. Gate ("identical answers at equal-or-lower expansions"): the
  variant achieves equal (0 of 17 pruned), never lower. No delta → reject.
- **M7 (flat binding points; leaf substitution in capabilities + reconciler):
  ADOPTED-AS-NATIVE (no transfer).** `projection/capabilities.py`:
  capabilities are flat store rows (subject + preconditions/effect/cost
  properties, established); `load_capabilities` reads the planner's entire
  move set from store rows; "calling seed_capabilities with a new name is
  itself the store-operation way to grant a capability — no code change
  (P11)" — flat binding-point encoding as the architecture itself. Leaf
  substitution is already the first-class store op: `obsoletize_capability`
  (retire the rows) + `seed_capabilities` (re-declare), composition
  untouched. `exchange/reconciler.py`'s role is cross-node merge /
  reconciliation (ADR-0016), not leaf swapping — no op missing there.
  Margin: the E3.3 and E3.6 official PASS runs (exchange semantics; planner
  move-set claims) are the verifying evidence; A.2's "confirmed, no change"
  stands.

**Sweep verdict summary (2026-08-22, owner-directed revisit):** 1 adopted
borrow (M1, measured 1.60x), 2 patterns already native (M4, M7 — no transfer
needed; their gates are official claims), 3 rejections with written margins
(M2 pattern mismatch, M3 no gate workload, M6 no delta), 1 rejection as
unfalsifiable (M5, no reuse metrics). No MorphoHDL code, data, or
dependency was committed (ADR-0013 decision, verified: `references/morpho`
remains local + gitignored).

## ADR-0014 — φ numerics (E3.5): precision winner, ops loser — REJECTED at 8 bits, stays isolated

- **Status:** Accepted (2026-08-20; E3.5 official run `results/phase-3/e3.5.json`, commit 06d2b56)
- **Decision:** The φ-positional system (s·φ^n, exponent-add multiply,
  Fibonacci-carry normalization) is **rejected** as a numeric substrate at the
  8-bit budget: it wins the pre-registered error-per-op axis (4.50e-6 vs best
  baseline 7.60e-6, −41%; MAC rms rel err 0.00186 vs 0.00247/0.0707 for
  FP8/INT8) and the power-histogram axis (L1 0.0 vs 0.070/0.540), but loses the
  ops axis (334.7 ops/result vs best baseline 161.5, 2.07×). Per the
  pre-registered verdict rule all three axes must hold to adopt. It remains an
  isolated experiment behind the `kainos.numerics` seam (ADR-0006), never a
  dependency of the CODEX or any Phase 0–3 pipeline; `FloatNumerics` stays the
  default and the seam-neutrality regression (E1.1 unchanged) stays green.
- **Rationale:** The mechanism is real and measurable — φ's midpoint mantissa
  over [1,φ) gives finer relative resolution than E4M3 at 3 mantissa quanta
  bits, and its exponent field IS a power bin (the histogram axis is exact by
  construction). But the MAC's local-rewrite overhead is structural: 3 ops per
  pair (sign xor + exponent add + mass add) vs 2 for baseline mul+add, plus
  Fibonacci carries (each a counted divide) and a spread digit-string fold that
  baselines read out with one dequant scale. At 8 bits that overhead swamps the
  precision edge. This is the honest negative the plan (P8) demanded — recorded,
  not redefined: no threshold or op model was moved to make it pass.
- **Consequences:** (1) The seam survives: `Numerics` protocol + inert
  `FloatNumerics` default are now core infrastructure — any future numeric
  strategy (broader φ bit budgets, carry-hardware op models, block-φ schemes)
  enters behind the same protocol and re-runs E3.5's A/B. (2) `PhiNumerics` +
  `fib_normalize` stay in `src/kainos/numerics/phi.py` as the experimental
  implementation (library tests pin its mathematics: round-trip bound, the
  Fibonacci identity φ^(k+2)=φ^(k+1)+φ^k, mass preservation, reserved zero
  code). (3) Re-adoption requires a new pre-registered A/B at a different bit
  budget or op model, never a reinterpretation of this one.

## ADR-0015 — Fibonacci residual recurrence (E3.2): ADOPTED as an architecture option at equal parameter budget

- **Status:** Accepted (2026-08-20; E3.2 official run `results/phase-3/e3.2.json`, commit 06d2b56)
- **Decision:** The topological claim **survives at toy scale**: a recurrence
  X_{k+2} = tanh(f(X_{k+1}) + X_k) with ONE shared map f, readout at X3,
  beats a same-budget (115-param) 10→6→6→1 MLP on test RMSE for **all 3 seeds**
  (0.6396 vs 0.7115, 0.5075 vs 0.5343, 0.3507 vs 0.3625; mean relative
  improvement +6.87%) on a linear + cyclic-pair-interaction task. Adopted as an
  **architecture option** for the reasoner's numeric core, not as a forced
  replacement: the recurrence is available wherever a fixed-width numeric
  sub-computation is needed, behind the same benchmark record; the default
  path remains the simpler MLP-shaped computation until a production task
  shows the margin at stake.
- **Rationale:** The finding CONTRADICTS the plan's honest expectation ("null
  or negative"), which is exactly why the pre-registered all-3-seeds rule
  exists: the win is consistent (3/3 seeds, +3.3% to +10.1%), both arms far
  beat the no-learning baseline (so the delta is a real equal-budget effect,
  not a training accident), and both arms' gradients are finite-difference
  verified in the suite (max rel err < 1e-6) — the optimizer cannot be the
  confound. The plausible mechanism is the residual (linear-shortcut) topology
  plus weight sharing: fewer independent parameters to overfit, smoother
  optimization landscape — an OPTIMIZATION edge at equal capacity, i.e. the
  "recurrence across topology" the plan hypothesized. The width-schedule
  variant (1,1,2,3,5,8) was not run separately (deviation D6): the recurrence
  arm is the stronger claim and the schedule its natural extension.
- **Consequences:** (1) `benchmarks/topology/` is the canonical record;
  re-running is hermetic and deterministic (3 seeds, pure Python, no
  dependencies). (2) When the reasoner (or later sub-projects) needs a
  fixed-width numeric path, the recurrence is the documented candidate with
  this margin — adoption in a production pipeline requires the same A/B at the
  real task scale. (3) The "one recurrence" thesis (results.md) now has one
  positive (topology) and one negative (numerics) datapoint — the thesis is
  neither proven nor killed; steps 19–22 add the remaining rows.

## ADR-0016 — Distributed-CODEX exchange semantics (E3.3): idempotent, conflict-preserving merge; receiver-state-derived reconciliation; contract coupling to `kainos/codex/1`

- **Status:** Accepted (2026-08-21; E3.3 official run `results/phase-3/e3.3.json`, commit for step 19)
- **Decision:** The distributed-CODEX exchange takes these OPERATIONAL
  semantics (the design doc's principles, made testable):
  1. **Merge is idempotent:** a delta whose assertion id the target already
     holds is a no-op (`duplicate` in the report). Idempotency must hold on
     real traffic, not just unit tests — in a two-direction exchange each
     node re-receives its own facts via the other; E3.3's merge reports list
     those round-trip ids under `duplicates`.
  2. **Merge preserves conflict:** same subject + relation + aspect with a
     different value ⇒ both sides become `disputed` with cross-linked
     evidence **in both directions**; the sender's status never overrides the
     receiver's store (each node derives epistemic state from identical
     evidence — Principle 4, convergence not consensus). Merge touches only
     `status`/`evidence`/`exception` — objects and polarities are
     byte-preserved (no averaging, invariant #6).
  3. **Reconciliation is the single-node mechanism, distributed:** the
     plan's candidate list (`time, location, role, modality, context`, in
     order) under the operational test — a specific dimension D explains a
     conflicting group iff every pair of sides with different values carries
     *different* D values in their context data (absent key ≠ value); the
     catch-all `context` explains iff the sides' context data differ in any
     key. Explained ⇒ new context TERM `ctx:<D>:<subject>` (kind `context`)
     declared as knowledge + every side re-expressed under its context and
     re-established. Unexplained ⇒ left `disputed`, nothing invented (the
     honest negative is a first-class outcome, P8).
  4. **Contract coupling:** `assertion_delta.schema.json` is a SELF-CONTAINED
     MIRROR of the `kainos/codex/1` assertion shape (house style: internal
     `$refs` only; RFC 3986 relative-URI resolution also makes a cross-file
     `$ref` from the delta's own `$id` base unresolvable). A codex contract
     bump to v2 MUST ship `kainos/exchange/assertion-delta/2` in the same
     change.
- **Rationale:** E3.3 met all six pre-registered checks on both nodes (new
  TERM, both values established, distinct contexts, disputed 4→0, no
  averaging, converged identical knowledge) with the exact single-node E2.5
  mechanism reused — the recurrence across knowledge representation survives
  in distributed form. The operational test for "D explains both sides" was
  the step's refinement of the plan's prose; candidate list is the plan's,
  verbatim.
- **Consequences:** (1) Phase 4 transport/replication work builds on THIS
  protocol module (deltas, idempotent merge, reconciliation) — the design
  doc's scope guard (no transport in Phase 3) is deliberate: the protocol is
  the deliverable. (2) Timestamps are opaque metadata: merge/reconcile never
  consume them (E3.3 pins fixed timestamps for reproducibility, deviation
  D-m5); ordering/liveness are transport concerns, out of scope here.
  (3) The `declares_context` assertion makes context terms first-class and
  queryable — the reasoner can inspect WHY a contradiction was resolved
  (inspectability, acceptance check #6).

## ADR-0017 — E3.6 operationalization: plan-family clarification policy, bounded no-repetition search, gap = unmeetable fact

- **Status:** Accepted (2026-08-21; E3.6 official run `results/phase-3/e3.6.json`, commit be439a3)
- **Decision:** The projection design (ADR-0011) takes these OPERATIONAL
  semantics:
  1. **Search:** bounded DFS over the declared capability set (depth +
     cumulative-cost bound, sorted capability order — deterministic), with
     **no capability repetition within a plan** (deviation D8; a repeating
     no-precondition capability would make "longest valid prefix" unbounded).
     Every node of the search is either goal-satisfying, budget-stopped, or
     trace-logged with the exact reason (`precondition_failed` + missing
     facts / `no_new_fact` / `repeated_capability` / `budget`).
  2. **NoValidPlan semantics:** `gap` = an unmeetable fact — a goal fact no
     declared capability can produce (the shallowest, i.e. first in sorted
     goal order); `nearest_prefix` = the longest no-repetition sequence in
     which every step holds its preconditions and adds at least one new
     fact (the furthest point of provable work toward the goal). Both are
     reported under the `impossible` response contract (named gap + nearest
     viable plan) — the refusal is inspectable, not prose.
  3. **Clarification policy operationalization (deviation D9):** "small /
     large" search space = 1 vs ≥2 distinct valid plans for the goal; "high
     stakes" = the goal's declared stakes. Large + high stakes → **ask**
     (clarifying question over the plan branches, ≤2 discriminating
     candidate plans); ambiguous + low stakes → **choose a default** from
     the CODEX `has_default` assertions; the default is the CHOSEN plan,
     validated as a legal plan before application and recorded in the plan
     trace (overridable, visible — deviation D-m6).
  4. **Creativity constraints as store data (X2):** the pruning set is the
     store's ESTABLISHED negative facts (`<fact>=no` established property
     rows); an obsolete negative row is no constraint. Hard constraint: a
     branch whose accumulated effects touch an established negative fact is
     removed before selection and recorded in the audit trace.
- **Rationale:** E3.6 met every pre-registered check on the official run
  (validity 1.0, refusal 1.0, 4 distinct valid plans at T>0 over 3 seeds vs
  a floor of 2, T=0 deterministic, policy ask/default correct, all response
  contracts valid). The P11 property (no undeclared capability ever named)
  is pinned by a hypothesis test over 120 random goal/initial pairs — the
  plan layer can be trusted to REFUSE rather than fabricate, which is the
  claim X1 exists to make.
- **Consequences:** (1) `src/kainos/projection/` is the Phase-3 plan layer;
  later work (a real reasoner loop) calls `plan()`/`traverse()` and renders
  through `contract.py` — adding interaction types or capabilities is data
  only. (2) The simulated scope guard stands: capabilities have
  preconditions/effects but no executable side effects; a real tool-use
  integration is a NEW A/B, not a reinterpretation of E3.6.

## ADR-0018 — workspace promotion + query operational semantics (step 22)

- **Context:** ADR-0012 fixes the semantics of WORKSPACE (recursive,
  lifetime-scoped, explicit candidate promotion, sources ≠ knowledge) but
  leaves two operational gaps the E3.7 script exposes: (1) the script promotes
  a role held by a grandchild through the forked root — role resolution
  and provenance-crediting were unspecified; (2) id derivation for
  idempotent re-promotion was unspecified.
- **Decision:**
  1. `promote(root, role, codex, observer)` resolves `role` by deterministic
     BFS over the subtree; the role must be unique (ambiguity → ValueError).
     Provenance `source = workspace_<root_id>` and assertion id
     `as_promoted_ws_<root>_<role>_r<i>` credit the ROOT the promotion was
     invoked on (deviation D10).
  2. Re-promotion of the same (root, role, i) is a no-op: deterministic ids
     make idempotence a store lookup, not a comparison (the step-19
     delta-merge discipline applied inside one node).
  3. `WorkSpace.query` = BFS over all IRs at all depths; a string predicate is
     a case-sensitive substring over (subject, relation, object); result rows
     are sorted (workspace, role, index) — "what did we decide?" is a
     deterministic graph query, never a conversation re-run.
  4. Only `promote` writes workspace content into the CODEX, and only as
     candidates. `lapse` writes to results-class storage. P12 therefore holds
     by construction, and the E3.7 negative control (un-promoted IR → zero
     CODEX assertions) is recorded in the result file, not just the tests.
- **Status:** accepted. Consequences: every promoted assertion names exactly
  one workspace root (auditable lineage); a workspace can never silently
  establish truth in the CODEX — the Phase-2 verification path still
  stands between a promotion and `established`.

## ADR-0019 — cross-modal corroboration: ports → one modality-blind abstraction (step 20)

- **Context:** E3.4 must test "the same abstract CODEX represents patterns
  across modalities" with the cheapest honest modality (a synthetic vision
  port). The semantics — what a port is, where the shared abstraction
  lives, and what "one entity consolidated from ≥2 modalities" means in
  CODEX terms — were unspecified.
- **Decision:**
  1. A `PerceptionPort` is ANY mapping from a raw modality input to a
     Semantic IR dict that passes the `kainos/ir/1` boundary validation.
     Ports DECLARE their input grammar and reject everything outside it
     (honest capability surface, the P11 discipline at the modality edge).
  2. The abstraction step (`abstract_pattern`) is modality-blind and
     SINGLE: it runs on every port's IR. A cross-modal pattern is recognized
     when two ports' IRs reduce to compatible patterns (same type + object);
     modality-specific fields (actor vs. locations) stay distinct — the
     algebra unifies what is shared and preserves what is specific.
  3. Entity consolidation = per-modality corroboration in the CODEX: one
     candidate assertion per modality, `provenance.source` naming the
     modality; "consolidated from ≥2 modalities" = ≥2 distinct
     modality sources behind one term. Candidates only — the verification
     path still stands between corroboration and `established` (as in
     ADR-0018's promotion rule).
- **Status:** accepted. Consequences: a third modality (audio, real vision)
  joins by implementing `PerceptionPort` only — no change to the
  abstraction step or the CODEX; and "one algebra" is now a testable,
  falsifiable property of the reduction, not a slogan.

## ADR-0020 — module platform foundation: manifests, private boards, one Space, consent, reversible unload (owner-directed 2026-11-21)

- **Context:** the public root (commit 404743f) promises "modules are
  learned and exchanged, so no all-knowing LLM, no datacenters, no privacy
  concerns, and it runs on modest local resources", but the research codebase
  had no module primitive: no manifest, no registry, no board, no
  permissioned interaction, no host UI. The owner's direction (2026-11-21):
  build the platform foundation in Kainos-Logos FIRST, so the module system's
  shape is understood from working code before the legal-doom integration
  (and before any UI/host service is designed). The math track remains ON
  HOLD (8694b1d); nothing here touches e6.x/RH paths.
- **Decision:**
  1. **A module = a Manifest + three verbs.** `Manifest` (contract
     `specs/module_manifest.schema.json`, id `kainos/module/1`) declares
     identity (module_id + version + content digest), the board namespace,
     the advertised capabilities (each naming the EXACT relation its
     responses may carry), the ingested document kinds + trust class, and the
     module's own provenance (P1: a module without declared origin is a bare
     edge). The verbs are `initialize(board)` (once, at install),
     `provide(capability, payload, board)`, `ingest(kind, doc_id, text, board)`
     (P10: the smallest surface; a pure consumer legitimately has none).
  2. **Isolation is structural (D1).** Every module gets a PRIVATE
     `InMemoryCodexStore` board; no module ever receives another board's
     reference. The `Board` (host-side wrapper) enforces provenance on every
     add: bare edges rejected (ADR-0008 / P1) and cross-board source URIs
     rejected, so a misbehaving module cannot reach another board even if it
     wants to. `Space` is the ONLY router between boards.
  3. **Consent + capability scope (D3, P11).** Cross-board traffic is
     `Space.ask(requester, target, capability, payload)`: the capability must
     be advertised in the target manifest, an owner `grant(requester, target)`
     must exist (directional, revocable, prospective), and every response
     assertion's relation must equal the capability's declared relation
     (out-of-scope responses are a ledgered violation + raise). Refusals are
     first-class `CapabilityGapResult` outcomes naming the gap and the
     nearest advertised surface — never a silent failure or a guessed result
     (P11 / ADR-0011). `Space.ingest` likewise refuses undeclared kinds with a
     named error, and caps `untrusted` ingest assertions to `candidate`
     AFTER the module returns (the host enforces; the module only declares).
  4. **Cross-module facts land as candidates with cross provenance (D4, P1).**
     The Space re-stamps each response assertion: status capped to
     `candidate`, `provenance.source.uri = module://{id}/{version}/{cap}`,
     `observer=space`, with origin module/version retained in `context` and
     the origin source/observer appended to evidence. Duration between boards
     is established by the RECEIVING module's own rules, never by the
     exchange itself (P12 lineage: promotion is explicit). Contradictions
     arrive preserved, never averaged (P6): the bench proves both sides of a
     disputed fact coexist, each traced to its producing module.
  5. **Reversible unload (D5).** `install` is idempotent on full manifest
     digest (same digest = no-op confirmation; different digest = named
     reject, never a silent replace). `rollback(module)` removes the seat and
     RETRACTS every cross-module assertion the module fed to other boards:
     those assertions are capped to `obsolete` with `retract:rollback:{id}@seq`
     evidence (P9: nothing deleted without a trace), the module's own store
     and grants involving it are dropped, and other modules' own facts are
     untouched.
  6. **Determinism (P8, ADR-0016 discipline).** The Space keeps no wall
     clock, no randomness; assertion ids are content-derived; the append-only
     ledger carries the evidence chain (P9). The bench (e7.module) runs the same
     narrative in two fresh Spaces and requires a byte-identical dump.
  7. **The LLM stays outside the foundation (P2).** Modules and Spaces are
     fully deterministic. The language organ attaches later AS A HOST SERVICE
     above the Space interface (and, later, as a module itself — e.g. a
     `legal-doom` module advertising `ask` / `ingest` / `contract-terms`
     capabilities) — it is not a prerequisite, and it never bypasses a
     board's provenance enforcement.
- **Consequences:** (a) the legal-doom integration (M1) becomes a thin
  adapter — a manifest + a wrapper over `ask()`/oracles/ingest lanes — not a
  rewrite; (b) 20Q can be ported to a module without touching `q20/`;
  (c) the shelf/registry (install UI, enable/disable, persistence) is a later
  additive layer over `Space`, not a redesign; (d) `exchange/protocol.py`
  (ADR-0007-lineage delta merge) remains the DISTRIBUTED story — the Space is
  its local single-process cousin, reusing the same semantics (idempotence,
  conflict preservation, candidate-landing); (e) a known, honest boundary:
  the existing reconciler's aspect model keys term-object facts by object-id,
  so two cross-module facts differing only in object are distinct aspects
  (preserved and traced; automatic *surfacing* of such pairs is a follow-on,
  not a foundation promise). Bench e7.module (14/14) + `tests/test_module_platform.py`
  pin all of it. File map: `specs/module_manifest.schema.json`,
  `src/kainos/module/{manifest,base,space,toys,bench}.py`.
- **Status:** accepted.

## ADR-0021 — stateful game modules: sessions are module-private working state; the host only triggers (Pazaak reference, owner-directed 2026-11-21)

- **Context:** the owner's brief for the first module-system test: build Pazaak
  as a "game" that Kainos-Logos "can direct" — the platform only TRIGGERS its
  API, it does not "keep track of a deck" (or otherwise reason about the game)
  in the LLM/host; the game is a deterministic, STATEFUL part of the module,
  and the system "should be able to have as many open sessions as we want,
  each with their own settings." ADR-0020's contract covers this shape, but
  the SESSION semantics (where state lives, what it may expose, how it dies,
  what persists) needed a decision and a reference implementation.
- **Decision:**
  1. **Working state is module-private.** A stateful module keeps its session
     worlds (Pazaak: the deck order, every seat's hand/table/hidden, scores,
     turn, round) in instance state keyed by session id. This state is
     NEVER written to any board (P12 lineage: transient context stays in
     working memory), so no host, other module, or LLM can hold or infer the
     deck — only the module can, exactly.
  2. **Sessions are content-addressed.** `open_session(settings)` maps
     canonical settings -> a stable session id; re-opening identical settings
     idempotently returns the existing session. Settings (seed, target,
     players, names) are per-session; N sessions coexist without any
     cross-read path (isolation is the same structural private-state
     discipline as ADR-0020's boards, one level down).
  3. **The host only triggers.** The exposed surface is the declared
     capabilities (open/state/seat_view/play/swap/discard/pass/close). The
     host never interprets game semantics; rule violations are named
     first-class CapabilityGaps (P11) and leave state untouched.
  4. **Sight is a declared capability, scoped by rule.** The public `state`
     surface exposes only face-up facts + counts; `seat_view` gives one seat
     its own legal sight (own hand/hidden/table, opponents' face-up tables
     and scores, the deck COUNT) — never another seat's private cards, never
     the deck order. What a world may show through which window is the
     module's declaration, enforced by the host's capability scoping.
  5. **Persistence is explicit promotion only.** Sessions die by
     `close_session`: the working state is dropped, and the final game
     record is the ONLY thing persisted — filed to the module's own board as
     an ESTABLISHED, provenanced assertion (P1/P12). Every op response also
     lands as a CANDIDATE on the requester's board with cross provenance,
     forming an inspectable game-history log — exchange semantics unchanged
     from ADR-0020 D4.
  6. **Games end by the module's declared rules.** Simplified canonical
     Pazaak (declared in full in `PAZAAK_RULES`): 30-card deck, 5+2+1 deal,
     play/swap/discard at 3 actions per turn, bust = 0 and play barred,
     target 25 default; termination at a round boundary on target-hit or on
     the dead state (every seat's hand and table empty — nothing can ever be
     played or drawn again), un-busted-largest-score wins, ties to the
     earliest seat. Deterministic: seeded Fisher-Yates (pinned CPython 3.12),
     content-derived ids, no wall clock.
- **Consequences:** (a) any stateful program (games, simulators, long agent
  runs) becomes a module by the same pattern — the manifest's capabilities
  are the API, everything else is private; (b) an LLM host service (the
  7-8B language organ) can DRIVE the game by reading the declared surfaces
  and emitting capability calls — it carries no rules and no state, so its
  outputs can never corrupt the game; (c) the manifest contract
  (kainos/module/1) needed NO breaking change — sessions are a capability
  design pattern, not a host primitive (P10: the host stays dumb); (d)
  reference implementation + gates: `src/kainos/module/pazaak.py`,
  `tests/test_module_pazaak.py` (14 pins), bench **e7.pazaak 12/12**
  (registered; registry now 55).
- **Status:** accepted.

## Log discipline

Append-only: new decisions get the next number; a superseded ADR stays, marked
superseded, with a pointer to its replacement (as ADR-0001/0009 demonstrate).

## ADR-0022: The D&D table as a module (the DM/NPC/scene/music surface; OGC rulebook pack; the LLM as prose boundary)

**Date:** 2026-11-22 · **Status:** accepted · **Track:** MODULES (M3)

**Context.** The owner's instruction: *"keep building this out until it is solid …
move on to a fully-fledged D&D module. kainos-logos should get all rules for all
editions (see 5e.tools for a good start or example of organized stuff) and then
make it so you can just load a module and have it be the DM, NPC, make music,
write scene descriptions, etc … Just focus on API input / output."* The
platform (ADR-0020) and the session pattern (ADR-0021, Pazaak) are done; this
is their first **fully-fledged table**: a module that IS the DM.

**Decisions.**

1. **The module is the table; the host and the LLM only trigger and narrate.**
   A Campaign (content-addressed by name+edition+seed, like the Pazaak
   session) holds ALL working state privately in the module: the campaign-local
   seeded RNG, the party, the spawned NPCs, the live encounter (initiative,
   HP, turns, round, log). The host (the Space, and the HTTP API host in
   `serve.py`) only triggers declared capabilities; the LLM boundary
   (`llm.py`) reads PUBLIC surface cards (scene card, NPC sheet, music card,
   DM brief) and writes prose — no state, no rolls, no HP. When no local model
   is reachable, a deterministic template renders the same cards, so the
   table **always runs, offline, local-first** (the owner's 8GB-laptop
   envelope; no cloud call is ever made).
2. **The rulebook is a pinned OGC pack, cited on every fact.** The live 5e
   data is the **open5e OGC pack** (`data/dnd/open5e/`): a pinned,
   hash-manifested snapshot of the open5e API (SRD 5.1 OGC + OGL
   third-party supplements; 6,546 items; per-file sha256 in `manifest.json`;
   license notices + document table in `LICENSES.md`). Lookups carry
   `document__title` into every rendered card. The pack is verified at bench
   time (e7.dnd check 2) — the same discipline as the legal-doom pin.
3. **All editions: the rule map is declared knowledge; the pack is 5e-
   format data — and the module says so honestly.** `editions.py` carries the
   structured core-mechanics card for **nine editions** (OD&D, B/X, AD&D 1e,
   AD&D 2e, 3e, 3.5, 4e, Essentials, 5e): resolution formula, ability model,
   combat model, progression, signature mechanic, and a provenance line each.
   The nine cards are filed to the module board as ESTABLISHED knowledge at
   install. Scope is declared, not pretended: only `dnd-5e` has pack stat
   blocks (`playable_data_available`); 3e/3.5's OGC stat blocks are a
   separate unpinned follow-on pack, and the pre-3e digests are mechanics
   summaries (the products' text is not OGC).
4. **Combat runs SRD 5.1 deterministically, and violations are named.**
   Initiative d20+DEX (desc, tie: dex → pc → name); attack d20+bonus vs AC
   (nat 20 hits and crits with doubled dice; nat 1 misses); rounds advance on
   initiative wrap with dead actors skipped; victory when every foe is down,
   defeat when every PC is down; terminal encounters refuse further action by
   name. Off-turn acts, unknown combatants, empty encounters, and bad input
   are first-class `CapabilityGap`s (the engine raises `TableRule`, the
   surface translates — the world never crashes). Monsters whose OGC stat
   block lacks parsed actions get a DERIVED basic attack, flagged `derived`
   on the card — never passed off as pack data.
5. **Scenes and music are module-generated and deterministic.** Scene cards
   (location/time/weather/mood/seeded features + prose template) and music
   cards (mood → mode + diatonic progression + seeded root; a real 16-bit
   WAV synthesized in-process with the stdlib, `Riff/WAVE`) are capability
   outputs; the LLM boundary re-renders their prose when a model is up. Both
   are seeded from the campaign RNG, so a twin run reproduces them exactly.
6. **API-first by owner decision; the UI is deferred to the owner.**
   `python -m kainos.dnd.serve --port 8788` is the product surface: JSON in /
   JSON out, 15 endpoints (see `docs/dnd-api.md`). The host process holds one
   DndModule on its private board and carries ZERO table logic. The Pazaak
   lesson holds: the manifest's capabilities are the API.
7. **Close promotes, the world dies.** `close_campaign` files the campaign
   record (outcome, party, npc census, ops) as ESTABLISHED + provenanced on
   the module board and drops the working world — P12 persistence, identical
   to Pazaak's close-session.

**Consequences.** (a) The module platform now carries a real game AND a real
rules corpus with citation; (b) the LLM's role is pinned by architecture —
it can be swapped (any Ollama-compatible model) or removed without touching a
number; (c) "load a module and have it be the DM" is a POST /campaigns away;
(d) the OGC data lives in-repo (15 MB, hash-pinned) so clone-and-play works;
(e) all-editions depth is a data question with a named next pack (3.5 SRD
OGC), not an architecture question.
- **Gates:** `tests/test_module_dnd.py` (16 pins), bench **e7.dnd 14/14 CLEAN**
  (registered — registry now 56 experiments; gate contract test updated),
  ruff + mypy clean on the package. Evidence commit follows in results/.

## ADR-0023: The rulebook as a pinned, span-citable corpus (SRD 5.2.1, CC-BY-4.0) + the `rule_lookup` capability

**Date:** 2026-11-22 · **Status:** accepted · **Track:** MODULES (M3)

**Context.** ADR-0022 shipped the table (state, combat, scenes, music) and
structured **gameplay data** (the open5e pack: stat blocks, spells,
equipment). But "the module knows the rules" also means the rule PROSE —
the actual SRD text for "Making an Attack", "Critical Hits", "Advantage/
Disadvantage" — available to the DM surface with the same citation
discipline as the legal-doom codex (verbatim spans, pinned sources, no
unresolvable quotes). The open5e API v1 lists the 17 source documents but
serves no raw text.

**Decisions.**

1. **A second pinned corpus, chosen for verbatim fidelity.** The rulebook
   is the **SRD 5.2.1** (Creative Commons Attribution 4.0) from
   `your5e/5e-srd-markdown` — a documented PDF→Markdown conversion in which
   this file is the **untouched** variant (no conversion edits). Pinned at
   `data/dnd/srd521/`: one 1,676,744-byte file, sha256 manifest
   (`manifest.json`: repo + commit + file hash), the publisher's required
   attribution statement verbatim in `LICENSE.md`. The module's
   `initialize()` verifies the pin on every install — a broken pin
   HARD-FAILS install (the legal-doom "pinned law" discipline, not a
   warning).
2. **1,656 sections, each a verbatim slice.** `rules.py` splits the file at
   its section headers; every section carries its char span, its own
   sha256, and a citation string (`SRD 5.2.1, "<Section>" (chars a:b of
   <file>, file sha256 …)`). Search ranks by term coverage (title hits
   first, document order on ties) and returns verbatim excerpts. No
   editorial content is ever added to the pack — the module's own knowledge
   (the engine, the edition cards, the NPC generator) stays separate from
   the pinned text.
3. **A declared capability: `rule_lookup` (relation `rule_cited`).**
   Payload `{query}` or `{section}`; no campaign needed — the rulebook is
   the module's declared knowledge, and its answers are ESTABLISHED on the
   module board (provenances: the pin), demoted to candidate only on
   requester boards by the Space, exactly like every other cross-module
   fact (ADR-0020 D4). API surface: `GET /rules?q=…` /
   `GET /rules?section=…`.
4. **Versioning honesty.** The data pack is SRD **5.1** (OGL), the rulebook
   is SRD **5.2.1** (CC-BY): same game, 5.2.1 carries errata + a few new
   entries. The pack relationship is declared in both LICENSE files rather
   than pretending one number covers both.

**Consequences.** (a) "the DM can cite the rule" is now a one-call,
verifiable fact — the LLM can quote from the pinned span, never invent a
number; (b) the citation pipeline (pinned file → span → hash → citation
string) is the same shape legal-doom uses for statutes, so the pattern
transfers; (c) the bench grew to **15/15** (new check: every returned
excerpt re-verifies byte-for-byte against the pinned file, section hashes
check, a fresh module instance reproduces the exact citation — declared
knowledge, not state).
- **Gates:** `tests/test_module_dnd.py::test_rule_lookup_is_verbatim_and_
  pinned` + bench check 15; e7.dnd evidence re-pinned after this ADR.

## ADR-0024: The table on the web — product image + PWA shell (the API is the product; the UI is a pure client)

**Date:** 2026-11-22 · **Status:** accepted · **Track:** MODULES (M4)

**Context.** The owner's direction: *"ideally we'd set this up on a website
and have it be a PWA … what can we do to make this available now, and what
would someone need to further develop it?"* The engine, module, and API had
no visible surface: there was nothing to install and no single-command way
to run it somewhere.

**Decisions.**

1. **One container, one port, zero services.** `deploy/Dockerfile` builds
   the whole product (engine + module + API + PWA + both pinned data
   packs) on the same pinned `python:3.12-slim` digest as the dev image.
   The install step VERIFIES both data pins before the image can be called
   built. Runtime needs: Docker only — no GPU, no API key, no database, no
   network. `docker run --rm -p 8788:8788 kainos-table` →
   `http://localhost:8788`.
2. **The API is the product; the PWA is a pure client.** The same process
   serves the JSON API and a same-origin shell (`src/kainos/dnd/web/`:
   vanilla JS, manifest + service worker, installable). The client
   **knows no rules and owns no state**: every number on screen is JSON
   that came back; every button is a capability call. It even has no dice
   parser — dice are strings you send the table. This keeps the UI
   swappable (the owner's stated wish) without touching the module.
3. **Service worker: shell offline, table live.** Cache-first for the
   shell (the PWA opens cold/offline); the worker NEVER caches a table
   response — a cached roll is a lie (`sw.js` says so in a comment).
   "Offline" is declared honestly in the manifest: `webax.offline:
   "shell-only"`.
4. **`list_campaigns` is a declared capability** (relation
   `campaign_list`), not a host-side peek at module memory: the PWA's home
   screen asks the module the canonical way (15 declared capabilities now).
5. **CRs travel in player notation.** The API accepts `"1/4"` as well as
   `0.25` (`_cr_norm` in `data.py`); an unparseable CR matches nothing
   (never everything). Pack data stays float-CRs; normalization lives at
   the boundary.
6. **The LLM's deployment posture is unchanged and named.** Optional,
   local-only (Ollama-compatible), prose-only, reported at `/health`
   (`llm: {up, host, model}`), every prose field stamped `prose_source`.
   The product works identically with no model — that is the shipped
   default.

**Consequences.** (a) "make this available now" = two commands (build +
run) — documented in `docs/deploy.md` alongside the developer's bill of
materials (Python 3.12, git, Docker, ruff/mypy/pytest; AI coding agent
optional, gates are the authority); (b) the PWA install path works over
localhost/https; LAN-over-http loses only the service worker (shell still
loads) — documented; (c) in-memory campaign worlds mean restarting the
container folds the table (each closed campaign is persisted first; live
worlds are scratch, like a game session at a real table) — stated, not
hidden; (d) the WebAX block in `manifest.json` mirrors the legal-doom
pattern (local services declared, empty `network.allowed`), keeping both
products installable under the same meta-framework.
- **Gates:** PWA shell served + content-types pinned by
  `tests/test_module_dnd.py::test_pwa_shell_is_served`; `list_campaigns`
  and CR-normalization pinned there too; ruff/mypy/pytest green; the
  product image runs both data pins' verification at build time.

## ADR-0025: Campaigns persist — deterministic world files, exact RNG continuation (owner recommendation, 2026-11-23)

**Context.** A table people *install* that forgets the party when the
laptop sleeps is a demo, not a product. But the module's worlds are
module-private working state, and the platform's discipline says the
module owns its state — so the module owns the *serialization* too; the
host only does file I/O.

**Decision.** `engine.Campaign.to_state()/from_state()` are the canonical
(des)erialization (actors, encounter, history, and the campaign RNG's
full state). `persist.py` is a file layer over `KAINOS_TABLE_HOME`
(default `~/.kainos-table`): one JSON world per campaign, sorted-key
bytes (the same world is always the same file — the file is a citable
artifact), atomic replace, save after every triggered op, load at boot.
A corrupt world file is a **loud boot failure** (`PersistError` → typed
500 at startup), never a silent skip — the legal-doom pin discipline,
applied to game state.

**Why not a database.** A handful of small JSON files is greppable,
diffable, and copyable — "send the other player a backup" is a `cp`.
When campaigns need cross-device sync or many concurrent tables, that is
a stated future ADR, not a migration into mystery now.

**Consequences.** (a) Bench `e7.dnd` 15→16: world bytes deterministic,
reloaded world == live world at the same ledger point, and two homes
holding the same file roll the *identical next die* (RNG continuation is
the honest check — not "it comes back," but "it comes back *the same*");
(b) e2e exercises a real process restart; (c) the PWA's home screen now
lists closed tables alongside open ones, with their outcomes; (d) Docker
users mount a volume on the table home (`docs/deploy.md`).
- **Gates:** `tests/test_module_dnd.py` (isolated-home fixture — tests
  never touch a real home), bench 16, e2e restart section.

## ADR-0026: Private tables by default — one pure auth function + the public play-table option (owner recommendation, 2026-11-23)

**Context.** Exposing the table publicly is reasonable *only because the
table carries no private data* (pinned public OGC + player-chosen
character names) — and the whole point of that argument is to keep a
stranger's machine from touching *your* campaigns.

**Decision.** `TABLE_TOKEN` (env or `--token`, CLI wins) switches the
table from open to private: every path but `GET /health` requires
`Authorization: Bearer <token>`. The entire policy is one pure function
(`serve.auth_ok`): `required=="" → open; /health → always the ops
probe; else constant-time bearer compare` — a 401 body names exactly
what is missing. The PWA treats 401 as "ask once": it prompts, stores
the token, and retries. No sessions, no user model, no per-role
privileges — a table is one token, and that is the right size.

**Public table = same image.** A VPS + Caddy recipe with a long random
token lands in `docs/deploy.md`, including the honest footnotes:
character names are personal strings (don't seat a screen name you
wouldn't want a stranger to read), and `/health` stays open by design
so orchestrators' healthchecks work on a private table.
- **Gates:** `test_auth_policy_is_one_pure_function` + a real
  subprocess server with `TABLE_TOKEN` set (200/401/401/200 matrix over
  the wires) in `tests/test_e2e_http.py`.

## ADR-0027: Party seats — declared sight per player + table join codes (owner recommendation, 2026-11-23)

**Context.** "Really fun and easy to use" is unmet by a single DM
screen: each player's phone should be *their* sheet. The platform
already answers what a seat may see (Pazaak's `seat_view` is the
reference), so the D&D module gets the same declared-sight capability
instead of a second, client-side rules engine.

**Decision.** `seat_view` (capability 16) takes `{campaign, seat}` and
returns exactly what that player may see: their own full sheet, the
**public** table (all combatants with HP — D&D HP are open information —
turn order, round, status), and the honest `your_turn` flag. Hidden:
other players' classes/abilities/sheets, DM advice, the RNG. The PWA
renders it as a mobile seat screen (turn banner, HP, dice, party
status); dice come back from the table's seeded RNG — the seat screen
is still a pure API client.

**Join flow.** A table's shareable code is `cid[-6:]` uppercased;
`GET /campaigns?join=CODE` resolves it to the open campaign (exact,
case-insensitive, closed tables never appear). The DM screen shows the
code as a chip; the PWA home has the join card (code → sit down as one
of the listed characters).

**Consequences.** (a) The privacy story is *platform-level*, not
courtesy: a player's phone cannot render the DM screen because the
module would have to say it is allowed to; (b) bench `e7.dnd` 16→17
pins the sight boundaries + code join/expire; (c) e2e pins join/seat
over the wires; (d) seats add no new state — a seat is a projection, so
persisting the table persists the seats for free.
- **Gates:** `tests/test_module_dnd.py` seat/join pins (24 total in the
  file), bench 17, e2e join/seat section, `docs/dnd-api.md`.

## ADR-0028: Second rulebook volume — SRD 3.5 (OGL v1.0a) as a pinned, span-cited engine (owner recommendation, 2026-11-24)

**Context.** The all-editions map promised depth where the text is
license-clear. 3.5 has an official Open Game Content SRD (WotC, 2003)
— but it arrives as 87 RTF-converted section files, not one monolith,
and under the OGL, not CC-BY. The rulebook layer had to become a
two-volume engine without breaking the 5e surface that ships.

**Decision.** `data/dnd/srd35/` pins 87 section files (per-file sha256
manifest, source commit `c7f30a0c` of the `olimot/srd-v3.5-md`
markdown conversion; the OGL legal notice of record travels inside the
pack, `basic-rules-and-legal/legal-information.md`).
`kainos.dnd.rules` becomes a volume engine: `srd521` (CC-BY-4.0, the
legacy API — `pin()`, `sections()`, `get()`, `search()`, `toc()`,
`srd_text()` — is byte-for-byte unchanged for 5e callers) plus
`pin_for()`, `text_of()`, `sections_of()`, `get_in()`, `search_of()`,
`toc_of()` for any volume. Every volume is hash-verified at import;
a broken pin hard-fails install exactly like a broken statute pin.
`rule_lookup` takes `edition=dnd-5e|dnd-3.5` (default stays `dnd-5e`);
unpinned editions return a named capability gap, never an empty
answer. `/editions` advertises `rulebook: true` only where the pin
exists; `pack_data` (playable stat blocks) remains 5e-only via
open5e. OGL attribution is carried in the pack and surfaced in
`docs/dnd-api.md`.
- **Gates:** two-volume pins in `tests/test_module_dnd.py` (27 total
  in the file): both pins verify against their manifests, a 3.5
  search returns span-cited excerpts that are byte-slices of the
  pinned files, the 5e legacy API is unchanged, and an unpinned
  edition is a named gap.

## ADR-0029: legal-doom as a Kainos module — the codex is a first-class module (owner recommendation, 2026-11-23)

**Context.** The legal-doom codex (TN+FL statute span-locks, UCC/contract
verticals, the private-document lane) is a second, unrelated domain that
must prove ADR-0020 at scale. The recommendation was explicit: an
adapter, not a port — `leddom.reason.consult` stays the single home for
every answer, and the module *declares* it.

**Decision.** `kainos.legal` exposes `LegalDoomModule`, `module_id
"legal"`, with nine declared capabilities: `ask` (facts or wizard
answers → the cited memo, oracles, versions, conflicts), `citations`
(one pinned section verbatim + sha256), `verticals`, `coverage` (the
completeness gate, honest about gaps), and the private-document lane
(`ingest_contract` as a declared **untrusted** ingest kind,
`contract_terms`, `contract_deadlines` — given-date, no wall clock),
and the case-law surface (`case_search` / `case_cite` — offline over
the pinned opinions; the token-gated ingest itself is a leddom CLI
operation, deliberately NOT a module capability, because a host
should not be able to push opinion text into the codex).
The artifacts layer (`kainos.legal.artifacts`) resolves the codex pin
(`LEGAL_DOOM_HOME`, `LEDDBOM_DB`) once per process; the pin rides the
private board and *every* response. A missing checkout/store is a named
`CapabilityGap` from the module surface — construction never crashes
the host, and no reasoning pretends to happen without the codex.

**Trust model.** The adapter is local-only: the store is a local
SQLite file, ingested contracts are stored under the legal-doom data
dir (git-ignored; they never enter VCS) and the module never exfiltrates
anything — the LLM boundary (if ever attached) sees only public,
already-cited material. Cross-module consumers may receive what consent
grants them, as cross-stamped `candidate` facts, and roll the module
back exactly as ADR-0020 D5 requires.
- **Gates:** bench `e7.legal` 11/11 (pin, verticals, the owner's own TN
  and FL goldens through the module, the state-isolation redline at
  the module boundary — no T.C.A. cite in an FL memo — verbatim
  citations with sha256, the private-doc lane with verbatim term
  quotes + given-date deadlines, byte-identical re-memos, named gaps,
  the case-law surface (declared, honest-when-empty, named gaps;
  verifies any pinned opinion verbatim), and the watcher/rollback
  check); `tests/test_module_legal.py` (13 pins, P3.01 skip when the
  codex is unreachable); the runner gains `e7.legal`.
- **A1 addendum (same day):** the case-law layer (`leddom.ingest.caselaw`,
  legal-doom `a1f223a`) lands its read surface here; the write path
  (fetch + load) stays in leddom under the CourtListener token gate
  (ops/caselaw-token.md) — the platform can READ case law, only the
  owner's CLI can PIN it.

---

## ADR-0030: legal operation modes — one answer, three rooms (owner request, 2026-11-24)

**Context.** The module answers "what does the codex say" from a single
deterministic home (`leddom.reason.consult`), but a person in a *general
inquiry*, an attorney in a *law office*, and someone standing in a
*courtroom or a meeting* each need a different presentation of that
same answer. The owner asked for "different modes of operation for each
scenario — exactly as you think they might need to be from the UI side
/ quick features." The redline in force: any mode must change the
*presentation*, never the *law*; the findings, oracles, case-law state,
and memo are computed once, in the core, and must be byte-identical
across modes.

**Decision.** A new pure presentation layer, `leddom/modes.py` (legal-
doom; the single home for *how a given answer is served*), with three
modes:

- **`general`** — General inquiry (the default citizen surface).
  Surfaces: a plain-language summary, a "what to do next" list
  (finding/predicate-driven + date-driven), and the *deadline cards*
  (the computed dates). The "days remaining" count is a client-side
  browser-clock presentation — the server computes only the *date*.
- **`counsel`** — Law office. Surfaces: the copy-ready citation list,
  the case-law state split (pinned-verbatim with sha256 vs named-only,
  never cited), the exact version + as-of record the answer ran against,
  the full memo, and a **deterministic `diff_runs`** — when the facts
  change and the answer re-runs, exactly which findings/oracles moved.
- **`forum`** — Courtroom & meetings. Surfaces: *talking points*
  straight from the findings (what helps, what hurts / is conditional,
  the venue route, what is citable vs not-yet-citable), *exhibit
  references* (verbatim pulled on demand through the section surface),
  and the **`compare`** quick feature — two provisions side-by-side,
  each full-verbatim with its own hash + version.

The consult output itself is unchanged; `brief(out, mode, as_of, facts)`
returns the mode-specific envelope on top. Invariants, enforced by the
gates: (1) `brief` never mutates `findings` / `oracles` / `case_law` /
`markdown`; (2) no wall clock in the brief (only dates the codex
computed; deadline cards carry the date, the client counts down);
(3) same input → byte-identical brief, every run.

**Module surface (kainos.legal).** `ask` gains an optional `mode`
(default `general`) + `as_of` payload key and returns the brief; two new
*declared, read-only* capabilities: `modes` (relation `mode_registry` —
the registry the host UI renders from, in stable order) and `compare`
(relation `section_compare` — two citations, both verbatim, each
hashed). The host never re-presents law itself and never writes through
the mode surface; the write path (case-law pinning) still lives only in
leddom under the token gate.

**Client (leddom PWA).** The start tab opens with a mode band (pick the
room); the answer tab carries mode pills that re-ask the *same*
deterministic facts in another room (the memo stays identical, the
brief re-renders), a "change the facts & re-run" button, and the
forum/counsel quick panes. A compare tab renders the two provisions
side-by-side. The service-worker shell is version-bumped.

**Gates.** legal-doom: `tests/test_modes.py` (registry order/shape,
unknown-mode refusal, byte-identical twin-run briefs per mode,
mode-divergence, law-never-changed across modes, as-of passthrough,
citation dedupe/order + short hash, deadline discipline — only computed
*date strings* surface, fee/route/missing-date structs do not, diff
determinism + fact-change + synthetic status-change, and the full API
surface: `/api/modes`, ask+mode echo across the three rooms, unknown
mode → 400, **same-facts-same-law-across-modes** at the HTTP boundary,
`/api/compare` with sha256-verified bodies + 404-on-one-missing,
`/api/diff`; plus the CLI `ask --mode` and `compare`). Kainos:
`tests/test_module_legal.py` (manifest now carries `modes`+`compare`),
bench `e7.legal` check **[12]** (all three rooms byte-identical on the
law layer, mode-tagged briefs, `compare` verbatim+hashed, unknown mode
is a named `CapabilityGap`) raising the experiment to **12/12**; runner
gains nothing new (e7.legal already registered).

---

## ADR-0031: Agenda — the built-in PM of record, with the identity-scope and Kanboard-reconciliation contracts (owner reorder, 2026-11-26)

**Context.** The owner's reorder: "the agenda/PM module is the first
build — before we get too far," and it must track Kainos-Logos's own
work (every project on the shelf in one instance; the platform tracking
itself, made literal). MRM36 (`senneseph/MRM36`) supplies the workflow
shape (Project Attack Pattern), the roster theme (Bots Master), and the
runner pattern; the board of record must be durable and re-checkable,
which MRM36's in-memory state is not. Kanboard (self-hosted, v1.2.58 on
the shelf, S0.2) is the human-facing view; OpenProject is a migration
source only.

**Decision.** `kainos.agenda` is a built-in module (not a standalone
repo — it is the platform's own memory):

- **The world tree.** `ingest_projects` over `~/Projects` (git repos →
  `repo` with remote+HEAD; non-repos → `note`/`infra`; git-repo
  sub-repos join as children — this is how `mod-kl`'s legal-doom /
  mathematics / retarb / estate hang under the shelf) and over the
  `senneseph` GitHub account (public API, no secrets; first-party in,
  forks out by default; include/exclude declared by the caller). A
  local checkout wins over its remote original (working copy = source
  of truth; same-slug collision). Ids are unique by construction
  (slug collisions disambiguate with the parent's slug — the
  two-`STYLE-GUIDE` repos case).
- **The manifest = the syllabus.** Every project carries a
  `kainos/agenda/1` manifest; `.kainos/agenda.json` in the project dir
  is where the owner binds **identity scope**: per project, which
  persona plays which role, with which `file_scope` and
  `command_scope`. Empty scope means deny. (Enforcement — the
  out-of-scope call as a ledgered `scope_violation` that is never
  executed — lands with the S1b runner; the model and store are ready
  now.)
- **The store is the record.** SQLite (projects, tasks, sync, events).
  The **events table is the ledger**: replaying it rebuilds the board;
  nothing is ever silently deleted. Staleness is **per scan-source**
  (a local re-scan cannot stale the GitHub projects and vice versa).
  All mutations commit (regression-tested across reopen).
- **Idempotency is the contract.** Re-scans with no drift emit zero
  events; drift emits `project_updated` with the changed fields;
  gone projects become `project_stale`. Mirror re-syncs with no drift
  make zero write calls (asserted). Humanside board edits are pulled
  back keyed on task reference (module tasks) or board task id
  (humanside tasks) — a second pull is a no-op.
- **Kanboard is a mirror, not the record.** One-way module → Kanboard
  (project → board; goal → task with stable reference), Kanboard →
  module for human edits. The adapter speaks the v1.2.58 JsonRPC
  contract exactly as deployed (S0.2): plain camelCase methods, Basic
  auth `jsonrpc:<token>`, `false`-returns normalized, and the
  identifier law (alphanumeric only — dashes rejected **silently**).
  The ledger (program/07) rows this PHP deployment as interim: the TS
  agenda service re-implements the same contract and the container
  retires.
- **OpenProject** is migration source only (`kainos agenda migrate op`
  — additive, idempotent by `op-<id>` reference), then retired.

- **Gates:** `tests/test_module_agenda.py` (15: scan kinds + tree,
  slug-collision disambiguation, ingest idempotency + drift fields,
  manifest identity-scope merge + deny-by-default, per-source
  staleness, GitHub fork/include/exclude rules, mirror push
  idempotency (zero write calls on no-drift), humanside pull
  idempotency, humanside close, OP migration additive+idempotent, bad
  path/manifest handling, store persistence across reopen,
  identifier rules); **live run 2026-11-26: 86 projects ingested
  (50 local + 36 GitHub) and mirrored to the live Kanboard; the
  repeat push is 86 unchanged, zero writes.** Bench `e7.agenda`
  (the full attack-pattern narrative + twin-run) registers with S1b,
  when the workflow/runner/identities land.


## ADR-0032: S1c — the HITL card contract and the exactly-once alert rule (owner build plan, 2026-11-26)

**Context.** 02 §6 fixes the contract: the HITL card is
`{what, options[], context}`; no card means no action required; the
alert classes (proposal approval, emergency meeting, activity overrun
(Pomodoro: finish/extend/reschedule), milestone complete,
deadline-at-risk) are **bench fixtures** — each must fire exactly once
per fixture and never twice, because the failure mode is a *missed*
alert (or a duplicate that trains the owner to ignore the phone). The
client is the PWA (dnd-PWA pattern: installable, service-worker shell,
offline queue) that the Palm Pixi Plus picks up when the webOS install
exists; the Pixi's idle battery profile means the client must be
long-poll, not websocket.

**Decision.** The alert layer is deterministic ledger logic with an
injected clock, so "exactly once" is a property of the ledger, not of
any process:

- **Once by key, ever.** A card key (e.g. `wf:<id>:proposal`,
  `wf:<id>:help:<event-id>`, `wf:<id>:ms:<milestone>`,
  `activity:<id>:w<n>`, `deadline:<text>`) fires exactly once:
  `open_card` checks key existence in **any** state (open *or*
  decided) and returns `None` otherwise. Decisions are one-shot (a
  decided card cannot be decided again).
- **Reconcile, don't remember.** `CardSync` has no persistent cursor:
  the first `sync()` walks the whole ledger and opens cards for every
  candidate event; the key check makes a restarted service reopen
  nothing. A cursor that can be lost is exactly how alerts get missed.
- **The Pomodoro layer** (`ActivityEngine`) is window-based with an
  injected `now()`: each window fires its overrun card at window end
  and never again (`alerted` flag + card key `activity:<id>:w<n>`);
  `extend` starts a new window (which may fire once, for itself),
  `reschedule` defers the start, `finish` closes.
- **The service** (`kainos agenda serve`) is stdlib-only (no deps):
  JSON API (`/api/projects`, `/api/tasks`, `/api/alerts`,
  `/api/activities`, decide/start POSTs) + the built PWA shell + a 1s
  tick thread (`CardSync.sync()` → `ActivityEngine.tick()` → optional
  Kanboard HITL mirror, idempotent by `hitl-<id>` reference). The
  store is shared across threads: `check_same_thread=False` + WAL +
  write-serialization (the request threads must never race the tick
  thread).
- **The PWA is TypeScript** (ledger 07: the human surface is TS):
  `web/src/app.ts` + `web/src/sw.ts`, built by `web/build.sh` (bun,
  tsc fallback) into `web/dist/`. Shell = cache-first; `/api` =
  network-first with stale fallback; 30s refresh (idle-battery over
  latency — a Pomodoro card is found within a window anyway);
  `visibilitychange` refreshes on phone wake. The service is Python
  *by architecture* (platform core, stdlib, no deps) — it is the
  machine side of the loop, and its retirement is "the TS agenda
  service re-implements the same contract" (same row as Kanboard).
- **Scan robustness:** the world-tree ingest must survive a real
  filesystem — restricted dirs (the systemd-private-dir class) are
  skipped, not fatal (`_safe_exists` / `_is_dir` / `_iterdirs`);
  3.12's `Path.exists()` swallows only ENOENT-class errors,
  `is_dir()` propagates EACCES.

- **The day planner** (`dayplan.py`, same sprint): deadlines are
  first-class facts (a `deadlines` table; `kainos agenda deadline
  add/list`); the serve tick turns in-window deadline rows into
  `deadline_at_risk` cards (keyed `deadline:<label>@<due>` — a
  rescheduled deadline fires once, for itself). `plan_day` is a pure
  function of (store state, now, day_end, params): deadline windows
  first (by due), then open tasks in board order, a short break after
  every window (the long break every 4th), and **overflow is
  carryover, never fabricated capacity** — the P11 contract in the
  time domain. The plan's sha256 fingerprint is the ledgered/compared
  fact. `kainos agenda day plan` renders it; the PWA shows it per
  project (`/api/dayplan`).
- **Gates:** `tests/test_module_agenda_alerts.py` (18: the once rule
  per class — proposal/emergency/milestone/deadline fire once and a
  restarted `CardSync` reopens nothing; overrun tick-early/at-window/
  every-later-tick; extend/finish/reschedule windows; one-shot
  decisions; the service API over a real socket incl. 409 on double
  decide; the PWA shell served; the Kanboard HITL mirror idempotent +
  closing decided cards; ingest survives a permission-denied dir;
  workflow invariants still hold; the day plan deterministic +
  deadline-first + overflow-as-carryover; deadline risk sync from
  store rows). Bench `e7.agenda` extended to **20 checks** (14–18 =
  the five alert classes, each exactly once; 19–20 = the day plan;
  twin-run byte-identical ledger). **Live smoke 2026-11-26:** `kainos
  agenda serve` on :8096 — health OK, PWA shell + manifest + app.js +
  sw.js all 200, activity start OK; `agenda day plan` on the live board
  (read-only, deterministic fingerprint) and on a copy with a deadline
  (deadline window first + break); `/api/dayplan` 200.

## ADR-0033: Cases — the L5 case brain as a module; research-tier provenance as a declared ingest class (build plan S3, 2026-11-27)

**Context.** The estate session proved the shape and the gap: the
owner's questions needed an answer tied to its evidence, its
jurisdiction, its deadlines, and the owner's decisions — a *matter* —
and the standing provenance rule (T1 pinned codex text / T2 cited web
source / T3 model note) needed a place to be *enforced*, not merely
*advised*. legal-doom's 7-layer architecture planned this as L5 ("case
brain") and the MVP never built it.

**Decision.** `kainos.cases` is a `kainos/module/1` module (the
pattern: standalone ledger + thin module surface; leddom reasons, the
module stores).

* A **matter** = one legal question with an owner, jurisdiction,
  status, and a provenance-tiered evidence trail. The ledger is a
  local-only SQLite file (`KAINOS_CASES_DB` / default
  `data/cases.sqlite`); every recorded date is the caller's `as_of` —
  the module keeps no wall clock (twin-run determinism is a bench
  axis).
* **The new pattern: research-tier provenance as a declared ingest
  class.** The manifest's `ingests` declares the three evidence kinds
  with their trust class: `statute-span` (trusted — the pinned codex
  text), `web-source` (trusted — fetched + cited + cached),
  `model-note` (**untrusted** — host-capped to candidate by the
  Space's existing P1 rule). The module's tier machinery (T1/T2/T3)
  is the *consequence* of the declared trust class, and the standing
  rule runs as a check on every answer and report: **a T3 item may
  inform, may not lead.** Concretely: an answer's leading citations
  are the codex's own (T1 by construction — leddom cites only its
  pinned corpus); T3 evidence sources are reported in an
  `informing_citations` bucket, never in `leading_citations`; and a
  matter whose only evidence is T3 *and* whose codex produced no
  citation is **refused with a named reason** (`no_trusted_basis`),
  recorded as a refusal, not answered. The refusal is the point: the
  estate lesson (a T3-only matter cannot carry a recommendation) is
  machine-checked at the module boundary, the way the Space enforces
  capability scope.
* **ONE HOME for the answer (ADR-0029, again):** `answer` and
  `deadlines` are thin adapters over `leddom.reason.consult` — the
  same function the leddom PWA and the legal module call. The cases
  module stores, tier-checks, and lists; it never reasons. A matter
  without a resolvable codex pin gets a *named* gap (P3.01), never a
  guess.
* **Deadlines are first-class facts:** every matter carries deadline
  rows; the codex's SOL-family oracles (sol_deadline, contract_sol,
  ucc_filing_lapse, fha_deadline) computed from the matter's facts are
  recorded as rows idempotently (by label/due/basis). 02's agenda
  module is what alerts on such deadline facts — the two workstreams
  meet there (M3.4).
* **The decision is the HITL point:** the owner's call lands as a
  provenanced ledger fact; re-decision is a new fact (the ledger
  keeps both); the module never decides for the owner.
* **Rollback** retracts cross-module effects per ADR-0020 D5
  (tested with the watcher pattern).

**Gate.** `tests/test_module_cases.py` (11: lifecycle, boundary
tier-enforcement, named gaps, the single-consult-home answer, T3
cannot lead, deadline idempotence, cross-module rollback,
twin-store determinism) + bench **`e7.cases` 12/12** through the
harness (the twin run is byte-identical). The estate workstream's
memos become the first live matters against the running store — the
migration is both the test and the demo.

## ADR-0034: Strategy — the argument-strategy board; outcomes as promotion evidence (build plan S3/M3.6, 2026-11-27)

**Context.** The owner's argument strategies — the moves that "appeal
to common, jury-sensitive issues that transcend legal doctrine" —
were being carried in conversation and memos: unversioned, unproven,
and at risk of being conflated with doctrine (the standing rule that
doctrine and strategy must never be conflated in an answer had no
machine surface). The program (01-case-infrastructure, M3.6) declared
the shape: a strategy card (situation class, move, principle tags,
codex refs, target tribunal) on its OWN board, separate from the
doctrine board, with a promotion loop that applies the platform's own
promotion discipline to rhetoric — a hypothesis until used, the
outcome observed, a win promoting (with the ledger as evidence), a
backfire recorded. The bridge LLM (S5) will want a lane to propose
strategies; the standing rule for untrusted material (T3 may inform,
may not lead) says that lane is propose-only.

**Decision.** A `kainos.strategy` module (kainos/module/1, board
prefix `strategy`, six capabilities) over a local SQLite ledger (no
wall clock — every date is the caller's `as_of`; twin runs are
byte-identical, a bench axis). The state machine:

* `hypothesis` — an owner-declared card (ingest class
  `strategy-card`, trusted): the owner's own move, stated, unused.
* `proposed` — a bridge-LLM card (ingest class `model-proposal`,
  untrusted, host-capped): provenanced to the proposer; it may never
  be promoted on its rank — it must earn an outcome first, and its
  adoption is the owner's act.
* `tested` — the first non-backfire outcome has been recorded. A WIN
  alone moves a card here and makes promotion AVAILABLE; promotion is
  never automatic — the win's pleasantness is not the evidence, the
  outcome ledger is.
* `promoted` — only by the owner's explicit `promote_strategy`, which
  is REFUSED (named gap) unless a win outcome is logged. This is the
  anti-sycophancy gate: a card is promoted on its record, not on how
  well it argues.
* `backfired` — a recorded backfire (escalated fees, a triggered
  counterclaim): learned AGAINST. Recording failures, not just wins,
  is what makes the loop honest.

The card always carries the explicit doctrine/strategy separation:
`doctrine_refs` point at the codex board (T1, span-locked, validated
there), the move is the owner's rhetoric on this board, proven by
outcomes — different kinds of fact, labeled, never merged in an
answer.

**Consequences.** (1) The strategy board is a second, permanent
board in the Space, beside the codex and the cases matters; its
`doctrine_refs` are references INTO the codex, not copies — the
codex stays the single home for what the law says. (2) The bridge
LLM's first concrete, constrained surface (S5) is defined now:
`propose_strategy` is the only strategy capability it may call, and
the ingest class says so in the manifest. (3) Outcomes are ledgered
forever (used_when, against, result, note) — the evidence a
promotion stands on is inspectable, the way a decision is on the
cases board. (4) No agenda seam yet: a strategy board does not emit
alerts (nothing on it is time-bounded); it joins the corpus (S5) as
a source class once outcomes accumulate. (5) The two seed cards are
recorded verbatim from the owner (2026-11-26) as hypotheses — the
board starts from the owner's own words, not from a model's.
