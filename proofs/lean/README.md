# Lean 4 proofs: the payment journal and getTickAtSqrtRatio

Lean 4 v4.36.0 with Mathlib v4.36.0 (`lean-toolchain`, `lake-manifest.json`). Two results:

- **L1, the payment journal.** `proofs/tla/Journal.tla` (model 4.2) as a Lean state machine, with its safety
  proved for every finite world.
- **M6, `getTickAtSqrtRatio`.** `src/math/TickMath.mo` transcribed line for line, with the tick it returns proved
  correct for every price in the domain.

Every theorem below is in `THEOREMS.txt`. `scripts/check.sh` builds the library, scans the sources, and prints
the axioms behind each of them. Only Lean's three standard axioms appear: `propext`, `Classical.choice` and
`Quot.sound`. No source file contains `sorry`, `admit`, `axiom`, `native_decide`, `implemented_by`, `extern` or
`unsafe`. The large integer checks use `decide +kernel`, which evaluates in the kernel and adds no axiom.

## L1: the payment journal (`Exchange/Journal/`)

**The model.** `Model.lean` has one function `next U P a s : Option State` per TLA+ action. The action label `a`
carries every choice of the action's existential quantifiers, and each case cites the `Journal.tla` lines it
transcribes. `Step` is `∃ a, next U P a s = some s'`, and `Reachable` is its reflexive-transitive closure from
`Init`. `Params` holds every constant of the TLA+ model, and its clock takes two forms:
- `clock = some MaxTime`: the TLA+ window clock, one ledger, the counters bounded as in TLC's configs;
- `clock = none`: an unbounded clock, any finite type of ledgers, and the counters with or without bounds.

**The world.** Every result below holds for any finite type of items (pulls and payout legs), any finite type of
ledgers, either clock, and any bounds, or none, on ledger faults, trapped continuations, allowance changes,
upgrades and retakes.

**Hypotheses of the safety theorems.** `Good P` has three fields:
- `ic1 : lateApply = false`: IC-1;
- `proof : noProofRule = false`: the doubt rule keeps its block search;
- `dd : dedup = true ∨ (searchFirst = true ∧ searchUnknown = true)`: either the ledger deduplicates, or model
  4.2's search rule holds (a block search before an item left unknown is sent again).

| Theorem | Statement |
|---|---|
| `Journal.safety` (L1-a) | `Good P → Reachable s → Safety s`. `Safety` is the TLA+ invariant: NoDouble (no transfer applied twice), FailedMovedNothing, ClaimPaidNothing and CreditedIsReal |
| `Journal.claim_kept` (L1-b) | a claim leaves the claim state only by a retake of that item |
| `Journal.leg_closed` (L1-b) | a paid leg has its block on the ledger |
| `Journal.claim_unpaid` (L1-b) | a claim leg paid nothing, so retaking it cannot pay twice |
| `Journal.books` (L1-c) | under A-8, for every ledger, the change in the exchange's balance equals the books (credited pulls − paid legs) plus what is in flight (blocks not yet booked) |
| `Journal.noDedup_breaks` | with `dedup = false` and either `searchFirst = false` or `searchUnknown = false` (no search, or model 4.1's rule): a reachable state where a leg is paid twice, with no ledger fault. The `dd` hypothesis cannot be dropped |
| `Journal.noProof_breaks` | with `noProofRule = true`: a failed pull that moved money |
| `Journal.noIC1_breaks` | with `lateApply = true` (IC-1 dropped): a failed pull that moved money |
| `Journal.step_abs`, `window_fwd`, `window_bwd`, `window_safety_iff` | the TLA+ window clock is exact in both directions under IC-1. Every action commutes with the map `abs` from the unbounded clock to the window, so the two state graphs are the same graph up to `abs`, and Safety holds in one iff it holds in the other. Hypotheses: `T ≤ W`, `W + 1 ≤ MaxTime` (TLA+'s ASSUME) and `lateApply = false` |
| `Journal.mem_succs` | the executable successor list `succs` used by the checks below is exactly the `Step` relation |

**Assumptions of the model.** Each one is built into the transition relation. A-8 is the reading of the
ledgers' balances that `books` states its result in.
- **A-1.** An item has at most one attempt in flight (`msg` is one slot).
- **A-2.** Each handler between two awaits is atomic.
- **A-3.** `findByMemo` and `verifyBlock` are taken as one step.
- **A-4.** A block read answers the truth or "unknown". It never answers a false "found" or a false "absent";
  the code proves absence only over a range returned in full.
- **A-5.** A block that matches an item's expectation comes only from the exchange's own call for that item.
  Memos are distinct: one id space, prefixes 0x50 and 0x4C.
- **A-6.** An upgrade waits for every call and turns "sending" into "unknown".
- **A-7.** Ledgers are independent: an item calls only its own ledger.
- **A-8.** The exchange's balance on a ledger moves only by blocks that carry its memos. A pull's block credits
  `amount`. A leg's block debits `amount`: the transfer plus the fee it names.
- **IC-1.** A call that timed out is not executed after its deadline. It is the hypothesis `ic1` above, not built
  in, and `noIC1_breaks` shows what follows without it.

### Ties to the TLA+ model

- **The state graphs are the same (AC-3).**
  - `agree/run.sh` runs TLC 2.19 on `proofs/tla/Journal.tla` with `-dump dot,actionlabels` for five configs
    (`agree/configs/B1` to `B5`). It also runs the Lean model's breadth-first search over `succs`
    (`Main/Agree.lean`).
  - `agree/agree.py` compares the two graphs: the same states, the same initial states and the same transitions,
    each with its TLA+ action name.
  - The five configs cover every action, all seven ledger fault modes, and both values of every Boolean
    constant.
  - `agree/plant.sh` flips the result of the block search (`Search`) in a copy of the model, and the comparison must fail.
- **Recorded traces replay the same (AC-4).**
  - `replay/replay.py` takes every run under `traces/`. These are recorded trace-validation runs of the
    exchange, each with its traces (`test/py/tracer.py`), TLC's verdicts (`result.json`), and the TLC config of
    each trace (`work/Tr_<key>.cfg`) where the run kept it. `traces/MANIFEST.md` says what each run is.
  - It cuts and keys the traces as `test/py/tracecheck.py` does, and replays each one through the Lean step
    function under `JournalTrace.tla`'s rule (`Main/Replay.lean`).
  - Lean's verdict and highest matched line must equal TLC's for every distinct trace.
  - **Same rule as this repository's `test/py/tracecheck.py`.** The cutting and keying rule copied into
    `replay/replay.py` (`norm`, `traces`, and the key: the sha256 of kind, timeout and lines) is the one in
    `test/py/tracecheck.py`, which differs from the version the runs were made with only in two places outside
    that rule:
    - the TLC config it writes sets `TrapFinally = TRUE` explicitly;
    - TLC is called without `-workers 1`.
    The replay takes each trace's constants from the config the run kept (`TrapFinally = TRUE` in every one), so
    neither difference reaches it. Where a run kept no config (`tv2-accept-run1`, `tv2-gap-run1`), the replay
    builds the constants from the run's bounds. The four constants the earlier model lacked take the values that
    reproduce it: `TrapFinally`, `SearchFirst` and `SearchUnknown` FALSE, `Dedup` TRUE.
- **The TLA+ files.**
  - `proofs/tla/Journal.tla` and `JournalTrace.tla` were transcribed from files with the same code: they differ
    only in comments, line for line, so every line number the Lean cases cite is unchanged.
  - `SOURCES.txt` records their code hash, the sha256 of the token sequence without comments.
  - AC-3 runs TLC on this repository's `Journal.tla` itself.

## M6: getTickAtSqrtRatio (`Exchange/M6/`)

`TickMath.lean` is the transcription of `src/math/TickMath.mo` and of `U256.floorDiv`, line for line, on Lean's
exact `Nat` and `Int`. It uses core Lean only.

| Theorem | Statement |
|---|---|
| `M6.m6` | for every `r` with `MIN_SQRT_RATIO ≤ r < MAX_SQRT_RATIO`, `getTickAtSqrtRatio r = some t` with `MIN_TICK ≤ t < MAX_TICK` and `getSqrtRatioAtTick t ≤ r < getSqrtRatioAtTick (t + 1)` |
| `M6.m6_none` | outside that range, `getTickAtSqrtRatio r = none` |
| `M6.m5_strictMono` | `getSqrtRatioAtTick` is strictly increasing on `[MIN_TICK, MAX_TICK]`, so the `t` of `m6` is unique |
| `M6.mags_nearest` (with `mag_nearest`, `mag0_nearest`) | each of the 20 `MAGS` constants is the nearest integer to 2^128 · √1.0001^(−2^i). This fixes every constant uniquely |
| `M6.width` (S1) | `0 ≤ tickHi − tickLow ≤ 1`, from `A + B < 2^128` |
| `M6.log2_bound` (S2) | the truncated log2 `ℓ` satisfies `ℓ·log 2 ≤ log(r / 2^96) ≤ ℓ·log 2 + log 2 / 2^14 + 2^-100` |
| `M6.ratio_log` (S3), `log_mag`, `magsOK` | for `|t| ≤ 887272`, `getSqrtRatioAtTick t` is within a relative 2^-30 of 2^96 · √1.0001^t |
| `M6.C_L` (S4) | the multiplier `C` against `2^64 · log 2 / log √1.0001`, from Mathlib's bounds on log 2 and the series for log 1.0001 |
| `M6.ratio_min`, `ratio_max`, `msb_spec` | the ends of the domain, and the most significant bit |

**The route is analytic.**
- S5 combines S1–S4 into the bracket. Its margin is about 4.9·10^-7 in logs against S3's 2^-30.
- No proof enumerates ticks.

### Tie to the code

`lake exe m6check` runs the transcription on every tick and on every tick boundary (ratio(t) − 1, ratio(t),
ratio(t) + 1). It also runs 200,000 seeded prices. It compares the results with `test/py/v3ref.py`, the
exchange's second implementation, which equals v3-core and the canister on every tick. This is a test of the
transcription, not a proof. `scripts/sources.py` checks that the files transcribed are the ones recorded in
`SOURCES.txt`.

## Plants (AC-2)

Each plant is one textual change. `plants/make.py` writes it as a patch, and `scripts/plant.sh` applies it to a
temporary copy. `plants/run.py` builds the copy, and the build must fail in a declaration listed for that plant in
`plants/EXPECT.txt`.

| Plant | The change | Must break |
|---|---|---|
| P1-no-block-search | the doubt rule believes a repeated refusal without the block search | `Journal.replySet_spec`, `inv_step` or `safety` |
| P2-no-ic1 | a timed-out call is kept as one that may still execute | `Journal.inv_step` or `late_empty` |
| P3-window-no-read | the window path makes new arguments without reading the blocks | `Journal.inv_step` |
| P4-no-dedup | the `dd` hypothesis dropped from `Good` | `Journal.apply_empty` |
| P5-ok-no-verify | a reply Ok credited without `verifyBlock` | `Journal.replySet_spec` |
| P6-retake-paid | a paid leg can be taken again as a claim | `Journal.inv_step` or `claim_kept` |
| Q1-square-rounds-up | the squaring step of log2 rounds up | `M6.sqStep_spec` |
| Q2-B-lowered | the upper offset `B` lowered by 2^124 | `M6.m6` |
| Q3-mags7-digit | one digit of `MAGS[7]` changed | `M6.mags_nearest` |

The M6 plants also run m6check in the copy.
- Q2 and Q3 differ from `v3ref` there.
- Q1 differs on no tested value, and only its proof catches it.

## Reproduce

From this directory (`proofs/lean`), in a fresh clone:

```
elan toolchain install $(cat lean-toolchain)    # Lean v4.36.0 (elan reads lean-toolchain)
scripts/lk.sh exe cache get                     # Mathlib's build files, Mathlib at v4.36.0 (lake-manifest.json)
scripts/check.sh                                # AC-1: build, source scan, #print axioms of every listed theorem
python3 -I plants/run.py <out>/plants           # AC-2: every plant breaks the proof it is planted against
TLA_JAR=<tla2tools.jar> agree/run.sh <out>/agree <work>     # AC-3: TLC's state graph = the Lean model's, B1-B5
agree/plant.sh <out>/agree-plant <work>                     # AC-3's plant: the comparison must fail
python3 -I replay/replay.py <out>/replay        # AC-4: every recorded trace run in traces/, Lean against TLC
scripts/lk.sh build m6check && python3 -I m6check/vectors.py 4 | .lake/build/bin/m6check   # m6check
python3 -I scripts/sources.py                   # the transcribed files against SOURCES.txt
```

- **TLC.** TLC 2.19 (`tla2tools.jar`, sha256 `936a262061c91469…`) at `tools/tla/tla2tools.jar` from the
  repository root, or wherever `TLA_JAR` points.
- **`scripts/lk.sh`.** It runs lake at nice 10, with 32 GB of virtual memory and 2 threads.
- **Exit codes.** Every command exits 0 on pass.

## Results (`evidence/`)

These come from a fresh clone of this repository, by the commands above. AC-1 to AC-4 are the acceptance lines
named there. Each `run-info.txt` records the source tree it ran on (`scripts/treehash.sh`: one hash over every
file of `proofs/lean` outside `evidence/` and this README).

| Line | Result | Record |
|---|---|---|
| AC-1 | build OK; no gap token in the 16 source files; all 28 theorems of `THEOREMS.txt` depend only on `propext`, `Classical.choice`, `Quot.sound` | `evidence/check.txt` |
| AC-2 | 9 of 9 plants break the declaration expected. m6check on the copy: Q2 differs on 220,587 lookups, Q3 on 198, Q1 on none | `evidence/plants/` |
| AC-3 | on this repository's `proofs/tla/Journal.tla`, B1–B5 identical: 192,032 states and 630,615 transitions, 0 differ. The plant: 24,416 states differ, so the comparison fails as required | `evidence/agree/`, `evidence/agree-plant/` |
| AC-4 | the 8 runs of `traces/`, 74 distinct traces: Lean = TLC on all 74 (72 accepted, 2 rejected at the same line as TLC) | `evidence/replay/` |
| m6check | 1,774,545 ratios and 5,523,635 tick lookups, 0 differ from `test/py/v3ref.py` | `evidence/m6check.txt` |
| sources | the 6 files of `SOURCES.txt` match by sha256 | `evidence/sources.txt` |
