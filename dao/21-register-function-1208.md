# 21. Register DAO function 1208: Exchange: remove a launcher

| | |
|---|---|
| Proposal type | `AddGenericNervousSystemFunction` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 02 executed |
| Can be open at the same time as | 03-09, 20-22 |

The function it registers is on **CriticalDappOperations** (critical).

## Title (submitted)

```text
Register DAO function 1208: Exchange: remove a launcher
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_remove_launcher` of the exchange (<exchange canister id>) as DAO function 1208.

What it does: Removes a launcher: the pools it opens from then on take no share, and it lists no more tokens. The shares of the pools it already opened stay, with their accounts and basis points, and the tokens it listed stay listed. The validator refuses a principal that is not a registered launcher.

Topic: CriticalDappOperations (critical: 20% of all voting power and 67% of the votes cast).
Every call goes first to `validate_dao_remove_launcher` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1208 : nat64;
    name = "Exchange: remove a launcher";
    description = opt "Removes a launcher: the pools it opens from then on take no share, and it lists no more tokens. The shares of the pools it already opened stay, with their accounts and basis points, and the tokens it listed stay listed. The validator refuses a principal that is not a registered launcher.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_remove_launcher";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_remove_launcher";
      topic = opt variant { CriticalDappOperations };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1208.
- The installed module's candid has `dao_remove_launcher` and `validate_dao_remove_launcher`.

## After it executes

- `list_nervous_system_functions` lists id 1208 as above.
