#!/usr/bin/env bash
# Build every module the tests install, from this repository, into .build/: ./test/build_modules.sh
# Also the exchange's interface, .build/exchange.did, which the harnesses read field names from.
# The exchange and the test canisters use the same compiler ($MOC) and flags (build.sh).
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
b() { ./build.sh "$1" ".build/$2.wasm" 2> ".build/$2.log" || { cat ".build/$2.log"; exit 1; }; }
mkdir -p .build
b src/Exchange.mo exchange
MOC_FLAGS=--idl ./build.sh src/Exchange.mo .build/exchange.did 2> .build/exchange-did.log || { cat .build/exchange-did.log; exit 1; }
b test/ledger/FaultLedger.mo fault_ledger
b test/harness/MathHarness.mo math_harness
b test/harness/PoolHarness.mo pool_harness
b test/harness/Calibrate.mo calibrate
b test/harness/IcpIdHarness.mo icp_id_harness
b test/canisters/Caller.mo caller
b test/canisters/SplitterBad.mo splitter-bad
b test/canisters/SplitterGood.mo splitter-good
sha256sum .build/*.wasm
