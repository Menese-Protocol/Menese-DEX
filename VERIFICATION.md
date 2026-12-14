# Verification

Sections 1 to 3 record commit 3643e4e (module b69f5ade); the section "Release c2bd652d" records commit d8ac67c; the
section "Release cd5cbbf9" records commit 264743c; the section "Release e7d007dd" records the module of that name; the
section "Release f327912a" records the current head.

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
module `c2bd652d0c8a656b4433a50ec0e8dd2cedcfce673da49d46f5ec06ed5ccc9139`, built from commit `d8ac67c`.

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

## Release cd5cbbf9

The section "Release c2bd652d" is the record of commit `d8ac67c` and its module `c2bd652d…`. This section is the
record of the module `cd5cbbf9bc704ee4fbbf75a204b10e4b6e9fd0f2c00e3012f6c467225acc5122` and its steady module
`070dd9c19851abb07354093828b097b7ecdc812f0d8b92c6d006e4076a97b706`, built from commit `264743c`. It adds listing by a
launcher, reservations, `increaseLiquidity`, position transfers, per-owner position caps, the record of the ledger
modules in use, and the notice before an upgrade (`README.md`, `docs/TESTS.md`). The tools and the continuous checks
are those of the section above; `tools/setup.sh modules` also builds the previous release's module from commit
`d8ac67c` into `.build/exchange-c2bd652d.wasm` and checks its SHA-256, and `.github/workflows/verify.yml` also checks
that the interface only grows (`didc check` of the build's interface against `dao/installed.did`, the interface of
`c2bd652d`).

### 1. Reproduce the build

As in the section above; `BUILD.md` gives both hashes. An upgrade from `c2bd652d` installs `exchange-steady.wasm`:
the release form's migration starts from stored state without `#settled`, and `c2bd652d`'s has it, so that upgrade
is refused and the module and state are left as they were.

### 2. Run the checks

The commands of the section above, then the suites of this release:

```sh
tools/setup.sh && source tools/env.sh                              # also builds .build/exchange-c2bd652d.wasm
export XC_WASM=$PWD/.build/exchange.wasm XC_UPGRADE_WASM=$PWD/.build/exchange-steady.wasm
export XC_FROM=$PWD/.build/exchange-c2bd652d.wasm                   # the previous release
didc check .build/exchange.did dao/installed.did                    # the interface only grows
for s in a58_listing a58_reserve a58_transfer a58_modules a58_notice; do python3 test/py/$s.py .runs/$s; done
python3 test/py/a58_cap.py .runs/a58_cap 100000                     # 100,000 positions of one owner
tools/setup.sh gate2                                                # v3-core for the increase differential
A58_INC_RANDOM=2000 python3 test/py/a58_increase.py .runs/a58_increase
python3 test/py/ledger_release_check.py .build/ledger-applies-repeat.wasm test .runs/lrc-planted   # red on 1 to 3
python3 tools/ledger_releases.py --out .runs/releases --last 3 --sns
XC_PREV_WASM=$XC_FROM XC_WASM=$XC_UPGRADE_WASM python3 test/py/upgrade.py .runs/upgrade-from-c2bd652d
XC_PREV_WASM=$XC_FROM XC_WASM=$XC_UPGRADE_WASM python3 test/py/standing_upgrade.py .runs/su-from-c2bd652d
./test/run_gates.sh .build/exchange.wasm local A43:a43_exits A43:a43_locks A43:a43_share A43:a43_settle A43:a43_opid \
    A43:a43_history
```

`a43_settle` reads `.build/ledger-loses-funds.wasm`, and `a58_modules` and the planted release check read
`.build/ledger-applies-repeat.wasm`; `test/build_modules.sh` builds both. Every upgrade of the exchange in the suites
is announced first and waits out `upgradeNoticeSec` on the PocketIC clock (`docs/TESTS.md`, "Running").

### 3. Results on this module

#### From a fresh clone of this repository

Run on 2026-12-11 with the tools of the section above: the build, the interface check and the test suites of
`.github/workflows/verify.yml`, with its commands.

| Check | Command | Result |
|---|---|---|
| Build | `build.sh src/Exchange.mo`, twice, and `build.sh --steady`, with the release compiler | pass: `cd5cbbf9bc704ee4fbbf75a204b10e4b6e9fd0f2c00e3012f6c467225acc5122` twice; steady module `070dd9c19851abb07354093828b097b7ecdc812f0d8b92c6d006e4076a97b706` |
| Tools and modules | `tools/setup.sh packages tla tests modules` | pass, exit 0; `.build/exchange-c2bd652d.wasm` checked against its SHA-256 |
| The interface only grows | `didc check .build/exchange.did dao/installed.did` | pass, exit 0, with the warning below |
| `#err` before the first write | `test/py/err_before_write.py` | pass: 0 `#err` after a state write |
| Ingress inspect | `test/py/inspect_lint.py` | pass: 55 update methods, each with its arm |
| Regression tests R1 to R10 | `test/py/regress.py` | pass: 14 of 14 |
| Gate 5: tick cap, routing, smallest position | `test/py/gate5.py` | pass: 4 of 4 |
| B1: a cancel rebuilds the round's marks | `test/py/cancel_marks.py` | pass: 4 cases, failing 0 |
| B2: governance only through the dao_* doors | `test/py/gov_doors.py` | pass: 129 methods, 7 doors; 0 findings on both checks |
| B5: returned money goes to the account it was pulled from | `test/py/refund_from.py` | pass: 6 cases, failing 0 |
| Gate 9: upgrades | `test/py/upgrade.py` | pass: 13 of 13 stages |
| Gate G: the DAO package | `test/py/gate_g.py` | pass: 0 findings on both checks |
| Standing fee, free, by hand, 1-unit orders | `test/py/standing_fee.py` | pass, all three |
| Trace validation, self-test | `test/py/tracecheck_selftest.py` | pass: TV-0 PASS |
| Upgrade from an earlier release | `test/py/standing_upgrade.py`, from commit `3643e4e`'s module built here | pass: 13 of 13 stages |

#### The suites of this release, on the same module

| Check | Command | Result |
|---|---|---|
| Listing by a launcher | `test/py/a58_listing.py` | pass: 6 of 6 lines |
| Reservations | `test/py/a58_reserve.py` | pass: 5 of 5 lines |
| Adding to a position | `test/py/a58_increase.py`, `A58_INC_RANDOM=2000` | pass: 4 of 4 lines; line 1, 2,022 operations against v3-core's `UniswapV3Pool`, 0 differences |
| Position transfers | `test/py/a58_transfer.py` | pass: 5 of 5 lines |
| Per-owner position caps | `test/py/a58_cap.py`, n = 100,000 | pass: 4 of 4 lines; at 100,000 positions `myPositions` 3,394,528 instructions (last page), `getPosition` 5,377,020, `positionCap` 3,718,915, each under the query limit of 5,000,000,000 and at most 1.41x the same read at 1 position |
| Ledger modules in use | `test/py/a58_modules.py` | pass: 4 of 4 lines |
| The notice before an upgrade | `test/py/a58_notice.py` | pass: 4 of 4 lines |
| The interface only grows | `didc check .build/exchange.did dao/installed.did` | pass, exit 0; one warning, the reply variant `OutcomeView` read as `Outcome` (a client built on `c2bd652d`'s interface reads a `#transferred` outcome as `null`, `docs/INVARIANTS.md` rule 5) |
| Exits under every state | `test/py/a43_exits.py` | pass: 256 of 256 exits committed in 32 runs; 0 findings on both checks |
| Owner locks, launcher shares, exactly-once keys, kept price history | `a43_locks`, `a43_share`, `a43_opid`, `a43_history` | pass: 7 of 7, 6 of 6, 6 of 6, 6 of 6 lines |
| Settling doubt | `test/py/a43_settle.py` | pass: 10 of 10 lines |
| Upgrades, from the previous release | `test/py/upgrade.py`, `XC_PREV_WASM` `c2bd652d`, into the steady module | pass: 13 of 13 stages |
| Upgrade from the previous release, with standing orders | `test/py/standing_upgrade.py`, from `c2bd652d` into the steady module | pass: 13 of 13 stages |
| Gate 2: the maths against v3-core | `test/py/gate2.py all` | pass: GATE 2 PASS |
| A ledger module that applies a repeated transfer | `ledger_release_check.py` on `.build/ledger-applies-repeat.wasm` | red on lines 1 to 3, as required; no draft |
| DFINITY ledger releases | `tools/ledger_releases.py --last 3 --sns` | ICRC-1 ledger 2026-03-09 (both builds) and the SNS ledger: already on `ledgerModules`; 2026-02-02 and 2025-10-27 (both builds each): the check green, four drafts for function 1201 |

Each mutation test of these suites (`docs/TESTS.md`), applied to this module's source, is red on its line: the 19 of
the suites of this release, and `dup_no_stop`, `settle_audit_stop` and `settle_in_flight` of `a43_settle`.

#### Longer runs on the same module

| Suite | Line | Result |
|---|---|---|
| Gate 1 (`gate1.py`, `XC_POOLS_CHECK`) | 2 x 20,000 operations, seed 20261126 | pass: 40,000 operations, 54 pools, 4 launches graduated; 0 findings on both checks; the Pools-page checks 0 findings over 38,857 calls |
| Gate 3 (`gate3.py`) | all | pass: 10,000 pairs and 10,000 splits, 90,478 operations compared with v3-core, 60,415 swap-log rows checked; 0 findings on both checks |

## Release e7d007dd

The section "Release cd5cbbf9" is the record of commit `264743c` and its module `cd5cbbf9…`. This section is the
record of the module `e7d007dd7c0eda703156e96475b56b70f5b58d78251e62c75d3a785b698317af` and its steady module
`1331df45ae100c8e7bc4561c07dcf1b4a3673c4e7b1bb78d5b716c8b9480e1fb`, built from the commit that adds this section. It adds timers set by
work (one housekeeping timer every 10 minutes; the sweep, the round clears and the standing-order check set by the
work that needs them), the refusal of entries under the cycles reserve (`E_LOW_CYCLES`), and the built-in defaults
`largeOrderBps` 500 and `daoFeeDen` 5 (`README.md`, `docs/TESTS.md`). The tools and the continuous checks are those of
the sections above.

### 1. Reproduce the build

As in the sections above; `BUILD.md` gives both hashes. An upgrade from `cd5cbbf9` installs `exchange-steady.wasm`.
The stored types of `cd5cbbf9` and of this module are compatible (`moc --stable-compatible` on the two steady
sources). A stored setting keeps its value across an upgrade: an exchange installed with `largeOrderBps` 100 or
`daoFeeDen` 6 keeps them until a settings change.

### 2. Run the checks

The commands of the sections above, then the suites of this release:

```sh
tools/setup.sh && source tools/env.sh
export XC_WASM=$PWD/.build/exchange.wasm XC_UPGRADE_WASM=$PWD/.build/exchange-steady.wasm
python3 test/py/a61_lowcycles.py .runs/a61_lowcycles
python3 test/py/a61_large.py .runs/a61_large
XC_FROM=<cd5cbbf9's exchange.wasm> python3 test/py/a61_timers.py .runs/a61_timers 1234
XC_WASM=<cd5cbbf9's exchange.wasm> python3 test/py/a61_idle.py .runs/idle before
python3 test/py/a61_idle.py .runs/idle after
python3 test/py/timers.py .runs/timers
./build.sh test/harness/PoolStep.mo .build/pool_step-SK.wasm && python3 test/py/gate3.py .runs/gate3 1000 1000 20261211
```

`cd5cbbf9`'s module is built from commit `264743c` with the release compiler (its hash is in the section above).

### 3. Results on this module

| Check | Command | Result |
|---|---|---|
| Build | `build.sh src/Exchange.mo`, twice, and `build.sh --steady`, with the release compiler, from a fresh clone | pass: `e7d007dd7c0eda703156e96475b56b70f5b58d78251e62c75d3a785b698317af` twice; steady module `1331df45ae100c8e7bc4561c07dcf1b4a3673c4e7b1bb78d5b716c8b9480e1fb` |
| The interface only grows | `didc check .build/exchange.did dao/installed.did`, and against `cd5cbbf9`'s interface | pass, exit 0, with the `OutcomeView` warning of the section above; added: `meters().cycles.refusing` and `meters().timers` |
| The tests job of `.github/workflows/verify.yml` | its commands | pass: 14 of 14 result lines |
| The cycles reserve | `test/py/a61_lowcycles.py` | pass: 3 of 3 lines |
| Timers set by work | `test/py/a61_timers.py`, `XC_FROM` `cd5cbbf9` | pass: 4 of 4 lines; line 3 from the same build and from `cd5cbbf9` |
| The timers' return after a top-up | `test/py/timers.py` | pass: 133 stops, 105 at 1,600 B or below; 0 findings on both checks |
| The large-order default | `test/py/a61_large.py` | pass: 3 of 3 lines |
| Mutation tests | the seven of `docs/TESTS.md` ("The cycles reserve", "Timers set by work") | each red on its line |
| Idle cost (`a61_idle.py`, 1,200 s at one-second steps) | `cd5cbbf9` / this module | idle 6,794,780,430,168 / 14,677,397,856 cycles a day; one standing order 6,844,984,802,136 / 20,042,299,152; one round order 6,847,363,624,464 / 109,788,670,080. Timer messages in an idle day: 190,080 / 144 |
| Listing, reservations, transfers, ledger modules, the notice | `a58_listing`, `a58_reserve`, `a58_transfer`, `a58_modules`, `a58_notice` | pass: 6 of 6, 5 of 5, 5 of 5, 4 of 4, 4 of 4 lines |
| Adding to a position | `test/py/a58_increase.py`, `A58_INC_RANDOM=2000` | pass: 4 of 4 lines; line 1, 2,022 operations against v3-core, 0 differences |
| Per-owner position caps | `test/py/a58_cap.py`, n = 100,000 | pass: 4 of 4 lines; at 100,000 positions `myPositions` 3,314,528 instructions (last page), `getPosition` 5,377,020, `positionCap` 3,718,915 |
| Exits under every state | `test/py/a43_exits.py` | pass: 256 of 256 exits committed in 32 runs; 0 findings on both checks |
| Owner locks, launcher shares, exactly-once keys, kept price history | `a43_locks`, `a43_share`, `a43_opid`, `a43_history` | pass: 7 of 7, 6 of 6, 6 of 6, 6 of 6 lines |
| Settling doubt | `test/py/a43_settle.py` | pass: 10 of 10 lines |
| Upgrades from the previous release | `test/py/upgrade.py` and `test/py/standing_upgrade.py`, from `cd5cbbf9` into the steady module | pass: 13 of 13 stages each |
| Gate 3: rounding, with `daoFeeDen` 5 | `test/py/gate3.py`, 1,000 pairs and 1,000 splits, seed 20261211 | pass: 8,977 operations compared with v3-core, 5,914 log rows; 0 findings on both checks |
| Gate 1 | `test/py/gate1.py` | not run on this module |

## Release f327912a

The section "Release e7d007dd" is the record of the module `e7d007dd…` and its steady module `1331df45…`. This section
is the record of the module `b7705d01a90c636ea7431bc277a3b8839a8a97d6d9eb2672790a501771a37128` and its steady module
`f327912a1f5298396b637590d293ed9eab78020ddce8d04db7de9c10944fd057`, built from the current head. It adds: housekeeping
that starts each task in its own message within the cycles balance, one wake-up owned by the exchange, a back-off per
item and one shared block reader per token (`sweepMeter`, `costMeter`); a cycles floor of 1 TC; the pool-opening fee
of $20 in MENES and the least value of a new pool with a priced coin (`poolOpenTerms`, `usdValue`,
`getPoolOpenSettings`); large orders set by a share of the first pool's side and ended within two rounds
(`getRoundSettings`); a new pool of two market-priced coins opened at the market price; and the governance door that
lowers the pool-opening settings at once (`dao_ease_pool_open`, function 1212, `dao/25-register-function-1212.md`).
The tools and the continuous checks are those of the sections above.

### 1. Reproduce the build

As in the sections above; `BUILD.md` gives both hashes and the hashes with the other compilers. An upgrade from
`e7d007dd` or `cd5cbbf9` installs `exchange-steady.wasm`.

### 2. Run the checks

The commands of the sections above, then the suites of this release:

```sh
tools/setup.sh && source tools/env.sh && ./test/build_modules.sh
./build.sh --steady src/Exchange.mo .build/exchange-steady.wasm
export XC_WASM=$PWD/.build/exchange.wasm XC_UPGRADE_WASM=$PWD/.build/exchange-steady.wasm
XC_FROM=<steady module of commit "a new pool of two market-priced coins opens at the market price"> \
  python3 test/py/pool_open_fee.py .runs/pool_open_fee
python3 test/py/pool_open_market.py .runs/pool_open_market
python3 test/py/pool_open_ease.py .runs/pool_open_ease
XC_OLD_WASM=<module of commit "opening a pool costs $20 in MENES"> python3 test/py/rounds_cap.py .runs/rounds_cap
```

The two earlier modules are built from their commits with the release compiler: the steady module
`f6bca36b019de1b9dca997857bfa6d725df1e6c77b20ab66c3893c9e8f52f9d4` and the module
`c62d77987ddea9c99a35feadf6768b75f48e9090758e59e3d15e4a54c11af5e8`.

### 3. Results on this module

| Check | Command | Result |
|---|---|---|
| Build | `build.sh src/Exchange.mo`, twice, and `build.sh --steady`, with the release compiler, from a fresh clone | pass: `b7705d01a90c636ea7431bc277a3b8839a8a97d6d9eb2672790a501771a37128` twice; steady module `f327912a1f5298396b637590d293ed9eab78020ddce8d04db7de9c10944fd057` |
| Other compilers | `build.sh` and `build.sh --steady` with each other compiler of `BUILD.md` | the hashes in `BUILD.md`; the stock release binary and the build of the same version from source give the same modules |
| Earlier commits of this release | `build.sh --steady` at three of them | "fewer messages": `a9cf53ec…`, the hash its commit message gives; "a large order is half of a pool's side": `1b40929f…`; "market-priced coins": `f6bca36b…` |
| Stored types | `moc --stable-compatible`, the steady sources of `cd5cbbf9` and of `e7d007dd` against this one | pass, both |
| The interface only grows | `didc check .build/exchange.did` against the interfaces of `e7d007dd` and `cd5cbbf9` | pass, exit 0, both; added: `costMeter`, `sweepMeter`, `poolOpenTerms`, `usdValue`, `getPoolOpenSettings`, `getRoundSettings`, `dao_ease_pool_open`, `validate_dao_ease_pool_open`; none removed |
| Opening a pool: fee and least value | `test/py/pool_open_fee.py`, `XC_FROM` `f6bca36b` | pass: 15 of 15 lines |
| Opening at the market price | `test/py/pool_open_market.py` | pass: 8 of 8 lines |
| Lowering the pool-opening settings at once | `test/py/pool_open_ease.py` | pass: 9 of 9 lines |
| Large orders and the two-round rule | `test/py/rounds_cap.py`, `XC_OLD_WASM` `c62d7798` | pass: 7 of 7 lines |
