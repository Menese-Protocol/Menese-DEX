# 24. Register DAO function 1211: Exchange: open the upgrade window now (emergency)

| | |
|---|---|
| Proposal type | `AddGenericNervousSystemFunction` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 02 executed |
| Can be open at the same time as | 03-09, 20-24 |

The function it registers is on **CriticalDappOperations** (critical).

## Title (submitted)

```text
Register DAO function 1211: Exchange: open the upgrade window now (emergency)
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_open_upgrade_now` of the exchange (<exchange canister id>) as DAO function 1211.

What it does: Opens the upgrade window at once for a module, by its SHA-256, without the notice of upgradeNoticeSec, with a reason. For an emergency only: anything less pauses the exchange (function 1203, which keeps every exit open) and announces the upgrade (function 1210). Each upgrade clears the window. The validator refuses a hash that is not 32 bytes and a reason outside 1 to 2,000 characters, and states the hash and the reason.

Topic: CriticalDappOperations (critical: 20% of all voting power and 67% of the votes cast).
Every call goes first to `validate_dao_open_upgrade_now` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1211 : nat64;
    name = "Exchange: open the upgrade window now (emergency)";
    description = opt "Opens the upgrade window at once for a module, by its SHA-256, without the notice of upgradeNoticeSec, with a reason. For an emergency only: anything less pauses the exchange (function 1203, which keeps every exit open) and announces the upgrade (function 1210). Each upgrade clears the window. The validator refuses a hash that is not 32 bytes and a reason outside 1 to 2,000 characters, and states the hash and the reason.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_open_upgrade_now";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_open_upgrade_now";
      topic = opt variant { CriticalDappOperations };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1211.
- The installed module's candid has `dao_open_upgrade_now` and `validate_dao_open_upgrade_now`.

## After it executes

- `list_nervous_system_functions` lists id 1211 as above.
