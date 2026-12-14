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
| `exchange.wasm` SHA-256 | `b7705d01a90c636ea7431bc277a3b8839a8a97d6d9eb2672790a501771a37128` |
| `exchange-steady.wasm` SHA-256 | `f327912a1f5298396b637590d293ed9eab78020ddce8d04db7de9c10944fd057` |
| Previous release | `exchange.wasm` `e7d007dd7c0eda703156e96475b56b70f5b58d78251e62c75d3a785b698317af`, `exchange-steady.wasm` `1331df45ae100c8e7bc4561c07dcf1b4a3673c4e7b1bb78d5b716c8b9480e1fb` |

`exchange.wasm` carries the migration of the stored payouts to the state type with `#settled` (`src/Migration.mo`,
the line `(with migration = Migration.migrate)` in `src/Exchange.mo`). It is the module of a first installation and
of the upgrade from a build without `#settled`. `exchange-steady.wasm` is the same source with that line blanked (line
numbers unchanged); it upgrades from any build that has `#settled`, the previous releases `e7d007dd`, `cd5cbbf9` and `c2bd652d` included, and from
itself, and is the module of every upgrade after the first. Every upgrade is announced to the exchange first
(`dao_announce_upgrade`, then `upgradeNoticeSec`; `docs/INVARIANTS.md` rule 4).

The module hash depends on the compiler binary. The same `src/` built with other Motoko 1.4.1 compilers gives other
hashes:

| Compiler | Its SHA-256 | `exchange.wasm` SHA-256 | `exchange-steady.wasm` SHA-256 |
|---|---|---|---|
| Motoko 1.4.1 with its stock runtime: the release binary `tools/setup.sh` fetches, and a build of the same version from source (`9d0a1b0687611885d4cc4802519c7518408bef270f8c1b78a34f40af257bff4c`), which give the same modules | `2c7f1c242601db08465d9c96f9a933cc4458d2d74c8587261f970797c32f9d9d` | `beb5c1b3ec8b42069b78879397f13a414a655397a2151488029e8bf2781651d3` | `f481f1eff7be43c3ec4f0992726333e82b9bf8f68ed462d6228c14bd9669b716` |
| Motoko 1.4.1 with the linear-time LEB128 runtime, standalone build, which has the timer defect (the timers line's broken build, `docs/TESTS.md`) | `592ef078f4c25d428ebf4062712f6c145a6eed28d97802b1389001ff144b127a` | `73d2c948574658d4167b0710b9e2681fcfe39a642563e36de971894b5d04f90d` | `8f6f376546916a60adb6ae3bed98a725ff37493c2b53e149d5c59e260249b50c` |

Three things are part of the module besides the code: the compiler binary, the paths given to it, and the text of
string literals. `build.sh` gives relative paths only. Comments and doc comments do not reach the module.
