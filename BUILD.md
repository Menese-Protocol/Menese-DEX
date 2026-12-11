# Build

The canister is `src/Exchange.mo`, compiled with `build.sh`:

```sh
MOC=<compiler> ./build.sh src/Exchange.mo .build/exchange.wasm
MOC=<compiler> ./build.sh --steady src/Exchange.mo .build/exchange-steady.wasm
sha256sum .build/exchange.wasm .build/exchange-steady.wasm
```

`build.sh` checks the mops packages `core` 2.5.0 and `sha2` 0.1.9 by the hash of their `src/` trees, copies them to
`.mops/` in this tree, and runs `$MOC --package core .mops/core --package sha2 .mops/sha2 --release
--enhanced-orthogonal-persistence` from the repository's root. The packages are read from `$MOPS_PACKAGES` (default
`~/.cache/mops/packages`). Every path given to the compiler is relative, so no path of the build machine enters the
module.

## The release build

| | |
|---|---|
| Compiler | Motoko 1.4.1 with a runtime that decodes LEB128 numbers in time linear in their length, SHA-256 `6a2802400ccb121311c1dc7d34d066f1936cddfbb048a7d8a75789b9563212d3`, built from upstream Motoko 1.4.1 and the three patches in `compiler/` by `compiler/rebuild-moc.sh` (`compiler/README.md`) |
| Packages | mops `core` 2.5.0 (`src/` tree hash `1b70e1cc9429dec31bd9ccba2ca847ccdeb6dcf6bc3510af6b53bc85be2b291e`), `sha2` 0.1.9 (`01ec29ed953378266078a771f10d4d48723542f120b26f60712d31d25378b74c`) |
| `exchange.wasm` SHA-256 | `e7d007dd7c0eda703156e96475b56b70f5b58d78251e62c75d3a785b698317af` |
| `exchange-steady.wasm` SHA-256 | `1331df45ae100c8e7bc4561c07dcf1b4a3673c4e7b1bb78d5b716c8b9480e1fb` |
| Previous release | `exchange.wasm` `cd5cbbf9bc704ee4fbbf75a204b10e4b6e9fd0f2c00e3012f6c467225acc5122`, `exchange-steady.wasm` `070dd9c19851abb07354093828b097b7ecdc812f0d8b92c6d006e4076a97b706` |

`exchange.wasm` carries the migration of the stored payouts to the state type with `#settled` (`src/Migration.mo`,
the line `(with migration = Migration.migrate)` in `src/Exchange.mo`). It is the module of a first installation and
of the upgrade from a build without `#settled`. `exchange-steady.wasm` is the same source with that line blanked (line
numbers unchanged); it upgrades from any build that has `#settled`, the previous release `cd5cbbf9` and the one before it, `c2bd652d`, included, and from
itself, and is the module of every upgrade after the first. Every upgrade is announced to the exchange first
(`dao_announce_upgrade`, then `upgradeNoticeSec`; `docs/INVARIANTS.md` rule 4).

The module hash depends on the compiler binary. The same `src/` built with other Motoko 1.4.1 compilers gives other
hashes:

| Compiler | Its SHA-256 | `exchange.wasm` SHA-256 | `exchange-steady.wasm` SHA-256 |
|---|---|---|---|
| Motoko 1.4.1 with its stock runtime: the release binary `tools/setup.sh` fetches, and a build of the same version from source (`9d0a1b0687611885d4cc4802519c7518408bef270f8c1b78a34f40af257bff4c`), which give the same modules | `2c7f1c242601db08465d9c96f9a933cc4458d2d74c8587261f970797c32f9d9d` | `28eba9ac3b4497812ead469da8210f803dc2f2b38a5008cee953c5b9e780f15b` | `105be529c2f2e71cdf7a5cb409b760ee5914c612ae7c19e645385d912e43a9f7` |
| Motoko 1.4.1 with the linear-time LEB128 runtime, standalone build, which has the timer defect (the timers line's broken build, `docs/TESTS.md`) | `592ef078f4c25d428ebf4062712f6c145a6eed28d97802b1389001ff144b127a` | `e13a87eeec70ebc4edcc2573d24d00217bf7a8ae0a5a931aa2d6a63e6b4d374a` | `ad1b6b0fb4e8013c79f9c0c84267abbbfdc66e90137b9937c2f9fe3612d74f91` |

Three things are part of the module besides the code: the compiler binary, the paths given to it, and the text of
string literals. `build.sh` gives relative paths only. Comments and doc comments do not reach the module.
