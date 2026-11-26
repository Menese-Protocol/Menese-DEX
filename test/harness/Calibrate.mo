/// Gate 11 calibration: the price of one instruction on the test subnet, for a module built exactly as
/// the exchange is (same compiler, flags and memory mode). `burn(n)` runs a loop of n steps and returns the
/// replica's instruction counter for the message so far. Two calls with different n differ only in that
/// loop, so their cycle difference over their instruction difference is the price, with every fixed fee
/// (message, ingress, reply) cancelled.
import Prim "mo:prim";
import Nat64 "mo:core/Nat64";

persistent actor {
  var sink : Nat64 = 0;

  public func burn(n : Nat64) : async Nat64 {
    var x : Nat64 = sink;
    var i : Nat64 = 0;
    while (i < n) { x := x *% 6364136223846793005 +% 1442695040888963407; i += 1 };
    sink := x;
    Prim.performanceCounter(0)
  };
};
