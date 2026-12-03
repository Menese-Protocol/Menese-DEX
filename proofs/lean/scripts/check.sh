#!/bin/bash
# AC-1: the build, no gaps in the sources, and only the three standard axioms behind every listed theorem.
# usage: scripts/check.sh        Prints AXIOMS OK / FAIL lines; exit 0 only when all pass.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd); cd "$ROOT"
export PATH=$HOME/.elan/bin:$PATH; export LEAN_NUM_THREADS=2
fail=0
scripts/lk.sh build > .lake/check-build.log 2>&1 || { echo "BUILD FAIL (see .lake/check-build.log)"; grep error .lake/check-build.log | head; exit 1; }
echo "BUILD OK"
# sources: no sorry, admit, axiom, native_decide, implemented_by, extern, unsafe outside comments
python3 -I scripts/scan.py Exchange Main || fail=1
# axioms
{ echo "import Exchange"; sed 's/^/#print axioms /' THEOREMS.txt; } > .lake/check-axioms.lean
(ulimit -v 33554432; nice -n 10 lake env lean .lake/check-axioms.lean > .lake/check-axioms.out 2>&1) || { echo "AXIOMS FAIL: lean exited nonzero"; cat .lake/check-axioms.out | head; exit 1; }
python3 -I scripts/axioms.py THEOREMS.txt .lake/check-axioms.out || fail=1
exit $fail
