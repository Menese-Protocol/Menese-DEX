# Tests and gates

Every check below has a fixed pass line and, where the line can be broken, a deliberately broken version of the
exchange that must fail it. A broken version is either a **plant** (a script under `test/plants/` that patches one
rule in a copy of `src/`, never applied to `src/` itself) or the `src/` of an earlier commit of this repository that
lacks the rule.

Most checks have two independent proofs. **Proof 1** reads the exchange's own replies and views. **Proof 2** reads
something the exchange does not control: the ledgers' block logs (`test/py/blockcheck.py`), Uniswap v3-core's own
Solidity, or a second implementation written from the rules, not from the exchange's code.

Results on this commit are in `VERIFICATION.md`. How to run each suite is at the end of this file.

## Contents

- [The gates](#the-gates): 1 reserves, 2 maths, 3 rounding, 4 plan and apply, 5 tick cap, 6 batch rounds, 7 launches,
  8 failure injection, 9 upgrade, 10 exit, 11 load, G governance
- [Lessons tests](#lessons-tests) (ML)
- [Feature lines](#feature-lines): round rounding; large orders, band and carry (1, 1c); the opening round (2);
  Pools-page reads (3); the refused-pull drain (4); the trapped continuation (5); entry bounds (8); timers; journal
  retention; launch module pieces; the block search (S); paged lists (D); isolated clears (A1); the ICP ledger (A2);
  cancels, governance doors, the launch fee floor, fee forwarding, returned money (B1 to B5); cancel exits and arrival order;
  carried output paid once (CO); standing orders (SO); launch modules on the list (LM); ledger gates (G1 to G4, F-1,
  F-2); bounded state reads (SJ); the engine against v3-core at scale (Part B); exits under every
  state; owner locks; launcher shares; settling doubt; replies, refusal codes and exactly-once
  keys; kept price history; route search bounds; the ingress inspect and the standing fee; listing by a launcher;
  reservations; adding to a position; position transfers; per-owner position caps; ledger modules in use; new ledger
  releases; the notice before an upgrade; the cycles reserve; timers set by work; the large-order default
- [Formal checks](#formal-checks): SMT (M1 to M9), TLA+, trace validation (TV)
- [Running](#running)

---

## The gates

All gates run on PocketIC. The second implementations named below share no code with the exchange.

### Gate 1: reserves (`test/py/gate1.py`)

One PocketIC with 12 listed tokens (9 honest ledgers, 2 hostile ones lying on 20% of their calls in every gate 8
mode, 1 that refuses every transfer), 50 pools at all three fee levels with full-range and chosen-range positions,
and 10 launches, each with its own ICRC-ME ledger, 4 of them run to graduation. 1,000,000 seeded random operations:
swaps over 1 to 3 pools (dust to larger than the pool, including large orders that join rounds), adds, removes, fee
collections, launch buys and sells, cancels, claims, and refused requests. Time moves forward between operations.

- Proof 1 (after every operation): for every token, the exchange's ledger balance equals reserves + escrow + owed;
  `audits` holds for every pool; no reply is a trap.
- Proof 2 (every 10,000 operations and at the end): per pool, the amounts of all its positions at the current price
  computed by `test/py/v3ref.py`, plus uncollected fees plus the DAO part, never exceed the pool's reserves; per
  launch, the real quote reserve recomputed by `test/py/curveref.py` equals the exchange's and is never negative;
  `blockcheck.py` over every ledger gives 0 findings, and the balance rebuilt from blocks equals the ledger balance
  and the books.
- Method: "after every operation" means once its reply has come and no ledger call of the exchange is in flight, with
  time held. Before each proof 2, the lying ledgers stop lying and time moves on until nothing is open. At a quiet
  point the ledger balance is the books less the payouts applied but still owed plus the pulls applied but not yet
  credited, each matched by its memo in the ledger's own block log.
- **Pass:** 0 findings in both proofs over all 1,000,000 operations (50 seeded parts of 20,000 on the same state).
- Broken version: none is defined for this gate.

### Gate 2: maths against v3-core (`test/py/gate2.py`)

Source of truth: Uniswap v3-core at the commit in `oracle/V3_CORE_COMMIT`, compiled with solc 0.7.6 and run in
Foundry. Twelve functions: `getSqrtRatioAtTick`, `getTickAtSqrtRatio`, `mulDiv`, `mulDivRoundingUp`,
`getAmount0Delta` and `getAmount1Delta` in both rounding modes, the two signed `getAmount*Delta`,
`getNextSqrtPriceFromInput`, `getNextSqrtPriceFromOutput`, `computeSwapStep`, `addDelta`. 100,000 seeded vectors and
20,000 tick-edge vectors per function, every tick from −887,272 to 887,272 for `getSqrtRatioAtTick`, and
`getTickAtSqrtRatio` at ratio(t) − 1, ratio(t) and ratio(t) + 1 for every tick.

- Proof 1: the canister's output bytes (`test/harness/MathHarness.mo`; status byte and four 256-bit words per row,
  reverts included) equal the Solidity output bytes on every row and every tick.
- Proof 2: an independent Python implementation (`test/py/v3ref.py`, EVM word emulation) equals the Solidity bytes on
  every row; inside the canister, over every tick, the ratio is strictly increasing, tickAt(ratio(t)) = t and
  tickAt(ratio(t) − 1) = t − 1.
- Not vacuous: each function returns a value on at least 30% of its rows.
- **Pass:** 0 mismatches and 0 failures.
- Broken version: the SMT plants (`proofs/smt/vectors.py`) show that a one-unit rounding change differs from the
  reference on hundreds of vectors; gate 2 compares every byte.
- `increaseLiquidity` against v3-core: `test/py/a58_increase.py` line 1 runs a pool with two positions, swaps and
  increases on the exchange and the same operations on v3-core's `UniswapV3Pool` (one holder per position), and
  compares after every operation the price, tick, liquidity, fee growth and DAO part, and at each increase the amounts
  used, the position's liquidity and its fees owed. `A58_INC_RANDOM=<n>` adds n operations from a fixed seed
  (`A58_INC_SEED`, default 20261211): swaps either way and increases of either position. **Pass:** 0 differences.

### Gate 3: rounding (`test/py/gate3.py`)

Three pools, one per fee level (spacings 10, 60, 200), each opened at a seeded price with full-range liquidity and
seeded ranges.

1. 10,000 add-then-remove pairs, with ranges ending at, one spacing inside or one spacing outside an initialized
   tick, and amounts from 10^4 to 10^29 units: the person never gets back more than was taken, in either token, to
   the unit.
2. 10,000 split-against-whole tests: the exchange's `quote` for one swap, then that swap made as 2 to 10 parts with
   the same total input, all instant and under the tick cap: the parts never get more output than the quote for the
   whole.
3. After every step, `audits` holds for every pool and the books equal the ledger balances.

- Proof 1: the exchange's replies, payouts and queries.
- Proof 2: every operation replayed in order on v3-core's unmodified `UniswapV3Pool` through Foundry
  (`oracle/test/PoolOracle.t.sol`), with the DAO part as v3's protocol fee 1/`daoFeeDen`, read from the exchange (the
  module's built-in default, 5).
  v3-core gives the same amounts to the unit and accepts every removal's collect.
- **Pass:** 0 findings in both proofs.
- Broken version: none is defined for this gate.

### Gate 4: plan and apply (`test/py/regress.py`, `test/py/diff4.py`)

Proof 1, regression tests (`regress.py`):

- R1: a request whose payment never arrives changes no state, and no other position can profit from it.
- R2: a price limit is checked again at commit, in both directions; a request refused there costs the person only
  ledger fees.
- R3: after a swap crosses one initialized tick, the pool's liquidity equals the remaining positions' liquidity
  exactly.
- R4: a swap larger than the pool joins its pool's round; each round fills it to the band and carries the rest
  once its deadline passes, or once a round can fill none of it (the fill
  misses its floor), the rest comes back whole; its total output is at most the pool's reserve; no work is left open
  after; the call and each clear cost < 2 B cycles, and the 100 rounds after it < 0.1 B cycles.
  - Which cause it was is checked: a return before the deadline is accepted only when the second implementation, on
    the snapshot taken before that clear, removes the order or fills it below max(minShare, 1); a return after the
    deadline must come at the first clear past it.
  - (a) one position over ticks −600 to 600, where the floor is missed first; (b) one full-range position, where the
    deadline comes first and no return may come before it.
- R5: a refunded swap gives no position any fees.
- R6: in a pool with no liquidity, a swap in either direction is refused with the state hash and price unchanged.
- R7: a payout whose block the ledger stops returning is never sent a second time, across a full dedupe window with
  the sweeper running; once the blocks return, the leg is paid with that same block.
- R8 and R9: a ledger that applies a transfer, answers "insufficient funds", and then refuses every repeat with a
  generic error: the payout (R8) or pull (R9) has exactly one block, and ends paid or credited at it.
- R10: a fee collection takes a token's earned fees only when they are above its ledger fee; what is left stays in
  the position to the unit.

R1, R2, R3 and R5 run with the large-order line at its upper bound, set through the settings path, so the swaps they
test stay instant.

Proof 2, random differential (`diff4.py`): 20 seeded histories of 60 paid operations, each run twice, plain and with
a refused or unpaid request injected after every operation (no funds, no approval, a minimum above the pool's whole
output reserve, price limit passed, deadline passed while the payment is held, bad route). After every injected
request the state hash equals the hash before it; the final state hashes of the two runs are equal; the books equal
the ledger balances after every operation. With carry, both runs of a history take the same steps on one clock
(`DIFF4_ONE_CLOCK=1 DIFF4_LOCKSTEP=1`) and are compared at a sync point before each operation.

- **Pass:** 0 differences, and every regression test passes (`regress.py`: 14 of 14).
- Broken versions: `test/plants/r4_early_return.py` (a carried order's rest comes back at its next clear, with no floor
  miss) and `test/plants/r4_late_return.py` (the deadline tested 20 s late) each fail R4. R7 fails on the `src/` of the commit "Deposits sized at entry, and a pool registered only when its
  first position fits", which sends the payout a second time once its window passes. TV-2 checks the same gap from
  the traces.

### Gate 5: tick cap, routing, smallest position (`test/py/gate5.py`)

"Under the ceiling" means < 5 B instructions in the message, read from the exchange's own counter.

- Instant: a pool with 600 one-spacing ranges and a full-range position, tick cap 50, a 400-unit swap. Proof 1: done
  in the same call, the unused input comes back in that commit, every message under the ceiling, books equal. Proof
  2: an independent swap loop (`test/py/v3pool.py`) on a snapshot gives the same output, input used, 50 ticks crossed
  and capped, and the same final price and liquidity.
- Large order: 1,400 ranges, tick cap at its 500 upper bound, a 5,000-unit order, read clear by clear under carry,
  as R4 is. (a) It joins its round. (b) At each clear, from the snapshot before it: the second implementation of the
  round rule with carry (`test/py/roundref.py`) equals the exchange (fills, price, crossed ticks, and the carry equals
  the reference's refund); the initialized ticks crossed are at most min(tickCap, ⌈bandBps ÷ spacing⌉ + 1); the clear
  is under the ceiling. (c) The rest comes back whole at the first clear past the deadline, or earlier only at a floor
  miss on that clear's snapshot. (d) Books equal, audits true, no open work at the end. Not vacuous: the order
  carries over more than one clear.
- Routing: the best route equals an independent enumeration of every path of at most three pools through the hubs;
  a swap with no route given pays exactly that best quote.
- Smallest position: a position below the minimum is refused before any payment, the state hash and the caller's
  ledger balances unchanged.
- **Pass:** 4 of 4.
- Broken versions: `test/plants/round_no_band.py` (a round has no band) fails (b); `r4_early_return.py` and
  `r4_late_return.py` fail (c).

### Gate 6: batch rounds (`test/py/rounds.py`)

40 seeded rounds (2 to 30 orders, both directions, half with a minimum near the spot value, pools with up to 6 extra
ranges), 5 small-swap sandwich cases and 5 large-order sandwich cases. Before it is sent, each order is classified by
the second implementation on a copy of the live pool: large if it moves the price more than the large-order line, or
past the instant cap from the open round's opening price. The exchange must agree.

- Proof 1: every filled order in a round gets the same rate; no order fills below its minimum; an order that leaves
  gets its whole input back; books and pool audits hold after every round; no work is left open.
- Proof 2 (`test/py/roundref.py`): on a snapshot taken before the clear, it removes the same orders, gives every order
  the same output and refund to the unit and the same rate, and leaves the same pool reserves and price; inside the
  round both tokens balance exactly. With carry (`GATE6_CARRY=1`) it clears up to the band and carries the rest, and
  each round is checked with both proofs.
- Small-swap sandwich: 10 large orders wait in a round while an attacker sends 60 small swaps the same way, then sells
  back after the clear. Pass: the lanes send the attacker's swaps after the round, and the attacker's gain at the
  round's opening price is at most 1% of the round's volume.
- Large-order sandwich: an attacker's large order joins a round of large victims in the same direction, then sells
  back at once. Pass: no gain for the attacker, valued at the price before.
- Supplementary cases: uneven liquidity in the band (`GATE6_ONLY=dense`), a price limit under the band
  (`GATE6_ONLY=limit`), both on the same lines.
- **Pass:** 0 failing cases.
- Broken version: the large-order cases fail on the `src/` of the commit "A round is never cheaper than trading at
  once; the launch module in content-addressed pieces" (no band).

### Gate 7: launches (`test/py/gate7.py`)

Second implementation: `test/py/curveref.py` and `test/py/launchx.py`.

- Factory: a launch creates an ICRC-ME ledger from the approved module; all N tokens sit on the curve account, max
  supply N, the creator is not a controller, and a mint by anyone fails.
- 20 seeded launches, each with an opening round of 2 to 15 buyers, then 30 to 120 random buys and sells, some
  crossing graduation.
- Proof 1: the real quote reserve is never below 0; buying then selling back never gains; everyone in the opening
  round gets the same rate; the creator is refused above the cap and outside the opening round; at graduation the
  pool's sqrtPriceX96 equals floor(sqrt(last curve price × 2^192)); the position is locked, and removal and fee
  collection are refused for every caller; books equal after every step; the buy that crosses graduation gets the rest
  of its input back in the same commit.
- Proof 2: replaying the same requests in `curveref.py` gives the same output for every buy and sell to the unit, the
  same opening fills, the same graduation amounts, and the same pool price and liquidity. After all launches,
  `blockcheck.py` over the quote ledger and every launch ledger gives 0 findings.
- **Pass:** 0 failing launches.
- Broken version: `test/plants/o1_average.py` (the opening round always at the round's average): red on the opening
  fills (line 2-4).

### Gate 8: failure injection (`test/py/faults.py`)

30 seeded scenarios; each sends at once 16 small swaps, 3 large orders, 4 adds, 3 removes and 2 fee collections, with
faults on 35% of calls to both ledgers on every method the exchange awaits. The fault modes, equally likely: reject
before applying, apply then reject, apply then a false "busy", Ok without applying, a false Duplicate, busy, a delay,
a refusal, apply then a false "insufficient funds". Then the faults stop and only time passes.

- Proof 1: every request is answered; no pull or payout is left unfinished; books equal; pool audits hold.
- Proof 2 (`blockcheck.py`): no memo appears twice; every pull and payout matches its block exactly, or has no block
  when failed or a claim; every claim is listed for its owner; the balance rebuilt from blocks equals the ledger
  balance and the books; each person who swapped ends with exactly one of: nothing taken, their input back, their
  output, a claim.
- **Pass:** 0 findings in both proofs over all 30 scenarios.
- Broken version: none is defined for this gate on the exchange; the TLA+ plants break the same rules in the model.

### Gate 9: upgrade (`test/py/upgrade.py`, `test/py/upgrade_launch.py`)

Each stage is a fresh exchange with one request frozen by a held ledger call: pull held before the ledger applies it;
pull applied with its reply held; block check in flight; payout held before it is applied; payout applied with its
reply held; payout turned into a claim; a large order waiting in its round; an add whose second payment is in
flight; a removal whose payout is applied with the reply held; a settings change pending its delay; an open round
left by a build that kept no round flow; an upgrade while a clearing pass is under way (30 pools of full rounds, so
the pass spans replica rounds). Launch stages: the launch fee pull held; the launch call stopped while its ledger is
being built; an opening round holding orders; a buy whose quote pull is held; a sell whose payout is applied with its
reply held; a module switch while a launch is being built (L6). Each is stopped, upgraded keeping memory, started,
and then only time passes.

- Proof 1: the request was frozen at its stage when the upgrade ran; afterwards no work is open, books equal, audits
  hold, and the stage's own result is reached. For launches, exactly one ledger was created and the launch fee
  reached the DAO book exactly once; in L6 the launch keeps module A, module B is in use after it, and the next launch
  is on B.
- Proof 2: `blockcheck.py` gives 0 findings and nothing is paid twice; the person's outcome from the blocks is the
  expected one; every launch output equals `curveref.py` to the unit.
- **Pass:** every stage.
- Broken version: `test/plants/pieces_switch_while_building.py` (a checked module is put in use without waiting for
  the launches being built): L6 red.

### Gate 10: exit (`test/py/exit10.py`)

Every exit, 7 in all: `removeLiquidity` in full and in part, `collectFees`, `cancelOrder`, `takeClaim`,
`mergeClaims`, `launchSell`. Each in all 7 combinations of three situations: the exchange paused; one ledger answering
nothing for a set time and then answering again; a pool's other token delisted.

- Proof 1: every exit is accepted. The part in a working token is paid at once; the part in the stuck token is owed,
  listed in `myClaims`, and paid once the ledger answers, with no new request. Books equal after every step.
- Proof 2 (`blockcheck.py`): every exit payout is exactly one block with its memo, or is listed as a claim, and none
  appears twice; the balance rebuilt from blocks equals the books.
- **Pass:** 0 findings in both proofs, all 7 exits in all 7 combinations.
- Broken version: none is defined for this gate.

### Gate 11: load (`test/py/load11.py`)

Pools with real ticks (500 initialized ticks on the first pool, 200 ranges on each hub pool), ICRC ledgers on the
same PocketIC. Measured: swaps sent 1, 10 and 100 at a time over one, two and three pools; a full round of 200 large
orders; a launch's opening round with 200 buys; one honest swap at a time, 20 times (the cost of the payability check,
reported, with no bound of its own).

- Proof 1 (the exchange's own meters, `performanceCounter`): instructions per message of entry, commit and round
  clearing; every message under 20 B instructions, half the 40 B limit of one update message.
- Proof 2 (outside, for the two heaviest messages, the full round's clearing and the opening round's clearing): time
  is moved to just before the round is due and PocketIC runs until idle; then time moves 1 second and PocketIC runs
  one round, in which only that message runs. The cycles spent in that round, less those of the same step with
  nothing due, divided by the price of one instruction, give that message's instructions. The price is measured on
  the same subnet with `test/harness/Calibrate.mo`, built exactly as the exchange is: two loop lengths, cycle
  difference over instruction difference, two pairs agreeing to 1%.
- The 200 opening buys are sent in waves of at most `maxInFlightPerToken`, and the opening holds all 200 when it
  clears.
- **Pass:** proof 2 within a factor of 1.5 of proof 1 for both heavy messages; every metered message under 20 B
  instructions; every request answered with the books equal.
- Broken version: none is defined for this gate.

### Gate G: governance (`test/py/gate_g.py`)

The DAO package (`dao/`): twelve generic functions (ids 1200 to 1211), each with a validator and a target on the
exchange.

- Proof 1, on PocketIC: each payload encoded from its package file gives a validator `#Ok` naming each changed value,
  and the target called by governance makes exactly that change. A payload outside a hard bound gives `#Err` and the
  target traps with the state hash unchanged. A field of the other settings function is refused by both, and a caller
  other than governance traps. The launch module is approved by hash and piece hashes and uploaded in pieces by
  anyone; a wrong piece is refused with the previous module still in use, and a launch on the new module passes gate
  7's factory checks. Forwarding to the fee splitter: pool DAO parts are collected with the books exact; only tokens
  the splitter lists are sent; a forward refused for good returns to the DAO book and is sent in the next forward;
  nothing is sent twice across 3 forwards with faults on the ledger.
- Proof 2: every SNS proposal in `dao/` parses with `didc` against SNS governance's interface; each payload's bytes
  decode to the values in its file; every payload is at most 70,000 bytes; the function ids are unique and outside
  1000 to 1014; `dao/check-summaries.sh --allow-unfilled` passes. On the ledger, the forward payouts to the splitter
  are one block per paid leg with its memo, adding up to the legs' amounts less the ledger fee; no other block reaches
  the splitter; and the splitter's balance equals the balance its blocks rebuild.
- **Pass:** every item holds, 0 findings.
- Broken version: see B2 (`test/plants/restore_direct_settings.py`) and ML-30 (`test/plants/pieces_skip_whole_hash.py`).

---

## Lessons tests

`test/py/lessons.py <run_dir> <wasm> <test>...`, one fresh PocketIC per test. Each is a failure class found in
earlier concentrated-liquidity pools (Menese CLMM's review and operation, April to September 2026) or in the issue
tracker of `dfinity/public-multidex`, written as a case with two proofs.

| Line | Test | What it proves and its pass line | Broken version |
|---|---|---|---|
| ML-C3, C5, C10 | `april_lp` | One pool at fee 3000 with three LPs; 200 alternating swaps, then every LP collects and removes all. Proof 1: no LP gets more than its share, and the books equal. Proof 2: after every swap the pool's fee growth, DAO parts, price and liquidity equal a replay in `v3pool.py` with v3's protocol-fee rule exactly. Not vacuous: at least 90 swaps each way, every LP collects a non-zero fee in both tokens. | none defined |
| ML-C9 | `april_sandwich` | An attacker swaps, a victim swaps the same way, the attacker swaps back. Proof 1: the attacker's change in both tokens, valued at the price before, is ≤ 0. Proof 2: the victim's output is at least `roundref.py`'s for the round it was in, and the ledger delivers it less one ledger fee, to the unit. | the `src/` of the commit "Governance through the DAO's generic functions, and the DAO package" (no waiting lane) |
| ML-04 | `blobs` | A caller with no tokens sends 1,500,000-byte subaccounts or texts to every update that takes one. Proof 1: every call is refused, live heap grows by at most 1 MiB over all calls, `rowCount` unchanged. Proof 2: `memory_size` grows by at most 2 MiB. | none defined |
| ML-37 | `refused`, `refused_pull` | 20,000 refused requests from a caller with no allowance (1 unit: refused at entry; 10^6 units: refused at entry by the payability check). Live heap growth at most 64 bytes per request, `memory_size` at most 2 MiB; with retention the journal is unchanged. | none defined |
| ML-37w | `refused_windows`, `refused_pull_windows` | Three windows of refused requests, the slope of `memory_size` after warm-up, and every sampled row gone, with `getJournal().forgotten` growing by each window's count. | none defined |
| ML-40 | `fmt_id` | `swap` and `quote` with a route of one pool id equal to 2^(8 × 200,000) − 1. Proof 1: `swap` answers with a refusal, not a trap, at a cost of at most 2 × 10^9 instructions' worth plus the ingress fee. Proof 2: `quote` answers with a refusal. | none defined |
| ML-08 | `argbytes` | (a) A swap whose amountIn is a 40,000-byte nat costs at most 2 × 10^9 instructions' worth plus the ingress fee; (b) a non-controller calling `stateText` and `listPools` as ingress updates is refused before execution; (c) a 1,900,000-byte swap argument is refused before decoding. | none defined |
| ML-30 | `upload`, `upload_orders`, `upload_whole_hash` | The launch module upload against an attacker who sends wrong pieces first: the module is ready with its approved hash after the honest pieces; all 6 orders of 3 pieces give the same module; a list of pieces that does not make the approved module is refused at completion with no module in use. | `test/plants/pieces_skip_whole_hash.py`: `upload_whole_hash` red |
| ML-C4 | `neg_ticks` | Tick compression on negative ticks: 40 swaps across the word boundary at compressed tick −256. Proof 1: after every swap, price, tick, liquidity and output equal `v3pool.py`'s replay. Proof 2: each initialized negative tick not a multiple of 256 × 60 is crossed at least twice each way. | none defined |
| ML-C6 | `refusals` | Refusal points leave the state identical: entry refusals, a refused pull, a two-pool route whose second pool cannot fill, an add with only one token approved, and a deadline that passes while the pull is in flight. State hash, `rowCount` and the caller's balances unchanged (for the add: changed by exactly the ledger fees). Proof 2: no block names the pools for the refused request. | none defined |
| ML-C8 | `limit_early` | A swap whose price limit is reached after part of its input: the used amount, the output and the leftover equal `v3pool.py`'s replay with the same limit. | none defined |
| ML-21 | `inflight_trap` | The in-flight count after a continuation that traps returns to 0. | `test/plants/ml21_trap_after_pull.py` (the build the test runs on) |
| ML-42 | `xcall_decode` | A 60,000-byte number in a call from another canister (`test/canisters/Caller.mo`): each such call to `swap` and `quote` costs the exchange at most 100 × the 8-byte control call's instructions + 10^8. Proof 2: the caller is told an error; `rowCount` and the state hash unchanged. | the same `src/` built with the stock Motoko 1.4.1 runtime decoder (see `BUILD.md`) |
| ML-10 | `trap_in_clear` | One pool's round clear traps every time. The other due rounds and a due opening settle within 3 ticks; the trapped pool is stopped and its orders can be cancelled. | `test/plants/ml10_trap_in_clear.py` (the build the test runs on) |
| ML-01 | `test/py/ml01.py` | Many due rounds at once: P = ceil(44 × 10^9 / c) pools, each with a full round due in the same second, where c is the measured cost of clearing one full round. Proof 1: every round clears within ceil(P × c / (20 × 10^9)) + 2 ticks of being due. Proof 2: `rounds.check_round` on each. | none defined |

---

## Feature lines

### Round rounding (`test/py/lone.py`)

Lone orders in rounds against the instant lane: 200 orders per build, each alone in a round, compared with its instant
quote on the same pool state. **Pass:** no order gets more than its instant quote, and `roundref.py` with the cap
equals the exchange to the unit. Broken version: the `src/` of the commit "Small swaps during an open round, ingress
checks, and the lessons tests" (no cap): orders 1 to 3 units over the instant quote.

### Large orders: the band (1) and carry (1c)

| Line | Check | Pass | Broken version |
|---|---|---|---|
| 1-1, 1c-1 | gate 6 (with `GATE6_CARRY=1` for 1c) | its lines, 0 failing | carry: `test/plants/carry_full_gross.py` (a carried order brings its whole amountIn into every round) |
| 1-2, 1c-2 | the large-order case alone, at pool 10,000 and at 100,000 with `largeOrderBps` 10 | the attacker's value at most 0 | the commit "A round is never cheaper…" (no band) |
| 1-3, 1c-3 | `lone.py` | as above | — |
| 1-4, 1c-4 | uneven liquidity (`GATE6_ONLY=dense`) | the attacker's value at most 0 | — |
| 1-5 | M9 (a), `proofs/smt/m9_band.py` | unsat on one range; (b) sat without it | plant: a band of 5 × the fee, sat |
| 1-7, 1c-7 | a price limit under the band (`GATE6_ONLY=limit`) | the order fills to its limit and the rest is handled by its rule | — |
| 1c-5 | `carry.py multi`: N = 6 consecutive rounds with an attacker joining each | the attacker's value at most 0 in every round | — |
| 1c-6 | `carry.py deadline`: a 40 s deadline across rounds at 16, 32 and 48 s | the rest comes back whole at the deadline, with an "unfilled part" payout | `test/plants/carry_no_deadline.py` |

### The opening round at the curve's price after the round (2)

| Line | Check | Pass | Broken version |
|---|---|---|---|
| 2-1 | `test/py/opening_sellback.py`: a launch's opening round, then one buyer sells back at once | the quote received from the sale is at most the quote paid into the round | `test/plants/o1_average.py` |
| 2-2 | gate 7 with the second implementation following the rule | gate 7's lines | `test/plants/o1_average.py`: red on the opening fills |
| 2-3 | gate G | its lines | — |
| 2-4 | the plant | 2-1 and 2-2 red on it | — |
| 2-5 | M9 (c), `proofs/smt/m9_band.py` | unsat | plant: tokens at the price before the round, sat |

### Pools-page reads (3): `test/py/pools_check.py`, `test/py/pools_reads.py`

| Line | Check | Pass |
|---|---|---|
| 3-1 | the owner index equals a scan: after every update call (`XC_POOLS_CHECK`), for every relevant owner, `myPositions(o)` paged by 100 equals the ids whose `getPosition(id).owner` is o, in id order, none twice, and equals the receipt model; over gate 4's `diff4.py` and gate 1's histories, and `pools_reads.py index` (5 seeds, with and without gate 8's faults) | 0 findings |
| 3-2 | paging (`pools_reads.py paging`): one owner with 500 positions, take in {0, 1, 99, 100, 101}, after every id and id + 1 | each reply is the first min(take, 100) ids greater than `after`, in order; a reply never holds more than 100, and `take` 101 costs at most 2 × 10^8 instructions |
| 3-3 | the deposit basis, after every update call | `put` = the pulls credited on the add row less its "unused deposit" legs; `back` + `feesPaid` = the position's "withdrawal" and "fees" legs; `back` = the burns, each computed independently with `v3ref.py` |
| 3-4 | pool activity (`pools_reads.py activity`), over a clock moved by 1 h, 24 h, 25 h, 30 days and 31 days between groups of trades | the 24-hour inputs equal the receipts' input used inside the window; proof 2 from the ledger blocks (pull amounts less "unfilled part" and "refund" legs) |
| 3-5 | upgrade (`pools_reads.py upgrade <old wasm>`) from a build without the reads, with positions, an open round and a graduated launch | the index equals the scan; old positions have no basis, new ones an exact one; `since` is the upgrade's hour; an owner at `maxPositionsPerOwner` is still refused |
| 3-7 | plants `basis_from_deposit.py`, `bucket_no_reset.py`, `index_no_remove.py` | each red on its proof |

### The refused-pull drain (4): `test/py/drain.py`

| Line | Mode | Pass | Broken version |
|---|---|---|---|
| 4-1 | `refused`: 3 windows of 2,000 swaps whose every pull the ledger refuses, no sweep | at the end of each window `openWork` pulls is 0 and every reply is "err payment did not arrive: …"; each pull memo called exactly twice at the ledger; no block with a pull memo; the caller's balance unchanged; with retention `forgotten` grows by 2,000 per window | — |
| 4-2 | `doubt`: each fault mode on one swap, against a comparison build | outcomes equal; a generic error once and "apply then false error" end credited | — |
| 4-3 | `plant`: "apply then false error" | green on the exchange | `test/plants/drain_fail_first.py` (a pull fails on its first refusal): red, the money arrived and the pull failed |
| 4-4 | `parallel`: 20,000 pulls held unknown, then released | drained within 600 sweeps; no token past its in-flight cap, read at every round and by the ledger's own count | — |
| 4-5 | `flood`: 100 honest swaps among 20,000 requests from principals with no allowance | 100 of 100 honest swaps answer ok; every flood reply "err allowance on T0 is 0, …"; `rowCount` grows by exactly 3 per honest swap; no flood request holds an in-flight slot | — |
| 4-6 | `fair`: 337 pulls held open for ever | every pull attempted, by the ledger's per-memo count, within 5 sweeps | `test/plants/drain_cursor_reset.py`: red |

### The trapped continuation (5): `test/py/ml21_finally.py`

| Line | Mode | Pass | Broken version |
|---|---|---|---|
| 5-1 | `every`, `first`: a 777-unit pull traps after the reply (every attempt, or the first) | never "sending" in the 3 sweeps after the trap; credited 777 within 160 sweeps (the row's 900 s busy mark), or past the dedupe window by the window path | `test/plants/finally_pull_first_attempt.py`, `test/plants/ml21_trap_after_pull.py` (the builds the modes run on) |
| 5-2 | `leg`: every leg traps on its first attempt | the output leg never "sending" in the 3 sweeps after the trap, then paid once | `test/plants/finally_leg_first_attempt.py` |
| 5-3 | a trap after the block check's await | as 5-1 | `test/plants/finally_after_verify.py` |
| 5-4 | the `first` mode's plant applied to the `src/` of the commit "A round is never cheaper than trading at once; the launch module in content-addressed pieces" (before the outer `finally`) | the pull stays "sending": the check has teeth | |
| 5-5 | TLA+ `live-traps-finally.cfg` and `live-traps.cfg` | see [TLA+](#tla-proofstla) | |

### Entry bounds (8): `test/py/entry_bounds.py`

| Line | Check | Pass | Broken version |
|---|---|---|---|
| 8-1 | ML-42 | its line | |
| 8-2 | every (method, nat or int field) of the module's own `candid:service`, called from `test/canisters/Caller.mo` with 1 (the control) and with a 60,000-byte number | each 60,000-byte call refused with its reason, at a cost of at most 100 × the control + 10^8 instructions; state hash and `rowCount` unchanged | `test/plants/bounds_skip_swap.py`: red on `swap` and on no other method |
| 8-4 | `--edges`: each bound at its edge, by ingress | the value at the bound accepted (or refused for another reason), one past it refused with the bound named in its reason | |

### Timers (`test/py/timers.py`)

The exchange's timers (the sweep, the round clears and the housekeeping pass) come back by themselves after a top-up, however close to its freezing reserve
the canister ran, with rounds and pulls open. The balance is walked toward the freezing reserve by raising the
freezing threshold (which the IC treats as spending): from 3,000 B cycles above it in 50 B steps, then from 148 B to
0 in 2 B steps. The sweeper's tick is read at the ledger: a pull held by a busy fault is retried at every sweep, and
the fault ledger counts the calls per memo. When the count stops rising, the timers have stopped; the fault is then
switched off at the ledger and the threshold restored (the top-up).
- **Pass:** after every stop and its top-up, within 90 s and with no call to the exchange, the held pull is credited;
  proof 2: the round open at the stop settles within 90 s after its due time; at least one stop happens at 1,600 B or
  below; after the whole walk a new held pull is credited and a new round settles.
- Broken version: the same `src/` built with a compiler whose runtime has the timer defect this line was written
  for (a stop at or below 1,600 B does not come back within 90 s). That compiler is named in `BUILD.md`
  (`STANDALONE=1 compiler/rebuild-moc.sh`).

### Journal retention (`test/py/retention.py`)

One seeded world with finished rows, rows with claims, unknown legs and open pulls.
- Proof 1, the exchange's own views: after `retentionSec` and the sweeps, every finished row is compacted and
  `getRow` answers its chain index; no row with a claim, an unknown leg or an open pull is compacted, at any age.
- Proof 2, independent: the chain recomputed from the receipts the test saved equals the canister's; `blockcheck.py`
  matches every ledger block to a memo id, compacted rows included.
- Release: faults off, held calls released, one claim taken; those rows finish and are compacted in turn, and the
  chain still equals the test's. The snapshot is taken once every held row but the claim not taken has finished (at
  most 3 h): held work resumes on its own back-off, and the time it took is recorded (`release_settled_min`), not
  judged here (the drain lines judge speed).
- Upgrade: to the steady module (`XC_UPGRADE_WASM`), since a build with a one-way migration upgrades only from older
  builds. Governance's doors (`validate_dao_settings`, `activateSettings`) are called as governance.
- **Pass:** 0 findings in both proofs. Broken version: `test/plants/retention_compact_claims.py` (a claim leg counts as
  final): red in both proofs.

### The resuming block search (S): `test/py/search.py`

| Line | Case | Pass | Broken version |
|---|---|---|---|
| S-1 | `found_pull`, `found_leg`: the ledger applies the transfer and answers "busy" to every repeat; 61,000 filler blocks go on top and time passes the window | credited (or paid) within ceil(61,000 / 20,000) + 1 = 5 searches; proof 2: exactly one block with the memo, `blockcheck` 0 findings, books equal | `test/plants/search_restart.py` (the search restarts from the tip every sweep): red |
| S-2 | `absent_pull`, `absent_leg`: the same with nothing applied | the pull ends failed, "not applied within the dedupe window", within 6 searches, with no block for its memo (and its row removed); the leg is sent again with new arguments and paid once | |
| S-3 | `partial`, `archive`, `shrink`: the block applied under 30,000 filler blocks, and kept from the search for 6 sweeps (left out of answers; in an archive whose callback traps; the log length shortened) | neither failed nor credited in those sweeps; settled once the ledger answers in full | |
| S-4 | `upgrade`: two search sweeps, then an upgrade | the search resumes from its range | |
| S-5 | `above`: the transfer lands above the tip the search started from | found | |
| S-6 | `openWork.searching` read at every sweep | 1 while the item's search is under way, 0 after | |

### Paged lists (D): `test/py/pages.py`

| Line | Check | Pass |
|---|---|---|
| D-2 | for each of the six lists, at limits 1, 7, 1,000 and 10^6, the pages from start 0 following `next` | their items in order equal the whole reply's items exactly; no page has more than min(limit, 1,000) items or more than its byte budget |
| D-3 | positions | `total` equals the whole list's length (for `myClaimsPage`, the owner's payouts, paid ones included); a start at `total`, or at 2^64, gives no items and a null `next`; books equal |
| D-4 | the state is big enough to page: `poolTicks` at least 2,000, `myClaims` at least 1,001, at least 50 pools and 10 launches | holds |

The probe build `test/probes/page_bytes_small.py` (a 2,000-byte page budget) must also pass D-2: pages are then cut by
bytes before the item cap. A probe is expected green, unlike a plant.

### Isolated clears (A1): `test/py/clears.py`, `test/py/ml01.py`

| Line | Case | Pass | Broken version |
|---|---|---|---|
| A1-1 | `breaker`: a pool stopped while due | its round is skipped (`clearSkips` 1) and clears after `dao_breaker`, the rest carried | |
| A1-2 | `guard`: two clearing passes requested in the round the timer's pass starts | one pass at a time | `test/plants/clear_no_guard.py`: several passes at once, clears find their round gone |
| A1-3 | `cancel`: the round's last order cancelled between the due list and its clear | the clear checks again and skips it | `test/plants/clear_no_recheck.py`: the round of a stopped pool cleared |
| A1-4 | gates 6, 9 (with the upgrade during a pass) and 11 | their lines | |
| ML-10, ML-01 | lessons | their lines | |

### The ICP ledger (A2): `test/py/icp_ids.py`, `test/py/icp_ledger.py`

| Line | Check | Pass | Broken version |
|---|---|---|---|
| A2-1 | 1,000 seeded accounts' identifiers, computed by `src/IcpBlocks.mo` in a canister (`test/harness/IcpIdHarness.mo`), in Python from the ICP ledger documentation, and by the ICP ledger's own `account_identifier` | all three agree | `test/plants/icp_id_crc_le.py` (CRC32 written little-endian): 1,000 findings |
| A2-2 | `swap` against DFINITY's ICP ledger (`test/py/icpx.py`: the released wasm, at its id on an NNS subnet) | credited and paid, `blockcheck` 0 findings | |
| A2-3 | `archive`, `archive_down`: the item's block archived, and the archive stopped | found in the archive; unknown while the archive is down, then settled | `test/plants/icp_no_archive.py`: unknown for good |
| A2-4 | the S lines on ICP form, with 61,000 filler transfers | as S-1 to S-6, except S-5: the ICP ledger cannot hold a call and apply it late, so the late transfer is the user's own, and under strict matching it is never the pull: the pull ends failed, the books do not move, the ledger holds exactly that transfer above the books, and the audit records `surplus <amount>` and stops nothing | `test/plants/search_restart.py` |

### Cancels, governance doors, launch fee floor, fee forwarding, returned money (B1 to B5)

| Line | Test | Pass | Broken version |
|---|---|---|---|
| B1-1 to B1-3 | `test/py/cancel_marks.py`: a large order then its cancel; two orders and one cancel; one each way, both cancelled | after the cancel the round's marked ways are rebuilt: a small swap the same way trades at once when no order is left that way, and waits when one is | `test/plants/cancel_keeps_marks.py`: B1-1 and B1-3 red, B1-2 green |
| B2-1, B2-2 | `test/py/gov_doors.py` | the module's `candid:service` method set is exactly `test/expected_methods.txt`; each `dao_*` door does what it says, and called by anyone else it traps with the state unchanged | `test/plants/restore_direct_settings.py`: an extra method found |
| B3-1, B3-2 | `test/py/launch_fees.py`: 1,000 tiny swaps in a graduated launch's pool, each followed by `collectLaunchFees` from a stranger | every accepted call pays the creator a share above the ledger fee in each token it collects, and the shares add up; a refused call leaves `rowCount` and the state hash unchanged | `test/plants/launch_fees_no_floor.py`: every call collects, findings in both proofs |
| B4-1, B4-2 | `test/py/forward_message.py`: a fee splitter whose reply does not decode (`SplitterBad.mo`), 300 open payouts | every payout paid within ceil(300 / 200) + 1 sweeps; after the splitter is replaced (`SplitterGood.mo`) the forward resumes; `blockcheck` 0 findings | `test/plants/forward_inline.py` (the sweep awaits the forward): 0 of 300 paid |
| B5-1, B5-2 | `test/py/refund_from.py`: six cases pulling from subaccount X (a refused swap, a partial fill, an unused deposit, unused launch input, a cancel, a launch fee refund) | every returning leg goes to (user, X), in the journal and on the ledger | `test/plants/refund_default.py`: all six red |

### Cancel exits and arrival order (`test/py/cancel_at_clear.py`, `test/py/rounds.py`, `test/py/carry.py`)

Side A fills in arrival order when the band binds, and a cancel of an order in an open round takes effect at that
round's clear. The tests' comments call these two rules "design P".

| Line | Test | Pass | Broken version |
|---|---|---|---|
| Ride | `rounds.py` (gate 6, `large_sandwich_ride`): the attacker arrives after the victims, rides N rounds for N = 1 to 6, then trades back once; seeds 20261181 to 20261185, pools of 10,000 and 100,000 | the attacker's value at the opening price is at most 0 on every seed and every N; gate 6 is 60 of 60 | `test/plants/arrival_prorata.py` (side A pro rata again): red; `roundref_prorata.py` (the second implementation left pro rata): gate 6 proof 2 red |
| Front | `rounds.py`: the attacker arrives before the victims and cancels before its first clear | its order fills in that round | `test/plants/cancel_at_once.py` (the rest comes back at once): red |
| C1 to C6 | `cancel_at_clear.py` | C1: an order in an open round, cancelled, stays in the round, takes its fill at the clear, and its output and returned rest equal the second implementation's on the snapshot before; C2: an order in the waiting lane comes back whole at once; C3: while paused, at once; C4: a stopped pool's round, at once; C5: a round past dueAt + roundSec, at once; C6: a round a moment past due, less than roundSec, marked, and it takes the clear; books equal | `test/plants/cancel_never_at_once.py` (stopped and overdue rounds also marked): C4 and C5 red |
| 1c-7 | `rounds.py limit_partial`: ten large victims, a loose and a tight price limit | every fill of either is at or above its limit on the input it used; an order whose turn comes past its limit comes back whole; tight never fills below 0.2% under the opening price; books equal | `test/plants/round_no_floor.py` (a round's fill ignores the limit): red |
| B1 under cancel exits | `cancel_marks.py`: one_clear, one_paused, left, both_clear | with a cancel at the clear a small same-way swap waits until the clear, then trades at once; with an immediate cancel the marks are rebuilt at once | `cancel_at_once.py`: one_clear and both_clear red |

### Carried output paid once (CO): `test/py/carry.py`, `test/py/lessons.py`

| Line | Test | Pass |
|---|---|---|
| CO-1 | `lessons.py april_sandwich` | the victim's row has exactly one "swap output" leg, the sum of its round outputs, received on the ledger less one ledger fee |
| CO-2 | `carry.py multi` and `deadline`; `rounds.py` | each ended victim row has exactly one "swap output" leg; every row a round committed has at most one; books equal; the attacker's value at most 0 |
| CO-3 | `carry.py held` | while an order carries after 2 rounds its row has no output leg; `getCarry`'s held equals the outputs its result line names; the output sits in escrow and the books are equal |
| CO-4 | `carry.py upgrade` | an order carrying held output keeps `getCarry` (left, out, rounds, held) across an upgrade, and then ends with exactly one output leg, one transfer on the ledger |

- Broken version: `test/plants/carry_pay_per_round.py` (each round's output paid at once): CO-1, CO-2 (multi) and
  CO-3 red.

### Standing orders (SO-1 to SO-8): `test/py/standing.py`, `test/py/standingref.py`

`standingref.py` is an independent replay written from the rules of standing orders, not from the code:
its own oracle (observations, averages, triggers, trailing highs, floors) and its own tick maths
(`test/py/v3ref.py`); it shares no code with the exchange. The walk: 7 tokens, 30 pools, 10,000 orders from 200
owners (limit 25%, stop 25%, trailing 20%, DCA 15%, scheduled 15%, both ways, 10% large), 2 hours in 5 s steps
(1,440 steps, seed 20261128), with a 10% move held on one pool every 300 steps. Each step sets a whole second, so the
replay's averages are exact integers.

| Line | Pass | Broken version |
|---|---|---|
| SO-1, fires only on its trigger | proof 1: at every check, the orders fired are exactly the armed orders whose condition holds on that check's average; proof 2: the replay's averages and fired sets equal the exchange's at every check (0 differences); each DCA slice's due is read from its drawn time | `test/plants/standing_spot_trigger.py` (triggers read the spot tick) |
| SO-2, never below the floor | every execution's minimum equals its floor and its output is at least that, read from the ledger blocks; a floor-miss case on 40 orders: each `#keep` order is active again with its input back, each `#refund` order ended with its rest returned | `standing_no_floor.py` (minimum 0) |
| SO-3, exactly once | at most one execution row per firing or DCA slice; inputs + fees + left + returns = total exactly; 200 orders firing in one check across an upgrade each execute once; on a test build that traps one pool's executions (`standing_trap_one.py`), that pool's orders stop with their escrow intact and the others execute once | `standing_requeue.py` (a fired order queued again) |
| SO-4, stop hunting fails | 100 stops each way, pushes of 10% and 30% undone at once: every fire on a push has its level passed by the replay's average; the hunter's net over each push and undo is below 0; every fired stop fills at or above its floor or comes back whole; a 10% move held fires each crossed stop within two checks | `standing_window_zero.py` (window 0: the average is the spot price) |
| SO-5, DCA protected | every slice is in a round; 5 seeds × 8 attacker sizes from 10^10 to 10^11 around a slice: the attacker's value at the opening price is at most 0 at every size and seed, and every slice fill meets its prorated floor | `standing_dca_instant.py` (slices in the instant lane); `dca_fixed_time.py` (slices at fixed times): red |
| SO-6, escrow exact | after every step and call, books equal the ledgers and escrow holds every order's left and reserve; every cancel and expiry, also while paused, pays the order's `from` subaccount exactly its left less the ledger fee | `standing_refund_caller.py` (returns to the caller's default account) |
| SO-7, bounded work | every standing check costs at most a + p·P + b·k + c·m instructions (P pools checked, k orders fired or re-armed, m trailing entries popped; a = 5×10^6, p = 2.5×10^6, b = 4×10^6, c = 1.5×10^6) and no standing message above 20×10^9; runs: 10,000 orders in one pool with up to 500 fires a check; 10,000 trailing orders popped by one new high; the walk; the counts equal the replay's | `standing_full_scan.py` (every check reads every order) |
| SO-8, upgrade | `moc --stable-compatible` from the earlier builds; from each earlier build, gate 9 with this build as the target, each pool's ring seeded and `getAverage` answering after one window (`standing_upgrade.py`); within this build, the walk upgraded at step 720: orders, rings, trailing stacks and the fired queue equal across the upgrade, and SO-1, SO-3 and SO-6 hold on the upgraded walk; pending DCA draws are kept: every returned order's replacement slice is due in [base − j, base] | `standing_transient_ring.py` (rings not kept); `draws_dropped_on_upgrade.py` (pending draws dropped) |

DCA slice times: a slice that comes back while the order has moved on keeps its turn (`standing_trap_dca_second.py`
is the test build for that case), and a draw is applied once (`test/plants/draw_kept.py` makes "drawn once" red).

### Launch modules on the list (LM-1 to LM-5): `test/py/launchlist.py`

| Line | Pass |
|---|---|
| LM-1 | a module not on the current list: the validator refuses it naming the hash, the target traps, nothing is approved |
| LM-2 | add, then approve: while the money-settings change that adds it waits, the validator accepts it and names the entry; after the upload and activation the module is in use |
| LM-3 | while a waiting change leaves a module out, approving that module is refused |
| LM-4 | a change that leaves out a module in use is refused (validator and target), the pending list unchanged: (a) the module in use, (b) the approved module while its pieces upload, (c) the module a launch ledger runs |
| LM-5 | a change that leaves out a module nothing uses is accepted and takes effect |

- Broken version: `test/plants/launch_no_list_check.py` (the approval skips the list): LM-1 red.

### Ledger gates (G1 to G4), and F-1 and F-2

| Line | Test | Pass | Broken version |
|---|---|---|---|
| G1, no double payout on a ledger without deduplication | `test/py/nodedup.py`, the fault ledger's deduplication off | G1-1, G1-2: a payout and a pull applied while the reply is held past the timeout: one block with the memo, settled at it, one call with the memo; G1-3, G1-4: a request held before it applies and released after its absence was proven and it was sent again: the second block found within 20 sweeps, the breaker trips, `duplicates` records both, a pull's extra amount goes back to the payer and a payout's is the shortfall; G1-5: listing refuses a module not on `ledgerModules` (validator and target); G1-6: a ledger upgraded off the list gets no repeat after doubt, its breaker trips and the item is settled from its blocks | `test/plants/g1_resend_on_timeout.py` (a repeat sent at once after doubt): G1-1 and G1-2 red |
| G2, the launch ledger's refusal of a repeat | `test/py/medup.py`, on the pinned ICRC-ME module | a leg paid at t0; the module's deduplication map filled to its cap at t0 + 12 h + 60 s; at t0 + 13 h the same transfer is refused (`Duplicate` or `TemporarilyUnavailable`) with one block; a leg paid while the map is full is paid exactly once; total supply equals the balances the blocks give | the module's earlier build, which evicts entries at the cap: a second block |
| G3, overlapping sweeps | `test/py/oversweep.py`: a payout whose block reads are each answered 100 s late, so one attempt outlasts the 900 s sweep lease | in each of three cases, one block with the memo, the payout paid at it, the in-flight count back to 0, nothing left sending, books equal, never two of the payout's calls inside the ledger at once | `test/plants/g3_no_entry_check.py` (`payOnce` without its entry check) |
| G4, no caller-supplied block indices | `test/py/noblockargs.py`, over the module's own `candid:service` | no argument at any depth has a field named for a ledger block or transaction; every unnamed `nat` argument is on the reviewed list with what it is | `test/plants/g4_block_arg.py` (a method that takes a block index) |
| F-1, a payment proven absent gets its reply | `test/py/paid_reply.py`: swap, addLiquidity, a launch buy and placeStanding, with the pull refused twice and no block | each replies `#err("payment did not arrive: …")` naming the ledger's refusal, with no trap; the row and its pulls are gone; books equal; no new block | `test/plants/notpaid_pullof.py`: each case traps |
| F-2, no repeat without the search after an outcome not seen | `test/py/nodedup_unknown.py`, deduplication off, eight cases: applied then busy, applied then refused, applied and answered Ok with the block hidden from reads, and Ok without applying, each for a payout and a pull | one block with the memo, the item paid or credited at it, calls with the memo 1 (2 where the first was not applied; 1 while the block is hidden), books equal, no duplicates, breaker off | the `src/` before the fix (`F2_EXPECT_OLD=1`): the six applied cases each show two or more transfers |

### Bounded state reads (SJ): `test/py/statepages.py`

- SJ-1: on a reference build that also has the whole-state read (`test/plants/wholeread.py`, test only), the pages of
  sections 0 to 5 read at take 1, 7, 200 and 500 equal the whole read byte for byte at every step, with and without
  300 swaps after each step, while the whole read answers.
- SJ-2: on the exchange, every page at take 200 answers at every step up to the largest test (thousands of positions),
  including past the point where the whole read is refused.
- SJ-6: section 6 and an `after` past the end give empty text and no next; take 0 reads as 1 and 10^6 as 500.
- Broken version: `test/plants/state_page_drop_boundary.py` (each page after a section's first drops its first item):
  SJ-1 red.

### Part B: the pool engine against v3-core at scale

The engine's own `Pool` module runs in a test canister (`test/harness/PoolStep.mo`); v3-core, unmodified, runs on
anvil through `oracle/src/PoolOracleStep.sol`. `test/py/v3step.py` sends the same chunks of operations to both and
compares every word of every operation's row (status, amounts, price, tick, liquidity, fee growth, the DAO part, the
position, its range ticks, the balances) and its crossed ticks; the first difference stops the run and names the
operation, the word and both values.

| Line | Test | Pass |
|---|---|---|
| S1 | `v3step.py` on gate 3's books, and gate 3 itself | 0 differences on every operation; one changed word in the engine's row stops the comparison there |
| S2 | `gate2grid.py`: every combination of named edge values, through v3-core, the Python reference and the Motoko maths | equal bytes on every row |
| S3 | `v3gen.py`: 1,000,000 generated operations on one pool at each fee level, aimed at the pool's current state | 0 differences on every operation |
| S4 | `v3hist.py`: a real pool's history from its events | 0 differences, and v3-core's rows equal the chain's events |
| S5 | `v3first.py` and `v3step.py` with `test/plants/swap_fee_round_down.py` (one fee rounded down instead of up) | the comparison stops at exactly the first operation the plant changes, on a word it changes |

The client checks: `test/py/stepat_test.py` (a chunk sent again after a lost reply is answered with the saved rows and
does not run twice), `test/py/pic_submit_once_test.py` (an update is submitted once under every fault at the HTTP
layer) and `test/py/pic_retry_test.py` (every retry in the PocketIC client is logged: R18-1, R18-2).

### Exits under every state (`test/py/a43_exits.py`)

Eight exits (the seven of gate 10 and cancelling a standing order), each in the 16 states of: the exchange paused,
the pool's breaker on, the token's breaker on, the token delisted. Each state runs twice, as set up and after an
upgrade to the same module. Pass: all 256 exits commit (32 runs); proof 1 (each exit accepted with a committed row and
its legs, every leg paid or merged, books equal the ledgers) and proof 2 (one ledger block per paid leg) 0 findings.
Plants, each red: `exit_pause_check` (removeLiquidity refused while paused), `exit_breaker_check` (collectFees refused
under a token breaker), `standing_return_unlisted` (cancelStanding's reply does not reach the row that returned the
order's input).

### Owner locks (`test/py/a43_locks.py`)

Pass: 7 of 7 lines. (1) Locked until T: removeLiquidity refused at T - 1 s with the lock named, accepted at T.
(2) collectFees accepted while locked. (3) A shorter `until` refused; an equal or later one accepted. (4) A lock with
no end refuses every later lockPosition and every removal, also after an upgrade. (5) A stranger's lockPosition and a
lock on a launch's position refused. (6) Each lock is a journal row; PositionView shows it; every lock reads the same
after an upgrade. (7) The lock entry is gone once the position is emptied. Plants, each red: `lock_no_time_check`,
`lock_shorten`.

### Launcher shares (`test/py/a43_share.py`)

Two worlds run the same pool, position and swaps, one opened with a launcher's share. Pass: 6 of 6 lines. (1) DAO book
change + share = the pool's DAO part at collection, to the unit; share = floor(part x bps / 10,000). (2) Every LP fee
is equal in both worlds. (3) An unregistered caller's share, and bps over the launcher's cap or over
maxLauncherShareBps, refused. (4) Only the share's account moves it; registering the launcher again with a higher cap
leaves the pool's bps unchanged. (5) collectShare at or below the ledger fee refused and the share kept; collectShare
works while paused. (6) Books equal the ledgers in both worlds after every step; the share reads the same after an
upgrade. Plants, each red: `share_from_lp`, `share_index_stale`.

### Settling doubt (`test/py/a43_settle.py`)

A token whose ledger runs a module not on `ledgerModules`: a payout found absent after doubt gets no repeat. In each
world the token's ledger is upgraded, while no call is in flight, to a module not on the list, as its controller
would. Pass: 10 of 10 lines, among them: not applied (d = 0) leaves the payout to governance with no transfer, and pays
it once from its block if the first request applies afterwards; applied alone (d = its amount) marks it paid with the
journal row of the reading and no second transfer; a 1-unit gift before the reading, or two doubtful payouts with one
applied, leave everything to governance; the module back on `ledgerModules` resumes repeats, each payout paid once; no
reading while a payout in the token is in flight. (8) A payout repeated after doubt is on the duplicate watch: with the
module listed and a larger payout in flight (so the audit alone cannot stop the token), the first request applies
late on a ledger that no longer deduplicates, and the second block stops the token ("two blocks") before the audit.
(5) A token stopped by the ledger audit is never read this way: the token is in noRepeat with a payout in doubt, its
ledger loses funds from the exchange's account (`.build/ledger-loses-funds.wasm`, a test ledger built with one more
method, `loseFunds`), the audit stops the token, and no reading or settlement follows. Plants, each red:
`settle_any_d`, `settle_in_flight`, `settle_audit_stop`, `settle_resend_d0`, `window_resend_norepeat`,
`resent_not_watched`, `dup_no_stop`.

### Replies, refusal codes and exactly-once keys (`test/py/a43_opid.py`, `test/py/refuse_codes.py`, `test/py/err_before_write.py`)

`a43_opid`, pass: 6 of 6 lines. A swap with an opId called again, again after an upgrade, and read through getByOp
gives one row, one set of legs and the same receipt; two calls with one key submitted together make one row; another
caller's key is another operation; removeLiquidity, collectFees, lockPosition and takeClaim called twice with a key
write nothing the second time and return the first reply; every outcome matches the legs and every leg's status is
set; every `#err` text starts with a code, and a refused entry keeps no key. Plant, red: `opid_no_lookup`.
`refuse_codes`, pass: every refusal text of the update methods gets a code from `src/Refuse.mo` (computed by the
module itself), and a coded text keeps its code. `err_before_write`, pass: no `#err` reply after the first money or
journal write of its method (a static check of `src/Exchange.mo`).

### Kept price history (`test/py/a43_history.py`, `test/py/history_check.py`)

`a43_history`, pass: 6 of 6 lines. (1) A direct swap writes one log row on its pool, a two-pool swap one row on each
pool with the same row id, a cleared round one round row. (2) Across 30 hours of swaps, the hourly and daily candles
recomputed from the log equal the stored ones; the open bucket ends the list. (3) Logs, candles and sizes read the same
after an upgrade. (4) With `historyArchiveBytes` at its smallest, the sweep moves whole pages to an archive canister;
every pool's log read through the redirects equals the read before the move, also after an upgrade and more rows.
(5) Every finished row's outcome reads the same from getRow after compaction. (6) No log row field is a principal.
Gate 1 and gate 3 also check the history (`history_check.py`; gate 3 compares each swap-log row with v3-core's Swap
event). Plants, each red: `log_skip_step`, `candle_wrong_close`, `archive_drop_page`.

### Route search bounds (`test/py/route_worst.py`, `test/py/route_choice.py`, `test/py/rangeidx.py`)

`route_worst`: 84 pools, every candidate route walking its full tick cap. Pass: the worst unrouted swap stays within
the update message's instruction limit with no trap, at the default tick cap of 200. `route_choice`: seeded swaps on
ordinary markets. Pass: the chosen route is the best exact quote of the shortlist; when the unbounded search's choice
is in the shortlist, the outputs are identical; the setting's bounds 1 and 32 hold. `rangeidx`: the compacted-row
index; every getRow after compaction equals the answer of a build without the index. Plants, each red: `route_no_budget`
and `route_unbounded` on `route_worst`; `index_cleared` on `rangeidx`. `route_no_shortlist` is measured, not a plant.

### Ingress inspect and the standing fee (`test/py/inspect_lint.py`, `test/py/standing_fee.py`)

`inspect_lint`, pass: every update method of the module's candid has an explicit arm in `src/Exchange.mo`'s inspect,
and the last arm refuses. Plants, each red: `inspect_arm_missing`, `inspect_default_open`. `standing_fee` computes every
expected standing fee by hand from the rule (reserve ceil(g x standingFeeBps / 10,000); fee = reserve less its returned
part). Pass on this build, all three cases: `free` (ledger fee 0, 0 bps: every execution fee 0, the DAO book unchanged,
books equal the ledgers); `by_hand` (10 and 100 bps: each execution's reserve, input and fee equal the rule, and the
amounts whose output is 0 on the case's pool, 2 and 3, are refused at placement with nothing pulled); `one_unit` (a
1-unit order of each kind is refused at placement; four placed on the previous release's module, `XC_FROM`, and
carried across the upgrade each close "below the ledger fee" with the unit returned, no fee and no execution).
Plant, red on `by_hand`: `standing_fee_floor`.

### Plants for the lessons lines

Each changes one rule; the named line must be red on it: `swap_keeps_args.py` (ML-37), `allowance_refusal_takes_row_id.py`
(ML-37w), `refusal_takes_row_id.py` (ML-C6), `clear_one_per_pass.py` (ML-01), `compress_truncate.py` (ML-C4),
`fmt_id_unbounded.py` (ML-40), `inspect_no_arg_bound.py` (ML-08), `keep_caller_blob.py` (ML-04), `limit_used_all.py`
(ML-C8), `protocol_fee_round_up.py` (ML-C3, C5, C10).

---

### Listing by a launcher (`test/py/a58_listing.py`)

Pass: 6 of 6 lines. (1) A launcher with `canList` lists a token whose module is on `ledgerModules`; the token's view
and a journal row name the launcher. (2) Refused with nothing written (token list, launchers and row count unchanged):
a launcher without `canList`, a caller that is no launcher, a ledger whose module is not on the list, a ledger whose
block log does not answer, a token already listed, a delisted token. (3) Two listings of one ledger in the same round
make one token and one listing row; the other reply is "already listed". (4) `maxLaunchListingsPerDay`: a money
setting within 1 to 100; once it is 2, a launcher's third listing in 24 hours is refused with nothing written, and 24
hours after the first it lists. (5) The DAO keeps delisting, relisting and the smallest position of a token a launcher
listed; a removed launcher lists nothing more. (6) An upgrade from the previous release keeps every token and
launcher. Plants, each red: `list_no_canlist`, `list_no_module_check`, `list_no_recheck`, `list_relist_ok`.

### Reservations (`test/py/a58_reserve.py`)

Pass: 5 of 5 lines. (1) While a reservation holds, another caller's opening of a pool with the token is refused at
entry with nothing pulled, at every fee level, against the launch quote token and against another token; the holder
opens all three fee levels, and anyone joins a pool the holder opened. (2) A reservation made while an opening's
payment is held at the ledger: the commit refuses the opening, the deposit comes back in full, no pool is made, and
the books equal the ledgers. (3) After a release by the holder, and after the reservation ends, anyone opens; a
release by another caller, or with no reservation, is refused. (4) `maxReserveSec`: a money setting within 1 hour to
30 days; a launcher's listing reserves for it; a DAO reservation above it is refused; a reservation is never
lengthened nor given to another holder, it can be shortened, and 0 seconds ends it. (5) An upgrade from the previous
release keeps every pool and the books. Plants, each red: `reserve_no_commit_check`, `reserve_per_pair`,
`reserve_ignore_expiry`.

### Adding to a position (`test/py/a58_increase.py`)

Pass: 4 of 4 lines. (1) The differential against v3-core (gate 2 above). (2) The position's basis grows by what was
used, no new position is made, an owner at its position cap still adds, and the same `opId` returns the same receipt
with one row. (3) It works under an owner lock; refused with nothing pulled: a stranger, a launch's locked position,
deposits paused, a delisted token, a stopped pool. (4) A position made before the upgrade from the previous release is
added to after it; books equal the ledgers. Plant, red: `increase_drops_fee_credit`.

### Position transfers (`test/py/a58_transfer.py`)

Pass: 5 of 5 lines. (1) After the accept the new owner collects and removes and the old owner is refused; fees earned
before the transfer are paid to the new owner; both owners' position lists move; the accept's row carries
`#transferred`. (2) An owner lock stays with the position: the new owner's removal and a shorter lock are refused. (3)
Refused: an offer by someone who is not the owner, and its accept; an offer of a launch's locked position; an accept by
a stranger; an accept after the offer is withdrawn; an accept over the recipient's position cap (the offer stays); an
accept after a removal emptied the position; an accept by the first principal after a new offer to another. (4) No
token moves on an offer or an accept, and the books equal the ledgers. (5) An upgrade from the previous release keeps
every position and its owner, and a position made before it is transferred after it. Plants, each red:
`accept_no_offer_check`, `accept_no_cap_check`, `transfer_keeps_old_index`, `offer_no_owner_check`.

### Per-owner position caps (`test/py/a58_cap.py <run_dir> [n]`)

Pass: 4 of 4 lines. (1) An owner with a DAO cap of 100,000 adds past `maxPositionsPerOwner` (500) up to 100,000
through the normal `addLiquidity` path, and the next add is refused; an owner without one is refused at 500; a
recipient's cap is the one `acceptPosition` checks. (2) The validator refuses a cap of 0 or above 100,000, the
anonymous owner, and clearing a cap that is not set, and states the old cap, the new one and the positions held; only
governance calls the method; clearing returns the owner to `maxPositionsPerOwner` with its positions kept. (3) At
100,000 positions of one owner (n, default 100,000), `myPositions` (first, middle and last page), `getPosition` and
`positionCap`, measured through a calling canister: each under the query instruction limit and within 2x of the same
read at 1 position. (4) The cap survives an upgrade, and after an upgrade from the previous release a cap can be set.
Plant, red: `cap_ignored`.

### Ledger modules in use (`test/py/a58_modules.py`)

Pass: 4 of 4 lines. (1) A listing records the module its ledger runs (`TokenView.moduleHash`); a later read records
the module the ledger runs then. (2) A `ledgerModules` change that leaves out a module a token's ledger was last read
as is refused, by the validator and by the method, naming the module and the token; a delisted token's module stays
too; a module no token uses is removed. (3) The record is kept over an upgrade. (4) After the upgrade from the previous
release, tokens listed before have no record, and the first `ledgerModules` change judged reads their modules. Plants,
each red: `list_no_module_record`, `modules_ignore_tokens`, `unrecorded_not_read`.

### New ledger releases (`tools/ledger_releases.py`, `test/py/ledger_release_check.py`)

`ledger_release_check.py <module> <icrc|test> <run_dir>` runs one ledger module in PocketIC. Pass: 4 of 4 lines. (1)
The same `icrc1_transfer` sent twice is refused as `Duplicate`, with one block. (2) The same for
`icrc2_transfer_from`. (3) The block log reads back every block. (4) The exchange lists the module, pays out and pulls
through it, and its books equal the ledger. `tools/ledger_releases.py` takes the DFINITY `ledger-suite-icrc-*`
releases and the SNS ledger SNS-W publishes, checks each file against the release's `SHA256SUMS` and its notes, reports a
module already on `ledgerModules` as listed, runs the check on each new one, and drafts the DAO vote for function
1201 for each that passes. `.github/workflows/ledger-releases.yml` runs it each week. Results on the last three releases
are in `VERIFICATION.md`. Plant, red on lines 1 to 3 and given no draft: `ledger_applies_repeat` (the test ledger with
deduplication compiled off, `.build/ledger-applies-repeat.wasm`).

### The notice before an upgrade (`test/py/a58_notice.py`)

The cases upgrade straight through `install_code`, as SNS root does. Pass: 4 of 4 lines. (1) With no notice the
upgrade is refused and the exchange answers as before, its module hash and state unchanged, and is not left unable to
upgrade; an upgrade from the previous release, whose `preupgrade` has no such rule, goes through. (2)
`dao_announce_upgrade`: the notice shows the module's SHA-256 and opens `upgradeNoticeSec` later; an upgrade inside the
window is refused; at the opening it goes through with state kept and the notice cleared, and the next upgrade needs a
notice of its own. (3) `dao_open_upgrade_now`: through at once, the validator states the reason, the notice cleared.
(4) Both validators refuse a hash that is not 32 bytes and an empty reason; only governance calls the methods;
`upgradeNoticeSec` within 3 to 14 days, and a change to 3 days sets the next window. Plants, each red:
`preupgrade_always_passes`, `notice_survives_upgrade`, `opens_at_ignores_setting`.

### The cycles reserve (`test/py/a61_lowcycles.py`)

The balance is put under the line by setting `cyclesReserve` above it, in the world of `exit10.py` with every exit
ready. Pass: 3 of 3 lines. (1) Each of the seven entries that take a deposit or add work (`swap` at the instant size
and at the round size, `addLiquidity`, `increaseLiquidity`, `placeStanding`, `launch`, `launchBuy`,
`launcherListToken`) replies `E_LOW_CYCLES`; no row is written, no ledger has a new block, the caller's balances are
unchanged, the books equal the ledgers, and `meters().cycles` shows `refusing`. (2) Each of the eight exits (cancel an
order in a round, remove all, remove part, collect fees, take a claim, merge claims, sell back to the launch curve,
cancel a standing order) commits, and every payout is delivered by the sweep, one ledger block per paid payout with
its amount to the unit. (3) After a top-up `refusing` is false and the entries work again. Mutation tests, each red:
`lowcycles_refuses_withdraw` (an exit refused), `lowcycles_pulls_first` (the check after the pull),
`lowcycles_no_check`.

### Entries while busy (`test/py/entries_while_busy.py`)

The IC holds cycles for each call out until its reply, and the exchange's own balance reads net of them; the sweep
spends what is above its headroom on lanes, and entries are refused under `cyclesReserve`. The probe build
`test/probes/cycles_burn.py` spends the balance to the case's figure; 300 pulls held by `errBusy` are let through with
every ledger call answering after 2 rounds, and every pass a second account sends a swap. Pass: 2 of 2 cases.
(A) At 3.29 TC: no swap is refused for low cycles while the backlog drains, and every pull is credited.
(B) 0.1 TC under the reserve: every swap is refused with `E_LOW_CYCLES`, a withdrawal is paid in its own message, the
held pulls wait (a pass reached by the wake-up starts its first lane from about 1.05 TC), and after a top-up to the
reserve plus 0.5 TC every pull is credited. Books equal ledger balances and the ledgers' blocks match, in both cases.

### Timers set by work (`test/py/a61_timers.py`, `test/py/a61_idle.py`)

Pass: 4 of 4 lines. (1) Idle for 1,800 s: no sweep, round or standing message, 3 housekeeping passes, no timer set.
(2) Each kind of work sets its timer and the timer stops when the work is done: a round order (every clear within 2 s
of its due time, one timer run per clear), a pull and a payout the ledger refuses once (each done within 15 s), a limit
order filled after a price move (within the price average's window plus 15 s), a scheduled order (within 3 s of its
time). No call is made to the exchange while the work is waited for. (3) An upgrade with every kind waiting (a round,
refused pulls and payouts, a limit order, a scheduled order, a pending setting), from the same build and from the
previous release: after the upgrade every item finishes, the pull and payout within 15 s of the ledger answering, the
limit order within the price average's window after the last price change, the scheduled order within 3 s of its
time, the setting within 6 s of its time. (4) The exchange is frozen (its freezing
threshold raised over its balance) for 300 s with a round open and a refused pull, past the round's due time; the
ledger's call count shows no sweep ran. After the top-up, with no call to the exchange, the pull is taken and the
round clears within 90 s, and the order then fills with every clear on time. Mutation tests, each red:
`timer_not_rearmed_postupgrade` (3), `sweep_disarms_with_queue`, `round_timer_never_armed`, `standing_price_unchecked`
(2). `a61_idle.py` measures the cycles burned and the timer messages over 1,200 s at one-second steps: idle, with one
standing order, and with one round order.

### Fewer messages (`test/py/fewer_messages.py`, `test/py/wake_walk.py`)

Pass: 3 of 3 lines of `fewer_messages.py` and the walk. (1) `backoff`: a pull the ledger answers "busy" for 7,200 s of
clock, with no call to the exchange: the ledger counts 8 to 11 calls of the pull (the swap's own attempt, then 5 s,
5 s, 30 s, 2 min, 5 min, 15 min and every 30 min), the exchange wakes at most 30 times (`costMeter().wakes`), and the
pull is credited at its next try once the ledger answers, with one block. (2) `doors`: with nothing behind, 250
ingress calls each of `runSweep`, `clearRounds`, `activateSettings` and `forwardDaoFees`, from the anonymous principal
and 249 others, are all refused by the inspect; the state hash is unchanged and the balance falls by at most 1 M
cycles; governance's calls go through. (3) `trap`, on the probe build `test/probes/lane_trap.py` (`labTrapRow`,
governance only) with `maxInFlightPerToken` 1, so a token's items share one lane: of three held swaps the middle row
traps at the start of its work; within 600 s the other two are credited (the lane's items are worked alone at their
next try) and over the next 3,600 s the marked row's lane traps at most 3 times; unmarked, it is credited by its next
try plus 60 s; one block per pull, `blockcheck` 0 findings, books equal. The walk, `wake_walk.py`, runs on the probe
build `test/probes/cycles_burn.py` (`labBurn`, governance only): the balance is burned to 1,000 B, 995 B, ... 0 B above
the freezing reserve with the threshold at its value (30 days), and at each step the clock goes to the next wake-up.
A step with no wake-up is a stop: 2,000 B are added; the stop is "back" when the exchange wakes by itself within 30 s,
"revived" when it does not and, past the doors' 120 s, one call (anonymous `runSweep`, governance `activateSettings`,
anonymous `clearRounds`, in turn) brings the wake-ups back with no further call. RED: a stop neither back nor revived.
After the walk the held pull is credited at its next try. Measured: the IC uses up a global timer that comes due while
the balance is 164 to 165 B above the reserve, without running it (a canister whose handler only counts and re-arms
loses it at the same point); below that the timer is held and runs after the top-up. Mutation tests, each red:
`backoff_flat` (1), `door_open_to_anyone` (2), `lane_suspects_off` (3, on the probe build), `wake_not_replaced` (the
walk, on the probe build).

### The large-order default (`test/py/a61_large.py`)

Pass: 3 of 3 lines. (1) A fresh install has `largeOrderBps` 500 and `daoFeeDen` 5; the validator refuses 9 and 1001
and accepts 10 and 1000. (2) On a full-range pool of 1,000 and 1,000, a swap moving the price 4.9% (490 bps on the
squared price) fills at once. (3) On the same pool, a swap moving it 5.1% waits in the pool's round and fills at the
clear.

On a build with the two-round rule (`getRoundSettings`) the lines read: (1) `largeOrderBps` stays in the settings
record at 500 and every change naming it is refused as retired; `roundEntryBps` 5,000 and `maxRounds` 2 at a fresh
install, the validator refuses `roundEntryBps` 9 and 9,001 and `maxRounds` 0 and 51 and accepts 10, 9,000, 1 and 50;
(2) a swap taking 48.5% of the reserve of the coin it takes out fills at once; (3) one taking 51.5% waits for the round.

### Large orders and the two-round rule (`test/py/rounds_cap.py`)

An order is large when its output from the first pool is at least `roundEntryBps` of that pool's reserve of the coin
taken out. At its `maxRounds`-th clear, its rest trades first, as its own swap, to the order's own price limit; the
round's batch runs after it, and anything past the limit comes back. Run with `XC_WASM`, `XC_UPGRADE_WASM` (its steady
twin) and `XC_OLD_WASM` (the build before the rule). The other harnesses install with `ROUNDS_COMPAT` (test/py/xc.py:
an order taking 2.4% of a side is large, which on an even range is the retired 5% move, and up to 50 rounds), so they
see rounds as they were written for.

| Line | Check | Pass | Broken version |
|---|---|---|---|
| 1 | 48.5% and 51.5% of the reserve; the 60% order with `roundEntryBps` 9,000 | at once; in the round; at once | `test/plants/rc_entry_from_input.py` (the share is taken on the input) |
| 2 | a 60% order on a pool of 1,000 and 1,000 | carried after the first clear (rounds 1); done after the second, one output leg, no carry, no round open; output the instant swap's less at most 2 units; balances equal legs; books equal | `test/plants/rc_max_rounds_fixed.py` (a fixed 50 rounds) |
| 3 | the same order with a limit at half the price | the rest fills to the limit, the unfilled part comes back as one leg, the pool at or above the limit, balances equal legs, books equal | — |
| 4 | a small same-way swap and a small other-way swap while the big order's round is open | the same-way one waits for the round after; the other-way one trades at once; the joiner's round trip (sell back all it bought) loses token0; the big order's output at least line 2's | `test/plants/rc_rest_after_batch.py` (the rest after the batch: the joiner's round trip gains) |
| 5 | `maxRounds` 1 | the order ends at its first clear as its own swap, the instant output within a unit | `rc_max_rounds_fixed.py` |
| 6 | `dao_settings` `roundEntryBps` 6,000, `maxRounds` 3 | pending, then current after the delay; a 55% order then fills at once | — |
| 7 | an order carried twice on the build before the rule (`largeOrderBps` 10), upgraded to this build | `getRoundSettings` gives the install argument's values; its next clear ends it with one output leg; balances equal legs; books equal | `rc_max_rounds_fixed.py` |

Proof M9 is unchanged by the rule: a round's band is still three times the fee, and the rest that ends an order trades
before the batch, so no member of the batch shares its price.

### Opening at the market price (`test/py/pool_open_market.py`)

A new pool of two coins that both have a market price opens at that price, read when it opens (`openAtMarket`); the
price the opener names counts only when a coin of the pair has none, and then the first deposit sets it. A coin has a
market price when it is a dollar coin, a feed asset, the pool fee token with its MENES/ICP pool set, or priced by one of
the exchange's own pools. The price must be read within `priceMaxAgeSec`, or the opening is refused with nothing taken:
an old price is never used, nor the opener's. After a reading that missed, the next one waits 60 s, doubling with each
further miss up to `priceMaxAgeSec`. Run with `XC_WASM`.

| Line | Check | Pass | Broken version |
|---|---|---|---|
| 1 | ICP + dollar coin, opener names ICP at $1.20, feed $2.00 | opens at the price computed from the two market prices (Python reference from the same integers), not the opener's | `test/plants/pom_market_ignored.py` (the opener's price) |
| 2 | the same pair at another fee level, opener names $5.00 | opens at the market price | `pom_market_ignored.py` |
| 3 | MENES + dollar coin, opener names MENES at $1.00 | opens at MENES's market price (MENES/ICP pool times ICP's rate) | `pom_market_ignored.py` |
| 4 | ICP + X and X + Y (X, Y without a market price) | open at exactly the opener's price | — |
| 5 | the feed failed 400 s ago | ICP + dollar coin and MENES + dollar coin refused at entry ("the market price of ICP / MEN could not be read"), nothing written, no balance moved, no pool; within 60 s of the last miss, still refused with no new read; after it, opens at the market price | `pom_market_ignored.py`, `pom_stale_ok.py` (an old price is used), `pom_no_retry.py` (a miss waits `priceMaxAgeSec`) |
| 6 | a feed that never answered | ICP + dollar coin refused; dollar coin + X opens at the opener's price | `pom_availability_only.py` (a coin counts as priced only while a price is at hand) |
| 7 | the MENES/ICP pool paused | MENES + dollar coin refused | `pom_availability_only.py` |
| 8 | openings tried every 30 s for 10 minutes on a feed that stays down | the feed read 4 times, at 0, 60, 180 and 420 s | `pom_retry_flat.py` (a miss always waits 60 s) |

`test/py/pool_open_fee.py` line 11 opens ICP + an unknown coin on the failed feed (the fee still uses the last rate);
a pair of two market-priced coins is refused there, as line 5 above.

## Formal checks

### SMT (`proofs/smt/`)

`python3 proofs/smt/run.py` runs every script and prints each statement's status. On z3 4.13.0 every statement gives
the status below. Three statements are "unknown" as one formula within the 600 s limit and are proved as a chain of
lemmas in `m4_lemmas.py`: M2's width monotonicity of amount0 rounded up, and M4's two exact-input statements (input
plus fee at most the amount remaining; the next price between the current price and the target). On z3 5.4.1, M9c2
also stays "unknown".

| Line | Script | Pass | Broken version |
|---|---|---|---|
| M1 | `m1_muldiv.py`, `m1_fullmath.py` | every statement unsat | planted transcription error: sat |
| M2 | `m2_amount_delta.py` | unsat (width monotonicity of amount0 rounded up: via the lemma chain) | sat |
| M3 | `m34_swap_step.py`, `m34_plants.py`, `m3m4_output.py` | unsat | sat |
| M4 | `m4_lemmas.py`, `m3m4_output.py` | the lemma chains unsat, every glue's hypotheses satisfiable | plant (fee not taken; no cap) sat |
| M6 | `m6_tick.py`, `m6_boundaries.py` | monotonicity unsat; every tick boundary right on the transcription | sat |
| M7 | `m7_curve.py` | unsat on the states the curve reaches; the general statement sat, as expected | sat |
| M8 | `m8_round.py` | 130 statements unsat | sat |
| M9 | `m9_band.py` | (a), (c) unsat; (b) sat | sat |
| vectors | `vectors.py` | each transcription equals `test/py/v3ref.py` on 2,000 vectors per function | the plants differ |

### TLA+ (`proofs/tla/`)

| Config | Property | Pass |
|---|---|---|
| `safety.cfg`, `safety-finally.cfg` | `TypeOK`, `Safety` | no violation; the bounds and state counts printed |
| `live.cfg`, `live-traps-finally.cfg` | `EveryItemEnds` | holds |
| `live-traps.cfg` | `EveryItemEnds` without the outer `finally` | violated: an item stays "sending" |
| `no-ic1.cfg` | `Safety` without assumption IC-1 | violated |
| `plant-noproof.cfg` | `Safety` with the doubt rule's block search removed | violated |
| `plant-noproof-leg.cfg`, `plant-noproof-leg-double.cfg` | the same, payouts only | holds: the block search before a repeat finds the block first |
| `plant-noproof-leg-41.cfg`, `plant-noproof-leg-double-41.cfg` | the same, with the search only after doubt (`SearchUnknown = FALSE`) | violated |
| `safety-nodedup.cfg` | `TypeOK`, `Safety` on a ledger that does not refuse a repeat (`Dedup = FALSE`) | holds |
| `nodedup-late.cfg` | `NoDouble`, `Dedup = FALSE` and IC-1 dropped | violated |
| `live-nodedup-late.cfg` | `DoubleDetected`: every second block for one memo trips the breaker | no verdict: the temporal check did not finish within 12 h (26,291,920 distinct states) |
| `plant-resend-nodedup.cfg`, `plant-unknown-resend-nodedup.cfg` | `NoDouble`, `Dedup = FALSE`, a repeat with no search / the search only after doubt | violated |

### Trace validation (TV)

| Line | Test | Pass | Broken version |
|---|---|---|---|
| TV-0 | `test/py/tracecheck_selftest.py`: hand-written traces with known verdicts (`test/tv/selftest-cases.json`) | every verdict as written | the cases include traces that must be rejected |
| TV-1 | gates 4, 8, 9 and 10 run with `XC_TRACE=<dir>`, then `test/py/tracecheck.py` | every trace accepted | |
| TV-2 | `test/py/tv2.py` (gate 4's R7 alone, traced), then `test/py/tv2_line2.py` | `accept` on the exchange | the commit "Deposits sized at entry…" (R7's gap): `reject`, at the leg's re-queue, before the line with the second payout |

---

## Running

`tools/setup.sh` fetches every tool and module named below, each checked against a pinned SHA-256, and builds the
modules; `source tools/env.sh` then sets the paths (`VERIFICATION.md`, section "Release c2bd652d").

Build the modules once, then run a suite with the exchange's wasm in `XC_WASM`:

```sh
./test/build_modules.sh                                   # .build/*.wasm, with $MOC (BUILD.md)
XC_WASM=.build/exchange.wasm python3 test/py/regress.py .runs/regress
./test/run_gates.sh .build/exchange.wasm mybuild 04:regress 05:gate5 G:gate_g
```

- PocketIC: `pocket-ic-server` on `PATH`, or `POCKET_IC_BIN`. It binds unix sockets under `TMPDIR`, whose path must
  be short (under about 80 bytes); `run_gates.sh` uses `.tmp/` in the tree, or `GATE_TMPDIR`.
- Python packages: `ic-py` (the `ic` module) and `requests`.
- Gate 2 and gate 3: Foundry's `forge` and solc 0.7.6 in `oracle/foundry/bin/`, and v3-core at
  `oracle/V3_CORE_COMMIT` in `oracle/v3-core/`.
- SMT: `z3-solver` 4.13.0 in `tools/fv-venv/` (the statuses above are on 4.13.0; z3 5.4.1 leaves
  M9c2 "unknown" within the 600 s limit). TLA+ and trace validation: Java and `tools/tla/tla2tools.jar`.
- Launch tests (and the B2 and B5 lines, which open launches): the ICRC-ME ledger module (`Menese-Protocol/ICRC-ME`) at
  `.build/icrc_me.wasm`; `VERIFICATION.md` gives the SHA-256 of the one used for the results. The ICP
  ledger tests: the released ICP ledger wasm at `pocket-ic/ledger.wasm.gz`, pinned by hash in `test/py/icpx.py`.
- Gate G: the SNS governance interface at `.build/sns/sns_governance.did`, and the DAO's fee-splitter module at
  `.build/splitter.wasm` (pinned by hash in `test/py/gate_g.py`).
- Gate 9's stage "an open round left by a build that kept no round flow": that build at `.build/exchange-prev.wasm`
  (or `XC_PREV_WASM`), built with `build.sh` from the `src/` of the commit "Governance through the DAO's generic
  functions, and the DAO package".
- The suites built on `test/py/gate_g.py` (among them the exits, locks and shares suites)
  read the ICRC-ME module at `.build/icrc_me.wasm` too. `a43_settle.py` makes its second ledger module from
  `.build/fault_ledger.wasm` itself and reads `.build/ledger-loses-funds.wasm`; `a58_modules.py` and the release
  check's plant read `.build/ledger-applies-repeat.wasm`. `test/build_modules.sh` builds both test ledger variants.
- Upgrades in the suites: a build that carries a one-way migration (this one: `exchange.wasm`, `BUILD.md`) cannot be
  upgraded to itself. Set `XC_UPGRADE_WASM` to its steady form (`./build.sh --steady src/Exchange.mo
  .build/exchange-steady.wasm`), and every upgrade in a suite goes to that module. Every upgrade of the exchange in a
  suite takes the normal path: the test world gives the notice (`dao_announce_upgrade`) when it is made and waits the
  window out on the PocketIC clock before any case builds state, and the IC's memory charge for that time is let land
  first, so that no case's cost measure counts it; `a58_notice.py` gives each notice itself.
- A plant: copy the tree, run the plant on the copy (`B_ROOT=<copy> python3 test/plants/<plant>.py`, or with the
  tree as its argument where its docstring says so), build the copy, and run the test on that wasm.

`VERIFICATION.md` lists the exact versions and hashes used for the results on this commit.
