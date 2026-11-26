# 10. Approve the launch ledger module

| | |
|---|---|
| Proposal type | `ExecuteGenericNervousSystemFunction (function 1205)` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 03-09 executed |
| Can be open at the same time as | 11, 12-15 |

## Argument

```candid-arg
WasmArg
(record { sha256 = blob "<launch module sha256, as \\xx bytes>"; size = <launch module size>; pieces = vec { <launch module piece sha256s, in order, each as blob> } })
```

## Title (submitted)

```text
Approve the launch ledger module
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Approves the module every new token launch installs as its ledger: ICRC-ME, a self-indexing ICRC-1/2/3 ledger, built from <ICRC-ME public repository URL> at commit <ICRC-ME commit>. Each launch ledger is created by the exchange with a fixed supply minted once to the launch's curve, no minting after that, and its controller handed to <launch controller, decision 10>.

The module is cut every 1,000,000 bytes, and the argument lists each piece's SHA-256 in order. After execution anyone may upload the pieces (`uploadLaunchWasm`), in any order; the exchange keeps a piece only if its SHA-256 is listed in this proposal, and puts the module in use only if the joined pieces match the module's SHA-256 and size. Launches cannot start before a module is in use.

Payload: (record { sha256 = blob "<launch module sha256, as \\xx bytes>"; size = <launch module size>; pieces = vec { <launch module piece sha256s, in order, each as blob> } }), function 1205 (dao_launch_wasm).
SHA-256 of the payload <payload sha256>. Reproduce: didc encode -d exchange.did -t '(WasmArg)' '<the argument above>' | xxd -r -p | sha256sum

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
    function_id = 1205 : nat64;
    payload = blob "<didc encode -d exchange.did -t '(WasmArg)' of the argument>";
  } };
}
```

## Checks before submitting

- The module is rebuilt from the public source by two people and gives the hash, the size and the piece hashes in the argument (`split -b 1000000 -d` and `sha256sum` of each piece, in order).

## After it executes

- `launchWasmUpload` shows the approved hash and pieces; after the upload, `held` is all true and `inUse` = the approved hash.
