// Test-only canister for ML-42 (docs/TESTS.md): forwards a raw candid argument to a method of another
// canister, as any canister on the IC can. Never installed outside PocketIC; not part of the exchange.
import Prim "mo:⛔";
import Error "mo:core/Error";

persistent actor Caller {
  public func forward(target : Principal, method : Text, arg : Blob) : async { #reply : Blob; #reject : Text } {
    try { #reply(await (Prim.call_raw(target, method, arg))) } catch (e) { #reject(Error.message(e)) }
  };
};
