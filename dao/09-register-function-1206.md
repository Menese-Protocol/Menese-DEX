# 09. Register DAO function 1206: Exchange: pay from the DAO's exchange fees

| | |
|---|---|
| Proposal type | `AddGenericNervousSystemFunction` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 02 executed |
| Can be open at the same time as | 03-09, 20-22 |

The function it registers is on **TreasuryAssetManagement** (critical).

## Title (submitted)

```text
Register DAO function 1206: Exchange: pay from the DAO's exchange fees
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_pay` of the exchange (<exchange canister id>) as DAO function 1206.

What it does: Pays an amount of one token from the DAO's exchange fees (launch fees, curve fees, standing-order execution fees and the DAO's part of pool fees) to an account. Tokens the fee splitter shares are sent to it without a proposal; this function moves the others.

Topic: TreasuryAssetManagement (critical: 20% of all voting power and 67% of the votes cast).
Every call goes first to `validate_dao_pay` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1206 : nat64;
    name = "Exchange: pay from the DAO's exchange fees";
    description = opt "Pays an amount of one token from the DAO's exchange fees (launch fees, curve fees, standing-order execution fees and the DAO's part of pool fees) to an account. Tokens the fee splitter shares are sent to it without a proposal; this function moves the others.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_pay";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_pay";
      topic = opt variant { TreasuryAssetManagement };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1206.
- The installed module's candid has `dao_pay` and `validate_dao_pay`.

## After it executes

- `list_nervous_system_functions` lists id 1206 as above.
