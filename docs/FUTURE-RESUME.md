# FUTURE-RESUME — RH attack, on hold (owner order)

Status: **on hold.** No new RH work, no scheduled runs. Owner directive:
continue later, **entirely on our own path, ignoring the external
announcement's work and not using it directly**, "rather blindly" — to see
whether our machinery produces something new or different from what the
external route produced. Resume when the owner says so; this file is the
resume prompt.

## 0. What the hold is (and isn't)

- The external event that prompted the hold: an RH + GRH(Dirichlet) proof
  claim with a full Lean formalization, announced publicly (alpo.ge). The
  complete adjudication record — what was measured, the verification
  status, the verdicts, the prize-route supersession — is in
  `plan/40-prize-islands/rh-attack/day-024.md`. That report stays as
  history.
- **RH is NOT adopted in the store.** No `theorem:riemann`. The honesty
  contract (plan/40-prize-islands/rh-attack/README.md) is unchanged and
  binds the resume: every claim labeled measured / theorem / conjecture /
  unmapped / falsified-with-computation; constants computed or fetched,
  never recalled; honest walls reported as results.
- The prize framing (spec/prize-plan.md Phases 1–2) is **superseded and
  out of scope** for the resumed work. Do not re-derive the prize plan on
  resume. The resumed work is a research/verification program with its
  own terminal states (§5).

## 1. The resume posture (owner's directive, operative)

> Ignore the external work. Don't use it directly. Continue on our path,
> rather blindly. See if we produce something new or different.

This is a **divergence-detection program**: run our own route without the
external route as input, and let the comparison happen only at the end,
at the level of finished statements. An honest result is any of the
outcomes in §5 — including "what we produced is nothing outside our
existing record", which would itself be information about where our
machinery stops.

## 2. Independence protocol (hard, for the resuming agent)

1. **Do not fetch, read, or use as input, for work purposes:** the
   alpo.ge release or tarball, the GitHub mirrors of that release, the
   public verification pages' artifacts (exports, logs), or any
   secondary exposition of that proof's method internals. The statement-
   level facts already recorded in day-024.md (five theorem names,
   Mathlib's RH definition, the three-axiom class, the existence of a
   Stepanov/multiplicity/theta-lift method sketch) are the ONLY permitted
   knowledge of the external work. They exist to label convergence — not
   to steer the work.
2. **No borrowed objects.** All constants, pins, records, witnesses, and
   Lean facts are computed or proven in-repo. Our pins are ours
   (e.g. the 33.9864 closing pin, the [Z78] record family).
3. **No alignment-checking mid-stream.** Do not periodically compare our
   construction against the external one "to see if we're converging".
   The only permitted comparison is terminal: finished statement vs.
   finished statement (§5, the convergence label).
4. **Convergence label.** If an in-repo result independently matches an
   external claim, record it as **CONVERGENT — independently derived,
   not borrowed**, in the day report + DISCOVERY_LOG. That is the
   discovery to surface, and it changes nothing about store discipline:
   the store still does not adopt external proof objects.
5. **The external proof is, for the resumed work, a closed book.** If the
   owner later relaxes this (e.g. "now look at what they did"), that is
   a new directive with its own day report.

## 3. Exactly where the work is frozen

**This repo (kainos-logos):**
- Machine-proven core intact: B0–B5, P1–P9, §8 `p9_closure_at_audit_point`
  (C0/C5/C5b/C1-far/C1a/C6 + B5-CORE gates; `p9_margin_min` pin **33.9864**,
  C7 machine-checked). Verified state per day-021 + day-024.
- Python frozen as oracle; new development TypeScript (`scripts/rh-ts/`,
  `npm run check` / `npm test` gates).
- Last daily report: `plan/40-prize-islands/rh-attack/day-024.md`.
- The daily cron that drove this repo's cadence is removed at hold time
  (backup: `scripts/rh/cron.hold-backup`).

**The Lean/record repo (rh-missing-tail):**
- Terminal endpoint in tree: `rh_program78_stripfront_mach_unifiedPosReserve_PT2`
  — RH q follows from **record layer only**:
  - `hzF` — the [Z78] quasi-RH record (family at its method limit; the
    fractional-contact record family is exhausted in-repo: T within the
    declared precision of the method contact),
  - `hPT2` — on-line zeros certified up to 3×10¹² (the H1 fill workstream),
  - `hOffCPT2` — the off-line exclusion face above the frontier (the
    open RESEARCH object: a zero-exclusion statement our squeeze family
    cannot supply in the body — band window empty per the 0126 reorient;
    this is the object the resumed route is pointed at).
- CE census lane parked at t = 3,000,175,944,951 (census 2,599,992; every
  window adjudication-confirmed; NO RH CLAIM).
- Q2 formal unit landed (DISCOVERY_LOG 0257/0258, T4OffLE in body); named
  next fire: the worst-point norm_num pin (coarse ceiling ≥ 1.419123).
- Left-flank S8-wall faces are OFF-BOARD (0126: do NOT re-measure them as
  if open — they dissolved into the `hOffCPT2` exclusion footing).
- Build green at freeze: 17,454 jobs, zero warnings on new files.

**Fleet (H1 3e10/3e12 fill):** no fill process running on the primary box
at hold time; the 5900X secondary box's state is unverified from here.
All window data is checkpoint-filesystem-resumable by design (disjoint
`H1_WINDOWS`, per-window checkpoint files; runbook:
`docs/H1-FLEET-RUNBOOK.md` in rh-missing-tail + H1-FLEET-OPS.md here).
Re-starting the fleet is an owner-flagged decision, not an automatic
resume step (it is long compute; flag rule applies).

## 4. Resume queue (the old queue, re-framed; no prize items)

One thing at a time, pre-registered, in this order:

1. **Q-A — the T\* measurement (science, not tripwire).** The repaired
   21.1×10⁶ zero-list question (day-021 addendum 7: the 32-way P-0.8 flip
   walk on (6e6, 1e7] and the P1.1e re-run). Re-framed: *where does OUR
   statistic say our route's verified boundary is?* Produce the per-band
   table with the error-budget statistic (P1.1c) so that the 5×10³..10⁵
   masked region is either measured or certified-unmeasurable. Terminal
   artifact: a T\* record with provenance, no RH claim.
2. **Q-B — the named next fire, formal lane.** The worst-point norm_num
   pin from 0258 (coarse ceiling ≥ 1.419123; ideal 2.0000). Cheap, keeps
   the formal conveyor moving, and is pure in-repo work.
3. **Q-C — the exclusion face, blind attack.** The resumed route's main
   subject: attack `hOffCPT2` (a zero-exclusion statement above the
   frontier) with our own ideas, no map. This is where "something new or
   different" is most likely to come from, because the external route's
   answer to this exact object is the one thing we are forbidden to look
   at. Pre-register the first attempt as a spec (store language: the
   named object, the candidate instruments from our existing vocabulary —
   bridge S6, detector S7, the own-channel mass, the band-residue
   structure — each tried and recorded); the attempt may fail. A failed
   pre-registered attempt is an honest wall, recorded as such.
4. **Q-D — fleet decision (owner-flagged).** If Q-A or Q-C needs the
   higher frontier covered, ask before re-starting any fill. Otherwise
   the fleet stays parked.
5. **Q-E — divergence log.** From the first resumed day report onward,
   every report carries a standing section: *what did our machinery
   produce today that could not be produced without doing this work
   itself* (records, constants, faces, walls). This section is the
   instrument for the owner's actual question — "new or different".

## 5. Terminal states (pre-registered; none is a loss)

- **CONVERGENT** — route Q-C yields, in-repo, an exclusion statement that
  matches the external claim: RH completed INDEPENDENTLY. Label it exactly
  that. Everything downstream (what it means, who tells whom) is an owner
  call, not an agent action.
- **DIVERGENT** — the machinery yields a new invariant / record family /
  statement that is not among the external claims: a new object, filed
  with full provenance. This is a success of the program as directed.
- **WALL** — Q-C fails honestly after pre-registered effort: the ceiling
  report stands, the verification program remains the strongest
  hypothesis-free in-repo artifact it already is. Record where our route
  stops, in the same precise language we always use.
- In all three: the store does not adopt RH as a theorem unless the
  owner's own in-repo chain says so. External verification status
  (whatever it becomes) is tracked in the wiki, not acted on.

## 6. Standing rules that survive the hold (do not let these decay)

- Python frozen as oracle; new development TypeScript (gates: `npm run
  check`, `npm test`).
- No speculative long computes — build model, test later; flag long
  compute (fleet, rents, big downloads) BEFORE running it.
- Do-not-kill on running walks; checkpoint-boundary stops only.
- ONE THING AT A TIME; DOCS FIRST (pinned quickref + archived docs);
  stable toolchain pin v4.33.1; probe-compile-and-record discipline.
- PUSH after every green commit (no stale local history).
- Daily report contract unchanged (plan/.../README.md §report contract):
  work done + verdicts + interesting findings + the named missing
  ingredient + the exact next question + next-day queue.
- NEVER touch the e6.28 in-progress paths (src/kainos/tutor/brainstem.py,
  tools/bandgen/reflib.py, src/kainos/tutor/e628.py, bands/spec-e6.28.json,
  results/e6.28.json, results/phase-6/e6.28-*).
- No dates in project docs (DISCOVERY_LOG carries time); no internal
  codes in public-facing text; no RH claim anywhere.

## 7. Parked owner-call items (carried from the freeze; unchanged)

1. Middle-window re-walk accept-or-rewalk decision (B3-resume prompt,
   item 1).
2. `A_SPECTRAL_SOLUTION.md` keep/move.
3. Defective-early-rewalk-file rename policy.
4. Whether to re-start the fleet (new, §4 Q-D) — and if the project is
   resumed, whether the daily cron returns (restore from
   `scripts/rh/cron.hold-backup` and re-check the target date header).
