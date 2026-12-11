# 22. Register DAO function 1209: Exchange: set one owner's position cap

| | |
|---|---|
| Proposal type | `AddGenericNervousSystemFunction` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 02 executed |
| Can be open at the same time as | 03-09, 20-24 |

The function it registers is on **ApplicationBusinessLogic** (not critical).

## Title (submitted)

```text
Register DAO function 1209: Exchange: set one owner's position cap
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_set_position_cap` of the exchange (<exchange canister id>) as DAO function 1209.

What it does: Sets the number of positions one owner (a principal) may hold, from 1 to 100,000, in place of maxPositionsPerOwner (a trading setting of function 1200), or returns the owner to maxPositionsPerOwner. The cap is checked when the owner opens or adds a new position and when it accepts a position offered to it; increasing a position it holds is not a new position. Positions the owner already holds stay when its cap is lowered or cleared; it adds no new one until it holds fewer than its cap. No token moves. The validator refuses a cap of 0 or above 100,000, an anonymous or management principal, the exchange itself, and clearing a cap the owner does not have, and states the old cap, the new one and the positions the owner holds.

Topic: ApplicationBusinessLogic (not critical: 3% of all voting power and 50% of the votes cast).
Every call goes first to `validate_dao_set_position_cap` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1209 : nat64;
    name = "Exchange: set one owner's position cap";
    description = opt "Sets the number of positions one owner (a principal) may hold, from 1 to 100,000, in place of maxPositionsPerOwner (a trading setting of function 1200), or returns the owner to maxPositionsPerOwner. The cap is checked when the owner opens or adds a new position and when it accepts a position offered to it; increasing a position it holds is not a new position. Positions the owner already holds stay when its cap is lowered or cleared; it adds no new one until it holds fewer than its cap. No token moves. The validator refuses a cap of 0 or above 100,000, an anonymous or management principal, the exchange itself, and clearing a cap the owner does not have, and states the old cap, the new one and the positions the owner holds.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_set_position_cap";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_set_position_cap";
      topic = opt variant { ApplicationBusinessLogic };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1209.
- The installed module's candid has `dao_set_position_cap` and `validate_dao_set_position_cap`.

## After it executes

- `list_nervous_system_functions` lists id 1209 as above.
