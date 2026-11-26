# 19. Pay out DAO exchange fees in a token the fee splitter does not share

| | |
|---|---|
| Proposal type | `ExecuteGenericNervousSystemFunction (function 1206)` |
| Topic | TreasuryAssetManagement |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | when needed |
| Can be open at the same time as | any |

## Argument

```candid-arg
PayArg
(record { token = principal "<token ledger>"; amount = <amount>; to = record { owner = principal "<account owner>"; subaccount = null } })
```

## Title (submitted)

```text
Pay out DAO exchange fees in a token the fee splitter does not share
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Example: pays DAO exchange fees in a token the fee splitter does not share to an account the DAO chooses.

Payload: (record { token = principal "<token ledger>"; amount = <amount>; to = record { owner = principal "<account owner>"; subaccount = null } }), function 1206 (dao_pay).
SHA-256 of the payload <payload sha256>. Reproduce: didc encode -d exchange.did -t '(PayArg)' '<the argument above>' | xxd -r -p | sha256sum

The exchange's design, its tests and every proposal of this package in order: <forum thread URL>
```

## Payload

The `Proposal` record for SNS governance `c7nfk-eiaaa-aaaaq-aafja-cai` (`manage_neuron`, `MakeProposal`). Title, URL and summary are the blocks above.

```candid
record {
  title = "<the title block>";
  url = "<forum thread URL>";
  summary = "<the summary block>";
  action = opt variant { ExecuteGenericNervousSystemFunction = record {
    function_id = 1206 : nat64;
    payload = blob "<didc encode -d exchange.did -t '(PayArg)' of the argument>";
  } };
}
```

## Checks before submitting

- `daoFees` shows at least the amount for the token (book and pools together).

## After it executes

- The account received the amount less one ledger fee.
