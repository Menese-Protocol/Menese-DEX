#!/bin/bash
# AC-3's plant: plants/AGREE-search-flipped.patch (the block search, `Search`, reads "found" as "absent") applied to
# a temporary copy; the copy's state graph for config B1 is compared with TLC's B1 graph from an agree/run.sh run.
# Pass: the agreement check FAILS on the plant.   usage: agree/plant.sh <out dir> <work dir of an agree/run.sh run with B1>
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=$(mkdir -p "$1" && cd "$1" && pwd); WORK=$(cd "$2" && pwd)
[ -f "$WORK/B1.dot" ] || { echo "no $WORK/B1.dot (run agree/run.sh with B1 first)"; exit 2; }
cfg="$ROOT/agree/configs/B1.cfg"
v(){ grep -E "^ *$1 *=" "$cfg" | sed 's/.*= *//'; }
args="1 0 $(v W) $(v M) $(v T) $(v MaxTime) $(v MaxFaults) $(v MaxUpgrades) $(v MaxRetakes) $(v LateApply) $(v Traps) $(v NoProofRule) $(v TrapFinally) $(v Dedup) $(v SearchFirst) $(v SearchUnknown)"
cd "$ROOT"
scripts/plant.sh plants/AGREE-search-flipped.patch bash -c "export PATH=\$HOME/.elan/bin:\$PATH LEAN_NUM_THREADS=2
  scripts/lk.sh build Exchange.Exec.Graph > /dev/null 2>&1 || { echo 'plant build failed'; exit 1; }
  ulimit -v 33554432; nice -n 10 lake env lean -j2 --run Main/Agree.lean $args > '$WORK/B1.plant.lean.txt'" || exit 1
python3 -I agree/agree.py "$cfg" "$WORK/B1.dot" "$WORK/B1.plant.lean.txt" > "$OUT/agree.txt"; rc=$?
echo "plant plants/AGREE-search-flipped.patch $(sha256sum < plants/AGREE-search-flipped.patch | cut -c1-16); TLC B1 dot $(sha256sum < "$WORK/B1.dot" | cut -c1-16)" > "$OUT/run-info.txt"
cat "$OUT/agree.txt"
if [ $rc -ne 0 ] && grep -q -- '-> FAIL' "$OUT/agree.txt"; then echo "AGREE PLANT RED AS REQUIRED" | tee -a "$OUT/agree.txt"; exit 0; fi
echo "AGREE PLANT FAIL: the plant was not caught" | tee -a "$OUT/agree.txt"; exit 1
