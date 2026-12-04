// Test-only canister: forwards a raw candid argument to a method of another canister with
// cycles attached, as any canister on the IC can, and reports the cycles refunded. Never installed outside PocketIC.
import Prim "mo:⛔";
import Error "mo:core/Error";
import Cycles "mo:core/Cycles";

persistent actor PayCaller {
  public func forwardWith(target : Principal, method : Text, arg : Blob, cycles : Nat) : async { #reply : (Blob, Nat); #reject : (Text, Nat) } {
    try {
      let r = await (with cycles) Prim.call_raw(target, method, arg);
      #reply(r, Cycles.refunded());
    } catch (e) { #reject(Error.message(e), Cycles.refunded()) };
  };
};
