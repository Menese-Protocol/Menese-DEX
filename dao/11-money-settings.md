# 11. Set the exchange fees and the fee splitter

| | |
|---|---|
| Proposal type | `ExecuteGenericNervousSystemFunction (function 1201)` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | 03-09 executed |
| Can be open at the same time as | 10, 12-15 |

## Argument

```candid-arg
Change
(record { feeSplitter = opt opt principal "<fee splitter id>"; daoFeeDen = opt 5; feeTiers = opt vec { 500; 3000; 10000 }; launchQuote = opt principal "ryjl3-tyaaa-aaaaa-aaaba-cai"; graduationTarget = opt 100_000_000_000; curveFeeBps = opt 100; creatorFeeBps = opt 5000; ledgerModules = opt vec { record { hash = blob "\51\f4\be\01\0f\23\06\41\37\de\fa\cd\62\7f\fb\ec\02\4c\51\33\21\0c\68\ca\3b\80\ab\8f\25\71\01\d6"; name = "ICP ledger (ryjl3, as of 2026-11-28)" }; record { hash = blob "\35\4d\d6\ec\fd\c7\2b\54\09\80\5b\31\de\a2\2c\9d\b1\1d\f6\e1\40\95\a5\a6\89\24\eb\63\53\5e\6d\8a"; name = "ICRC-1 ledger (ckBTC mxzaz, as of 2026-11-28)" }; record { hash = blob "\39\0e\22\37\76\40\74\8f\5a\63\fc\35\d5\06\80\d2\7a\05\d3\e9\a0\5c\1c\25\c4\06\1c\ac\eb\da\4c\56"; name = "ICRC-1 ledger (ckUSDC xevnm, as of 2026-11-28)" }; record { hash = blob "\06\9f\d5\50\99\aa\d8\c7\c6\50\57\df\43\52\f6\95\84\b3\91\06\9d\42\12\22\47\ea\20\1c\ff\bc\52\4e"; name = "ICRC-ME ecf19ec (launch ledgers)" }; record { hash = blob "<MENES ledger module hash, read from drgmr>"; name = "MENES ledger (drgmr)" } } })
```

## Title (submitted)

```text
Set the exchange fees and the fee splitter
```

## URL (submitted)

```text
<forum thread URL>
```

## Summary (submitted)

```text
Sets the exchange's charges and where the DAO's fees go. The values are the DAO's decisions 4, 10 and 11, each within the hard limits in the exchange's code: the DAO's part is 1/5 of each pool fee and liquidity providers keep 4/5; new pools may use the 0.05%, 0.3% and 1% fee levels; launches are quoted in ICP (ryjl3-tyaaa-aaaaa-aaaba-cai) and graduate when the curve has raised 1,000 ICP; the launch curve fee is 1%; a launch's creator receives 50% of the locked pool's trading fees. They take effect after the settings delay, before trading is resumed.

The fee splitter (<fee splitter id>) receives the DAO's exchange fees in every token it shares, without further proposals, at most once a day; its own design splits them between staked MPV, the MENES buy-back, the DAO treasury and the voters.

It also sets the ledger modules the exchange accepts when a token is listed: the four it starts with (the ICP, ckBTC and ckUSDC ledgers' modules as installed on 2026-11-28, and the launch ledger module) and the MENES ledger's module, so that proposal 15 can list MENES. A token is listed only when its ledger's module hash, read through the management canister when the listing executes, is on this list.

Payload: (record { feeSplitter = opt opt principal "<fee splitter id>"; daoFeeDen = opt 5; feeTiers = opt vec { 500; 3000; 10000 }; launchQuote = opt principal "ryjl3-tyaaa-aaaaa-aaaba-cai"; graduationTarget = opt 100_000_000_000; curveFeeBps = opt 100; creatorFeeBps = opt 5000; ledgerModules = opt vec { record { hash = blob "\51\f4\be\01\0f\23\06\41\37\de\fa\cd\62\7f\fb\ec\02\4c\51\33\21\0c\68\ca\3b\80\ab\8f\25\71\01\d6"; name = "ICP ledger (ryjl3, as of 2026-11-28)" }; record { hash = blob "\35\4d\d6\ec\fd\c7\2b\54\09\80\5b\31\de\a2\2c\9d\b1\1d\f6\e1\40\95\a5\a6\89\24\eb\63\53\5e\6d\8a"; name = "ICRC-1 ledger (ckBTC mxzaz, as of 2026-11-28)" }; record { hash = blob "\39\0e\22\37\76\40\74\8f\5a\63\fc\35\d5\06\80\d2\7a\05\d3\e9\a0\5c\1c\25\c4\06\1c\ac\eb\da\4c\56"; name = "ICRC-1 ledger (ckUSDC xevnm, as of 2026-11-28)" }; record { hash = blob "\06\9f\d5\50\99\aa\d8\c7\c6\50\57\df\43\52\f6\95\84\b3\91\06\9d\42\12\22\47\ea\20\1c\ff\bc\52\4e"; name = "ICRC-ME ecf19ec (launch ledgers)" }; record { hash = blob "<MENES ledger module hash, read from drgmr>"; name = "MENES ledger (drgmr)" } } }), function 1201 (dao_fee_settings).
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
    function_id = 1201 : nat64;
    payload = blob "<didc encode -d exchange.did -t '(Change)' of the argument>";
  } };
}
```

## Checks before submitting

- `validate_dao_fee_settings` with this argument gives `Ok`, and its text shows each value as intended.
- The MENES entry's hash is the module hash of drgmr-ayaaa-aaaab-aereq-cai read on the day of the proposal (`dfx canister info drgmr-ayaaa-aaaab-aereq-cai --network ic`), and each other entry's hash is the module hash its name gives, read the same way.

## After it executes

- `getPendingSettings` shows the new values and their time; after it, `getSettings` shows them and `getLedgerModules` shows the five entries.
