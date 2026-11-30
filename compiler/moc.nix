# Reproducible moc build from a motoko checkout, with the RTS built at the SAME build path the
# official (sandboxed GitHub CI) release used: the build top is /build, the RTS sources /build/rts.
#
#   nix build --impure -f moc.nix --argstr src <motoko checkout> --argstr rev <commit> moc
#
# Why: rustc's legacy symbol hashes (`…::h<16 hex>`) in the RTS depend on cargo's -C metadata, which
# for path crates depends on the absolute build directory. In a nix sandbox that is /build; on a host
# where nix cannot sandbox (no user namespaces) nix 2.35 builds in /nix/var/nix/builds/nix-<pid>-<n>,
# which renames 45 RTS functions in the Wasm `name` section of every canister moc compiles (code and
# every other section identical). Here the RTS builder runs nix's genericBuild under proot (ptrace path
# binding, no privileges) with its own build top bound at /build, which is what the sandbox does.
# Nothing else about the derivations changes, and proot is not referenced by any output.
{ src, rev }:
let
  flake = builtins.getFlake ("git+file://" + src + "?rev=" + rev);
  system = builtins.currentSystem;
  pkgs = flake.packages.${system};
  # proot >= 5.5 is needed: 5.4.0 (motoko's nixos-25.05) does not translate the fchmodat2 syscall that
  # coreutils 9.7 `cp --preserve=mode` uses, and the RTS build's `unpackFile` fails with ENOENT.
  prootPkgs = import (builtins.fetchTarball {
    url = "https://releases.nixos.org/nixpkgs/nixpkgs-26.11pre1122334.e21fec321d73/nixexprs.tar.zst";
    sha256 = "sha256-i4bQ1+DYOg+08KQNJDtmhTlFnn1DYUMKGzVOfBt23mQ=";
  }) { inherit system; };
  bash = flake.inputs.nixpkgs.legacyPackages.${system}.bash;
  atBuild = drv: drv.overrideAttrs (old: {
    args = [ "-c" ''
      top="$NIX_BUILD_TOP"
      export NIX_BUILD_TOP=/build TMPDIR=/build TMP=/build TEMP=/build TEMPDIR=/build
      exec ${prootPkgs.proot}/bin/proot -b "$top:/build" -w /build ${bash}/bin/bash -e -c 'source "$stdenv/setup"; genericBuild'
    '' ];
  });
  rts = atBuild pkgs.rts;
  moc = pkgs.release.moc.overrideAttrs (old: {
    buildPhase = builtins.replaceStrings [ "${pkgs.rts}" ] [ "${rts}" ] old.buildPhase;
  });
in { inherit rts moc; }
