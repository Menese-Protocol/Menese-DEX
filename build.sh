#!/usr/bin/env bash
# Build a Motoko canister from this tree: ./build.sh [--steady] <src.mo> <out.wasm>
# The compiler is $MOC (default: moc on PATH); BUILD.md names the compiler of the release build by its SHA-256.
# The packages are mops core 2.5.0 and sha2 0.1.9, read from $MOPS_PACKAGES (default: ~/.cache/mops/packages) and
# checked by the hash of their src/ trees. They are copied to .mops/ in this tree and the compiler runs from the tree's
# root with relative paths, so no path of the build machine enters the module.
# --steady builds src/Exchange.mo with its migration line blanked (line numbers unchanged): the module of every upgrade
# after the migrating one (BUILD.md).
set -euo pipefail
cd "$(dirname "$0")"
STEADY=0
if [ "${1:-}" = --steady ]; then STEADY=1; shift; fi
MOC="${MOC:-moc}"
PKGS="${MOPS_PACKAGES:-$HOME/.cache/mops/packages}"
CORE_TREE=1b70e1cc9429dec31bd9ccba2ca847ccdeb6dcf6bc3510af6b53bc85be2b291e
SHA2_TREE=01ec29ed953378266078a771f10d4d48723542f120b26f60712d31d25378b74c
tree() { (cd "$1" && find . -type f -name '*.mo' | LC_ALL=C sort | while read -r f; do printf '%s  %s\n' "$(sha256sum < "$f" | cut -d' ' -f1)" "$f"; done) | sha256sum | cut -d' ' -f1; }
pkg() { # $1: .mops name, $2: source directory, $3: expected tree hash
  if [ ! -d ".mops/$1" ] || [ "$(tree ".mops/$1")" != "$3" ]; then
    [ "$(tree "$2")" = "$3" ] || { echo "$2: tree hash differs from $3" >&2; exit 1; }
    rm -rf ".mops/$1" && mkdir -p ".mops/$1" && cp -R "$2/." ".mops/$1/"
  fi
}
pkg core "$PKGS/core@2.5.0/src" "$CORE_TREE"
pkg sha2 "$PKGS/sha2@0.1.9/src" "$SHA2_TREE"
mkdir -p "$(dirname "$2")"
OUT="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
ROOT=.
if [ "$STEADY" = 1 ]; then
  ROOT=$(mktemp -d .steady.XXXXXX)
  trap 'rm -rf "$ROOT"' EXIT
  cp -R src .mops "$ROOT/"
  grep -qx '(with migration = Migration.migrate)' "$ROOT/src/Exchange.mo" || { echo "migration line not found" >&2; exit 1; }
  sed -i 's/^(with migration = Migration.migrate)$//' "$ROOT/src/Exchange.mo"
fi
(cd "$ROOT" && nice -n 10 "$MOC" --package core .mops/core --package sha2 .mops/sha2 --release \
  --enhanced-orthogonal-persistence "$1" -o "$OUT" ${MOC_FLAGS:-})
