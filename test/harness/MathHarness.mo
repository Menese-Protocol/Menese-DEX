/// MathHarness.mo: test canister exposing the engine math to the gate-2 oracle runner.
/// Same row format as oracle/test/Oracle.t.sol: input rows of 32-byte big-endian words,
/// output rows of 1 status byte + 4 words. Built from the same src/math modules the exchange uses.

import Blob "mo:core/Blob";
import VarArray "mo:core/VarArray";
import Nat8 "mo:core/Nat8";
import Nat64 "mo:core/Nat64";
import Int "mo:core/Int";
import Runtime "mo:core/Runtime";
import U "../../src/math/U256";
import T "../../src/math/TickMath";
import S "../../src/math/SqrtPriceMath";
import W "../../src/math/SwapMath";
import L "../../src/math/LiquidityMath";

persistent actor MathHarness {

  let TWO64 : Nat = 18_446_744_073_709_551_616;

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

  func writeWord(o : [var Nat8], at : Nat, v : Nat) {
    var rest = v;
    var limb = 4;
    while (limb > 0) {
      limb -= 1;
      var x : Nat64 = Nat64.fromNat(rest % TWO64);
      rest /= TWO64;
      var j = 8;
      while (j > 0) { j -= 1; o[at + limb * 8 + j] := Nat8.fromNat(Nat64.toNat(x & 0xff)); x >>= 8 };
    };
  };

  func row(o : [var Nat8], r : Nat, res : ?(Nat, Nat, Nat, Nat)) {
    let off = r * 129;
    switch (res) {
      case null {};
      case (?(a, b, c, d)) {
        o[off] := 1;
        writeWord(o, off + 1, a); writeWord(o, off + 33, b); writeWord(o, off + 65, c); writeWord(o, off + 97, d);
      };
    };
  };

  func one(v : ?Nat) : ?(Nat, Nat, Nat, Nat) { switch v { case null null; case (?x) ?(x, 0, 0, 0) } };
  func oneI(v : ?Int) : ?(Nat, Nat, Nat, Nat) { switch v { case null null; case (?x) ?(U.fromI256(x), 0, 0, 0) } };
  func sgn(x : Nat) : Int = U.toSigned256(x);

  let ARITY : [Nat] = [1, 1, 3, 3, 4, 4, 3, 3, 4, 4, 5, 2];

  public query func run(fn : Nat, input : Blob) : async Blob {
    let b = Blob.toArray(input);
    let w = ARITY[fn];
    let n = b.size() / (32 * w);
    if (n * 32 * w != b.size()) Runtime.trap("bad input length");
    let o = VarArray.repeat<Nat8>(0, n * 129);
    var r = 0;
    while (r < n) {
      func a(k : Nat) : Nat = readWord(b, (r * w + k) * 32);
      let res : ?(Nat, Nat, Nat, Nat) = switch fn {
        case 0 oneI(do ? { T.getSqrtRatioAtTick(sgn(a(0)))! });
        case 1 oneI(T.getTickAtSqrtRatio(a(0)));
        case 2 one(U.mulDiv(a(0), a(1), a(2)));
        case 3 one(U.mulDivRoundingUp(a(0), a(1), a(2)));
        case 4 one(S.getAmount0Delta(a(0), a(1), a(2), a(3) != 0));
        case 5 one(S.getAmount1Delta(a(0), a(1), a(2), a(3) != 0));
        case 6 oneI(S.getAmount0DeltaSigned(a(0), a(1), sgn(a(2))));
        case 7 oneI(S.getAmount1DeltaSigned(a(0), a(1), sgn(a(2))));
        case 8 one(S.getNextSqrtPriceFromInput(a(0), a(1), a(2), a(3) != 0));
        case 9 one(S.getNextSqrtPriceFromOutput(a(0), a(1), a(2), a(3) != 0));
        case 10 {
          switch (W.computeSwapStep(a(0), a(1), a(2), sgn(a(3)), a(4))) {
            case null null;
            case (?s) ?(s.sqrtRatioNextX96, s.amountIn, s.amountOut, s.feeAmount);
          }
        };
        case 11 one(L.addDelta(a(0), sgn(a(1))));
        case _ Runtime.trap("unknown fn");
      };
      row(o, r, res);
      r += 1;
    };
    Blob.fromVarArray(o)
  };

  /// 20-byte sqrt ratio per tick, for ticks from .. from+count-1.
  public query func sweepSqrt(from : Int, count : Nat) : async Blob {
    let o = VarArray.repeat<Nat8>(0, count * 20);
    var j = 0;
    while (j < count) {
      var p = T.sqrtAt(from + j);
      var k = 20;
      while (k > 0) { k -= 1; o[j * 20 + k] := Nat8.fromNat(p % 256); p /= 256 };
      j += 1;
    };
    Blob.fromVarArray(o)
  };

  /// For each tick t: getTickAtSqrtRatio at ratio(t)-1, ratio(t), ratio(t)+1, 4 bytes each (status, int24).
  public query func sweepTick(from : Int, count : Nat) : async Blob {
    let o = VarArray.repeat<Nat8>(0, count * 12);
    var j = 0;
    while (j < count) {
      let p = T.sqrtAt(from + j);
      var q = 0;
      while (q < 3) {
        let pq : Int = p + q - 1;
        switch (T.getTickAtSqrtRatio(Int.abs(pq))) {
          case null {};
          case (?t) {
            let bits = U.mod(t, 16_777_216);
            let off = j * 12 + q * 4;
            o[off] := 1; o[off + 1] := Nat8.fromNat(bits / 65536); o[off + 2] := Nat8.fromNat((bits / 256) % 256); o[off + 3] := Nat8.fromNat(bits % 256);
          };
        };
        q += 1;
      };
      j += 1;
    };
    Blob.fromVarArray(o)
  };

  /// Property checks over a tick range, computed inside the canister (second proof for TickMath):
  /// strict monotonicity, round trip tickAt(sqrtAt(t)) == t, tickAt(sqrtAt(t) - 1) == t - 1.
  /// Returns the number of ticks that broke a property.
  public query func tickProps(from : Int, count : Nat) : async Nat {
    var bad = 0;
    var prev : Nat = 0;
    var j = 0;
    while (j < count) {
      let t = from + j;
      let p = T.sqrtAt(t);
      if (j > 0 and p <= prev) bad += 1;
      if (T.getTickAtSqrtRatio(p) != ?t and p < T.MAX_SQRT_RATIO) bad += 1;
      if (p > T.MIN_SQRT_RATIO and T.getTickAtSqrtRatio(p - 1 : Nat) != ?(t - 1)) bad += 1;
      prev := p;
      j += 1;
    };
    bad
  };
};
