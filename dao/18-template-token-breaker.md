# 18. Stop new swaps in one token

| | |
|---|---|
| Proposal type | `ExecuteGenericNervousSystemFunction (function 1204)` |
| Topic | ApplicationBusinessLogic |
| Critical | no (3% of all voting power and 50% of the votes cast) |
| Submit after | when needed |
| Can be open at the same time as | any |

## Argument

```candid-arg
BreakerArg
(record { ledger = principal "<token ledger>"; on = true; reason = "<reason>" })
```

## Title (submitted)

```text
Stop new swaps in one token
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Example: stops new swaps in one token (for a ledger that misbehaves). Exits stay open. The same function with on = false clears it.

Payload: (record { ledger = principal "<token ledger>"; on = true; reason = "<reason>" }), function 1204 (dao_breaker).
SHA-256 of the payload <payload sha256>. Reproduce: didc encode -d exchange.did -t '(BreakerArg)' '<the argument above>' | xxd -r -p | sha256sum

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
    function_id = 1204 : nat64;
    payload = blob "<didc encode -d exchange.did -t '(BreakerArg)' of the argument>";
  } };
}
```

## Checks before submitting

- The token is listed and its breaker is off.

## After it executes

- `listTokens` shows the breaker on with the reason.
