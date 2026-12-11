# 23. Register DAO function 1210: Exchange: announce an upgrade

| | |
|---|---|
| Proposal type | `AddGenericNervousSystemFunction` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 02 executed |
| Can be open at the same time as | 03-09, 20-24 |

The function it registers is on **ApplicationBusinessLogic** (not critical).

## Title (submitted)

```text
Register DAO function 1210: Exchange: announce an upgrade
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Registers `dao_announce_upgrade` of the exchange (<exchange canister id>) as DAO function 1210.

What it does: Announces an upgrade of the exchange to a module, by its SHA-256 (the hash the install proposal shows), with a reason. The exchange refuses every upgrade unless one was announced and its window is open: the window opens upgradeNoticeSec after this proposal executes (a money setting of function 1201: 3 to 14 days, 7 by default), and an upgrade before then fails in the exchange itself and leaves it as it was. Each upgrade clears the notice, so every upgrade needs its own. A new announcement replaces the one before and starts its window again. getUpgradeNotice shows the announced hash and the second the window opens, so anyone can check that the install proposal installs the announced module. The validator refuses a hash that is not 32 bytes and a reason outside 1 to 2,000 characters, and states the hash, the notice and the reason.

Topic: ApplicationBusinessLogic (not critical: 3% of all voting power and 50% of the votes cast).
Every call goes first to `validate_dao_announce_upgrade` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.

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
    id = 1210 : nat64;
    name = "Exchange: announce an upgrade";
    description = opt "Announces an upgrade of the exchange to a module, by its SHA-256 (the hash the install proposal shows), with a reason. The exchange refuses every upgrade unless one was announced and its window is open: the window opens upgradeNoticeSec after this proposal executes (a money setting of function 1201: 3 to 14 days, 7 by default), and an upgrade before then fails in the exchange itself and leaves it as it was. Each upgrade clears the notice, so every upgrade needs its own. A new announcement replaces the one before and starts its window again. getUpgradeNotice shows the announced hash and the second the window opens, so anyone can check that the install proposal installs the announced module. The validator refuses a hash that is not 32 bytes and a reason outside 1 to 2,000 characters, and states the hash, the notice and the reason.";
    function_type = opt variant { GenericNervousSystemFunction = record {
      target_canister_id = opt principal "<exchange canister id>";
      target_method_name = opt "dao_announce_upgrade";
      validator_canister_id = opt principal "<exchange canister id>";
      validator_method_name = opt "validate_dao_announce_upgrade";
      topic = opt variant { ApplicationBusinessLogic };
    } };
  } };
}
```

## Checks before submitting

- `list_nervous_system_functions`: no function with id 1210.
- The installed module's candid has `dao_announce_upgrade` and `validate_dao_announce_upgrade`.

## After it executes

- `list_nervous_system_functions` lists id 1210 as above.
