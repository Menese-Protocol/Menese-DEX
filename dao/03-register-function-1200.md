# 03. Register DAO function 1200: Exchange: change trading settings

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
Register DAO function 1200: Exchange: change trading settings
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_settings` of the exchange (<exchange canister id>) as DAO function 1200.

What it does: Changes the exchange's trading settings within the hard limits written in its code: tick cap, large-order line, instant-lane cap, round length, routing hubs, limits per token, owner and round, call timeouts, deadlines, claim retries, the launch opening round's length and caps, how often DAO fees are forwarded, and the standing orders' average-price window, limits per owner and per pool, shortest DCA interval, longest life and executions per check. A change takes effect after the settings delay. Settings that move money or set charges are refused here; they have their own critical function. The validator refuses a value outside the limits and describes the change, old value to new.

Topic: ApplicationBusinessLogic (not critical: 3% of all voting power and 50% of the votes cast).
Every call goes first to `validate_dao_settings` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1200 : nat64;
    name = "Exchange: change trading settings";
    description = opt "Changes the exchange's trading settings within the hard limits written in its code: tick cap, large-order line, instant-lane cap, round length, routing hubs, limits per token, owner and round, call timeouts, deadlines, claim retries, the launch opening round's length and caps, how often DAO fees are forwarded, and the standing orders' average-price window, limits per owner and per pool, shortest DCA interval, longest life and executions per check. A change takes effect after the settings delay. Settings that move money or set charges are refused here; they have their own critical function. The validator refuses a value outside the limits and describes the change, old value to new.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_settings";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_settings";
      topic = opt variant { ApplicationBusinessLogic };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1200.
- The installed module's candid has `dao_settings` and `validate_dao_settings`.

## After it executes

- `list_nervous_system_functions` lists id 1200 as above.
