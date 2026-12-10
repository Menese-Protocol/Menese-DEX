# 08. Register DAO function 1205: Exchange: approve the launch ledger module

| | |
|---|---|
| Proposal type | `AddGenericNervousSystemFunction` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 02 executed |
| Can be open at the same time as | 03-09, 20-21 |

The function it registers is on **CriticalDappOperations** (critical).

## Title (submitted)

```text
Register DAO function 1205: Exchange: approve the launch ledger module
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_launch_wasm` of the exchange (<exchange canister id>) as DAO function 1205.

What it does: Approves the module every new launch ledger is installed with, by its SHA-256, its size and the SHA-256 of each 1,000,000-byte piece. Anyone may upload the pieces, in any order; the exchange keeps a piece only if its SHA-256 is listed, puts the module in use only if the joined pieces match the module's SHA-256, and launches already being built keep the module they started with.

Topic: CriticalDappOperations (critical: 20% of all voting power and 67% of the votes cast).
Every call goes first to `validate_dao_launch_wasm` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

The exchange's design, its tests and every proposal of this package in order: <forum thread URL>
```

## Payload

The `Proposal` record for SNS governance `c7nfk-eiaaa-aaaaq-aafja-cai` (`manage_neuron`, `MakeProposal`). Title, URL and summary are the blocks above.

```candid
record {
  title = "<the title block>";
  url = "<forum thread URL>";
  summary = "<the summary block>";
  action = opt variant { AddGenericNervousSystemFunction = record {
    id = 1205 : nat64;
    name = "Exchange: approve the launch ledger module";
    description = opt "Approves the module every new launch ledger is installed with, by its SHA-256, its size and the SHA-256 of each 1,000,000-byte piece. Anyone may upload the pieces, in any order; the exchange keeps a piece only if its SHA-256 is listed, puts the module in use only if the joined pieces match the module's SHA-256, and launches already being built keep the module they started with.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_launch_wasm";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_launch_wasm";
      topic = opt variant { CriticalDappOperations };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1205.
- The installed module's candid has `dao_launch_wasm` and `validate_dao_launch_wasm`.

## After it executes

- `list_nervous_system_functions` lists id 1205 as above.
