# 16. Open the exchange

| | |
|---|---|
| Proposal type | `ExecuteGenericNervousSystemFunction (function 1203)` |
| Topic | ApplicationBusinessLogic |
| Critical | no (3% of all voting power and 50% of the votes cast) |
| Submit after | 10, 11 (and its delay), 12-15 executed |
| Can be open at the same time as | none |

## Argument

```candid-arg
bool
(false)
```

## Title (submitted)

```text
Open the exchange
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Resumes the exchange: swaps, pools and launches open. The settings of proposal 11 are in effect, the listed tokens of proposals 12 to 15 can be traded, and launches can start once the module of proposal 10 is uploaded.

To stop again: a proposal calling function 1203 with true (pause), or 1204 to stop one token.

Payload: (false), function 1203 (dao_pause).
SHA-256 of the payload b881c6abe4018ea2c17150cccb03e126c8bf3cf75abcfa974ad754faa788cb6b, 8 bytes. Reproduce: didc encode -d exchange.did -t '(bool)' '(false)' | xxd -r -p | sha256sum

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
    function_id = 1203 : nat64;
    payload = blob "\44\49\44\4c\00\01\7e\00";
  } };
}
```

## Checks before submitting

- `getSettings` shows the values of 11; `listTokens` shows the tokens of 12-15.

## After it executes

- `swap` of a small amount in a listed pair works and `books` stays equal to the ledger balances.
