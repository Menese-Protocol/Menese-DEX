#!/bin/bash
# Apply one plant (a patch under plants/) to a temporary copy of this tree and run a command there.
# The copy shares .lake/packages (Mathlib's cached build) with this tree, read-only; only this repository's own
# modules are rebuilt.   usage: scripts/plant.sh <plant.patch> <command...>     (the command runs in the copy)
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PATCH=$(cd "$(dirname "$1")" && pwd)/$(basename "$1"); shift
mkdir -p "${PLANT_TMP:-$ROOT/.lake/plant-tmp}"; TMP=$(mktemp -d "${PLANT_TMP:-$ROOT/.lake/plant-tmp}/plant.XXXXXX")
(cd "$ROOT" && git ls-files -z | xargs -0 -I{} cp --parents {} "$TMP/")
mkdir -p "$TMP/.lake"; ln -s "$ROOT/.lake/packages" "$TMP/.lake/packages"
(cd "$TMP" && patch -p1 --forward --no-backup-if-mismatch -s -i "$PATCH") || { echo "PLANT-APPLY-FAILED $PATCH"; rm -rf "$TMP"; exit 4; }
(cd "$TMP" && "$@"); rc=$?
rm -rf "$TMP"
exit $rc
