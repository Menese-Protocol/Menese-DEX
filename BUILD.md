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
| `exchange.wasm` SHA-256 | `c2bd652d0c8a656b4433a50ec0e8dd2cedcfce673da49d46f5ec06ed5ccc9139` |
| `exchange-steady.wasm` SHA-256 | `2cdfa98b5980a89ba8a8e9d2735d194f69fd982ee664fd47ed04cefc7b1d2813` |

`exchange.wasm` carries the migration of the stored payouts to the state type with `#settled` (`src/Migration.mo`,
the line `(with migration = Migration.migrate)` in `src/Exchange.mo`). It is the module of the upgrade from a build
without `#settled`. `exchange-steady.wasm` is the same source with that line blanked (line numbers unchanged); it
upgrades from `exchange.wasm` and from itself, and is the module of every upgrade after that one.

The module hash depends on the compiler binary. The same `src/` built with other Motoko 1.4.1 compilers gives other
hashes:

| Compiler | Its SHA-256 | `exchange.wasm` SHA-256 | `exchange-steady.wasm` SHA-256 |
|---|---|---|---|
| Motoko 1.4.1 with its stock runtime | `22e7bcb86da9099a3042f926872fcde6c69ee68de5f2ee3d89e3aee199a22867` | `a823a4527539709caa56835c303219a233a3d072fd5462a027bd4e79bf52040d` | `0b40b95e446776911bbf21bf57b49135180494344d213c95d08afe422f99afee` |
| Motoko 1.4.1 with the linear-time LEB128 runtime, standalone build, which has the timer defect (the timers line's broken build, `docs/TESTS.md`) | `592ef078f4c25d428ebf4062712f6c145a6eed28d97802b1389001ff144b127a` | `3e6ff4db853b2ab3b9aa69a8f0db187748c2409c07c300c2bd74be992fcb5db0` | `803588c352070131398254466f1cea9282af3afa7740b7785e0275ce13bd79b4` |
| Motoko 1.4.1, another build from source | `9d0a1b0687611885d4cc4802519c7518408bef270f8c1b78a34f40af257bff4c` | `0f5123ca1bcfa461b26f9f049ec8d13fdc9a65032af1ffe1b9ffba7acfe50898` | `f777e5e4eacab9529cb23176c0abea32faa21f8f93df93c6d851460e162898d5` |

Three things are part of the module besides the code: the compiler binary, the paths given to it, and the text of
string literals. `build.sh` gives relative paths only. Comments and doc comments do not reach the module.
