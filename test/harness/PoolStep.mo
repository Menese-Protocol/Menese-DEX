/// PoolStep.mo: runs op chunks against the engine's Pool module (src/engine/Pool.mo, the code the exchange calls),
/// keeping the pool between calls, in the row format of oracle/src/PoolOracleStep.sol: the 769-byte row of
/// PoolOracle.t.sol (status byte + 24 words), then the crossed ticks: a count word and, for every initialized tick t
/// with min(tick before, tick after) <= t <= max(...), the words t, gross, net, out0, out1. kind 4 is a quote: the
/// swap is planned and not applied. Test only (Part B step 1).

import Array "mo:core/Array";
import Blob "mo:core/Blob";
import Int "mo:core/Int";
import List "mo:core/List";
import Map "mo:core/Map";
import Nat "mo:core/Nat";
import Nat8 "mo:core/Nat8";
import Nat64 "mo:core/Nat64";
import Runtime "mo:core/Runtime";
import VarArray "mo:core/VarArray";
import U "../../src/math/U256";
import P "../../src/engine/Pool";

persistent actor PoolStep {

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

  func word(v : Int) : [Nat8] {
    let o = VarArray.repeat<Nat8>(0, 32);
    var rest = U.fromI256(v);
    var i = 32;
    while (i > 0) { i -= 1; o[i] := Nat8.fromNat(rest % 256); rest /= 256 };
    Array.fromVarArray(o)
  };

  func tickWords(p : P.Pool, o : [var Nat8], off : Nat, k : Nat, t : Int) {
    switch (Map.get(p.ticks, Int.compare, t)) {
      case (?i) { put(o, off, k, i.gross); put(o, off, k + 1, i.net); put(o, off, k + 2, i.out0); put(o, off, k + 3, i.out1) };
      case null {};
    };
  };

  func crossed(p : P.Pool, a : Int, b : Int) : [[Nat8]] {
    let lo = Int.min(a, b); let hi = Int.max(a, b);
    let out = List.empty<[Nat8]>();
    var n = 0;
    label scan for ((t, i) in Map.entriesFrom(p.ticks, Int.compare, lo)) {
      if (t > hi) break scan;
      List.add(out, word(t)); List.add(out, word(i.gross)); List.add(out, word(i.net)); List.add(out, word(i.out0)); List.add(out, word(i.out1));
      n += 1;
    };
    Array.concat([word(n)], List.toArray(out))
  };

  // stepAt: an update whose reply was lost is sent again by the driver; a chunk at the
  // last base with the same size is that repeat and gets the saved rows without running again
  var applied : Nat = 0;
  var lastBase : Nat = 0;
  var lastSize : Nat = 0;
  var lastRows : Blob = "";
  var repeated : Nat = 0;

  public func stepAt(base : Nat, ops : Blob) : async Blob {
    let n = ops.size() / 224;
    if (base == applied) {
      let rows = run(ops);
      lastBase := base; lastSize := ops.size(); lastRows := rows; applied += n;
      return rows;
    };
    if (base == lastBase and ops.size() == lastSize and applied == lastBase + n) {
      repeated += 1;
      return lastRows;
    };
    Runtime.trap("stepAt: base " # Nat.toText(base) # " out of order (applied " # Nat.toText(applied) # ")")
  };

  public query func repeats() : async Nat { repeated };

  public func stepOps(ops : Blob) : async Blob { run(ops) };

  func run(ops : Blob) : Blob {
    let b = Blob.toArray(ops);
    let n = b.size() / 224;
    let parts = List.empty<[Nat8]>();
    var r = 0;
    while (r < n) {
      func wd(k : Nat) : Nat = readWord(b, (r * 7 + k) * 32);
      let kind = wd(0); let id = wd(1);
      let lo = U.toSigned256(wd(2)); let hi = U.toSigned256(wd(3));
      let amt = wd(4); let x = wd(5); let y = wd(6);
      let o = VarArray.repeat<Nat8>(0, 769);
      let pre : ?Int = switch pool { case (?p) ?p.tick; case null null };
      var ok = true;
      if (kind == 9) {
        switch (P.create(0, id, x, y)) { case (?p) pool := ?p; case null Runtime.trap("init") };
      } else {
        let ?p = pool else Runtime.trap("no pool");
        if (kind == 0) {
          switch (P.mint(p, id, lo, hi, amt)) { case (#ok((a0, a1))) { put(o, 0, 0, a0); put(o, 0, 1, a1) }; case (#err _) ok := false };
        } else if (kind == 1) {
          let res = switch (Map.get(p.positions, Nat.compare, id)) {
            case (?q) { if (q.lower == lo and q.upper == hi) P.burn(p, id, amt) else #err("range") };
            case null #err("np");
          };
          switch res { case (#ok((a0, a1))) { put(o, 0, 0, a0); put(o, 0, 1, a1) }; case (#err _) ok := false };
        } else if (kind == 2) {
          let res = switch (Map.get(p.positions, Nat.compare, id)) {
            case (?q) { if (q.lower == lo and q.upper == hi) P.collect(p, id, x, y) else #ok((0, 0)) };
            case null #ok((0, 0));
          };
          switch res { case (#ok((a0, a1))) { put(o, 0, 0, a0); put(o, 0, 1, a1) }; case (#err _) ok := false };
        } else if (kind == 3) {
          switch (P.planSwap(p, id != 0, U.toSigned256(amt), x, 1_000_000_000)) {
            case (#ok(pl)) {
              if (P.applySwap(p, pl)) { put(o, 0, 0, pl.amount0); put(o, 0, 1, pl.amount1) } else ok := false;
            };
            case (#err _) ok := false;
          };
        } else if (kind == 4) {
          switch (P.planSwap(p, id != 0, U.toSigned256(amt), x, 1_000_000_000)) {
            case (#ok(pl)) { put(o, 0, 0, pl.amount0); put(o, 0, 1, pl.amount1) };
            case (#err _) ok := false;
          };
        };
      };
      if (ok) o[0] := 1;
      var tail : [[Nat8]] = [word(0)];
      switch pool {
        case (?p) {
          put(o, 0, 2, p.sqrtPriceX96); put(o, 0, 3, p.tick); put(o, 0, 4, p.liquidity);
          put(o, 0, 5, p.fg0); put(o, 0, 6, p.fg1); put(o, 0, 7, p.dao0); put(o, 0, 8, p.dao1);
          switch (Map.get(p.positions, Nat.compare, id)) {
            case (?q) {
              if (q.lower == lo and q.upper == hi) {
                put(o, 0, 9, q.liquidity); put(o, 0, 10, q.in0); put(o, 0, 11, q.in1); put(o, 0, 12, q.owed0); put(o, 0, 13, q.owed1);
              };
            };
            case null {};
          };
          tickWords(p, o, 0, 14, lo); tickWords(p, o, 0, 18, hi);
          put(o, 0, 22, p.reserve0); put(o, 0, 23, p.reserve1);
          switch pre { case (?t0) { if (kind != 9) tail := crossed(p, t0, p.tick) }; case null {} };
        };
        case null {};
      };
      List.add(parts, Array.fromVarArray(o));
      for (x in tail.values()) List.add(parts, x);
      r += 1;
    };
    Blob.fromArray(Array.flatten(List.toArray(parts)))
  };

  public query func audit() : async (Bool, Nat, Nat, Nat, Nat) {
    let ?p = pool else return (false, 0, 0, 0, 0);
    let a = P.audit(p);
    (a.ok, a.owed0 + p.dao0, p.reserve0, a.owed1 + p.dao1, p.reserve1)
  };
};
