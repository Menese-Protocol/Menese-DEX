#!/usr/bin/env bash
# Fetches every tool and module the checks of VERIFICATION.md use, each checked against a pinned SHA-256 (or git
# commit and tree hash), into the paths the commands there name. Nothing is used that fails its check.
#
#   tools/setup.sh                 the default steps: packages smt tla tests modules
#   tools/setup.sh <step>...       one or more steps
#   tools/setup.sh all             every step, the compiler and gate 2's tools included
#   source tools/env.sh            then: PATH, MOC, MOPS_PACKAGES and POCKET_IC_BIN for the commands
#
# Steps:
#   compiler  the release compiler, rebuilt from source by compiler/rebuild-moc.sh (needs nix) into tools/moc-release
#   packages  mops core 2.5.0 and sha2 0.1.9 into tools/mops/packages, checked by build.sh's tree hashes
#   smt       z3-solver 4.13.0 into tools/fv-venv
#   tla       TLC 2.19 (tla2tools.jar, TLA+ tools v1.7.4) into tools/tla
#   tests     PocketIC server 16.0.0, didc, dfx 0.32.0 into tools/bin; the Python packages into tools/test-venv
#   modules   the modules the suites install besides this tree's own (docs/TESTS.md, "Running"):
#             .build/icrc_me.wasm, .build/splitter.wasm, .build/sns/sns_governance.did, pocket-ic/ledger.wasm.gz,
#             .build/exchange-prev.wasm, .build/exchange-base.wasm, .build/exchange-c2bd652d.wasm (the previous
#             release), and this tree's modules (test/build_modules.sh)
#   gate2     Foundry 1.10.0, solc 0.7.6 and Uniswap v3-core at oracle/V3_CORE_COMMIT, under oracle/
#
# Linux x86-64. Needs bash, curl, git, tar, gzip, python3 (3.12) with venv, and Java 11 or later for TLC.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
cd "$R" || exit 1
T="$R/tools"
DL="$T/downloads"
mkdir -p "$DL" "$T/bin" .build

say() { printf '%s\n' "$*"; }
die() { printf 'setup: %s\n' "$*" >&2; exit 1; }
sha() { sha256sum "$1" | cut -c1-64; }

# fetch <url> <file under tools/downloads> <sha256>: downloads once, then checks the hash every time
fetch() {
  local url=$1 out="$DL/$2" want=$3
  if [ ! -f "$out" ] || [ "$(sha "$out")" != "$want" ]; then
    curl -fsSL --retry 3 -o "$out.part" "$url" || die "download failed: $url"
    mv "$out.part" "$out"
  fi
  [ "$(sha "$out")" = "$want" ] || die "$2: SHA-256 $(sha "$out"), expected $want"
}

# check <file> <sha256>
check() { [ "$(sha "$1")" = "$2" ] || die "$1: SHA-256 $(sha "$1"), expected $2"; }

# clone_at <url> <dir> <tag or commit> <commit>: a checkout at exactly <commit>
clone_at() {
  local url=$1 dir=$2 ref=$3 want=$4
  if [ ! -d "$dir/.git" ]; then
    rm -rf "$dir"
    git clone -q "$url" "$dir"
  fi
  git -C "$dir" -c advice.detachedHead=false checkout -q --detach "$ref" 2>/dev/null \
    || { git -C "$dir" fetch -q --tags origin; git -C "$dir" -c advice.detachedHead=false checkout -q --detach "$ref"; }
  [ "$(git -C "$dir" rev-parse HEAD)" = "$want" ] || die "$dir: commit $(git -C "$dir" rev-parse HEAD), expected $want"
}

# the same tree hash as build.sh's
tree() { (cd "$1" && find . -type f -name '*.mo' | LC_ALL=C sort | while read -r f; do printf '%s  %s\n' "$(sha256sum < "$f" | cut -d' ' -f1)" "$f"; done) | sha256sum | cut -d' ' -f1; }

# a mops package as a directory <name>@<version> holding src/, from the package's git tag
package() {
  local name=$1 version=$2 url=$3 tag=$4 commit=$5 treehash=$6 into=$7
  local src="$T/mops/git/$name@$version"
  clone_at "$url" "$src" "$tag" "$commit"
  [ "$(tree "$src/src")" = "$treehash" ] || die "$name $version: src/ tree hash $(tree "$src/src"), expected $treehash"
  mkdir -p "$into/$name@$version"
  rm -rf "$into/$name@$version/src"
  cp -r "$src/src" "$into/$name@$version/src"
}

release_moc() {
  if [ -n "${MOC:-}" ]; then printf '%s' "$MOC"; return; fi
  [ -x "$T/moc-release/moc/bin/moc" ] || die "no release compiler: run tools/setup.sh compiler, or set MOC"
  printf '%s' "$T/moc-release/moc/bin/moc"
}

step_compiler() {
  say "== compiler"
  compiler/rebuild-moc.sh "$T/moc-release"
  check "$T/moc-release/moc/bin/moc" 6a2802400ccb121311c1dc7d34d066f1936cddfbb048a7d8a75789b9563212d3
}

step_packages() {
  say "== packages"
  package core 2.5.0 https://github.com/dfinity/motoko-core.git v2.5.0 1b6e4995e730b5f152106e64d943ae0cc0aa117b \
    1b70e1cc9429dec31bd9ccba2ca847ccdeb6dcf6bc3510af6b53bc85be2b291e "$T/mops/packages"
  package sha2 0.1.9 https://github.com/research-ag/sha2.git 0.1.9 fa0e6976ef52c1625e19d6577ce9fffd78c656b3 \
    01ec29ed953378266078a771f10d4d48723542f120b26f60712d31d25378b74c "$T/mops/packages"
}

step_smt() {
  say "== smt"
  [ -x "$T/fv-venv/bin/python" ] || python3 -m venv "$T/fv-venv"
  "$T/fv-venv/bin/pip" install -q --disable-pip-version-check --require-hashes --no-deps -r "$T/requirements-fv.txt"
}

step_tla() {
  say "== tla"
  fetch https://github.com/tlaplus/tlaplus/releases/download/v1.7.4/tla2tools.jar tla2tools.jar \
    936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88
  mkdir -p "$T/tla"
  cp "$DL/tla2tools.jar" "$T/tla/tla2tools.jar"
}

step_tests() {
  say "== tests"
  fetch https://github.com/dfinity/pocketic/releases/download/16.0.0/pocket-ic-x86_64-linux.gz pocket-ic-16.0.0.gz \
    268ba79ec7fe9a563a575adf4983c69627093cce2711d142e476cdc7ad04249e
  gunzip -c "$DL/pocket-ic-16.0.0.gz" > "$T/bin/pocket-ic-server"
  check "$T/bin/pocket-ic-server" 69e324bdb68d32d878b7a9504b1379f08f8d1921272bacb065b0fabb3d0f3792
  fetch https://github.com/dfinity/candid/releases/download/2025-12-18/didc-linux64 didc-2025-12-18 \
    32693c76d9c6fe0f273f2c1ebf7e48ba3c383e925e5afd17dd264a06aed9fbcc
  cp "$DL/didc-2025-12-18" "$T/bin/didc"
  fetch https://github.com/dfinity/sdk/releases/download/0.32.0/dfx-x86_64-unknown-linux-gnu.tar.gz dfx-0.32.0.tar.gz \
    04229af24ebb7e30bf3a2dba5d69240849338da148f6bf1d56c8a48daaa2dbe3
  tar -xzf "$DL/dfx-0.32.0.tar.gz" -C "$T/bin" --strip-components=1 dfx-x86_64-unknown-linux-gnu/dfx
  chmod +x "$T/bin/pocket-ic-server" "$T/bin/didc" "$T/bin/dfx"
  [ -x "$T/test-venv/bin/python" ] || python3 -m venv "$T/test-venv"
  "$T/test-venv/bin/pip" install -q --disable-pip-version-check --require-hashes --no-deps -r "$T/requirements-tests.txt"
}

step_modules() {
  say "== modules"
  local moc pk
  moc=$(release_moc)
  [ -d "$T/mops/packages/core@2.5.0" ] || step_packages
  pk="$T/mops/packages"
  # the ICRC-ME ledger module the DAO package approves for launch ledgers (dao/11-money-settings.md)
  cp test/modules/icrc_me.wasm .build/icrc_me.wasm
  check .build/icrc_me.wasm 069fd55099aad8c7c65057df4352f69584b391069d42122247ea201cffbc524e
  # the DAO's fee splitter, built from its repository as its build/BUILD.md states (upstream Motoko 1.4.1, core 2.4.0)
  fetch https://github.com/dfinity/motoko/releases/download/1.4.1/motoko-Linux-x86_64-1.4.1.tar.gz motoko-1.4.1.tar.gz \
    c4202c0f23d1b2f56543d9d7af9193e709363ecbef2f3a4b3da06b7de40f448d
  mkdir -p "$T/moc-1.4.1"
  tar -xzf "$DL/motoko-1.4.1.tar.gz" -C "$T/moc-1.4.1" ./moc
  check "$T/moc-1.4.1/moc" 2c7f1c242601db08465d9c96f9a933cc4458d2d74c8587261f970797c32f9d9d
  local sp="$T/src/mpv-fee-splitter"
  clone_at https://github.com/Menese-Protocol/mpv-fee-splitter.git "$sp" 464ecf78e1455821cbb2878faf54a8e80685f8c9 \
    464ecf78e1455821cbb2878faf54a8e80685f8c9
  package core 2.4.0 https://github.com/dfinity/motoko-core.git v2.4.0 cd37dbfb6ae63552b1151324cf7e3ae461278b4c \
    5a1c208a0a1c6f4cb3b691304f2632596fff2970f360581c861b6b8c11591ec0 "$sp/.mops"
  package sha2 0.1.9 https://github.com/research-ag/sha2.git 0.1.9 fa0e6976ef52c1625e19d6577ce9fffd78c656b3 \
    01ec29ed953378266078a771f10d4d48723542f120b26f60712d31d25378b74c "$sp/.mops"
  (cd "$sp" && "$T/moc-1.4.1/moc" -o "$R/.build/splitter.wasm" --package core .mops/core@2.4.0/src \
    --package sha2 .mops/sha2@0.1.9/src src/Splitter.mo 2>/dev/null)
  check .build/splitter.wasm daccbe9bfcaa4a8d9c2d86feeb1dddd692ab3af1884d7893b3c7681273f6b997
  # SNS governance's interface, as dfinity/ic has it at the pinned commit
  fetch https://raw.githubusercontent.com/dfinity/ic/c6d9ec12f0fe4209c8a357868087baa03c005bd2/rs/sns/governance/canister/governance.did \
    sns_governance-c6d9ec12.did 302c60f65ad8514ace351830637938a5b9f3c94db8fdb576fe7f9774ff616f59
  mkdir -p .build/sns; cp "$DL/sns_governance-c6d9ec12.did" .build/sns/sns_governance.did
  # the ICP ledger module ryjl3 runs: DFINITY's build at IC commit 69b75506
  fetch https://download.dfinity.systems/ic/69b755062f5ef0a7d6efc9a127172b46121420c8/canisters/ledger-canister_notify-method.wasm.gz \
    icp-ledger-69b75506.wasm.gz 51f4be010f23064137defacd627ffbec024c5133210c68ca3b80ab8f257101d6
  mkdir -p pocket-ic; cp "$DL/icp-ledger-69b75506.wasm.gz" pocket-ic/ledger.wasm.gz
  # this tree's modules, the steady module, and the two earlier builds the upgrade suites start from
  MOC="$moc" MOPS_PACKAGES="$pk" ./test/build_modules.sh > .build/build_modules.txt
  MOC="$moc" MOPS_PACKAGES="$pk" ./build.sh --steady src/Exchange.mo .build/exchange-steady.wasm 2> .build/exchange-steady.log
  local w="$T/src/prev"
  rm -rf "$w"; mkdir -p "$w"
  git archive HEAD build.sh | tar -x -C "$w"
  git archive 45f54b0 src | tar -x -C "$w"
  MOC="$moc" MOPS_PACKAGES="$pk" "$w/build.sh" src/Exchange.mo .build/p.wasm 2> "$R/.build/exchange-prev.log"
  cp "$w/.build/p.wasm" .build/exchange-prev.wasm
  check .build/exchange-prev.wasm e7b0834eeb54f7aaf62e38634392f0702ccd76d62420aab7bee23b52b8957163
  # the previous release, c2bd652d (commit d8ac67c): the module the upgrade from the last release starts from
  w="$T/src/release"
  rm -rf "$w"; mkdir -p "$w"
  git archive d8ac67c build.sh src | tar -x -C "$w"
  MOC="$moc" MOPS_PACKAGES="$pk" "$w/build.sh" src/Exchange.mo .build/r.wasm 2> "$R/.build/exchange-c2bd652d.log"
  cp "$w/.build/r.wasm" .build/exchange-c2bd652d.wasm
  check .build/exchange-c2bd652d.wasm c2bd652d0c8a656b4433a50ec0e8dd2cedcfce673da49d46f5ec06ed5ccc9139
  # the previous release (commit 3643e4e) with its own build.sh, which gives the compiler the packages' absolute
  # path: its module is b69f5ade when the packages are where the release build had them, and another hash elsewhere
  w="$T/src/base"
  rm -rf "$w"; mkdir -p "$w"
  git archive 3643e4e | tar -x -C "$w"
  MOC="$moc" MOPS_PACKAGES="$pk" "$w/build.sh" src/Exchange.mo .build/b.wasm 2> "$R/.build/exchange-base.log"
  cp "$w/.build/b.wasm" .build/exchange-base.wasm
  say "exchange-base.wasm (commit 3643e4e): $(sha .build/exchange-base.wasm)"
  sha256sum .build/exchange.wasm .build/exchange-steady.wasm
}

step_gate2() {
  say "== gate2"
  fetch https://github.com/foundry-rs/foundry/releases/download/v1.10.0/foundry_v1.10.0_linux_amd64.tar.gz foundry-1.10.0.tar.gz \
    90729233bd9a683b872783ae2e3217fb56876fa2a3c37185f13e39dca8525041
  mkdir -p oracle/foundry/bin
  tar -xzf "$DL/foundry-1.10.0.tar.gz" -C oracle/foundry/bin
  check oracle/foundry/bin/forge bf2f6a6f290389f9db6c850c82789472710394128250a99988e63f642c19a8b1
  fetch https://binaries.soliditylang.org/linux-amd64/solc-linux-amd64-v0.7.6+commit.7338295f solc-0.7.6 \
    bd69ea85427bf2f4da74cb426ad951dd78db9dfdd01d791208eccc2d4958a6bb
  cp "$DL/solc-0.7.6" oracle/foundry/bin/solc-0.7.6; chmod +x oracle/foundry/bin/solc-0.7.6
  local c; c=$(cat oracle/V3_CORE_COMMIT)
  clone_at https://github.com/Uniswap/v3-core.git oracle/v3-core "$c" "$c"
}

steps=("$@")
[ ${#steps[@]} -gt 0 ] || steps=(packages smt tla tests modules)
[ "${steps[0]}" = all ] && steps=(compiler packages smt tla tests modules gate2)
for s in "${steps[@]}"; do
  case "$s" in
    compiler|packages|smt|tla|tests|modules|gate2) "step_$s" ;;
    *) die "unknown step: $s" ;;
  esac
done
say "setup: done (${steps[*]})"
