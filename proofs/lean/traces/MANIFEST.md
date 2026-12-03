# Recorded trace-validation runs

These are the input of the AC-4 replay (`replay/replay.py`). Each run was recorded from an earlier build of the
exchange under PocketIC with `XC_TRACE` set (`test/py/tracer.py`), then checked by `test/py/tracecheck.py` against
the TLA+ model with TLC 2.19.

Each run holds three things:
- `traces/`: the recorded traces;
- `result.json`: TLC's verdict and highest matched line for every distinct trace;
- `work/Tr_<key>.cfg`: the TLC config of each trace, where the run kept it.

The replay checks the Lean model against TLC on these traces. The result does not depend on which build produced
them.

| Run | Recorded by | Build (`exchange.wasm` sha256) | Model the verdicts come from | Distinct traces | TLC |
|---|---|---|---|---|---|
| `tv1-exit10-run1` | TV-1, `test/py/exit10.py` | `415649b7…` | same code as `proofs/tla/Journal.tla` | 11 | 11 accepted |
| `tv1-exit10-run2` | TV-1, `test/py/exit10.py` | `415649b7…` | same code as `proofs/tla/Journal.tla` | 9 | 9 accepted |
| `tv1-faults-run1` | TV-1, `test/py/faults.py` | `415649b7…` | same code as `proofs/tla/Journal.tla` | 35 | 35 accepted |
| `tv1-regress-run1` | TV-1, `test/py/regress.py` | `415649b7…` | same code as `proofs/tla/Journal.tla` | 5 | 5 accepted |
| `tv1-upgrade-run1` | TV-1, `test/py/upgrade.py` | `415649b7…` | same code as `proofs/tla/Journal.tla` | 8 | 7 accepted, 1 rejected at line 3 |
| `tv2-line2-run1` | TV-2, `test/py/tv2.py`, then `tv2_line2.py accept` | `415649b7…` | same code as `proofs/tla/Journal.tla` | 2 | 2 accepted |
| `tv2-accept-run1` | TV-2, `test/py/tv2.py` | `8e42160f…` | an earlier model, before the constants `TrapFinally`, `Dedup`, `SearchFirst`, `SearchUnknown` | 2 | 2 accepted |
| `tv2-gap-run1` | TV-2, `test/py/tv2.py`, on the build with R7's gap (docs/TESTS.md, TV-2) | `a2a25c38…` | the same earlier model | 2 | 1 accepted, 1 rejected at line 2 (the leg's re-queue) |

**Configs.**
- The first six runs kept the config of every trace. Their constants are the bounds above with
  `TrapFinally`, `Dedup`, `SearchFirst` and `SearchUnknown` all TRUE.
- The two runs on the earlier model kept none. The replay builds their constants from the run's bounds. The four
  newer constants take the values that reproduce the earlier model: `TrapFinally`, `SearchFirst` and
  `SearchUnknown` FALSE, `Dedup` TRUE.

**Model check.** "Same code" means the model file kept with the run has the code hash of
`proofs/tla/Journal.tla` (`scripts/sources.py`: the TLA+ tokens without comments).
