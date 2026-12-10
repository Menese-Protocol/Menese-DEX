# 04. Register DAO function 1201: Exchange: change fees and money settings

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
Register DAO function 1201: Exchange: change fees and money settings
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_fee_settings` of the exchange (<exchange canister id>) as DAO function 1201.

What it does: Changes the settings that set charges or move money: fee levels, the DAO's part of pool fees, the launch curve fee, the launch creator's share of pool fees, the launch fee, the launch pool's fee level, the launch quote token, graduation target and supply, the controller of launch ledgers, the fee splitter the DAO's fees are sent to, the standing-order execution fee, the ledger modules a token may be listed on (module hashes known to refuse a repeated transfer), the listings each launcher may make in any 24 hours, the longest reservation of a new token's first pools, and the settings delay itself. A change takes effect after the settings delay. The validator refuses a value outside the hard limits and describes the change, old value to new.

Topic: CriticalDappOperations (critical: 20% of all voting power and 67% of the votes cast).
Every call goes first to `validate_dao_fee_settings` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1201 : nat64;
    name = "Exchange: change fees and money settings";
    description = opt "Changes the settings that set charges or move money: fee levels, the DAO's part of pool fees, the launch curve fee, the launch creator's share of pool fees, the launch fee, the launch pool's fee level, the launch quote token, graduation target and supply, the controller of launch ledgers, the fee splitter the DAO's fees are sent to, the standing-order execution fee, the ledger modules a token may be listed on (module hashes known to refuse a repeated transfer), the listings each launcher may make in any 24 hours, the longest reservation of a new token's first pools, and the settings delay itself. A change takes effect after the settings delay. The validator refuses a value outside the hard limits and describes the change, old value to new.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_fee_settings";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_fee_settings";
      topic = opt variant { CriticalDappOperations };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1201.
- The installed module's candid has `dao_fee_settings` and `validate_dao_fee_settings`.

## After it executes

- `list_nervous_system_functions` lists id 1201 as above.
