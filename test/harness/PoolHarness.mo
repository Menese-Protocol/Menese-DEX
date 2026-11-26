/// PoolHarness.mo: runs op files against the engine's Pool module, same row format as
/// oracle/test/PoolOracle.t.sol (status byte + 22 words per op).

import Blob "mo:core/Blob";
import VarArray "mo:core/VarArray";
import Nat8 "mo:core/Nat8";
import Nat64 "mo:core/Nat64";
import Int "mo:core/Int";
import Map "mo:core/Map";
import Nat "mo:core/Nat";
import Runtime "mo:core/Runtime";
import U "../../src/math/U256";
import P "../../src/engine/Pool";

persistent actor PoolHarness {

  let TWO64 : Nat = 18_446_744_073_709_551_616;
  var pool : ?P.Pool = null;

  func readWord(b : [Nat8], at : Nat) : Nat {
    var n : Nat = 0;
    var limb = 0;
    while (limb < 4) {
      var x : Nat64 = 0;
      var j = 0;
      while (j < 8) { x := (x << 8) | Nat64.fromNat(Nat8.toNat(b[at + limb * 8 + j])); j += 1 };
      n := n * TWO64 + Nat64.toNat(x);
      limb += 1;
    };
    n
  };

  func put(o : [var Nat8], off : Nat, k : Nat, v : Int) {
    var rest = U.fromI256(v);
    var i = 32;
    let at = off + 1 + k * 32;
    while (i > 0) { i -= 1; o[at + i] := Nat8.fromNat(rest % 256); rest /= 256 };
  };

  func tickWords(p : P.Pool, o : [var Nat8], off : Nat, k : Nat, t : Int) {
    switch (Map.get(p.ticks, Int.compare, t)) {
      case (?i) { put(o, off, k, i.gross); put(o, off, k + 1, i.net); put(o, off, k + 2, i.out0); put(o, off, k + 3, i.out1) };
      case null {};
    };
  };

  public func runOps(ops : Blob) : async Blob {
    let b = Blob.toArray(ops);
    let n = b.size() / 224;
    let o = VarArray.repeat<Nat8>(0, n * 769);
    var r = 0;
    while (r < n) {
      func wd(k : Nat) : Nat = readWord(b, (r * 7 + k) * 32);
      let kind = wd(0); let id = wd(1);
      let lo = U.toSigned256(wd(2)); let hi = U.toSigned256(wd(3));
      let amt = wd(4); let x = wd(5); let y = wd(6);
      let off = r * 769;
      var ok = true;
      if (kind == 9) {
        switch (P.create(0, id, x, y)) { case (?p) pool := ?p; case null Runtime.trap("init") };
      } else {
        let ?p = pool else Runtime.trap("no pool");
        if (kind == 0) {
          switch (P.mint(p, id, lo, hi, amt)) { case (#ok((a0, a1))) { put(o, off, 0, a0); put(o, off, 1, a1) }; case (#err _) ok := false };
        } else if (kind == 1) {
          let res = switch (Map.get(p.positions, Nat.compare, id)) {
            case (?q) { if (q.lower == lo and q.upper == hi) P.burn(p, id, amt) else #err("range") };
            case null #err("np");
          };
          switch res { case (#ok((a0, a1))) { put(o, off, 0, a0); put(o, off, 1, a1) }; case (#err _) ok := false };
        } else if (kind == 2) {
          let res = switch (Map.get(p.positions, Nat.compare, id)) {
            case (?q) { if (q.lower == lo and q.upper == hi) P.collect(p, id, x, y) else #ok((0, 0)) };
            case null #ok((0, 0));
          };
          switch res { case (#ok((a0, a1))) { put(o, off, 0, a0); put(o, off, 1, a1) }; case (#err _) ok := false };
        } else if (kind == 3) {
          switch (P.planSwap(p, id != 0, U.toSigned256(amt), x, 1_000_000_000)) {
            case (#ok(pl)) {
              if (P.applySwap(p, pl)) { put(o, off, 0, pl.amount0); put(o, off, 1, pl.amount1) } else ok := false;
            };
            case (#err _) ok := false;
          };
        };
      };
      if (ok) o[off] := 1;
      switch pool {
        case (?p) {
          put(o, off, 2, p.sqrtPriceX96); put(o, off, 3, p.tick); put(o, off, 4, p.liquidity);
          put(o, off, 5, p.fg0); put(o, off, 6, p.fg1); put(o, off, 7, p.dao0); put(o, off, 8, p.dao1);
          switch (Map.get(p.positions, Nat.compare, id)) {
            case (?q) {
              if (q.lower == lo and q.upper == hi) {
                put(o, off, 9, q.liquidity); put(o, off, 10, q.in0); put(o, off, 11, q.in1); put(o, off, 12, q.owed0); put(o, off, 13, q.owed1);
              };
            };
            case null {};
          };
          tickWords(p, o, off, 14, lo); tickWords(p, o, off, 18, hi);
          put(o, off, 22, p.reserve0); put(o, off, 23, p.reserve1);
        };
        case null {};
      };
      r += 1;
    };
    Blob.fromVarArray(o)
  };

  /// Engine-only invariants after the run (not part of the v3 comparison).
  public query func audit() : async (Bool, Nat, Nat, Nat, Nat) {
    let ?p = pool else return (false, 0, 0, 0, 0);
    let a = P.audit(p);
    (a.ok, a.owed0 + p.dao0, p.reserve0, a.owed1 + p.dao1, p.reserve1)
  };
};
