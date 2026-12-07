/// The upgrade from a build whose payout state has no `#settled` case. A payout's `state` is a
/// mutable field, and a mutable field's stored type must stay the same across an upgrade, so the new case needs this
/// explicit migration: every stored payout is copied field by field, its state case for case. No state changes and no
/// payout becomes `#settled` here. A module carrying this migration upgrades only from a build without `#settled`; the
/// build that upgrades from it leaves the migration out (docs/GOVERNANCE.md, "Upgrades with a migration").
import Map "mo:core/Map";
import L "Ledger";

module {
  public type OldLegState = { #queued; #sending; #unknown; #paid : Nat; #claim : Text; #merged : Nat; #returned };
  public type OldLeg = {
    id : Nat;
    row : Nat;
    token : Principal;
    owner : Principal;
    amount : Nat;
    var to : L.Account;
    var created : Nat64;
    var fee : Nat;
    var state : OldLegState;
    var attempts : Nat;
    var definitive : ?Text;
    why : Text;
    var doubt : Bool;
  };
  public type LegState = { #queued; #sending; #unknown; #paid : Nat; #claim : Text; #merged : Nat; #returned; #settled : Nat };
  public type Leg = {
    id : Nat;
    row : Nat;
    token : Principal;
    owner : Principal;
    amount : Nat;
    var to : L.Account;
    var created : Nat64;
    var fee : Nat;
    var state : LegState;
    var attempts : Nat;
    var definitive : ?Text;
    why : Text;
    var doubt : Bool;
  };

  public func state(s : OldLegState) : LegState {
    switch s {
      case (#queued) #queued;
      case (#sending) #sending;
      case (#unknown) #unknown;
      case (#paid b) #paid(b);
      case (#claim w) #claim(w);
      case (#merged l) #merged(l);
      case (#returned) #returned;
    };
  };

  public func leg(g : OldLeg) : Leg {
    {
      id = g.id;
      row = g.row;
      token = g.token;
      owner = g.owner;
      amount = g.amount;
      var to = g.to;
      var created = g.created;
      var fee = g.fee;
      var state = state(g.state);
      var attempts = g.attempts;
      var definitive = g.definitive;
      why = g.why;
      var doubt = g.doubt;
    };
  };

  public func migrate(old : { legs : Map.Map<Nat, OldLeg> }) : { legs : Map.Map<Nat, Leg> } {
    { legs = Map.map<Nat, OldLeg, Leg>(old.legs, func(_, g) = leg(g)) };
  };
};
