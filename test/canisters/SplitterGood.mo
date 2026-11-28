/// Test splitter for B4 (docs/TESTS.md): books() lists the token set with setToken (none until set).
persistent actor {
  var listed : ?Principal = null;
  public func setToken(p : Principal) : async () { listed := ?p };
  public query func books() : async [{ token : Principal }] {
    switch listed { case (?p) [{ token = p }]; case null [] }
  };
};
