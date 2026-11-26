#!/usr/bin/env bash
# Build a Motoko canister: ./build.sh <src.mo> <out.wasm>
# The compiler is $MOC (default: moc on PATH); BUILD.md names the compiler of the release build by its SHA-256.
# The packages are mops core 2.5.0 and sha2 0.1.9, read from $MOPS_PACKAGES (default: ~/.cache/mops/packages).
set -euo pipefail
cd "$(dirname "$0")"
MOC="${MOC:-moc}"
PKGS="${MOPS_PACKAGES:-$HOME/.cache/mops/packages}"
mkdir -p .build
nice -n 10 "$MOC" --package core "$PKGS/core@2.5.0/src" --package sha2 "$PKGS/sha2@0.1.9/src" --release --enhanced-orthogonal-persistence "$1" -o "$2" ${MOC_FLAGS:-}
