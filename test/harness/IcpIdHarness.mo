/// Test harness for A2-1 (docs/TESTS.md): the exchange's own account-identifier code (src/IcpBlocks.mo), as
/// it runs inside a canister.
import Array "mo:core/Array";
import I "../../src/IcpBlocks";

persistent actor {
  public query func ids(accts : [{ owner : Principal; subaccount : ?Blob }]) : async [Blob] { Array.map(accts, I.accountId) };
  public query func table() : async [Nat32] { I.CRC_TABLE };
};
