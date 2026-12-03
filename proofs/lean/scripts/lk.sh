#!/bin/bash
# Run lake at nice 10, with 32 GB of virtual memory, Lean and lake at 2 threads. Where the cgroup limits tasks
# (pids.max), wait (up to 20 minutes) until at least 100 tasks are free under the limit.   usage: scripts/lk.sh <lake args>
export PATH=$HOME/.elan/bin:$PATH
max=$(cat /sys/fs/cgroup/pids.max 2>/dev/null || echo max); [ "$max" = max ] && max=100000
for n in $(seq 1 240); do
  p=$(cat /sys/fs/cgroup/pids.current 2>/dev/null || echo 0)
  [ "$p" -lt $((max - 100)) ] && break
  [ "$n" = 240 ] && { echo "stopped: pids.current $p (pids.max $max)"; exit 3; }
  sleep 5
done
ulimit -v 33554432
export LEAN_NUM_THREADS=2
exec nice -n 10 lake "$@"
