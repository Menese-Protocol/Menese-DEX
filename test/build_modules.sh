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
b test/canisters/MockXrc.mo mock_xrc
b test/canisters/MockMenesPool.mo mock_menes_pool
# Test ledger variants, each the test ledger with one plant applied (test/plants/<plant>.py), built from a copy:
# ledger-applies-repeat (deduplication compiled off: test/py/a58_modules.py, test/py/ledger_release_check.py) and
# ledger-loses-funds (loseFunds: test/py/a43_settle.py line 5). Neither is ever on ledgerModules.
lv() {
  rm -rf .build/variant && mkdir -p .build/variant/test/ledger && cp test/ledger/FaultLedger.mo .build/variant/test/ledger/
  B_ROOT=.build/variant python3 "test/plants/$1.py" > /dev/null
  ./build.sh .build/variant/test/ledger/FaultLedger.mo ".build/$2.wasm" 2> ".build/$2.log" || { cat ".build/$2.log"; exit 1; }
  rm -rf .build/variant
}
lv ledger_applies_repeat ledger-applies-repeat
lv ledger_loses_funds ledger-loses-funds
sha256sum .build/*.wasm
