# 07. Register DAO function 1204: Exchange: set or clear a token breaker

| | |
|---|---|
| Proposal type | `AddGenericNervousSystemFunction` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 02 executed |
| Can be open at the same time as | 03-09, 20-22 |

The function it registers is on **ApplicationBusinessLogic** (not critical).

## Title (submitted)

```text
Register DAO function 1204: Exchange: set or clear a token breaker
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_breaker` of the exchange (<exchange canister id>) as DAO function 1204.

What it does: Stops new swaps in one token, with a reason, or clears that stop. Exits stay open.

Topic: ApplicationBusinessLogic (not critical: 3% of all voting power and 50% of the votes cast).
Every call goes first to `validate_dao_breaker` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1204 : nat64;
    name = "Exchange: set or clear a token breaker";
    description = opt "Stops new swaps in one token, with a reason, or clears that stop. Exits stay open.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_breaker";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_breaker";
      topic = opt variant { ApplicationBusinessLogic };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1204.
- The installed module's candid has `dao_breaker` and `validate_dao_breaker`.

## After it executes

- `list_nervous_system_functions` lists id 1204 as above.
