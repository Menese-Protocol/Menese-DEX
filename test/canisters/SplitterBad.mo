/// Test splitter for B4 (docs/TESTS.md): books() answers with a token as text, a reply the exchange cannot decode as
/// [{ token : Principal }], so the exchange's forward traps after its await. Upgraded to SplitterGood.mo to fix it.
persistent actor {
  public query func books() : async [{ token : Text }] { [{ token = "not a principal" }] };
};
