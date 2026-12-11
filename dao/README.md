# MPV DAO package: the Menese exchange

The proposals that bring the exchange under the MPV SNS (governance `c7nfk-eiaaa-aaaaq-aafja-cai`, root
`cwoow-saaaa-aaaaq-aafiq-cai`), one file per proposal, in the order they are submitted. Each file has the
title, URL and summary exactly as submitted, the payload, the checks before submitting and the checks after
it executes. Every submission is made on the team's go. Nothing here is submitted from the build machine.

The files are written by `make_package.py` from the built module's interface (`exchange.did`), so every
payload's bytes and SHA-256 come from `didc`, not from hand. Rerun it after any change to the module:

```sh
python3 make_package.py <the built module's .did>
./check-summaries.sh --allow-unfilled
```

## Checklist: values to fill before submitting

Nothing below may be guessed. Each value comes from the source named.

| Value | Used in | Comes from |
|---|---|---|
| `<exchange canister id>` | 00-19 | the empty canister the team creates with SNS root as its only controller (00) |
| `MODULE HASH: from the reproducible build of <commit>`, `<public repository URL>`, `<build command>` | 02 | SHA-256 of the gzipped module (`gzip -n -9`) built from the public source at `<commit>`, rebuilt by two people |
| `<launch module sha256, ...>`, `<launch module size>`, `<ICRC-ME public repository URL>`, `<ICRC-ME commit>` | 10 | the ICRC-ME module built from its public source, rebuilt by two people |
| `<launch controller, decision 10>` | 10 | the SNS governance canister's id (decision 10, locked 2026-11-28: the exchange's governance) |
| `<fee splitter id>` | 00, 11 | the fee splitter's canister id, a dapp of the same SNS |
| `<smallest ... position, in ledger units>` | 12-15 | the listing tier per token |
| `<forum thread URL>` | every file | the forum post once published |
| `<payload sha256>`, the `<didc encode ...>` blobs | 10-15 | `make_package.py` once the values above are in the arguments |

Gates, run before each submission:

```sh
./check-summaries.sh <file>        # no draft or status line; size limits; nothing left to fill
```

and the `## Checks before submitting` list of that file. In the repository, `./check-summaries.sh
--allow-unfilled` passes and lists what each file still needs.

## Order

| # | Proposal | Type | Topic | Critical | After |
|---|---|---|---|---|---|
| 00 | Preconditions (not a proposal) | | | | |
| 01 | Register the exchange | RegisterDappCanisters | DappCanisterManagement | no | 00 |
| 02 | Install the exchange, paused | UpgradeSnsControlledCanister, mode 1 | DappCanisterManagement | no | 01 |
| 03-09 | Register functions 1200-1206 | AddGenericNervousSystemFunction | CriticalDappOperations | yes | 02 |
| 10 | Approve the launch ledger module (1205) | ExecuteGenericNervousSystemFunction | CriticalDappOperations | yes | 03-09 |
| 11 | Set the fees and the fee splitter (1201) | ExecuteGenericNervousSystemFunction | CriticalDappOperations | yes | 03-09 |
| 12-15 | List ICP, ckUSDC, ckBTC, MENES (1202) | ExecuteGenericNervousSystemFunction | ApplicationBusinessLogic | no | 03-09 |
| 16 | Open the exchange (1203) | ExecuteGenericNervousSystemFunction | ApplicationBusinessLogic | no | 10, 11 and its delay, 12-15 |
| 17-19 | Templates: change a trading setting (1200), stop one token (1204), pay out DAO fees (1206) | ExecuteGenericNervousSystemFunction | | | when needed |
| 20-24 | Register functions 1207-1211 (register and remove a launcher, one owner's position cap, announce an upgrade, open the upgrade window now) | AddGenericNervousSystemFunction | CriticalDappOperations | yes | 02 |

**Custom functions**

| Id | Method | Topic of its calls | Critical |
|---|---|---|---|
| 1200 | `dao_settings` (trading settings) | ApplicationBusinessLogic | no |
| 1201 | `dao_fee_settings` (charges, the fee splitter, the settings delay) | CriticalDappOperations | yes |
| 1202 | `dao_list_token` (list or delist, smallest position) | ApplicationBusinessLogic | no |
| 1203 | `dao_pause` (pause or resume) | ApplicationBusinessLogic | no |
| 1204 | `dao_breaker` (stop or clear one token) | ApplicationBusinessLogic | no |
| 1205 | `dao_launch_wasm` (the launch ledger module, by hash) | CriticalDappOperations | yes |
| 1206 | `dao_pay` (pay from the DAO's exchange fees) | TreasuryAssetManagement | yes |
| 1207 | `dao_register_launcher` (a launcher and its largest share of the DAO's part of pool fees) | CriticalDappOperations | yes |
| 1208 | `dao_remove_launcher` (no share on the pools it opens from then on) | CriticalDappOperations | yes |
| 1209 | `dao_set_position_cap` (one owner's position cap, 1 to 100,000, in place of maxPositionsPerOwner) | ApplicationBusinessLogic | no |
| 1210 | `dao_announce_upgrade` (the notice before an upgrade: the module's hash; the window opens after upgradeNoticeSec) | ApplicationBusinessLogic | no |
| 1211 | `dao_open_upgrade_now` (the upgrade window opened at once, for an emergency) | CriticalDappOperations | yes |

Which functions are critical is decision 8; the table is the default. Registering any function is
itself critical (`AddGenericNervousSystemFunction` is on CriticalDappOperations). Ids 1000-1016 are used by
the private-swaps package and 1100-1103 by the fee splitter, on the same governance; 00 checks that 1200-1211 are
free, and gate G checks the live governance for them.

## How the exchange answers the SNS

- Each target refuses by failing (a trap), never with an `#err` reply, which the SNS would record as
  executed. Its validator runs the same check and returns `Ok` with the change in words, or `Err`.
- A payload is at most 70,000 bytes (`PROPOSAL_EXECUTE_SNS_FUNCTION_PAYLOAD_BYTES_MAX` in SNS governance).
  The launch ledger module is larger, so proposal 10 approves only its hash and size, and anyone uploads the
  bytes afterwards.
- The DAO's exchange fees in tokens the fee splitter lists in its `books` go to it without a proposal, at
  most once per `forwardSec`. Fees in other tokens stay with the exchange until a 1206 proposal pays them.

## Files

- `00-...` to `24-...`: the proposals (17-19 are templates and are not checked as ready to submit). 20-24 register
  functions 1207 to 1211; they are numbered after the templates so that no earlier file moves, and are submitted
  after 02, alongside 03-09.
- `exchange.did`: the built module's interface the payloads are encoded from.
- `make_package.py`: writes the files. `check-summaries.sh`: the gate above.
