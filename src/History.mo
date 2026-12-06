/// Kept price history: the swap log and the candles, as fixed-width rows in stable-memory
/// Regions. Rows are not on the heap, so they add nothing to the heap or to garbage collection, and an upgrade does
/// not copy them. The exchange and its archive canisters share this module, so a row reads the same in both.
///
/// A log is a sequence of 256-byte rows numbered from 0 (the global index). Every row belongs to one key (a pool,
/// or a pool and a candle period) and has a per-key sequence number `seq` (0, 1, 2, ... for that key); readers page
/// a key by `seq`. Each row links to the next row of its key, and a directory keeps the global index of every 64th
/// row of a key, so a page costs at most 63 + take row reads. Rows are stored in 64 KiB pages through a page table,
/// so pages whose rows moved to an archive are reused.
import Prim "mo:⛔";
import Map "mo:core/Map";
import List "mo:core/List";
import Nat "mo:core/Nat";
import Int "mo:core/Int";
import Blob "mo:core/Blob";
import Principal "mo:core/Principal";
import Array "mo:core/Array";

module {
  public let W : Nat = 256; // bytes per row
  let PAGE : Nat = 65_536;
  public let PER_PAGE : Nat = 256; // rows per page
  public let DIR : Nat = 64; // a directory entry every DIR rows of a key
  // Archives (src/HistoryArchive.mo): the cycles a new one is created with, the cycles each moved byte carries (about
  // ten years of storage at the 13-node rate of 4 T cycles per GiB per year), the rows one archive holds (64 GiB),
  // and the pages one append moves (1 MiB) and the appends one task makes.
  public let ARCHIVE_CYCLES : Nat = 2_000_000_000_000;
  public let CYCLES_PER_BYTE : Nat = 40_000;
  public let ARCHIVE_MAX_ROWS : Nat = 268_435_456;
  public let MOVE_PAGES : Nat = 16;
  public let MOVES_PER_TASK : Nat = 8;

  // Offsets shared by both row kinds.
  let O_KEY : Nat = 8;
  let O_SEQ : Nat = 16;
  let O_NEXT : Nat = 24; // global index + 1 of the key's next row; 0: none yet

  public type Chain = {
    var count : Nat; // the key's next seq
    var last : Nat; // global index of the key's last row
    var firstLocal : Nat; // seq of the key's first row held here (count when none is)
    var firstLocalAt : Nat; // its global index
    dir : Map.Map<Nat, Nat>; // seq (a multiple of DIR) -> global index, rows held here only
    archives : List.List<(Nat, Nat)>; // (archive number, first seq it holds), in order; the exchange's log only
  };
  public type Log = {
    region : Region;
    pages : Map.Map<Nat, Nat64>; // logical page -> physical page
    free : List.List<Nat64>;
    var top : Nat; // rows written
    var base : Nat; // first row held here (rows below it are in archives)
    chains : Map.Map<Nat, Chain>;
  };

  public func newLog(first : Nat) : Log {
    { region = Prim.regionNew(); pages = Map.empty(); free = List.empty(); var top = first; var base = first; chains = Map.empty() };
  };

  /// Bytes of stable memory the log holds (pages mapped, freed pages excluded).
  public func heldBytes(l : Log) : Nat { Map.size(l.pages) * PAGE };
  public func regionBytes(l : Log) : Nat { Prim.nat64ToNat(Prim.regionSize(l.region)) * PAGE };

  func at(l : Log, g : Nat) : Nat64 {
    let ?p = Map.get(l.pages, Nat.compare, g / PER_PAGE) else Prim.trap("history: row not held");
    Prim.natToNat64(Prim.nat64ToNat(p) * PAGE + (g % PER_PAGE) * W);
  };
  func mapPage(l : Log, lp : Nat) {
    if (Map.get(l.pages, Nat.compare, lp) != null) return;
    let phys = switch (List.removeLast(l.free)) {
      case (?p) p;
      case null {
        let old = Prim.regionGrow(l.region, 1);
        if (old == 0xFFFF_FFFF_FFFF_FFFF) Prim.trap("history: stable memory exhausted");
        old;
      };
    };
    Map.add(l.pages, Nat.compare, lp, phys);
  };

  // Little-endian fixed-width numbers.
  public func putU64(r : Region, o : Nat64, n : Nat) { Prim.regionStoreNat64(r, o, Prim.natToNat64(n)) };
  public func getU64(r : Region, o : Nat64) : Nat { Prim.nat64ToNat(Prim.regionLoadNat64(r, o)) };
  /// An unsigned number of `words` 64-bit words; traps if it does not fit.
  public func putUW(r : Region, o : Nat64, n : Nat, words : Nat) {
    var x = n;
    var i = 0;
    while (i < words) {
      Prim.regionStoreNat64(r, o + Prim.natToNat64(8 * i), Prim.natToNat64(x % 0x1_0000_0000_0000_0000));
      x /= 0x1_0000_0000_0000_0000;
      i += 1;
    };
    if (x != 0) Prim.trap("history: number too wide for its field");
  };
  public func getUW(r : Region, o : Nat64, words : Nat) : Nat {
    var x = 0;
    var i = words;
    while (i > 0) {
      i -= 1;
      x := x * 0x1_0000_0000_0000_0000 + Prim.nat64ToNat(Prim.regionLoadNat64(r, o + Prim.natToNat64(8 * i)));
    };
    x;
  };
  let TWO128 : Int = 0x1_0000_0000_0000_0000_0000_0000_0000_0000;
  public func putI128(r : Region, o : Nat64, v : Int) {
    if (v >= TWO128 / 2 or v < -(TWO128 / 2)) Prim.trap("history: number too wide for its field");
    putUW(r, o, Int.abs(if (v < 0) TWO128 + v else v), 2);
  };
  public func getI128(r : Region, o : Nat64) : Int {
    let u = getUW(r, o, 2);
    if (u >= Int.abs(TWO128 / 2)) u - TWO128 else u;
  };
  /// A square-root price (below 2^160): 20 bytes.
  public func putSqrt(r : Region, o : Nat64, v : Nat) {
    if (v >= 0x1_0000_0000_0000_0000_0000_0000_0000_0000_0000_0000) Prim.trap("history: sqrt price too wide");
    Prim.regionStoreNat64(r, o, Prim.natToNat64(v % 0x1_0000_0000_0000_0000));
    Prim.regionStoreNat64(r, o + 8, Prim.natToNat64((v / 0x1_0000_0000_0000_0000) % 0x1_0000_0000_0000_0000));
    Prim.regionStoreNat32(r, o + 16, Prim.natToNat32(v / 0x1_0000_0000_0000_0000_0000_0000_0000_0000));
  };
  public func getSqrt(r : Region, o : Nat64) : Nat {
    Prim.nat64ToNat(Prim.regionLoadNat64(r, o)) + Prim.nat64ToNat(Prim.regionLoadNat64(r, o + 8)) * 0x1_0000_0000_0000_0000 + Prim.nat32ToNat(Prim.regionLoadNat32(r, o + 16)) * 0x1_0000_0000_0000_0000_0000_0000_0000_0000;
  };
  public func putI32(r : Region, o : Nat64, v : Int) { Prim.regionStoreInt32(r, o, Prim.intToInt32(v)) };
  public func getI32(r : Region, o : Nat64) : Int { Prim.int32ToInt(Prim.regionLoadInt32(r, o)) };

  func chainOf(l : Log, key : Nat, seq : Nat) : Chain {
    switch (Map.get(l.chains, Nat.compare, key)) {
      case (?c) c;
      case null {
        let c : Chain = { var count = seq; var last = 0; var firstLocal = seq; var firstLocalAt = 0; dir = Map.empty(); archives = List.empty() };
        Map.add(l.chains, Nat.compare, key, c);
        c;
      };
    };
  };

  /// Write a new row for `key`: `fill` writes its own fields at the row's offset (the shared fields are written
  /// here). Returns the row's seq. `seq` is given only by an archive copying rows (it keeps the exchange's seq).
  public func append(l : Log, key : Nat, seq : ?Nat, fill : Nat64 -> ()) : Nat {
    let g = l.top;
    mapPage(l, g / PER_PAGE);
    let o = at(l, g);
    var z : Nat64 = 0;
    while (z < 256) { Prim.regionStoreNat64(l.region, o + z, 0); z += 8 }; // a reused page holds old rows
    fill(o);
    link(l, g, key, seq);
  };
  /// Make row g (already in place) the key's next row: its shared fields, the previous row's link, the directory.
  func link(l : Log, g : Nat, key : Nat, seq : ?Nat) : Nat {
    let o = at(l, g);
    let c = chainOf(l, key, switch seq { case (?s) s; case null 0 });
    let s = switch seq {
      case (?s) {
        if (s < c.count) Prim.trap("history: seq out of order");
        if (c.firstLocal == c.count) c.firstLocal := s;
        c.count := s;
        s;
      };
      case null c.count;
    };
    putU64(l.region, o + Prim.natToNat64(O_KEY), key);
    putU64(l.region, o + Prim.natToNat64(O_SEQ), s);
    putU64(l.region, o + Prim.natToNat64(O_NEXT), 0);
    if (c.firstLocal < s and c.last >= l.base) putU64(l.region, at(l, c.last) + Prim.natToNat64(O_NEXT), g + 1);
    if (c.firstLocal == s) c.firstLocalAt := g;
    if (s % DIR == 0) Map.add(c.dir, Nat.compare, s, g);
    c.last := g;
    c.count := s + 1;
    l.top += 1;
    s;
  };

  public func chain(l : Log, key : Nat) : ?Chain { Map.get(l.chains, Nat.compare, key) };

  /// Global indexes of up to `take` rows of `key` from seq `from` (held here: from >= firstLocal).
  public func walk(l : Log, c : Chain, from : Nat, take : Nat) : [Nat] {
    if (from >= c.count or take == 0 or from < c.firstLocal) return [];
    let (s0, g0) = switch (Map.reverseEntriesFrom(c.dir, Nat.compare, from).next()) {
      case (?(s1, g1)) if (s1 >= c.firstLocal) (s1, g1) else (c.firstLocal, c.firstLocalAt);
      case null (c.firstLocal, c.firstLocalAt);
    };
    var s = s0;
    var g = g0;
    func next(x : Nat) : Nat {
      let n = getU64(l.region, at(l, x) + Prim.natToNat64(O_NEXT));
      if (n == 0) Prim.trap("history: broken chain");
      n - 1 : Nat;
    };
    while (s < from) { g := next(g); s += 1 };
    let out = List.empty<Nat>();
    label w while (true) {
      List.add(out, g);
      s += 1;
      if (List.size(out) >= take or s >= c.count) break w;
      g := next(g);
    };
    List.toArray(out);
  };

  /// Offset of a held row.
  public func offset(l : Log, g : Nat) : Nat64 { at(l, g) };
  public func seqAt(l : Log, g : Nat) : Nat { getU64(l.region, at(l, g) + Prim.natToNat64(O_SEQ)) };

  /// The pages from the oldest held row: `pages` whole pages (rows base .. base + pages * PER_PAGE, all written).
  public func oldest(l : Log, pages : Nat) : (Nat, [Blob]) {
    let n = Nat.min(pages, (l.top - l.base : Nat) / PER_PAGE);
    let out = Array.tabulate<Blob>(n, func i {
      let lp = l.base / PER_PAGE + i;
      let ?p = Map.get(l.pages, Nat.compare, lp) else Prim.trap("history: page not held");
      Prim.regionLoadBlob(l.region, Prim.natToNat64(Prim.nat64ToNat(p) * PAGE), PAGE);
    });
    (l.base, out);
  };

  /// The oldest `rows` rows have been copied to an archive: drop them here. `moved(key, seq)` is told each one.
  public func release(l : Log, rows : Nat, moved : (Nat, Nat) -> ()) {
    if (rows % PER_PAGE != 0 or l.base % PER_PAGE != 0 or l.base + rows > l.top) Prim.trap("history: release not whole pages");
    var g = l.base;
    let end = l.base + rows;
    while (g < end) {
      let o = at(l, g);
      let key = getU64(l.region, o + Prim.natToNat64(O_KEY));
      let s = getU64(l.region, o + Prim.natToNat64(O_SEQ));
      let nx = getU64(l.region, o + Prim.natToNat64(O_NEXT));
      switch (Map.get(l.chains, Nat.compare, key)) {
        case (?c) {
          if (s % DIR == 0) Map.remove(c.dir, Nat.compare, s);
          c.firstLocal := s + 1;
          if (nx != 0) c.firstLocalAt := nx - 1;
        };
        case null Prim.trap("history: row without a chain");
      };
      moved(key, s);
      g += 1;
    };
    var lp = l.base / PER_PAGE;
    while (lp < end / PER_PAGE) {
      switch (Map.take(l.pages, Nat.compare, lp)) {
        case (?p) List.add(l.free, p);
        case null {};
      };
      lp += 1;
    };
    l.base := end;
  };

  /// Copy whole pages of rows into this log (an archive), keeping each row's key and seq. The rows must start at top.
  public func copyIn(l : Log, first : Nat, pages : [Blob]) {
    if (first != l.top or first % PER_PAGE != 0) Prim.trap("history: rows out of order");
    for (b in pages.values()) {
      if (b.size() != PAGE) Prim.trap("history: a page is 65536 bytes");
      mapPage(l, l.top / PER_PAGE);
      Prim.regionStoreBlob(l.region, at(l, l.top), b);
      var i = 0;
      while (i < PER_PAGE) {
        // The key and seq of the row as the exchange wrote them.
        let o = at(l, l.top);
        ignore link(l, l.top, getU64(l.region, o + Prim.natToNat64(O_KEY)), ?getU64(l.region, o + Prim.natToNat64(O_SEQ)));
        i += 1;
      };
    };
  };

  // ── The swap log ────────────────────────────────────────────────────────────────────────────────────────────
  // Row: 0 kind (1 swap step, 2 round), 1 zeroForOne, 4 tick (i32), 8 pool, 16 seq, 24 next, 32 time (ns),
  // 40 row id, 48 amount0 (i128, the pool's view: positive = the pool received), 64 amount1, 80 sqrtPriceX96 after
  // (20 bytes), 104 liquidity after, 120 in0, 136 in1 (what the step took in, fee included), 152 fee0, 168 fee1 (LP
  // fees credited), 184 reserve0, 200 reserve1 (after), 216..256 zero. No caller.
  public type Step = {
    kind : { #swap; #round };
    pool : Nat;
    row : Nat;
    time : Nat64;
    zeroForOne : Bool;
    amount0 : Int;
    amount1 : Int;
    sqrtPriceX96 : Nat;
    tick : Int;
    liquidity : Nat;
    in0 : Nat;
    in1 : Nat;
    fee0 : Nat;
    fee1 : Nat;
    reserve0 : Nat;
    reserve1 : Nat;
  };
  public type StepView = Step and { seq : Nat };

  public func putStep(l : Log, s : Step) : Nat {
    let r = l.region;
    append(l, s.pool, null, func(o : Nat64) {
      Prim.regionStoreNat8(r, o, switch (s.kind) { case (#swap) 1; case (#round) 2 });
      Prim.regionStoreNat8(r, o + 1, if (s.zeroForOne) 1 else 0);
      putI32(r, o + 4, s.tick);
      Prim.regionStoreNat64(r, o + 32, s.time);
      putU64(r, o + 40, s.row);
      putI128(r, o + 48, s.amount0);
      putI128(r, o + 64, s.amount1);
      putSqrt(r, o + 80, s.sqrtPriceX96);
      putUW(r, o + 104, s.liquidity, 2);
      putUW(r, o + 120, s.in0, 2);
      putUW(r, o + 136, s.in1, 2);
      putUW(r, o + 152, s.fee0, 2);
      putUW(r, o + 168, s.fee1, 2);
      putUW(r, o + 184, s.reserve0, 2);
      putUW(r, o + 200, s.reserve1, 2);
    });
  };
  public func getStep(l : Log, g : Nat) : StepView {
    let r = l.region;
    let o = at(l, g);
    {
      seq = getU64(r, o + 16);
      kind = if (Prim.regionLoadNat8(r, o) == 2) #round else #swap;
      pool = getU64(r, o + 8);
      row = getU64(r, o + 40);
      time = Prim.regionLoadNat64(r, o + 32);
      zeroForOne = Prim.regionLoadNat8(r, o + 1) == 1;
      amount0 = getI128(r, o + 48);
      amount1 = getI128(r, o + 64);
      sqrtPriceX96 = getSqrt(r, o + 80);
      tick = getI32(r, o + 4);
      liquidity = getUW(r, o + 104, 2);
      in0 = getUW(r, o + 120, 2);
      in1 = getUW(r, o + 136, 2);
      fee0 = getUW(r, o + 152, 2);
      fee1 = getUW(r, o + 168, 2);
      reserve0 = getUW(r, o + 184, 2);
      reserve1 = getUW(r, o + 200, 2);
    };
  };
  public func stepsFrom(l : Log, pool : Nat, from : Nat, take : Nat) : [StepView] {
    let ?c = chain(l, pool) else return [];
    Array.map<Nat, StepView>(walk(l, c, from, take), func g = getStep(l, g));
  };

  // ── Candles ─────────────────────────────────────────────────────────────────────────────────────────────────
  // Key: pool * 2 + period (0 hour, 1 day). Row: 0 period, 4 swaps (u32), 8 key, 16 seq, 24 next, 32 start (s),
  // 40 open, 64 high, 88 low, 112 close (each a sqrtPriceX96 of 20 bytes and its tick), 136 in0, 152 in1, 168 fee0,
  // 184 fee1, 200 reserve0, 216 reserve1 (at close), 232 pool, 240..256 zero. Prices are those after each step, as
  // the v3 subgraph's PoolHourData and PoolDayData: open is the price after the bucket's first step.
  public type Period = { #hour; #day };
  public type Price = { sqrtPriceX96 : Nat; tick : Int };
  public type Candle = {
    period : Period;
    pool : Nat;
    start : Nat64; // seconds
    swaps : Nat;
    open : Price;
    high : Price;
    low : Price;
    close : Price;
    in0 : Nat;
    in1 : Nat;
    fee0 : Nat;
    fee1 : Nat;
    reserve0 : Nat;
    reserve1 : Nat;
  };
  public type CandleView = Candle and { seq : ?Nat };
  public type Open = {
    var start : Nat64;
    var swaps : Nat;
    var open : Price;
    var high : Price;
    var low : Price;
    var close : Price;
    var in0 : Nat;
    var in1 : Nat;
    var fee0 : Nat;
    var fee1 : Nat;
    var reserve0 : Nat;
    var reserve1 : Nat;
  };
  public func periodSec(p : Period) : Nat64 { switch p { case (#hour) 3_600; case (#day) 86_400 } };
  public func candleKey(pool : Nat, p : Period) : Nat { pool * 2 + (switch p { case (#hour) 0; case (#day) 1 }) };

  public func putCandle(l : Log, c : Candle) : Nat {
    let r = l.region;
    append(l, candleKey(c.pool, c.period), null, func(o : Nat64) {
      Prim.regionStoreNat8(r, o, switch (c.period) { case (#hour) 0; case (#day) 1 });
      Prim.regionStoreNat32(r, o + 4, Prim.natToNat32(c.swaps));
      Prim.regionStoreNat64(r, o + 32, c.start);
      for ((at_, p) in [(40 : Nat64, c.open), (64 : Nat64, c.high), (88 : Nat64, c.low), (112 : Nat64, c.close)].values()) {
        putSqrt(r, o + at_, p.sqrtPriceX96);
        putI32(r, o + at_ + 20, p.tick);
      };
      putUW(r, o + 136, c.in0, 2);
      putUW(r, o + 152, c.in1, 2);
      putUW(r, o + 168, c.fee0, 2);
      putUW(r, o + 184, c.fee1, 2);
      putUW(r, o + 200, c.reserve0, 2);
      putUW(r, o + 216, c.reserve1, 2);
      putU64(r, o + 232, c.pool);
    });
  };
  public func getCandle(l : Log, g : Nat) : CandleView {
    let r = l.region;
    let o = at(l, g);
    func price(a : Nat64) : Price { { sqrtPriceX96 = getSqrt(r, o + a); tick = getI32(r, o + a + 20) } };
    {
      seq = ?getU64(r, o + 16);
      period = if (Prim.regionLoadNat8(r, o) == 1) #day else #hour;
      pool = getU64(r, o + 232);
      start = Prim.regionLoadNat64(r, o + 32);
      swaps = Prim.nat32ToNat(Prim.regionLoadNat32(r, o + 4));
      open = price(40);
      high = price(64);
      low = price(88);
      close = price(112);
      in0 = getUW(r, o + 136, 2);
      in1 = getUW(r, o + 152, 2);
      fee0 = getUW(r, o + 168, 2);
      fee1 = getUW(r, o + 184, 2);
      reserve0 = getUW(r, o + 200, 2);
      reserve1 = getUW(r, o + 216, 2);
    };
  };
  /// The first candle seq of `key` whose start is at or after `fromSec` (count if none).
  public func candleSeek(l : Log, key : Nat, fromSec : Nat64) : Nat {
    let ?c = chain(l, key) else return 0;
    // the last directory entry starting at or before fromSec, then a walk of at most DIR rows
    var s0 = c.firstLocal;
    label d for ((s, g) in Map.entries(c.dir)) {
      if (Prim.regionLoadNat64(l.region, at(l, g) + 32) <= fromSec) s0 := s else break d;
    };
    for (g in walk(l, c, s0, DIR + 1).values()) {
      if (Prim.regionLoadNat64(l.region, at(l, g) + 32) >= fromSec) return seqAt(l, g);
    };
    c.count;
  };

  /// A step into the open candle of its period: a new bucket writes the open one first.
  public func candleStep(l : Log, opens : Map.Map<Nat, Open>, s : Step, p : Period) {
    let key = candleKey(s.pool, p);
    let start = (s.time / 1_000_000_000) / periodSec(p) * periodSec(p);
    let px : Price = { sqrtPriceX96 = s.sqrtPriceX96; tick = s.tick };
    switch (Map.get(opens, Nat.compare, key)) {
      case (?c) {
        if (c.start == start) {
          c.swaps += 1;
          if (px.sqrtPriceX96 > c.high.sqrtPriceX96) c.high := px;
          if (px.sqrtPriceX96 < c.low.sqrtPriceX96) c.low := px;
          c.close := px;
          c.in0 += s.in0;
          c.in1 += s.in1;
          c.fee0 += s.fee0;
          c.fee1 += s.fee1;
          c.reserve0 := s.reserve0;
          c.reserve1 := s.reserve1;
          return;
        };
        ignore putCandle(l, frozen(s.pool, p, c));
      };
      case null {};
    };
    Map.add(opens, Nat.compare, key, {
      var start = start; var swaps = 1; var open = px; var high = px; var low = px; var close = px;
      var in0 = s.in0; var in1 = s.in1; var fee0 = s.fee0; var fee1 = s.fee1; var reserve0 = s.reserve0; var reserve1 = s.reserve1;
    });
  };
  public func frozen(pool : Nat, p : Period, c : Open) : Candle {
    {
      period = p; pool; start = c.start; swaps = c.swaps; open = c.open; high = c.high; low = c.low; close = c.close;
      in0 = c.in0; in1 = c.in1; fee0 = c.fee0; fee1 = c.fee1; reserve0 = c.reserve0; reserve1 = c.reserve1;
    };
  };
  /// Write open candles whose bucket has ended (at most `budget`, from `cursor`); returns the next cursor.
  public func closeDue(l : Log, opens : Map.Map<Nat, Open>, nowSec : Nat64, cursor : Nat, budget : Nat) : Nat {
    let done = List.empty<Nat>();
    var looked = 0;
    var next = 0;
    label s for ((key, c) in Map.entriesFrom(opens, Nat.compare, cursor)) {
      if (looked >= budget) { next := key; break s };
      looked += 1;
      let p : Period = if (key % 2 == 1) #day else #hour;
      if (c.start + periodSec(p) <= nowSec) {
        ignore putCandle(l, frozen(key / 2, p, c));
        List.add(done, key);
      };
    };
    for (k in List.values(done)) Map.remove(opens, Nat.compare, k);
    next;
  };

  // ── Outcomes of compacted rows ────────────────────────────────────────────────
  // One 192-byte slot per row id, written when the row is compacted: 0 tag (0 none, 1 added, 2 removed,
  // 3 collected, 4 swapped, 5 refused), 1 refusal code, 8 position, then up to five 32-byte numbers from 16; a swap's
  // two numbers, then its two tokens at 80 and 112 (a length byte and up to 29 bytes each).
  public let OUT_W : Nat = 192;
  public func outPut(r : Region, id : Nat, tag : Nat, code : Nat, position : Nat, nums : [Nat], tokens : [Principal]) {
    let o = Prim.natToNat64(id * OUT_W);
    let need = (id + 1) * OUT_W;
    let have = Prim.nat64ToNat(Prim.regionSize(r)) * PAGE;
    if (need > have) {
      let more = (need - have + PAGE - 1 : Nat) / PAGE;
      if (Prim.regionGrow(r, Prim.natToNat64(more)) == 0xFFFF_FFFF_FFFF_FFFF) Prim.trap("history: stable memory exhausted");
    };
    Prim.regionStoreNat8(r, o, Prim.natToNat8(tag));
    Prim.regionStoreNat8(r, o + 1, Prim.natToNat8(code));
    putU64(r, o + 8, position);
    var i = 0;
    for (n in nums.values()) { putUW(r, o + 16 + Prim.natToNat64(32 * i), n, 4); i += 1 };
    var j = 0;
    for (p in tokens.values()) {
      let b = Principal.toBlob(p);
      let a = o + 80 + Prim.natToNat64(32 * j);
      Prim.regionStoreNat8(r, a, Prim.natToNat8(b.size()));
      Prim.regionStoreBlob(r, a + 1, b);
      j += 1;
    };
  };
  /// (tag, code, position, the five numbers, the two tokens); null when no outcome was written for the id.
  public func outGet(r : Region, id : Nat) : ?(Nat, Nat, Nat, [Nat], [Principal]) {
    let o = Prim.natToNat64(id * OUT_W);
    if ((id + 1) * OUT_W > Prim.nat64ToNat(Prim.regionSize(r)) * PAGE) return null;
    let tag = Prim.nat8ToNat(Prim.regionLoadNat8(r, o));
    if (tag == 0) return null;
    let nums = Array.tabulate<Nat>(5, func i = getUW(r, o + 16 + Prim.natToNat64(32 * i), 4));
    let toks = if (tag != 4) [] else Array.tabulate<Principal>(2, func j {
      let a = o + 80 + Prim.natToNat64(32 * j);
      Principal.fromBlob(Prim.regionLoadBlob(r, a + 1, Prim.nat8ToNat(Prim.regionLoadNat8(r, a))));
    });
    ?(tag, Prim.nat8ToNat(Prim.regionLoadNat8(r, o + 1)), getU64(r, o + 8), nums, toks);
  };
  public func outBytes(r : Region) : Nat { Prim.nat64ToNat(Prim.regionSize(r)) * PAGE };
};
