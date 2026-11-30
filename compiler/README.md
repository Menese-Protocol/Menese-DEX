# The release compiler

The release module (`BUILD.md`) is built with Motoko 1.4.1 plus three patches, all in this folder. The base is
upstream Motoko (`caffeinelabs/motoko`, tag `1.4.1`, commit `a33069b68b02fff41491dc283077a00761dbf047`), which is
licensed under the Apache License 2.0, Copyright 2020 DFINITY Stiftung (`LICENSE` and `NOTICE` here are its own).
The patches are under the same licence.

| Order | Patch | What it changes | Commit after it |
|---|---|---|---|
| 1 | `moc-1.4.1-root-chunks.patch` | `initialize_root_array` split into chunk functions, so a canister with more than ~20,000 static allocations installs (IC0505) | `37dfda49a58e579b311d713abb55be2b782e0d82` |
| 2 | `moc-1.4.1-timers-6440.patch` | timers keep running after a canister runs short of cycles (backport of upstream #6440) | `d930b091047e5fd3baafe3641d698af834e18dc7` |
| 3 | `moc-1.4.1-linear-leb128.patch` | the runtime decodes and encodes candid `nat`/`int` (S)LEB128 in time linear in the number's length | `8cfad8e47b549f68b06053c04e7afe0c6c4636ff` |

Each patch's message describes the change and its tests. Patch 3 touches only `rts/`.

## Rebuild

```sh
compiler/rebuild-moc.sh <workdir>                # patches 1, 2, 3
STANDALONE=1 compiler/rebuild-moc.sh <workdir>   # patch 3 alone on 1.4.1
```

It clones upstream Motoko, checks out 1.4.1, applies the patches with `git am` (fixed committer and dates, so the
commit ids above are checked), builds with `moc.nix` and checks the binary's SHA-256. Needs git and nix >= 2.18 with
`nix-command` and `flakes`, and network access for the clone, the nix substitutes and the pinned nixpkgs that
`moc.nix` takes `proot` from.

| Build | `moc` SHA-256 |
|---|---|
| patches 1, 2, 3: the release compiler | `6a2802400ccb121311c1dc7d34d066f1936cddfbb048a7d8a75789b9563212d3` |
| patch 3 alone (`STANDALONE=1`) | `592ef078f4c25d428ebf4062712f6c145a6eed28d97802b1389001ff144b127a` |

`moc.nix` builds Motoko's own flake at the patched commit. The one difference from a plain `nix build` is that the
runtime is built at the path `/build`, as in a sandboxed nix build (upstream's release builds are sandboxed). Rust
symbol hashes in the runtime depend on the build directory, so a build in another directory gives a compiler whose
canisters differ in the names of 45 runtime functions in the Wasm `name` section, with the code the same.

`SHA256SUMS` lists the patches and `moc.nix`; `rebuild-moc.sh` checks them before it builds.
