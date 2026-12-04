/// Test harness (E-05): the exchange's own block matchers (src/Ledger.mo, src/IcpBlocks.mo) as
/// they run in a canister, on blocks built here from plain fields.
import List "mo:core/List";
import Nat64 "mo:core/Nat64";
import Principal "mo:core/Principal";
import L "../../src/Ledger";
import I "../../src/IcpBlocks";

persistent actor {
  type Account = L.Account;

  func acct(a : Account) : L.Value {
    switch (a.subaccount) {
      case (?s) #Array([#Blob(Principal.toBlob(a.owner)), #Blob(s)]);
      case null #Array([#Blob(Principal.toBlob(a.owner))]);
    };
  };

  /// An ICRC-3 block: `btype` null writes the legacy form (no btype, tx.op = "xfer").
  public query func icrc(btype : ?Text, spender : ?Account, from : Account, to : Account, amt : Nat, memo : Blob, viaAllowance : Bool) : async Bool {
    let tx = List.empty<(Text, L.Value)>();
    if (btype == null) List.add(tx, ("op", #Text("xfer")));
    List.add(tx, ("amt", #Nat(amt)));
    List.add(tx, ("from", acct(from)));
    List.add(tx, ("to", acct(to)));
    List.add(tx, ("memo", #Blob(memo)));
    switch (spender) {
      case (?s) List.add(tx, ("spender", acct(s)));
      case null {};
    };
    let top = List.empty<(Text, L.Value)>();
    switch (btype) {
      case (?t) List.add(top, ("btype", #Text(t)));
      case null {};
    };
    List.add(top, ("ts", #Nat(0)));
    List.add(top, ("tx", #Map(List.toArray(tx))));
    L.blockMatches(#Map(List.toArray(top)), { from; to; amount = amt; memo; viaAllowance });
  };

  /// An ICP ledger block holding a Transfer.
  public query func icp(spender : ?Account, from : Account, to : Account, amt : Nat, memo : Blob, viaAllowance : Bool) : async Bool {
    let sp = switch (spender) {
      case (?s) ?I.accountId(s);
      case null null;
    };
    let b : I.Block = {
      parent_hash = null;
      timestamp = { timestamp_nanos = 0 };
      transaction = {
        memo = 0;
        icrc1_memo = ?memo;
        created_at_time = { timestamp_nanos = 0 };
        operation = ?#Transfer({ from = I.accountId(from); to = I.accountId(to); amount = { e8s = Nat64.fromNat(amt) }; fee = { e8s = 10_000 }; spender = sp });
      };
    };
    I.blockMatches(b, { from; to; amount = amt; memo; viaAllowance });
  };
};
