# 13. List ckUSDC on the exchange

| | |
|---|---|
| Proposal type | `ExecuteGenericNervousSystemFunction (function 1202)` |
| Topic | ApplicationBusinessLogic |
| Critical | no (3% of all voting power and 50% of the votes cast) |
| Submit after | 03-09 executed |
| Can be open at the same time as | 10, 11, 12-15 |

## Argument

```candid-arg
ListArg
(record { ledger = principal "xevnm-gaaaa-aaaar-qafnq-cai"; minPosition = <smallest ckUSDC position, in ledger units>; delist = false })
```

## Title (submitted)

```text
List ckUSDC on the exchange
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Lists ckUSDC on the exchange by its ledger canister id xevnm-gaaaa-aaaar-qafnq-cai. Tokens are identified by their ledger, never by name. The exchange reads the ledger's fee, decimals, symbol and module hash when this executes, and lists it only if the module hash is on its list of ledger modules (proposal 11); the validator shows them in this proposal, with the module's name.

The smallest position allowed in ckUSDC is in the argument. While the exchange is paused nothing trades; pools in ckUSDC can be opened once it is resumed.

Payload: (record { ledger = principal "xevnm-gaaaa-aaaar-qafnq-cai"; minPosition = <smallest ckUSDC position, in ledger units>; delist = false }), function 1202 (dao_list_token).
SHA-256 of the payload <payload sha256>. Reproduce: didc encode -d exchange.did -t '(ListArg)' '<the argument above>' | xxd -r -p | sha256sum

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
    function_id = 1202 : nat64;
    payload = blob "<didc encode -d exchange.did -t '(ListArg)' of the argument>";
  } };
}
```

## Checks before submitting

- `icrc1_fee`, `icrc1_decimals` and `icrc1_symbol` on xevnm-gaaaa-aaaar-qafnq-cai answer; the validator text shows the same values.
- The module hash of xevnm-gaaaa-aaaar-qafnq-cai (`dfx canister info xevnm-gaaaa-aaaar-qafnq-cai --network ic`) is the one the validator text names, and it is on `getLedgerModules`.

## After it executes

- `listTokens` shows ckUSDC with its fee and smallest position.
