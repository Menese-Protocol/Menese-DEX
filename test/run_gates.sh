#!/usr/bin/env bash
# Runs test suites one at a time on one exchange build: ./test/run_gates.sh <wasm> <tag> <name:script[:args]>...
# Each suite writes into .runs/<name>/<tag>-<script>/: run-info.txt (the wasm's SHA-256, the tree, start and end),
# stdout.txt, and what the suite itself writes there. The last RESULT line of each suite is printed.
# Optional limits, checked before each suite: GATE_MIN_FREE_GB (free space on GATE_DISK, default .) and
# GATE_MAX_TASKS (threads on the machine). A suite is not started past either limit.
cd "$(dirname "$0")/.." || exit 1
W="$1"; TAG="$2"; shift 2
SHA=$(sha256sum "$W" | cut -c1-64)
for spec in "$@"; do
  IFS=: read -r G SCRIPT ARGS <<< "$spec"
  FREE=$(df -BG --output=avail "${GATE_DISK:-.}" | tail -1 | tr -dc 0-9); TASKS=$(ps -eLf | wc -l)
  if [ -n "${GATE_MIN_FREE_GB:-}" ] && [ "$FREE" -lt "$GATE_MIN_FREE_GB" ]; then echo "not started: $G $SCRIPT, free ${FREE} GB"; exit 2; fi
  if [ -n "${GATE_MAX_TASKS:-}" ] && [ "$TASKS" -gt "$GATE_MAX_TASKS" ]; then echo "not started: $G $SCRIPT, tasks ${TASKS}"; exit 2; fi
  D=".runs/$G/$TAG-$SCRIPT"; mkdir -p "$D" .tmp
  echo "exchange wasm $W sha256 $SHA (tree $(git rev-parse --short HEAD) + $(git status --short src | wc -l) changed src files); started $(date -u +%FT%TZ)" > "$D/run-info.txt"
  # shellcheck disable=SC2086
  XC_WASM="$W" TMPDIR="${GATE_TMPDIR:-$PWD/.tmp}" timeout "${GATE_TIMEOUT:-5400}" nice -n 10 python3 "test/py/$SCRIPT.py" "$D" $ARGS > "$D/stdout-raw.txt" 2>&1
  echo "exit $? ended $(date -u +%FT%TZ)" >> "$D/run-info.txt"
  grep -v -i "warn\|INFO\|urllib3" "$D/stdout-raw.txt" > "$D/stdout.txt"
  echo "$G $SCRIPT: $(grep RESULT "$D/stdout.txt" | tail -1)"
  rm -rf .tmp/*
done
