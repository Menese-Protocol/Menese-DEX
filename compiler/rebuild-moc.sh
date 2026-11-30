#!/usr/bin/env bash
# Rebuild the release compiler (Motoko 1.4.1 with the three patches in this folder) and check its SHA-256.
#
#   compiler/rebuild-moc.sh [workdir]               1.4.1 + root-array chunking + timer fix #6440 + linear LEB128
#   STANDALONE=1 compiler/rebuild-moc.sh [workdir]  1.4.1 + linear LEB128 only
#
# Needs git and nix >= 2.18 (nix-command, flakes). Builds caffeinelabs/motoko tag 1.4.1 (commit a33069b68) with the
# patches applied in order, through moc.nix. The binary is <workdir>/moc/bin/moc.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
W=$(mkdir -p "${1:-$PWD/moc-1.4.1-build}" && cd "${1:-$PWD/moc-1.4.1-build}" && pwd)

BASE=a33069b68b02fff41491dc283077a00761dbf047       # motoko 1.4.1
CHUNKS=37dfda49a58e579b311d713abb55be2b782e0d82
TIMERS=d930b091047e5fd3baafe3641d698af834e18dc7
LEB_ON_STACK=8cfad8e47b549f68b06053c04e7afe0c6c4636ff
LEB_ON_STOCK=3aa00168ba383f670b0a2dfccd8659ae9623598c
MOC_SHA_STACK=6a2802400ccb121311c1dc7d34d066f1936cddfbb048a7d8a75789b9563212d3
MOC_SHA_STOCK=592ef078f4c25d428ebf4062712f6c145a6eed28d97802b1389001ff144b127a

ident() { GIT_COMMITTER_NAME="Menese DeFi Team" GIT_COMMITTER_EMAIL="dev@menese.io" GIT_COMMITTER_DATE="$1" "${@:2}"; }
(cd "$here" && sha256sum -c --ignore-missing SHA256SUMS)
[ -d "$W/motoko/.git" ] || git clone -q https://github.com/caffeinelabs/motoko.git "$W/motoko"
cd "$W/motoko"
git -c advice.detachedHead=false checkout -q --detach "$BASE"
test "$(git rev-parse '1.4.1^{commit}')" = "$BASE"
if [ -z "${STANDALONE:-}" ]; then
  ident "1795002255 +0000" git am -q "$here/moc-1.4.1-root-chunks.patch"; test "$(git rev-parse HEAD)" = "$CHUNKS"
  ident "1795038000 +0000" git am -q "$here/moc-1.4.1-timers-6440.patch"; test "$(git rev-parse HEAD)" = "$TIMERS"
  ident "1795723200 +0000" git am -q "$here/moc-1.4.1-linear-leb128.patch"; test "$(git rev-parse HEAD)" = "$LEB_ON_STACK"
  want=$MOC_SHA_STACK
else
  ident "1795723200 +0000" git am -q "$here/moc-1.4.1-linear-leb128.patch"; test "$(git rev-parse HEAD)" = "$LEB_ON_STOCK"
  want=$MOC_SHA_STOCK
fi
nix --extra-experimental-features 'nix-command flakes' build --impure -f "$here/moc.nix" \
  --argstr src "$W/motoko" --argstr rev "$(git rev-parse HEAD)" moc --max-jobs 1 --cores 8 --out-link "$W/moc"
echo "$want  $W/moc/bin/moc" | sha256sum -c -
"$W/moc/bin/moc" --version
