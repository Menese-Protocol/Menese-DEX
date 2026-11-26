# 02. Install the exchange, paused

| | |
|---|---|
| Proposal type | `UpgradeSnsControlledCanister, mode 1` |
| Topic | DappCanisterManagement |
| Critical | no (3% of all voting power and 50% of the votes cast) |
| Submit after | 01 executed |
| Can be open at the same time as | none |

## Title (submitted)

```text
Install the exchange, paused
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Installs the code of the Menese exchange (<exchange canister id>), registered by the previous proposal. It starts paused, with no tokens listed: nothing can trade until later proposals list tokens and resume it.

What it holds: the tokens people put into pools, orders waiting for a round, launch curves and payouts on their way. Its books (reserves, orders waiting and payouts owed, per token) equal its ledger balances, and anyone can read both with the `books` query. Nobody holds a key to it: SNS governance is its only governance, and SNS root its only controller.

MODULE HASH: from the reproducible build of <commit>
Source: <public repository URL> at commit <commit>. Build: <build command>. The module is gzipped (gzip -n -9) because it is over the 2,000,000-byte limit for module plus argument; the gzipped module's SHA-256 must equal the hash above.

Install argument (the proposal shows only its SHA-256 and length):
(record { governance = principal "c7nfk-eiaaa-aaaaq-aafja-cai"; paused = opt true })
SHA-256 144d3358454e565501c6ca74d9da9ada980b899a2591de065bacfae3820d4bb0, 37 bytes. Reproduce: didc encode -t '(record { governance : principal; paused : opt bool })' '(record { governance = principal "c7nfk-eiaaa-aaaaq-aafja-cai"; paused = opt true })' | xxd -r -p | sha256sum

The exchange's design, its tests and every proposal of this package in order: <forum thread URL>
```

## Payload

The `Proposal` record for SNS governance `c7nfk-eiaaa-aaaaq-aafja-cai` (`manage_neuron`, `MakeProposal`). Title, URL and summary are the blocks above.

```candid
record {
  title = "<the title block>";
  url = "<forum thread URL>";
  summary = "<the summary block>";
  action = opt variant { UpgradeSnsControlledCanister = record {
    canister_id = opt principal "<exchange canister id>";
    new_canister_wasm = blob "<the gzipped module, gzip -n -9>";
    canister_upgrade_arg = opt blob "\44\49\44\4c\02\6c\02\a2\d2\be\a8\0c\68\ae\81\91\fc\0e\01\6e\7e\01\00\01\0a\00\00\00\00\02\00\01\52\01\01\01\01";
    mode = opt (1 : int32);              // 1 = install
    canister_upgrade_options = null;
    chunked_canister_wasm = null;
  } };
}
```

## Checks before submitting

- The release is public: source at the commit, the build command, the gzipped module and its SHA-256; two people rebuild it and get the same hash.
- The gzipped module plus the argument is under 2,000,000 bytes (`MAX_INSTALL_CODE_WASM_AND_ARG_SIZE`).
- The governance gate (test/py/gate_g.py) passed for this exact module.

## After it executes

- `dfx canister --network ic info <exchange canister id>`: module hash = the hash in the summary.
- `getSettings` answers; `books` is empty; a `swap` is refused with "trading paused".
