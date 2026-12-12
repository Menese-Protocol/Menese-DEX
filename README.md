# Menese DEX

A decentralized exchange that runs as one canister on the Internet Computer, written in Motoko and governed by the
MPV DAO (an SNS): concentrated-liquidity pools on Uniswap v3's arithmetic, routed swaps, batch rounds for large
orders, standing orders, and token launches on a bonding curve.

## What it does

- **Pools.** Concentrated or full-range liquidity on Uniswap v3-core's arithmetic (`src/math/`, `src/engine/Pool.mo`),
  at fee levels of 0.05%, 0.30% and 1.00%. The DAO's part is 1/5 of each pool fee (set at install, proposal 11:
  `daoFeeDen` = 5, also the module's built-in default); liquidity providers keep 4/5, earned on every swap as v3 fee
  growth over their ranges. The DAO's part is held in the pool and swept to the DAO book. A launcher the DAO
  registers can open a pool with a share of that pool's DAO part (at most `maxLauncherShareBps`, default 50% of
  it), fixed at the opening; the LPs' part is unchanged. `increaseLiquidity`
  adds to an existing position on its pool and range, as v3's mint to the same position: the fees it has earned are
  credited to it first, and no new position is made.
- **Owner locks.** `lockPosition` locks one of the caller's positions until a time, or with no end. A lock can only be
  extended; no one, governance included, can shorten or remove it. Fees can be collected while it holds.
- **Position transfers and caps.** A position moves to another owner in two steps: `offerPosition` names the new owner
  (or withdraws the offer), and nothing moves until that owner calls `acceptPosition`; `positionOffer` shows a
  position's open offer. The position keeps its range, liquidity, fees and lock, and the receipt's outcome is
  `#transferred`. A launch's locked position cannot be offered. Each owner holds at most `maxPositionsPerOwner`
  (default 500, at most 5,000) positions; `dao_set_position_cap` (function 1209) sets one owner's cap, 1 to 100,000,
  and `positionCap` shows an owner's cap and how many positions it holds.
- **Swaps.** Over one to three pools, through hub tokens (by default the ICP, ckUSDC, ckBTC and MENES ledgers; at most
  6). A swap with no route given ranks every candidate by a constant-cost estimate and plans the best `routePlans`
  (default 8) exactly, under an instruction budget; it takes the best of those (`src/Exchange.mo`).
- **Large orders and batch rounds.** A swap that would move the pool's price by more than `largeOrderBps` (default 5%)
  joins its pool's round (`roundSec`, default 15 s). In a round every order pays the pool fee on its whole amount, the
  two directions are netted, only the difference goes through the pool, and every order gets one rate. No order gets
  more than the same input would get at once; the units this cuts, and the dust of rounding, stay in the pool as
  fees. A round moves the price by at most 3 × the fee level. When that bound stops it, orders fill in arrival order
  and the rest carries into the next round, until it fills, its deadline passes (default 600 s, at most a day) or a
  fill misses its floor; a carried order's output is paid once, when it ends (`src/engine/Round.mo`).
- **Standing orders.** Limit, stop, trailing stop, DCA and scheduled swaps. The whole input is held in escrow at
  placement. Triggers read the pool's average price over a window (default 300 s), kept as a ring of observations,
  never the spot price. Each execution is a swap with the order's floor as its minimum; DCA slices and scheduled
  swaps go through the round, and DCA slice times after the first are drawn with `raw_rand`. An order can be cancelled
  at any time, also while trading is paused, and ends at its expiry (`src/engine/Standing.mo`, `src/Exchange.mo`).
- **Token launches.** The creator pays the launch fee (default 10 ICP) in the quote token (ICP). The exchange creates
  an ICRC-ME ledger for the new token and sells it on a bonding curve (curve fee 1%), opening with a round of
  `openingSec` (default 60 s) at one price. When the curve has raised `graduationTarget` (default 1,000 ICP), the token
  graduates into a pool at the 1.00% fee level whose liquidity stays locked; the creator receives `creatorFeeBps`
  (default 50%) of that pool's fees (`src/engine/Curve.mo`, `src/Exchange.mo`).
- **Tokens.** ICRC-1 and ICRC-2 ledgers, identified by canister id and listed by the DAO. A ledger is listed only when
  its module hash is on `ledgerModules` (defaults: the ICP, ckBTC and ckUSDC ledger modules as installed on 2026-11-28,
  and the ICRC-ME launch ledger module). The ICP ledger's blocks are read through its own `query_blocks` and archives
  (`src/IcpBlocks.mo`); every other listed ledger through ICRC-3 (`src/Exchange.mo`, `src/Ledger.mo`). The module each
  token's ledger was last read as is shown in its `moduleHash`, and stays on `ledgerModules` while the token is listed
  or delisted with exits still paying. A launcher the DAO registers with `canList` (function 1207) lists a new token
  itself with `launcherListToken`, under the same checks as a DAO listing, at most `maxLaunchListingsPerDay` (default
  10, 1 to 100) in any 24 hours; relisting, smallest positions and delisting stay with the DAO.
- **Reservations.** A new token's first pools can be reserved for one holder: a launcher's listing reserves them for
  the launcher, and a DAO listing may name a holder (`reserveFor`, function 1202). While the reservation holds, only
  its holder opens a pool with the token; it ends after `maxReserveSec` (default 7 days, 1 hour to 30 days), or earlier
  when the holder calls `releaseReservation`. A reservation is never lengthened.
- **Price history.** Every swap step and every cleared round is a fixed-width row in a stable-memory Region, with
  hourly and daily candles per pool (`src/History.mo`), read through `swapsPage` and `candlesPage`. Past
  `historyArchiveBytes` (default 4 GiB) the oldest rows move to an archive canister the exchange creates
  (`src/HistoryArchive.mo`).

## How it is designed

- **One canister.** `persistent actor class Exchange` in `src/Exchange.mo` holds every pool, request, order, launch
  and book in orthogonal persistence. The pure parts are modules: `src/engine/` (pools, rounds, the curve, standing
  orders, entry bounds), `src/math/`, `src/Settings.mo` (every setting with its default and hard bounds).
- **The payment journal.** Each request is a row. Its pulls (`icrc2_transfer_from`) are written before they are sent,
  each with a memo and a fixed `created_at_time`. Nothing else is written until the payment has arrived; the request
  then commits in one step with no `await`, after checking its price limit and minimum again. Payouts are legs, sent
  the same way. Each pull and payout has its own next try: 5 s after it is written, then 30 s, 2 min, 5 min, 15 min
  and every 30 min while the ledger refuses it or does not answer. A sweep runs when the first of them is due, takes at
  most 100 rows' pulls and 200 legs, and works them in lanes: one message works its items one after another, at most
  16 lanes a sweep, one for each 300 B of balance above 0.5 TC. An attempt whose
  outcome was not seen is settled from the ledger's blocks before anything is sent again, and a refusal is believed
  only when the blocks show no transfer. A leg that cannot be paid becomes a claim (`takeClaim`). For a token whose
  ledger module is not on `ledgerModules`, a payout in doubt is never sent again automatically: the token's breaker
  trips, and a balance reading only marks payouts paid when the difference matches them exactly. Finished rows older
  than `retentionSec` (default 7 days) are folded into a SHA-256 chain and removed; their outcomes stay readable.
- **Replies.** An `#err` reply comes before any money or journal write, so it means nothing moved and nothing is
  owed; its text starts with a code (`src/Refuse.mo`). A receipt carries the row's status and outcome, and each leg its
  status. `swap`, `addLiquidity`, `removeLiquidity`, `collectFees`, `takeClaim` and `lockPosition` take an optional key
  (`opId`): a second call with the same key gets the first reply and writes nothing; `getByOp` reads it.
- **Money across awaits.** Input waiting for a request, a round or a standing order is held in escrow. For every token,
  `books()` shows the exchange's ledger balance as pool reserves plus escrow plus what it owes. Money a request
  returns goes to the account it was pulled from. One attempt at a time per pull or payout, and at most
  `maxInFlightPerToken` (default 100) calls in flight per token.
- **Governance.** The governance principal, set at install, is the SNS governance canister. Settings, listings, the
  pause, breakers, the launch ledger module and payments from the DAO book change only through the `dao_*` methods
  (SNS generic functions 1200 to 1211), each with a validator that runs the same check as its target. Settings stay
  within the hard bounds of `src/Settings.mo` and take effect after `settingsDelaySec` (default 2 days). Every upgrade
  is announced first: `dao_announce_upgrade` (function 1210) names the new module's SHA-256, and the exchange refuses
  any upgrade until `upgradeNoticeSec` has passed (default 7 days, 3 to 14 days). `getUpgradeNotice` shows the
  announced hash and when the window opens, so the module the DAO votes to install can be checked against it; each
  upgrade clears the notice. `dao_open_upgrade_now` (function 1211), a critical DAO vote, opens the window at once for
  an emergency. `docs/INVARIANTS.md` gives the rules kept across upgrades. No method
  moves pool reserves, escrow or claims to governance or anyone else. Removing liquidity, collecting fees, cancelling
  an order, taking or merging a claim, selling back to a launch curve and collecting a share commit whatever the
  pause, breaker or listing state.
- **Limits that protect the canister.** The ingress gate refuses an update argument over 4,096 bytes from anyone but
  governance (a launch-module piece: 1,000,256). Every caller-sized number is bounded first (`src/engine/Bounds.mo`:
  amounts at most 2^256 − 1, ids below 2^64, deadlines at most a day). One swap hop crosses at most `tickCap`
  initialized ticks (default 200); a round holds at most `maxOrdersPerRound` orders (default 200), and each round
  clears in a message of its own. Pool reserves stay below 2^127. List replies come in pages of at most 1,000 items and
  1,000,000 bytes. The launch ledger module arrives in pieces of at most 1,000,000 bytes, each checked against the
  SHA-256 list the DAO approved. Every update method has its own arm in the ingress inspect, and the last arm refuses.
- **Timers set by work.** No timer runs on a schedule except one housekeeping pass every 10 minutes (the solvency
  audit of every listed token, fee forwarding, journal retention, the cycles meter). The sweep, each pool's round
  clear and the standing-order check are one-off timers, set by the work that needs them (a pull or payout waiting, a
  round's due time, a price move or an order's due time or expiry) and set again from stored state after an upgrade. An
  idle exchange runs 144 timer messages a day. `meters()` shows each timer, its runs and when it is next due;
  `costMeter()` counts the wake-ups, lanes, rows, payouts and passes of each kind.
- **Maintenance calls.** `runSweep` and `clearRounds` do their work for governance at any time and for any other
  caller only while the exchange is behind (a sweep, round, standing check or setting due more than 120 s ago); at
  other times they return at once. The ingress inspect admits these two and `activateSettings` from a caller other
  than governance only while the exchange is behind, and `forwardDaoFees` also while a forward is due, so a refused
  message costs the exchange nothing. `activateSettings` from governance also makes every waiting pull and payout due
  at once. After a top-up, one such call, or any update call, sets the exchange's wake-up again if the IC used it up
  while the balance was at the freezing line.
- **Cycles reserve.** When the balance is below `cyclesReserve`, every entry that takes a deposit or adds work (swap,
  adding liquidity, launches and launch buys, listing, standing orders) is refused with `E_LOW_CYCLES`, before
  anything is pulled. Exits, payouts, claims, cancels, reads and governance keep working: a withdrawal, cancel or
  claim pays in its own message. `meters().cycles.refusing` shows it. The reserve is 1 TC by default (1 TC to
  1,000 TC). The balance the exchange reads is net of the cycles the IC holds for its calls out until they answer
  (about 83 B each), so a sweep draining a backlog lowers it for a while; at 3.29 TC a sweep of 8 lanes held 1.44 TC
  and entries stayed open.
- **Reads by other canisters.** Reads whose cost grows with the state are not served to calls from other canisters;
  their paged forms and the heavy reads are sold through `paidRead` and `paidHistoryRead`, at fees that cover the
  exchange's own cost (`src/ReadFees.mo`). Queries stay free.

**Status:** not installed on any canister. Installation and configuration are the SNS proposals in `dao/`.

## Licence and credit

GNU General Public License v3.0 or later (`LICENSE`), copyright Menese Protocol. `NOTICE` credits Uniswap v3-core,
whose maths this exchange follows, FullMath (MIT) and the motoko-clmm port. `PROVENANCE.md` gives the lineage.
`compiler/` holds patches to upstream Motoko and keeps Motoko's own Apache-2.0 `LICENSE` and `NOTICE`.

## Build

```sh
MOC=<path to the release compiler> ./build.sh src/Exchange.mo .build/exchange.wasm
sha256sum .build/exchange.wasm
```

`BUILD.md` names the compiler and packages and gives the expected SHA-256 of the module and of its steady form. `compiler/rebuild-moc.sh` builds the
release compiler from upstream Motoko 1.4.1 and the patches in `compiler/`.
`tools/setup.sh` fetches every other tool and module the checks use, each checked against a pinned SHA-256
(`VERIFICATION.md`).

## Tests

`docs/INVARIANTS.md` states the rules kept across upgrades, among them that an exit always commits.
`docs/TESTS.md` lists every test and gate, its pass line and the broken build it must fail on, and how to run each.
`VERIFICATION.md` gives the results on this commit.
`.github/workflows/verify.yml` rebuilds the compiler and the module and runs the proofs and the test suites on
every push to `main` and every pull request.

## Repository

| Path | What |
|---|---|
| `src/` | the canister (`src/Exchange.mo`), the pool engine, rounds, standing orders, the launch curve, the maths |
| `test/` | the test suites (Python on PocketIC), test canisters, and the planted builds |
| `oracle/` | Uniswap v3-core in Foundry, the reference for the maths |
| `proofs/smt/` | SMT proofs (Z3) of the arithmetic |
| `proofs/tla/` | a TLA+ model of the payment journal, and trace validation against the code |
| `proofs/lean/` | Lean 4 proofs: the payment journal's safety for every finite world, and getTickAtSqrtRatio correct for every price (`proofs/lean/README.md`) |
| `dao/` | the SNS proposals that install and configure the exchange |
| `compiler/` | the release compiler: Motoko 1.4.1, three patches, and the script that rebuilds it to its SHA-256 |
| `tools/` | `setup.sh`, which fetches and checks the tools and modules; `env.sh`; the SMT and TLA+ checks |
| `.github/workflows/` | the continuous checks |
| `BUILD.md`, `build.sh` | how to build the canister and check its hash |
| `VERIFICATION.md` | how to reproduce the build and run the checks, and the results on this commit |
| `PROVENANCE.md` | where this work comes from, and the commit map |
| `docs/INVARIANTS.md` | the rules the exchange keeps across upgrades: exits |
| `docs/TESTS.md` | every test and gate |
