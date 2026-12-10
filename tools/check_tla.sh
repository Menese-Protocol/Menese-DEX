#!/usr/bin/env bash
# Runs TLC on the configs of proofs/tla/configs and checks each outcome against docs/TESTS.md ("TLA+"): "holds" is
# TLC's "No error has been found", "violated" an invariant or property violation.
#
#   tools/check_tla.sh [<log dir>]          the twelve safety and plant configs (minutes in all)
#   TLA_LIVE=1 tools/check_tla.sh [<dir>]   the four liveness configs as well: TLC checks their temporal properties
#                                           on one thread, which takes hours each (VERIFICATION.md)
#   TLC_THREADS (default 4), TLA_JAR (default tools/tla/tla2tools.jar)
set -uo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
JAR=${TLA_JAR:-$R/tools/tla/tla2tools.jar}
LOG=${1:-$R/.runs/tla}
mkdir -p "$LOG" && LOG=$(cd "$LOG" && pwd)
[ -f "$JAR" ] || { echo "no $JAR: run tools/setup.sh tla"; exit 1; }
declare -A EXPECT=(
  [safety.cfg]=holds [safety-finally.cfg]=holds
  [live.cfg]=holds [live-traps-finally.cfg]=holds
  [live-traps.cfg]=violated
  [no-ic1.cfg]=violated
  [plant-noproof.cfg]=violated
  [plant-noproof-leg.cfg]=holds [plant-noproof-leg-double.cfg]=holds
  [plant-noproof-leg-41.cfg]=violated [plant-noproof-leg-double-41.cfg]=violated
  [safety-nodedup.cfg]=holds
  [nodedup-late.cfg]=violated
  [live-nodedup-late.cfg]=none
  [plant-resend-nodedup.cfg]=violated [plant-unknown-resend-nodedup.cfg]=violated
)
bad=0
cd "$R/proofs/tla" || exit 1
LIVE=(live.cfg live-traps.cfg live-traps-finally.cfg live-nodedup-late.cfg)
for cfg in configs/*.cfg; do
  n=$(basename "$cfg")
  if [ -z "${TLA_LIVE:-}" ] && [[ " ${LIVE[*]} " == *" $n "* ]]; then echo "$n: not run (TLA_LIVE=1 runs it)"; continue; fi
  want=${EXPECT[$n]:-}
  if [ -z "$want" ]; then echo "$n: no stated outcome in docs/TESTS.md"; bad=1; continue; fi
  m=Journal.tla
  grep -q 'JournalTrace' "$cfg" && m=JournalTrace.tla
  java -XX:+UseParallelGC -cp "$JAR" tlc2.TLC -workers "${TLC_THREADS:-4}" -metadir "$LOG/meta-${n%.cfg}" \
    -config "$cfg" "$m" > "$LOG/${n%.cfg}.txt" 2>&1
  if grep -q 'No error has been found' "$LOG/${n%.cfg}.txt"; then got=holds
  elif grep -qE 'is violated|Temporal properties were violated' "$LOG/${n%.cfg}.txt"; then got=violated
  else got=error; fi
  states=$(grep -E 'states generated' "$LOG/${n%.cfg}.txt" | tail -1)
  if [ "$want" = none ]; then echo "$n: no stated outcome (docs/TESTS.md: no verdict), got $got; $states"
  elif [ "$got" = "$want" ]; then echo "$n: expected $want, got $got; $states"; else echo "$n: expected $want, got $got"; bad=1; fi
done
echo "RESULT $([ $bad = 0 ] && echo PASS || echo FAIL): TLC outcomes as docs/TESTS.md states"
exit $bad
