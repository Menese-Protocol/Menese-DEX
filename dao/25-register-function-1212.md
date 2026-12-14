# 25. Register DAO function 1212: Exchange: make opening a pool easier, at once

| | |
|---|---|
| Proposal type | `AddGenericNervousSystemFunction` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 02 executed |
| Can be open at the same time as | 03-09, 20-25 |

The function it registers is on **ApplicationBusinessLogic** (not critical).

## Title (submitted)

```text
Register DAO function 1212: Exchange: make opening a pool easier, at once
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_ease_pool_open` of the exchange (<exchange canister id>) as DAO function 1212.

What it does: Lowers, in force when the proposal executes, any of: the pool opening fee in dollars (poolOpenFeeUsd), its MENES fallback, floor and ceiling (poolFeeMenesFallback, poolFeeMenesMin, poolFeeMenesMax), the least value of a new pool with a priced coin (poolOpenMinUsd), and the least value of a priced pool that routes through other pools pass through (routeMinUsd). A lower value only makes opening a pool cheaper or easier, or lets a smaller pool take routed swaps; it raises nothing anyone pays and holds back no one's funds, so it needs no settings delay. Every raise, and every other setting, goes through functions 1200 and 1201 with the settings delay. The validator refuses a raise, a value equal to the one in force, any other setting, values outside the hard limits (poolFeeMenesMin <= fallback <= poolFeeMenesMax), and any call while a pool-opening change waits for its delay; it states each change, old value to new. Settings waiting for their delay are left as they are.

Topic: ApplicationBusinessLogic (not critical: 3% of all voting power and 50% of the votes cast).
Every call goes first to `validate_dao_ease_pool_open` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1212 : nat64;
    name = "Exchange: make opening a pool easier, at once";
    description = opt "Lowers, in force when the proposal executes, any of: the pool opening fee in dollars (poolOpenFeeUsd), its MENES fallback, floor and ceiling (poolFeeMenesFallback, poolFeeMenesMin, poolFeeMenesMax), the least value of a new pool with a priced coin (poolOpenMinUsd), and the least value of a priced pool that routes through other pools pass through (routeMinUsd). A lower value only makes opening a pool cheaper or easier, or lets a smaller pool take routed swaps; it raises nothing anyone pays and holds back no one's funds, so it needs no settings delay. Every raise, and every other setting, goes through functions 1200 and 1201 with the settings delay. The validator refuses a raise, a value equal to the one in force, any other setting, values outside the hard limits (poolFeeMenesMin <= fallback <= poolFeeMenesMax), and any call while a pool-opening change waits for its delay; it states each change, old value to new. Settings waiting for their delay are left as they are.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_ease_pool_open";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_ease_pool_open";
      topic = opt variant { ApplicationBusinessLogic };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1212.
- The installed module's candid has `dao_ease_pool_open` and `validate_dao_ease_pool_open`.

## After it executes

- `list_nervous_system_functions` lists id 1212 as above.
