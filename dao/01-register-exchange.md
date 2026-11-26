# 01. Register the exchange with the DAO

| | |
|---|---|
| Proposal type | `RegisterDappCanisters` |
| Topic | DappCanisterManagement |
| Critical | no (3% of all voting power and 50% of the votes cast) |
| Submit after | 00 checked |
| Can be open at the same time as | none |

## Title (submitted)

```text
Register the exchange with the DAO
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers canister <exchange canister id> with the DAO. It is the canister that will run the Menese exchange: concentrated-liquidity pools for every pair, large orders settled in rounds at one price, and token launches on a bonding curve that graduate into a locked pool.

The canister was created with SNS root (cwoow-saaaa-aaaaq-aafiq-cai) as its only controller and no code installed. Anyone can check both: `dfx canister --network ic info <exchange canister id>` shows the controllers and an empty module hash. Registering makes it a dapp of the DAO: from then on only DAO proposals can install or change its code.

The next proposal installs its code, paused. Nothing trades until a later proposal resumes it.

The exchange's design, its tests and every proposal of this package in order: <forum thread URL>
```

## Payload

The `Proposal` record for SNS governance `c7nfk-eiaaa-aaaaq-aafja-cai` (`manage_neuron`, `MakeProposal`). Title, URL and summary are the blocks above.

```candid
record {
  title = "<the title block>";
  url = "<forum thread URL>";
  summary = "<the summary block>";
  action = opt variant { RegisterDappCanisters = record {
    canister_ids = vec { principal "<exchange canister id>" };
  } };
}
```

## Checks before submitting

- `dfx canister --network ic info <exchange canister id>`: controllers = `cwoow-saaaa-aaaaq-aafiq-cai` only, module hash = None.
- `list_sns_canisters` on `cwoow-saaaa-aaaaq-aafiq-cai` does not yet list it.

## After it executes

- `list_sns_canisters` on `cwoow-saaaa-aaaaq-aafiq-cai` lists it among `dapps`.
