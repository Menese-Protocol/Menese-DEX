# Build

The canister is `src/Exchange.mo`, compiled with `build.sh`:

```sh
MOC=<compiler> ./build.sh src/Exchange.mo .build/exchange.wasm
sha256sum .build/exchange.wasm
```

`build.sh` runs `$MOC --package core <core-2.5.0>/src --package sha2 <sha2-0.1.9>/src --release
--enhanced-orthogonal-persistence`, with the mops packages read from `$MOPS_PACKAGES` (default
`~/.cache/mops/packages`).

## The release build

| | |
|---|---|
| Compiler | Motoko 1.4.1 with a runtime that decodes LEB128 numbers in time linear in their length, SHA-256 `6a2802400ccb121311c1dc7d34d066f1936cddfbb048a7d8a75789b9563212d3`, built from upstream Motoko 1.4.1 and the three patches in `compiler/` by `compiler/rebuild-moc.sh` (`compiler/README.md`) |
| Packages | mops `core` 2.5.0, `sha2` 0.1.9 |
| `exchange.wasm` SHA-256 | `b69f5ade3f852474d204a3aace4bc015de98652f3dcd65c5e9543adbf3692dc7` |

The module hash depends on the compiler binary. The same `src/` built with other Motoko 1.4.1 compilers gives other
hashes:

| Compiler | Its SHA-256 | `exchange.wasm` SHA-256 |
|---|---|---|
| Motoko 1.4.1 with its stock runtime | `22e7bcb86da9099a3042f926872fcde6c69ee68de5f2ee3d89e3aee199a22867` | `7e9f1a8dea2251cd28c9553b38f7930d1d1ff4e7947cef639882ea0a71fb275a` |
| Motoko 1.4.1 with the linear-time LEB128 runtime, standalone build, which has the timer defect (the timers line's broken build, `docs/TESTS.md`) | `592ef078f4c25d428ebf4062712f6c145a6eed28d97802b1389001ff144b127a` | `08a22cd71577fdd3b016803b03e614a62cdc17757e96b29ef483c4f9fc663776` |
| Motoko 1.4.1, another build from source | `9d0a1b0687611885d4cc4802519c7518408bef270f8c1b78a34f40af257bff4c` | `8e20f43b0f34ca36f83de4b7787754df3e554618a42590323ad566526168035d` |

Two things are part of the module besides the code: the compiler binary, and the source path as given to it.
`build.sh` is run from the repository's root with the relative path `src/Exchange.mo`, as above. Comments and doc
comments do not reach the module.
