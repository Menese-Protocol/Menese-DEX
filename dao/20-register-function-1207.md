# 20. Register DAO function 1207: Exchange: register a launcher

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
Register DAO function 1207: Exchange: register a launcher
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_register_launcher` of the exchange (<exchange canister id>) as DAO function 1207.

What it does: Registers a launcher (a principal that opens pools, such as a launch service) with its largest share, in basis points of the DAO's part of pool fees: from 1 to maxLauncherShareBps (a money setting of function 1201). Only a registered launcher may name a share when it opens a pool. The share goes to an account the launcher names, is fixed at the opening (nobody can raise it afterwards), and comes out of the DAO's part of that pool's fees only; the LPs' part is unchanged. A pool's share is at most the launcher's largest share and at most maxLauncherShareBps. Registering a launcher again changes its largest share for the pools it opens from then on. With canList = true the launcher may also list a token the exchange has never listed (launcherListToken), after the checks of function 1202 (the ledger answers its fee, decimals and symbol, its module is on ledgerModules, its block log can be read), at most maxLaunchListingsPerDay listings in any 24 hours (a money setting of function 1201); the token names the launcher that listed it. Relisting a delisted token, delisting and the smallest position stay with function 1202. Registered without canList, or again without it, the launcher lists no tokens. The validator refuses an anonymous or management principal, the exchange itself, and a share of 0 or above maxLauncherShareBps, and describes the change.

Topic: CriticalDappOperations (critical: 20% of all voting power and 67% of the votes cast).
Every call goes first to `validate_dao_register_launcher` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1207 : nat64;
    name = "Exchange: register a launcher";
    description = opt "Registers a launcher (a principal that opens pools, such as a launch service) with its largest share, in basis points of the DAO's part of pool fees: from 1 to maxLauncherShareBps (a money setting of function 1201). Only a registered launcher may name a share when it opens a pool. The share goes to an account the launcher names, is fixed at the opening (nobody can raise it afterwards), and comes out of the DAO's part of that pool's fees only; the LPs' part is unchanged. A pool's share is at most the launcher's largest share and at most maxLauncherShareBps. Registering a launcher again changes its largest share for the pools it opens from then on. With canList = true the launcher may also list a token the exchange has never listed (launcherListToken), after the checks of function 1202 (the ledger answers its fee, decimals and symbol, its module is on ledgerModules, its block log can be read), at most maxLaunchListingsPerDay listings in any 24 hours (a money setting of function 1201); the token names the launcher that listed it. Relisting a delisted token, delisting and the smallest position stay with function 1202. Registered without canList, or again without it, the launcher lists no tokens. The validator refuses an anonymous or management principal, the exchange itself, and a share of 0 or above maxLauncherShareBps, and describes the change.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_register_launcher";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_register_launcher";
      topic = opt variant { CriticalDappOperations };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1207.
- The installed module's candid has `dao_register_launcher` and `validate_dao_register_launcher`.

## After it executes

- `list_nervous_system_functions` lists id 1207 as above.
