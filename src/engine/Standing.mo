/// Standing.mo: the parts of standing orders that are pure data structures.
///   - Ring: a pool's price observations, (second, tick cumulative), in v3-core's Oracle form, and the average tick
///     over a window.
///   - Level: the orders that fire when an average reaches a level, sorted by that level, with the orders waiting to
///     be armed again.
///   - Trail: trailing stops grouped by their highest average since placement, each group a leftist heap.
///   - The integer price rules: ticks for a price, the tick distance of a trail, and an execution's floor.
/// Values are compared in one direction only: an order that fires when the average falls is kept with every
/// value negated (v = -tick), so every structure fires when v reaches its key from below or falls to it.

import Array "mo:core/Array";
import VarArray "mo:core/VarArray";
import Int "mo:core/Int";
import Nat "mo:core/Nat";
import Map "mo:core/Map";
import Order "mo:core/Order";
import TM "../math/TickMath";
import U "../math/U256";

module {

  // ── The observation ring ────────────────────────────────────────────────────────────

  /// Observations of one pool, oldest to newest in a circular buffer: `t` in whole seconds, `c` the tick cumulative
  /// at that second. `head` is the newest, `n` how many are held.
  public type Ring = { var t : [var Int]; var c : [var Int]; var head : Nat; var n : Nat };

  /// The window's upper bound is 3,600 s and at most one observation is written a second, so 3,601 observations
  /// always reach back one window.
  public let RING_MAX : Nat = 3_601;
  let RING_START : Nat = 16;

  public func newRing(s : Int) : Ring {
    let t = VarArray.repeat<Int>(0, RING_START);
    let c = VarArray.repeat<Int>(0, RING_START);
    t[0] := s;
    { var t; var c; var head = 0; var n = 1 };
  };

  func at(r : Ring, k : Nat) : Nat { (r.head + r.t.size() + k + 1 - r.n) % r.t.size() }; // k-th oldest

  func grow(r : Ring) {
    let cap = Nat.min(r.t.size() * 2, RING_MAX);
    let t = VarArray.repeat<Int>(0, cap);
    let c = VarArray.repeat<Int>(0, cap);
    var k = 0;
    while (k < r.n) { let i = at(r, k); t[k] := r.t[i]; c[k] := r.c[i]; k += 1 };
    r.t := t;
    r.c := c;
    r.head := r.n - 1 : Nat;
  };

  /// Written before a price change at second `s`; `held` is the tick that held since the last observation. A second
  /// change in the same second writes nothing: its tick held for no time.
  public func observe(r : Ring, s : Int, held : Int) {
    let last = r.t[r.head];
    if (s <= last) return;
    let c = r.c[r.head] + held * (s - last);
    if (r.n == r.t.size() and r.t.size() < RING_MAX) grow(r);
    let i = (r.head + 1) % r.t.size();
    r.t[i] := s;
    r.c[i] := c;
    r.head := i;
    if (r.n < r.t.size()) r.n += 1;
  };

  /// The tick cumulative at second `s`, with `now` the pool's current tick (held since the newest observation);
  /// null before the oldest observation. Between two observations the tick was constant, so the value is exact.
  public func cumAt(r : Ring, s : Int, now : Int) : ?Int {
    let last = r.t[r.head];
    if (s >= last) return ?(r.c[r.head] + now * (s - last));
    if (s < r.t[at(r, 0)]) return null;
    // The newest observation at or before s: k in [lo, hi).
    var lo = 0;
    var hi = r.n - 1 : Nat;
    while (lo + 1 < hi) { let m = (lo + hi) / 2; if (r.t[at(r, m)] <= s) lo := m else hi := m };
    let (b, a) = (at(r, lo), at(r, lo + 1));
    let tick = (r.c[a] - r.c[b]) / (r.t[a] - r.t[b]);
    ?(r.c[b] + tick * (s - r.t[b]));
  };

  /// The mean tick over the `w` seconds before second `s`, rounded toward negative infinity (v3's consult); null
  /// while the ring does not reach back w.
  public func average(r : Ring, s : Int, w : Nat, now : Int) : ?Int {
    let ?a = cumAt(r, s, now) else return null;
    let ?b = cumAt(r, s - w, now) else return null;
    let d = a - b;
    let q = d / w;
    ?(if (d < 0 and d % w != 0) q - 1 else q);
  };

  public func ringSize(r : Ring) : Nat { r.n };
  /// The observations, oldest first.
  public func ringView(r : Ring) : [(Int, Int)] {
    Array.tabulate<(Int, Int)>(r.n, func(k) { let i = at(r, k); (r.t[i], r.c[i]) });
  };

  // ── Keys ────────────────────────────────────────────────────────────────────────────

  public type Key = (Int, Nat); // (value, order id or group id)
  public func keyCompare(a : Key, b : Key) : Order.Order {
    switch (Int.compare(a.0, b.0)) {
      case (#equal) Nat.compare(a.1, b.1);
      case o o;
    };
  };

  // ── Level orders ────────────────────────────────────────────────────────────────────

  /// Orders that fire when v ≥ key (`fire`), and orders that missed their floor and are armed again once v < key
  /// (`rearm`).
  public type Level = { fire : Map.Map<Key, ()>; rearm : Map.Map<Key, ()> };
  public func newLevel() : Level { { fire = Map.empty<Key, ()>(); rearm = Map.empty<Key, ()>() } };

  /// The orders whose rearm key lies above v go back to `fire`; then the orders whose key is at or below v leave
  /// `fire` and are returned, smallest key first, with the number moved back. Work: one step per order moved.
  public func levelCheck(l : Level, v : Int) : ([Nat], Nat) {
    var moved = 0;
    label re loop {
      switch (Map.maxEntry(l.rearm)) {
        case (?(k, _)) {
          if (k.0 > v) { Map.remove(l.rearm, keyCompare, k); Map.add(l.fire, keyCompare, k, ()); moved += 1 } else break re;
        };
        case null break re;
      };
    };
    let acc = ListBuf();
    label f loop {
      switch (Map.minEntry(l.fire)) {
        case (?(k, _)) { if (k.0 <= v) { Map.remove(l.fire, keyCompare, k); acc.add(k.1) } else break f };
        case null break f;
      };
    };
    (acc.toArray(), moved);
  };

  /// A small growable buffer (append, then read once).
  class ListBuf() {
    var a : [var Nat] = [var];
    var n = 0;
    public func add(x : Nat) {
      if (n == a.size()) {
        let b = VarArray.repeat<Nat>(0, Nat.max(8, a.size() * 2));
        var i = 0;
        while (i < n) { b[i] := a[i]; i += 1 };
        a := b;
      };
      a[n] := x;
      n += 1;
    };
    public func toArray() : [Nat] { Array.tabulate<Nat>(n, func(i) { a[i] }) };
  };

  // ── Leftist heaps ───────────────────────────────────────────────────────────────────

  /// A leftist heap of (distance, order id), smallest first (Okasaki 1998, §3.1): merge, insert and taking the
  /// smallest are O(log n) in the worst case.
  public type Heap = { #leaf; #node : (Nat, Int, Nat, Heap, Heap) };

  func rank(h : Heap) : Nat { switch h {
    case (#leaf) 0;
    case (#node(r, _, _, _, _)) r;
  } };
  func make(d : Int, id : Nat, a : Heap, b : Heap) : Heap {
    if (rank(a) >= rank(b)) #node(rank(b) + 1, d, id, a, b) else #node(rank(a) + 1, d, id, b, a);
  };
  public func merge(x : Heap, y : Heap) : Heap {
    switch (x, y) {
      case (#leaf, _) y;
      case (_, #leaf) x;
      case (#node(_, d1, i1, l1, r1), #node(_, d2, i2, l2, r2)) {
        if (keyCompare((d1, i1), (d2, i2)) != #greater) make(d1, i1, l1, merge(r1, y)) else make(d2, i2, l2, merge(x, r2));
      };
    };
  };
  public func push(h : Heap, d : Int, id : Nat) : Heap { merge(h, #node(1, d, id, #leaf, #leaf)) };
  public func top(h : Heap) : ?(Int, Nat) { switch h {
    case (#leaf) null;
    case (#node(_, d, id, _, _)) ?(d, id);
  } };
  public func pop(h : Heap) : Heap { switch h {
    case (#leaf) #leaf;
    case (#node(_, _, _, l, r)) merge(l, r);
  } };

  // ── Trailing groups ─────────────────────────────────────────────────────────────────

  /// A group: the orders whose highest value since they joined is `h`, in a heap by trail distance. Its fire key is
  /// h less the smallest distance in its heap.
  public type Group = { h : Int; var heap : Heap; var key : Int };
  /// The groups by h, one group for each h, and their fire keys (key, h): a group fires while its key is at least v.
  public type Trail = { groups : Map.Map<Int, Group>; keys : Map.Map<(Int, Int), ()> };
  public func newTrail() : Trail { { groups = Map.empty<Int, Group>(); keys = Map.empty<(Int, Int), ()>() } };

  func tkCompare(a : (Int, Int), b : (Int, Int)) : Order.Order {
    switch (Int.compare(a.0, b.0)) {
      case (#equal) Int.compare(a.1, b.1);
      case o o;
    };
  };

  func rekey(t : Trail, g : Group) {
    Map.remove(t.keys, tkCompare, (g.key, g.h));
    switch (top(g.heap)) {
      case (?(d, _)) { g.key := g.h - d; Map.add(t.keys, tkCompare, (g.key, g.h), ()) };
      case null Map.remove(t.groups, Int.compare, g.h);
    };
  };

  /// A value v read at a check: every group with h ≤ v is popped, and their heaps are merged into the one group at
  /// h = v. Returns the groups popped (m). No order is re-indexed one by one.
  public func raise(t : Trail, v : Int) : Nat {
    var merged : Heap = #leaf;
    var m = 0;
    label p loop {
      switch (Map.minEntry(t.groups)) {
        case (?(h, g)) {
          if (h <= v) {
            Map.remove(t.keys, tkCompare, (g.key, h));
            Map.remove(t.groups, Int.compare, h);
            merged := merge(merged, g.heap);
            m += 1;
          } else break p;
        };
        case null break p;
      };
    };
    joinHeap(t, v, merged);
    m;
  };

  /// A heap of orders joins at value v, as one merge: into the group at h = v when there is one, else as a new group.
  /// The other groups are not touched, so an order's arming reads the value for that order alone.
  public func joinHeap(t : Trail, v : Int, hp : Heap) {
    if (top(hp) == null) return;
    switch (Map.get(t.groups, Int.compare, v)) {
      case (?g) { g.heap := merge(g.heap, hp); rekey(t, g) };
      case null {
        let g : Group = { h = v; var heap = hp; var key = v };
        Map.add(t.groups, Int.compare, v, g);
        rekey(t, g);
      };
    };
  };

  /// An order with trail distance d joins at value v.
  public func join(t : Trail, v : Int, d : Int, id : Nat) { joinHeap(t, v, push(#leaf, d, id)) };

  /// The orders that fire at value v: in each group whose key ≥ v, those with h - d ≥ v. `live` drops a cancelled
  /// order when it reaches the top of its heap (each such order once). Returns (order id, h of its group).
  public func fire(t : Trail, v : Int, live : Nat -> Bool) : [(Nat, Int)] {
    let ids = ListBuf();
    let hs = Map.empty<Nat, Int>();
    label g loop {
      switch (Map.maxEntry(t.keys)) {
        case (?(k, _)) {
          if (k.0 < v) break g;
          let ?grp = Map.get(t.groups, Int.compare, k.1) else { Map.remove(t.keys, tkCompare, k); continue g };
          label o loop {
            switch (top(grp.heap)) {
              case (?(d, id)) {
                if (not live(id)) { grp.heap := pop(grp.heap) } else if (grp.h - d >= v) {
                  grp.heap := pop(grp.heap);
                  ids.add(id);
                  Map.add(hs, Nat.compare, id, grp.h);
                } else break o;
              };
              case null break o;
            };
          };
          rekey(t, grp);
        };
        case null break g;
      };
    };
    Array.map<Nat, (Nat, Int)>(ids.toArray(), func(id) { (id, switch (Map.get(hs, Nat.compare, id)) {
      case (?h) h;
      case null 0;
    }) });
  };

  public func groupCount(t : Trail) : Nat { Map.size(t.groups) };
  public func heapIds(h : Heap) : [Nat] {
    switch h {
      case (#leaf) [];
      case (#node(_, _, id, l, r)) Array.concat<Nat>([id], Array.concat<Nat>(heapIds(l), heapIds(r)));
    };
  };
  /// The groups, lowest h first: (h, orders in it).
  public func trailView(t : Trail) : [(Int, [Nat])] {
    Array.map<Group, (Int, [Nat])>(Array.fromIter<Group>(Map.values(t.groups)), func(g) { (g.h, Array.sort<Nat>(heapIds(g.heap), Nat.compare)) });
  };

  // ── Prices on the tick grid ────────────────────────────────────────────────────────

  /// The largest tick whose sqrt price is at most p, and the smallest whose sqrt price is at least p.
  public func tickDown(p : Nat) : ?Int { TM.getTickAtSqrtRatio(p) };
  public func tickUp(p : Nat) : ?Int {
    let ?t = TM.getTickAtSqrtRatio(p) else return null;
    if (TM.sqrtAt(t) == p) ?t else ?(t + 1);
  };

  func isqrt(x : Nat) : Nat {
    if (x < 2) return x;
    var a = x;
    var b = (a + 1) / 2;
    while (b < a) { a := b; b := (a + x / a) / 2 };
    a;
  };

  /// The ticks a price must fall for a fall of `bps` basis points: the smallest d with price(-d) ≤ 1 - bps / 10^4.
  public func trailTicks(bps : Nat) : Int {
    let s = isqrt(((10_000 - bps : Nat) * U.Q96 * U.Q96) / 10_000);
    switch (TM.getTickAtSqrtRatio(s)) {
      case (?t) -t;
      case null 0;
    };
  };

  /// The least output for `amountIn` at the price of tick `t`, less `bps` basis points: selling token0
  /// (zeroForOne) gets token1 at price sqrt^2 / 2^192, selling token1 gets token0 at its inverse. Rounded down.
  public func floorAt(amountIn : Nat, zeroForOne : Bool, t : Int, bps : Nat) : Nat {
    let s = TM.sqrtAt(t);
    if (zeroForOne) (amountIn * s * s * (10_000 - bps : Nat)) / (U.Q96 * U.Q96 * 10_000) else (amountIn * U.Q96 * U.Q96 * (10_000 - bps : Nat)) / (s * s * 10_000);
  };

  /// The same at an exact sqrt price (a limit order's own price).
  public func floorAtPrice(amountIn : Nat, zeroForOne : Bool, s : Nat) : Nat {
    if (zeroForOne) (amountIn * s * s) / (U.Q96 * U.Q96) else (amountIn * U.Q96 * U.Q96) / (s * s);
  };
};
