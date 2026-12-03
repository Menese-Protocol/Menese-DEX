#!/bin/bash
# AC-3: for every agreement config, TLC's state graph (-dump dot,actionlabels) of proofs/tla/Journal.tla against the
# Lean model's (Main/Agree.lean, interpreted: no Mathlib object code is built). Big files go to <work dir>; the pass
# lines and the hashes go to <out dir>. TLC 2.19: $TLA_JAR, default tools/tla/tla2tools.jar at the repository root.
# usage: agree/run.sh <out dir> <work dir> [configs...]       (default: B1 B2 B3 B4 B5)
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd); REPO=$(cd "$ROOT/../.." && pwd)
OUT=$1; WORK=$2; shift 2
CFGS=${@:-B1 B2 B3 B4 B5}
JAR=${TLA_JAR:-$REPO/tools/tla/tla2tools.jar}
MODEL=$REPO/proofs/tla/Journal.tla
[ -f "$JAR" ] || { echo "no TLC jar at $JAR (set TLA_JAR)"; exit 2; }
mkdir -p "$OUT" "$WORK"
export PATH=$HOME/.elan/bin:$PATH LEAN_NUM_THREADS=2
cp "$MODEL" "$WORK/"
{ echo "Journal.tla $(sha256sum < "$MODEL" | cut -c1-64)"; echo "tla2tools.jar $(sha256sum < "$JAR" | cut -c1-64)";
  echo "lean $(lean --version)"; echo "source tree $("$ROOT/scripts/treehash.sh")"; } > "$OUT/run-info.txt"
fail=0
for c in $CFGS; do
  cfg="$ROOT/agree/configs/$c.cfg"; cp "$cfg" "$WORK/"
  v(){ grep -E "^ *$1 *=" "$cfg" | sed 's/.*= *//'; }
  np=$( [ "$(v Pulls)" = "{}" ] && echo 0 || echo 1 ); nl=$( [ "$(v Legs)" = "{}" ] && echo 0 || echo 1 )
  args="$np $nl $(v W) $(v M) $(v T) $(v MaxTime) $(v MaxFaults) $(v MaxUpgrades) $(v MaxRetakes) $(v LateApply) $(v Traps) $(v NoProofRule) $(v TrapFinally) $(v Dedup) $(v SearchFirst) $(v SearchUnknown)"
  (cd "$WORK" && nice -n 10 java -Xmx4g -XX:+UseParallelGC -cp "$JAR" tlc2.TLC -workers 1 -metadir "$WORK/meta-$c" \
     -deadlock -dump dot,actionlabels "$c.dot" -config "$c.cfg" Journal.tla > "$WORK/$c.tlc.txt" 2>&1); rm -rf "$WORK/meta-$c"
  grep -E "states generated|Error" "$WORK/$c.tlc.txt" > "$OUT/$c.tlc.txt"
  (cd "$ROOT" && ulimit -v 33554432 && nice -n 10 lake env lean -j2 --run Main/Agree.lean $args > "$WORK/$c.lean.txt")
  echo "$c: sha256 $(sha256sum < "$cfg" | cut -c1-16) dot $(sha256sum < "$WORK/$c.dot" | cut -c1-16) lean $(sha256sum < "$WORK/$c.lean.txt" | cut -c1-16); args $args" >> "$OUT/run-info.txt"
  python3 -I "$ROOT/agree/agree.py" "$cfg" "$WORK/$c.dot" "$WORK/$c.lean.txt" | tee -a "$OUT/agree.txt" || fail=1
done
exit $fail
