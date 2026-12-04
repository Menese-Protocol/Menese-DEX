/// Ledger.mo: ICRC-1/2/3 types and the checks the exchange runs on every ledger reply.
///
/// A reply is never trusted on its own: an Ok (or a Duplicate) is checked against the block the
/// ledger itself recorded (ICRC-3), matched on kind, accounts, amount and memo. Memos are unique per
/// transfer (made from the journal row), so a block can be found again after the dedupe window.

import Blob "mo:core/Blob";
import Nat8 "mo:core/Nat8";
import Nat64 "mo:core/Nat64";
import Array "mo:core/Array";
import Principal "mo:core/Principal";

module {

  public type Account = { owner : Principal; subaccount : ?Blob };
  public type TransferArgs = {
    from_subaccount : ?Blob;
    to : Account;
    amount : Nat;
    fee : ?Nat;
    memo : ?Blob;
    created_at_time : ?Nat64;
  };
  public type TransferError = {
    #BadFee : { expected_fee : Nat };
    #BadBurn : { min_burn_amount : Nat };
    #InsufficientFunds : { balance : Nat };
    #TooOld;
    #CreatedInFuture : { ledger_time : Nat64 };
    #Duplicate : { duplicate_of : Nat };
    #TemporarilyUnavailable;
    #GenericError : { error_code : Nat; message : Text };
  };
  public type TransferFromArgs = {
    spender_subaccount : ?Blob;
    from : Account;
    to : Account;
    amount : Nat;
    fee : ?Nat;
    memo : ?Blob;
    created_at_time : ?Nat64;
  };
  public type TransferFromError = {
    #BadFee : { expected_fee : Nat };
    #BadBurn : { min_burn_amount : Nat };
    #InsufficientFunds : { balance : Nat };
    #InsufficientAllowance : { allowance : Nat };
    #TooOld;
    #CreatedInFuture : { ledger_time : Nat64 };
    #Duplicate : { duplicate_of : Nat };
    #TemporarilyUnavailable;
    #GenericError : { error_code : Nat; message : Text };
  };
  public type Value = { #Blob : Blob; #Text : Text; #Nat : Nat; #Int : Int; #Array : [Value]; #Map : [(Text, Value)] };
  public type GetBlocksArgs = [{ start : Nat; length : Nat }];
  public type GetBlocksResult = {
    log_length : Nat;
    blocks : [{ id : Nat; block : Value }];
    archived_blocks : ?[Archived]; // optional: a ledger that leaves it out still decodes (ICRC-ME a38c072)
  };

  public type Archived = { args : GetBlocksArgs; callback : shared query GetBlocksArgs -> async GetBlocksResult };
  public func archived(r : GetBlocksResult) : [Archived] { switch (r.archived_blocks) {
    case (?a) a;
    case null [];
  } };

  public type Icrc = actor {
    icrc1_transfer : shared TransferArgs -> async { #Ok : Nat; #Err : TransferError };
    icrc2_transfer_from : shared TransferFromArgs -> async { #Ok : Nat; #Err : TransferFromError };
    icrc1_balance_of : shared query Account -> async Nat;
    icrc2_allowance : shared query { account : Account; spender : Account } -> async {
      allowance : Nat;
      expires_at : ?Nat64;
    };
    icrc1_fee : shared query () -> async Nat;
    icrc1_decimals : shared query () -> async Nat8;
    icrc1_symbol : shared query () -> async Text;
    icrc3_get_blocks : shared query GetBlocksArgs -> async GetBlocksResult;
  };

  public func actorOf(ledger : Principal) : Icrc { actor (Principal.toText(ledger)) };

  func subOf(s : ?Blob) : [Nat8] {
    switch s {
      case null Array.repeat<Nat8>(0, 32);
      case (?b) { if (b.size() == 0) Array.repeat<Nat8>(0, 32) else Blob.toArray(b) };
    };
  };

  public func sameAccount(a : Account, b : Account) : Bool {
    a.owner == b.owner and subOf(a.subaccount) == subOf(b.subaccount)
  };

  func field(m : [(Text, Value)], k : Text) : ?Value {
    for ((n, v) in m.values()) { if (n == k) return ?v };
    null;
  };

  /// An ICRC-3 account: [owner] or [owner, subaccount]; also read as a map {owner, subaccount}, the form
  /// ICRC-ME a38c072 writes. Either way the match against the expected account stays exact.
  func accountOf(v : ?Value) : ?Account {
    switch v {
      case (?#Map(m)) {
        let owner = switch (field(m, "owner")) {
          case (?#Blob(b)) Principal.fromBlob(b);
          case _ return null;
        };
        let sub = switch (field(m, "subaccount")) {
          case (?#Blob(b)) ?b;
          case null null;
          case _ return null;
        };
        for ((k, _) in m.values()) { if (k != "owner" and k != "subaccount") return null };
        ?{ owner; subaccount = sub };
      };
      case (?#Array(xs)) {
        if (xs.size() == 0) return null;
        let owner = switch (xs[0]) {
          case (#Blob(b)) Principal.fromBlob(b);
          case _ return null;
        };
        let sub = if (xs.size() > 1) { switch (xs[1]) {
          case (#Blob(b)) ?b;
          case _ return null;
        } } else null;
        ?{ owner; subaccount = sub };
      };
      case _ null;
    };
  };

  public type Expect = { from : Account; to : Account; amount : Nat; memo : Blob; viaAllowance : Bool };

  /// True when the ICRC-3 block is exactly the requested transfer. A pull is an icrc2_transfer_from made with the
  /// exchange's allowance, so its block must name the exchange as the spender: a plain transfer that happens to carry
  /// the pull's memo and amount is not the pull. A pull's `to` is the exchange's account, which is that spender.
  public func blockMatches(b : Value, e : Expect) : Bool {
    let #Map(top) = b else return false;
    let ?#Map(tx) = field(top, "tx") else return false;
    let kindOk = switch (field(top, "btype"), field(tx, "op")) {
      case (?#Text(t), _) { if (e.viaAllowance) t == "2xfer" else t == "1xfer" };
      case (null, ?#Text(op)) op == "xfer";
      case _ false;
    };
    if (not kindOk) return false;
    if (e.viaAllowance) {
      let ?spender = accountOf(field(tx, "spender")) else return false;
      if (not sameAccount(spender, e.to)) return false;
    };
    let ?#Nat(amt) = field(tx, "amt") else return false;
    let ?#Blob(memo) = field(tx, "memo") else return false;
    let ?from = accountOf(field(tx, "from")) else return false;
    let ?to = accountOf(field(tx, "to")) else return false;
    amt == e.amount and memo == e.memo and sameAccount(from, e.from) and sameAccount(to, e.to);
  };

  public func blockTs(b : Value) : ?Nat {
    let #Map(top) = b else return null;
    switch (field(top, "ts")) {
      case (?#Nat(t)) ?t;
      case _ null;
    };
  };

  public func blockMemo(b : Value) : ?Blob {
    let #Map(top) = b else return null;
    let ?#Map(tx) = field(top, "tx") else return null;
    switch (field(tx, "memo")) {
      case (?#Blob(m)) ?m;
      case _ null;
    };
  };

  /// Memo for journal transfer `id` of kind `k` (0x50 'P' = pull, 0x4C 'L' = payout): "MX" + k + 8-byte id.
  public func memo(k : Nat8, id : Nat) : Blob {
    let out = Array.tabulate<Nat8>(
      11,
      func(i) {
        if (i == 0) 0x4D else if (i == 1) 0x58 else if (i == 2) k else Nat8.fromNat((id / (256 ** (10 - i : Nat))) % 256);
      },
    );
    Blob.fromArray(out);
  };

  public func ns64(t : Int) : Nat64 { Nat64.fromIntWrap(t) };
};
