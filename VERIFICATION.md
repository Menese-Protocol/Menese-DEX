# Verification

Sections 1 to 3 record commit 3643e4e (module b69f5ade); the section "Release c2bd652d" records the current head.

How anyone can reproduce the build hash and run the checks, and the results on this commit.

## 1. Reproduce the build

1. Build the compiler named in `BUILD.md` with `compiler/rebuild-moc.sh`, which checks its SHA-256.
2. Install the mops packages `core` 2.5.0 and `sha2` 0.1.9 (`mops install`, or place them under
   `~/.cache/mops/packages/core@2.5.0` and `sha2@0.1.9`).
3. From a fresh clone:

```sh
MOC=<compiler> ./build.sh src/Exchange.mo .build/exchange.wasm
sha256sum .build/exchange.wasm
```

The SHA-256 must be the one in `BUILD.md`. Building twice gives the same bytes.

## 2. Run the checks

```sh
./test/build_modules.sh                                            # every module the tests install
python3 test/py/gate2.py all .runs/gate2                           # gate 2: the maths against v3-core
tools/fv-venv/bin/python proofs/smt/run.py                         # SMT proofs
python3 test/py/tracecheck_selftest.py .runs/tv0                   # trace validation, self-test
(cd proofs/tla && java -cp ../../tools/tla/tla2tools.jar tlc2.TLC -config configs/safety.cfg Journal.tla)
./test/run_gates.sh .build/exchange.wasm local 04:regress 05:gate5 B2:gov_doors
```

`docs/TESTS.md` gives every suite's pass line and the broken build each must fail on. Each suite prints a `RESULT`
line; `test/run_gates.sh` keeps its output under `.runs/`.

The tools, at the versions the results below were produced with:

| Tool | Version | Where the tests look for it |
|---|---|---|
| Motoko compiler (release) | SHA-256 `6a2802400ccb121311c1dc7d34d066f1936cddfbb048a7d8a75789b9563212d3` | `$MOC` for `build.sh` |
| mops packages | `core` 2.5.0, `sha2` 0.1.9 | `~/.cache/mops/packages` or `$MOPS_PACKAGES` |
| PocketIC | pocket-ic-server 16.0.0 | `pocket-ic-server` on `PATH`, or `POCKET_IC_BIN` |
| Foundry | forge Version: 1.10.0 | `oracle/foundry/bin/forge` |
| solc | Version: 0.7.6+commit.7338295f.Linux.g++ | `oracle/foundry/bin/solc-0.7.6` |
| Uniswap v3-core | the commit in `oracle/V3_CORE_COMMIT`, unmodified | `oracle/v3-core/` |
| Z3 (`z3-solver`) | 4.13.0 | the Python that runs `proofs/smt/run.py` (`tools/fv-venv/` in the commands) |
| TLC (`tla2tools.jar`) | 2.19, SHA-256 `936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88` | `tools/tla/tla2tools.jar` |
| ICRC-ME ledger module | SHA-256 `069fd55099aad8c7c65057df4352f69584b391069d42122247ea201cffbc524e` | `.build/icrc_me.wasm` |
| Java | openjdk version "21.0.10" 2026-01-20 | `PATH` |
| Python | Python 3.12.13, with `ic-py` and `requests` | `PATH` |

## 3. Results on this commit

### From a fresh clone of this repository

| Check | Command | Result |
|---|---|---|
| Build | `build.sh src/Exchange.mo`, twice, with each compiler of `BUILD.md` | pass: the release build gives `b69f5ade3f852474d204a3aace4bc015de98652f3dcd65c5e9543adbf3692dc7`, twice, the same as the development record's `src/` at the source commit; each other compiler also gives the record's module |
| History | every commit whose `src/` comes from the development record, built against the record's `src/` at that commit | pass: 13 of 13 commits give the same module (or, before the canister exists, the same files) |
| Authors | `git log --format='%an <%ae>' \| sort -u` | 2 identities: the author of commits 1 to 3 (`PROVENANCE.md`) and `Menese DeFi Team <dev@menese.io>` |
| Scrub | `tools/gates/scrub_grep.py`, every commit's files and every message | 0 failing hits; 130 allowed (the lineage authorship, the DAO package and the text that explains it, and one word of the Apache-2.0 text in `compiler/LICENSE`, upstream Motoko 1.4.1) |
| Rerun | the pipeline twice from the same source | pass: two runs, identical commit ids and trees (27 commits) |
| Gate 4, proof 1: regression tests R1 to R10 | `test/py/regress.py` | pass, exit 0: RESULT 14 of 14  (38s) |
| Gate 5: tick cap, routing, smallest position | `test/py/gate5.py` | pass, exit 0: RESULT 4 of 4  (118s) |
| B1: a cancel rebuilds the round's marks | `test/py/cancel_marks.py` | pass, exit 0: RESULT PASS: cancel marks, 4 cases; failing 0  (16s) |
| B2: governance only through the dao_* doors | `test/py/gov_doors.py` | pass, exit 0: RESULT PASS: governance doors, 95 methods, 7 doors; proof 1 0 findings, proof 2 0  (4s) |
| B5: returned money goes to the account it was pulled from | `test/py/refund_from.py` | pass, exit 0: RESULT PASS: refunds to the pull account, 6 cases; failing 0  (18s) |
| Gate 2: the maths against v3-core | `test/py/gate2.py all` | pass, exit 0: GATE 2 PASS |
| SMT proofs M1 to M9 and the vector ties | `proofs/smt/run.py` | pass, exit 1: every statement gives the status `docs/TESTS.md` states; run.py exits 1 because the one-formula statements of M2 (width monotonicity, rounded up) and M4 (exact input) stay "unknown" within 600 s, as stated there; m4_lemmas.py proves them as a lemma chain |
| TV-0: trace validation self-test | `test/py/tracecheck_selftest.py` | pass, exit 0: TV-0 PASS |
| TLA+ `no-ic1.cfg` | TLC 2.19, 4 threads | pass: expected violated, got violated; Error: Invariant Safety is violated. / Error: The behavior up to this point is: / 77189 states generated, 32401 distinct states found, 20615 states left on queue. |
| TLA+ `nodedup-late.cfg` | TLC 2.19, 4 threads | pass: expected violated, got violated; Error: Invariant NoDouble is violated. / Error: The behavior up to this point is: / 272253 states generated, 96200 distinct states found, 53279 states left on queue. |
| TLA+ `plant-noproof-leg-41.cfg` | TLC 2.19, 4 threads | pass: expected violated, got violated; Error: Invariant Safety is violated. / Error: The behavior up to this point is: / 3786 states generated, 2168 distinct states found, 1099 states left on queue. |
| TLA+ `plant-noproof-leg-double-41.cfg` | TLC 2.19, 4 threads | pass: expected violated, got violated; Error: Invariant NoDouble is violated. / Error: The behavior up to this point is: / 21704 states generated, 10708 distinct states found, 4088 states left on queue. |
| TLA+ `plant-noproof-leg-double.cfg` | TLC 2.19, 4 threads | pass: expected holds, got holds; Model checking completed. No error has been found. / 128760 states generated, 42411 distinct states found, 0 states left on queue. |
| TLA+ `plant-noproof-leg.cfg` | TLC 2.19, 4 threads | pass: expected holds, got holds; Model checking completed. No error has been found. / 128760 states generated, 42411 distinct states found, 0 states left on queue. |
| TLA+ `plant-noproof.cfg` | TLC 2.19, 4 threads | pass: expected violated, got violated; Error: Invariant Safety is violated. / Error: The behavior up to this point is: / 211589 states generated, 79331 distinct states found, 43780 states left on queue. |
| TLA+ `plant-resend-nodedup.cfg` | TLC 2.19, 4 threads | pass: expected violated, got violated; Error: Invariant NoDouble is violated. / Error: The behavior up to this point is: / 10250 states generated, 5290 distinct states found, 3827 states left on queue. |
| TLA+ `plant-unknown-resend-nodedup.cfg` | TLC 2.19, 4 threads | pass: expected violated, got violated; Error: Invariant NoDouble is violated. / Error: The behavior up to this point is: / 10915 states generated, 5500 distinct states found, 3982 states left on queue. |
| TLA+ `safety-finally.cfg` | TLC 2.19, 4 threads | pass: expected holds, got holds; Model checking completed. No error has been found. / 64530541 states generated, 14331920 distinct states found, 0 states left on queue. |
| TLA+ `safety-nodedup.cfg` | TLC 2.19, 4 threads | pass: expected holds, got holds; Model checking completed. No error has been found. / 64530541 states generated, 14331920 distinct states found, 0 states left on queue. |
| TLA+ `safety.cfg` | TLC 2.19, 4 threads | pass: expected holds, got holds; Model checking completed. No error has been found. / 69833586 states generated, 16130934 distinct states found, 0 states left on queue. |

The fourth row above is a check of how this repository was published, made with the publishing tools, which are not
part of this repository. The other rows can be run from a clone with the tools `tools/setup.sh` fetches (section "Release
c2bd652d").

### On the same module in the development record

The development record ran these suites on the module with SHA-256 `b69f5ade3f852474d204a3aace4bc015de98652f3dcd65c5e9543adbf3692dc7`, the release build of this
`src/`:

| Suite | Line | Result |
|---|---|---|
| Gate 1 (`gate1.py`, `XC_POOLS_CHECK`) | all | pass: 40,000 operations, 54 pools, 4 launches graduated; proof 1 and proof 2 findings 0; the Pools-page checks 0 findings |
| Gate 3 (`gate3.py`) | all | pass: 10,000 pairs and 10,000 splits, 90,345 operations compared with v3-core; proof 1 and proof 2 findings 0 |
| Gate 5 (`gate5.py`) | all, with the large order read under carry | pass: 4 of 4; plants `round_no_band` red on (b), `r4_early_return` and `r4_late_return` red on (c) |
| Gate 6 (`rounds.py`) | all, and the ride case | pass: 60 of 60; ride 60 of 60, the attacker's value at most 0 everywhere |
| Gate 7 (`gate7.py`) | all | pass: 20 launches, 14 graduated, 0 findings |
| Gate 9 (`upgrade.py`, `upgrade_launch.py`) | all stages | pass: 13 of 13; launch stages 6 of 6 |
| Gate 10 (`exit10.py`) | all | pass: 7 exits in 7 situations, 0 findings on both proofs |
| Gate G (`gate_g.py`) | proofs 1 and 2 | pass: 0 findings |
| Governance doors (`gov_doors.py`) | B2-1, B2-2 | pass: 95 methods, 7 doors, 0 findings |
| Journal retention (`retention.py`) | all | pass: 0 findings |
| Cancel exits (`cancel_at_clear.py`) | C1 to C6 | pass; plant `cancel_never_at_once` red on C4, and the C5 plant red on C5 |
| Cancels (`cancel_marks.py`) | B1, 4 cases | pass; plant `cancel_at_once` red |
| 1c-7 (`rounds.py limit_partial`) | 1c-7 | pass: 5 of 5; plant `round_no_floor` red |
| Isolated clears (`clears.py`) | 3 cases | pass |
| Carry (`carry.py`) | multi, deadline, held, upgrade (CO-2 to CO-4) | pass: 5 of 5, 5 of 5, 3 of 3, 3 of 3; plant `carry_pay_per_round` red on multi and held |
| Standing orders (`standing.py`) | SO-1 walk (SO-1, SO-2 (a), SO-3 (a), SO-6, SO-7 (iii)) | pass, books equal |
| Standing orders | SO-3 (c), SO-4, SO-5, SO-7 (i) and (ii) | pass; plants `standing_window_zero` (SO-4) and `dca_fixed_time` (SO-5) red |
| Standing orders | SO-8: proof 1, the walk upgraded, pending DCA draws | pass; plants `standing_transient_ring` and `draws_dropped_on_upgrade` red |
| DCA slice times (`standing.py`) | drawn once; a returned slice keeps its turn | pass; plant `dca_fixed_time` red |
| Lessons plants | ML-04, ML-08, ML-37, ML-37w, ML-40, ML-C3, ML-C4, ML-C6, ML-C8, ML-01 | each plant red on its line |
| SMT (`proofs/smt/run.py`, z3 4.13.0) | M1 to M9 | every statement with its stated status; M9c2 proved |

The development record ran the ledger gates (G1 to G4), F-1, F-2, the Part B lines, ML-01 and TV-1 on
earlier builds of this work, before the last changes to rounds and DCA times; those results are not claimed for this
module. The memory soak had no result on this module in the record.

The suites of `docs/TESTS.md` not listed above were not run on this module: their results are not claimed here.

## Release c2bd652d

The sections above are the record of commit `3643e4e` and its module `b69f5ade`. This section is the record of the
module `c2bd652d0c8a656b4433a50ec0e8dd2cedcfce673da49d46f5ec06ed5ccc9139`, built from the current head.

### Tools and the continuous checks

`tools/setup.sh` fetches every tool and module the commands below use and checks each against a pinned SHA-256 (or a
git commit and tree hash); nothing that fails its check is used. `source tools/env.sh` then sets `PATH`, `MOC`,
`MOPS_PACKAGES` and `POCKET_IC_BIN`. Its steps (`tools/setup.sh <step>`; with no step: packages, smt, tla, tests,
modules; `all`: every step):

| Step | What | From |
|---|---|---|
| `compiler` | the release compiler, into `tools/moc-release` | `compiler/rebuild-moc.sh` (needs nix), checked against `BUILD.md` |
| `packages` | mops `core` 2.5.0 and `sha2` 0.1.9, into `tools/mops/packages` | their git tags, checked by `build.sh`'s tree hashes |
| `smt` | `z3-solver` 4.13.0, into `tools/fv-venv` | PyPI, by hash (`tools/requirements-fv.txt`) |
| `tla` | `tools/tla/tla2tools.jar` | the TLA+ tools v1.7.4 release |
| `tests` | PocketIC server 16.0.0, `didc`, `dfx` 0.32.0 into `tools/bin`; the Python packages into `tools/test-venv` | their releases; PyPI, by hash (`tools/requirements-tests.txt`) |
| `modules` | `.build/icrc_me.wasm`, `.build/splitter.wasm`, `.build/sns/sns_governance.did`, `pocket-ic/ledger.wasm.gz`, `.build/exchange-prev.wasm`, `.build/exchange-base.wasm`, and this tree's modules (`test/build_modules.sh`, the steady module) | `test/modules/icrc_me.wasm`; `Menese-Protocol/mpv-fee-splitter` at `464ecf7`, built as its `build/BUILD.md` states with upstream Motoko 1.4.1; `dfinity/ic` at `c6d9ec1`; DFINITY's ICP ledger build at IC commit `69b7550` (the module `ryjl3` runs); this repository's history |
| `gate2` | Foundry 1.10.0 and solc 0.7.6 into `oracle/foundry/bin`, Uniswap v3-core into `oracle/v3-core` | their releases; the commit in `oracle/V3_CORE_COMMIT` |

- `test/modules/icrc_me.wasm` is the ICRC-ME ledger module the DAO package approves for launch ledgers
  (`dao/11-money-settings.md`), SHA-256 `069fd55099aad8c7c65057df4352f69584b391069d42122247ea201cffbc524e`, built from
  `Menese-Protocol/ICRC-ME` at `ecf19ec`.
- `.build/exchange-prev.wasm` is this `build.sh` on the `src/` of commit `45f54b0`, SHA-256
  `e7b0834eeb54f7aaf62e38634392f0702ccd76d62420aab7bee23b52b8957163`.
- `.build/exchange-base.wasm` is commit `3643e4e`'s module built with that commit's own `build.sh`, which gives the
  compiler the packages' absolute path. Its SHA-256 is `b69f5ade…` when the packages are at the path the release build
  had them, and another hash elsewhere, from the same code.

`.github/workflows/verify.yml` runs on every push to `main`, on every pull request, and by hand, on GitHub's runners
and from this repository alone:

- the release compiler rebuilt from source, and the module built twice to the hashes in `BUILD.md`;
- the SMT proofs, checked by `tools/check_smt.py` against the statuses `docs/TESTS.md` states;
- the twelve TLA+ safety and plant configs, checked by `tools/check_tla.sh` against the outcomes `docs/TESTS.md`
  states (the four liveness configs take hours each, past a runner's limit, and run with `TLA_LIVE=1`);
- the Lean proofs (`proofs/lean/scripts/check.sh`: the build, the source scan, the axioms of every listed theorem);
- `err_before_write`, `inspect_lint`, regress, gate 5, B1, B2, B5, gate 9, gate G, the three standing fee cases,
  TV-0 and the upgrade from the previous release.

Gate 2, the A43 and route suites, and the longer runs are run with the commands below.

### 1. Reproduce the build

1. Build the compiler named in `BUILD.md` with `compiler/rebuild-moc.sh`, which checks its SHA-256.
2. Install the mops packages `core` 2.5.0 and `sha2` 0.1.9 (`tools/setup.sh packages` and `source tools/env.sh`,
   `mops install`, or place them under `~/.cache/mops/packages/core@2.5.0` and `sha2@0.1.9`).
3. From a fresh clone:

```sh
MOC=<compiler> ./build.sh src/Exchange.mo .build/exchange.wasm
sha256sum .build/exchange.wasm
```

The SHA-256 must be the one in `BUILD.md`. Building twice gives the same bytes. `./build.sh --steady src/Exchange.mo
.build/exchange-steady.wasm` builds the steady module (`BUILD.md`).

### 2. Run the checks

```sh
tools/setup.sh && source tools/env.sh                             # the tools and modules below
export XC_FROM=$PWD/.build/exchange-base.wasm                      # the previous release
./build.sh --steady src/Exchange.mo .build/exchange-steady.wasm    # the module upgrades go to
export XC_UPGRADE_WASM=$PWD/.build/exchange-steady.wasm
./test/build_modules.sh                                            # every module the tests install
python3 test/py/err_before_write.py && python3 test/py/inspect_lint.py .build/exchange.wasm src/Exchange.mo
./test/run_gates.sh .build/exchange.wasm local 04:regress 05:gate5 B1:cancel_marks B2:gov_doors B5:refund_from 09:upgrade
./test/run_gates.sh .build/exchange.wasm local A43:a43_exits A43:a43_locks A43:a43_share A43:a43_settle A43:a43_opid \
    A43:a43_history A43:refuse_codes RT:route_worst RT:route_choice TV0:tracecheck_selftest
python3 test/py/standing_fee.py free .runs/sf-free
python3 test/py/standing_fee.py by_hand .runs/sf-by_hand
XC_WASM=.build/exchange.wasm python3 test/py/standing_fee.py one_unit .runs/sf-one_unit
XC_WASM=.build/exchange.wasm python3 test/py/standing_upgrade.py .runs/su
tools/setup.sh gate2                                               # Foundry, solc, v3-core
python3 test/py/gate2.py all .runs/gate2                           # the maths against v3-core
tools/fv-venv/bin/python proofs/smt/run.py                         # SMT proofs
tools/fv-venv/bin/python tools/check_smt.py                        # the same, checked against docs/TESTS.md
tools/check_tla.sh                                                 # the TLA+ safety and plant configs, checked
TLA_LIVE=1 tools/check_tla.sh                                      # with the four liveness configs (hours each)
```

`docs/TESTS.md` gives every suite's pass line and the broken build each must fail on. Each suite prints a `RESULT`
line; `test/run_gates.sh` keeps its output under `.runs/`. The module carries a one-way migration (`BUILD.md`), so
every upgrade in the suites goes to the steady module (`XC_UPGRADE_WASM`).

The tools, at the versions the results below were produced with:

| Tool | Version | Where the tests look for it |
|---|---|---|
| Motoko compiler (release) | SHA-256 `6a2802400ccb121311c1dc7d34d066f1936cddfbb048a7d8a75789b9563212d3` | `$MOC` for `build.sh` |
| mops packages | `core` 2.5.0, `sha2` 0.1.9 | `~/.cache/mops/packages` or `$MOPS_PACKAGES` |
| PocketIC | pocket-ic-server 16.0.0 | `pocket-ic-server` on `PATH`, or `POCKET_IC_BIN` |
| Foundry | forge Version: 1.10.0 | `oracle/foundry/bin/forge` |
| solc | Version: 0.7.6+commit.7338295f.Linux.g++ | `oracle/foundry/bin/solc-0.7.6` |
| Uniswap v3-core | the commit in `oracle/V3_CORE_COMMIT`, unmodified | `oracle/v3-core/` |
| Z3 (`z3-solver`) | 4.13.0 | the Python that runs `proofs/smt/run.py` (`tools/fv-venv/` in the commands) |
| TLC (`tla2tools.jar`) | 2.19, SHA-256 `936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88` | `tools/tla/tla2tools.jar` |
| ICRC-ME ledger module | SHA-256 `069fd55099aad8c7c65057df4352f69584b391069d42122247ea201cffbc524e` | `.build/icrc_me.wasm` |
| Java | openjdk version "21.0.10" 2026-01-20 | `PATH` |
| Python | Python 3.12.13, with `ic-py` and `requests` | `PATH` |

### 3. Results on this commit

#### From a fresh clone of this repository

Run on 2026-12-10, with the tools above.

| Check | Command | Result |
|---|---|---|
| Build | `build.sh src/Exchange.mo`, twice, with the release compiler | pass: `c2bd652d0c8a656b4433a50ec0e8dd2cedcfce673da49d46f5ec06ed5ccc9139` twice; steady module `2cdfa98b5980a89ba8a8e9d2735d194f69fd982ee664fd47ed04cefc7b1d2813` |
| History | every commit since `3643e4e` that changes `src/`, built with this `build.sh` | pass: 14 of 14 commits give the same module as the `src/` of their source commit (`PROVENANCE.md`); the last two give `c2bd652d…` |
| Test modules | `test/build_modules.sh` | pass, exit 0: the exchange module built is `c2bd652d…` |
| `#err` before the first write | `test/py/err_before_write.py` | pass: 0 `#err` after a state write |
| Ingress inspect | `test/py/inspect_lint.py` | pass: 44 update methods, each with its arm |
| Regression tests R1 to R10 | `test/py/regress.py` | pass: 14 of 14 |
| Gate 5: tick cap, routing, smallest position | `test/py/gate5.py` | pass: 4 of 4 |
| B1: a cancel rebuilds the round's marks | `test/py/cancel_marks.py` | pass: 4 cases, failing 0 |
| B2: governance only through the dao_* doors | `test/py/gov_doors.py` | pass: 115 methods, 7 doors; 0 findings on both checks |
| B5: returned money goes to the account it was pulled from | `test/py/refund_from.py` | pass: 6 cases, failing 0 |
| Gate 9: upgrades | `test/py/upgrade.py` | pass: 13 of 13 stages |
| Upgrade from the previous release | `test/py/standing_upgrade.py`, from `b69f5ade3f852474d204a3aace4bc015de98652f3dcd65c5e9543adbf3692dc7` (commit `3643e4e`, its own `build.sh`) | pass: 13 of 13 stages |
| Exits under every state | `test/py/a43_exits.py` | pass: 256 of 256 exits committed in 32 runs; 0 findings on both checks |
| Owner locks | `test/py/a43_locks.py` | pass: 7 of 7 lines |
| Launcher shares | `test/py/a43_share.py` | pass: 6 of 6 lines |
| Settling doubt | `test/py/a43_settle.py` | pass: 10 of 10 lines |
| Replies and exactly-once keys | `test/py/a43_opid.py` | pass: 6 of 6 lines |
| Kept price history | `test/py/a43_history.py` | pass: 6 of 6 lines |
| Refusal codes | `test/py/refuse_codes.py` | pass: 79 refusal texts, each with its code |
| Route search, worst case | `test/py/route_worst.py` | pass: worst unrouted swap 2,893,404,897 instructions, 7.2% of the 40,000,000,000 limit; 867 candidates over 84 pools |
| Route search, ordinary markets | `test/py/route_choice.py` | pass: 300 searches, 0 findings |
| Trace validation, self-test | `test/py/tracecheck_selftest.py` | pass: TV-0 PASS |
| Standing fee, free | `test/py/standing_fee.py free` | pass |
| Standing fee, by hand | `test/py/standing_fee.py by_hand` | pass: at 10 and 100 bps, 4 executions each with reserve, input and fee equal to the rule; the DAO book up by the computed fees (15 and 132); amounts 2 and 3 refused at placement |
| Standing fee, 1-unit orders | `test/py/standing_fee.py one_unit`, from `b69f5ade3f852474d204a3aace4bc015de98652f3dcd65c5e9543adbf3692dc7` | pass: refused at placement on this module; the four placed on the previous release each close "below the ledger fee" after the upgrade, unit returned, no fee, no execution |
| Gate 2: the maths against v3-core | `test/py/gate2.py all` | pass: GATE 2 PASS |
| SMT proofs M1 to M9 | `proofs/smt/run.py` | pass, exit 1: every statement gives the status `docs/TESTS.md` states; run.py exits 1 because the one-formula statements of M2 (width monotonicity, rounded up) and M4 (exact input) stay "unknown" within 600 s, as stated there; m4_lemmas.py proves them as a lemma chain |

`proofs/tla/`, `proofs/lean/`, `oracle/` and `compiler/` are unchanged since commit `3643e4e`; their results are the
ones in the sections above.

#### Longer runs on the same module

These runs used the module with SHA-256 `c2bd652d0c8a656b4433a50ec0e8dd2cedcfce673da49d46f5ec06ed5ccc9139` and the
suites of this commit:

| Suite | Line | Result |
|---|---|---|
| Gate 1 (`gate1.py`, `XC_POOLS_CHECK`) | 2 x 20,000 operations | pass: 40,000 operations, 54 pools, 4 launches graduated; 0 findings on both checks; the Pools-page checks 0 findings |
| Gate 3 (`gate3.py`) | all | pass: 10,000 pairs and 10,000 splits, 90,478 operations compared with v3-core, 60,415 swap-log rows checked; 0 findings on both checks |
