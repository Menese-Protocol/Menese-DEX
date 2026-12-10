# 00. Preconditions (not a proposal)

All reads are anonymous queries (`--identity anonymous`). Each must pass before 01 is submitted. Save every
output next to the submission record.

| # | Check | Read | Pass |
|---|---|---|---|
| 1 | Governance is in normal mode | `dfx canister --network ic call --query c7nfk-eiaaa-aaaaq-aafja-cai get_mode '(record {})'` | `mode = opt (1 : int32)` |
| 2 | Function ids 1200-1208 are free | `… call --query c7nfk-eiaaa-aaaaq-aafja-cai list_nervous_system_functions '()'` | no id in 1200-1208 among the functions or the reserved ids (1000-1016 belong to the private-swaps package, 1100-1103 to the fee splitter) |
| 3 | The empty exchange canister exists | `dfx canister --network ic info <exchange canister id>` | controllers = `cwoow-saaaa-aaaaq-aafiq-cai` only; module hash None |
| 4 | The fee splitter is a dapp of the DAO | `… call --query cwoow-saaaa-aaaaq-aafiq-cai list_sns_canisters '(record {})'` | `<fee splitter id>` among `dapps` |
| 5 | The fee splitter shares the tokens the exchange will forward | `… call --query <fee splitter id> books '()'` | ICP listed (ckBTC when its shielded ledger is registered) |

The empty exchange canister of check 3 is created by the team (SNS governance cannot create canisters), with
cycles for its first launches and SNS root as its only controller from the start, so nothing can be
installed in it except by the DAO. It must hold cycles for every launch ledger it creates (`launchCycles`
each, paid for by the launch fee).
