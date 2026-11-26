# 17. Change the round length

| | |
|---|---|
| Proposal type | `ExecuteGenericNervousSystemFunction (function 1200)` |
| Topic | ApplicationBusinessLogic |
| Critical | no (3% of all voting power and 50% of the votes cast) |
| Submit after | when needed |
| Can be open at the same time as | any |

## Argument

```candid-arg
Change
(record { roundSec = opt <seconds, 3 to 300> })
```

## Title (submitted)

```text
Change the round length
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Example of a trading-settings change: the length of a round in which large orders settle at one price. Any field of the trading settings can be given; fields left out keep their value.

Payload: (record { roundSec = opt <seconds, 3 to 300> }), function 1200 (dao_settings).
SHA-256 of the payload <payload sha256>. Reproduce: didc encode -d exchange.did -t '(Change)' '<the argument above>' | xxd -r -p | sha256sum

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
    function_id = 1200 : nat64;
    payload = blob "<didc encode -d exchange.did -t '(Change)' of the argument>";
  } };
}
```

## Checks before submitting

- `validate_dao_settings` gives `Ok` and shows old and new values.

## After it executes

- `getSettings` shows the new value after the delay.
