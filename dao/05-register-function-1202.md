# 05. Register DAO function 1202: Exchange: list or delist a token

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
Register DAO function 1202: Exchange: list or delist a token
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_list_token` of the exchange (<exchange canister id>) as DAO function 1202.

What it does: Lists a token by its ledger canister id with the smallest position allowed in it, or delists it. A delisted token takes no new pools, swaps or positions; every exit stays open. The validator reads the ledger's fee, decimals, symbol and module hash, and shows them with the name of the ledger implementation. A ledger whose module hash is not on the exchange's list of ledger modules is refused, by the validator and again when the proposal executes. A listing may also name a reservation (reserveFor: a holder and a number of seconds, at most maxReserveSec, a money setting of function 1201): until it ends, only the holder opens a pool that contains the token, at any fee level and against any token; joining a pool and every exit stay open. A reservation that holds is only shortened, for the same holder (seconds = 0 ends it); a launcher's listing reserves the token for the launcher for maxReserveSec.

Topic: ApplicationBusinessLogic (not critical: 3% of all voting power and 50% of the votes cast).
Every call goes first to `validate_dao_list_token` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1202 : nat64;
    name = "Exchange: list or delist a token";
    description = opt "Lists a token by its ledger canister id with the smallest position allowed in it, or delists it. A delisted token takes no new pools, swaps or positions; every exit stays open. The validator reads the ledger's fee, decimals, symbol and module hash, and shows them with the name of the ledger implementation. A ledger whose module hash is not on the exchange's list of ledger modules is refused, by the validator and again when the proposal executes. A listing may also name a reservation (reserveFor: a holder and a number of seconds, at most maxReserveSec, a money setting of function 1201): until it ends, only the holder opens a pool that contains the token, at any fee level and against any token; joining a pool and every exit stay open. A reservation that holds is only shortened, for the same holder (seconds = 0 ends it); a launcher's listing reserves the token for the launcher for maxReserveSec.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_list_token";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_list_token";
      topic = opt variant { ApplicationBusinessLogic };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1202.
- The installed module's candid has `dao_list_token` and `validate_dao_list_token`.

## After it executes

- `list_nervous_system_functions` lists id 1202 as above.
