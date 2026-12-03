# Menese DEX

A decentralized exchange that runs as one canister on the Internet Computer, written in Motoko and governed by the
MPV DAO (an SNS): concentrated-liquidity pools on Uniswap v3's arithmetic, routed swaps, batch rounds for large
orders, standing orders, and token launches on a bonding curve.

## What it does

- **Pools.** Concentrated or full-range liquidity on Uniswap v3-core's arithmetic (`src/math/`, `src/engine/Pool.mo`),
  at fee levels of 0.05%, 0.30% and 1.00%. Liquidity providers earn the pool fee on every swap, as v3 fee growth over
  their ranges; the DAO's part is the fee divided by `daoFeeDen` (default 6), held in the pool and swept to the DAO
  book.
- **Swaps.** Over one to three pools, through hub tokens (by default the ICP, ckUSDC, ckBTC and MENES ledgers; at most
  6). A swap with no route given takes the best quote (`src/Exchange.mo`).
- **Large orders and batch rounds.** A swap that would move the pool's price by more than `largeOrderBps` (default 1%)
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
  (`src/IcpBlocks.mo`); every other listed ledger through ICRC-3 (`src/Exchange.mo`, `src/Ledger.mo`).

## How it is designed

- **One canister.** `persistent actor class Exchange` in `src/Exchange.mo` holds every pool, request, order, launch
  and book in orthogonal persistence. The pure parts are modules: `src/engine/` (pools, rounds, the curve, standing
  orders, entry bounds), `src/math/`, `src/Settings.mo` (every setting with its default and hard bounds).
- **The payment journal.** Each request is a row. Its pulls (`icrc2_transfer_from`) are written before they are sent,
  each with a memo and a fixed `created_at_time`. Nothing else is written until the payment has arrived; the request
  then commits in one step with no `await`, after checking its price limit and minimum again. Payouts are legs, sent
  the same way. A timer sweeps every 5 s and sends at most 100 rows' pulls and 200 legs a sweep. An attempt whose
  outcome was not seen is settled from the ledger's blocks before anything is sent again, and a refusal is believed
  only when the blocks show no transfer. A leg that cannot be paid becomes a claim (`takeClaim`). Finished rows older
  than `retentionSec` (default 7 days) are folded into a SHA-256 chain and removed.
- **Money across awaits.** Input waiting for a request, a round or a standing order is held in escrow. For every token,
  `books()` shows the exchange's ledger balance as pool reserves plus escrow plus what it owes. Money a request
  returns goes to the account it was pulled from. One attempt at a time per pull or payout, and at most
  `maxInFlightPerToken` (default 100) calls in flight per token.
- **Governance.** The governance principal, set at install, is the SNS governance canister. Settings, listings, the
  pause, breakers, the launch ledger module and payments from the DAO book change only through the `dao_*` methods
  (SNS generic functions 1200 to 1206), each with a validator that runs the same check as its target. Settings stay
  within the hard bounds of `src/Settings.mo` and take effect after `settingsDelaySec` (default 2 days). No method
  moves pool reserves, escrow or claims to governance or anyone else; removing liquidity, collecting fees, cancelling
  an order and taking a claim work while trading is paused.
- **Limits that protect the canister.** The ingress gate refuses an update argument over 4,096 bytes from anyone but
  governance (a launch-module piece: 1,000,256). Every caller-sized number is bounded first (`src/engine/Bounds.mo`:
  amounts at most 2^256 − 1, ids below 2^64, deadlines at most a day). One swap hop crosses at most `tickCap`
  initialized ticks (default 200); a round holds at most `maxOrdersPerRound` orders (default 200), and each round
  clears in a message of its own. Pool reserves stay below 2^127. List replies come in pages of at most 1,000 items and
  1,000,000 bytes. The launch ledger module arrives in pieces of at most 1,000,000 bytes, each checked against the
  SHA-256 list the DAO approved.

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

`BUILD.md` names the compiler and packages and gives the expected SHA-256. `compiler/rebuild-moc.sh` builds the
release compiler from upstream Motoko 1.4.1 and the patches in `compiler/`.

## Tests

`docs/TESTS.md` lists every test and gate, its pass line and the broken build it must fail on, and how to run each.
`VERIFICATION.md` gives the results on this commit.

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
| `BUILD.md`, `build.sh` | how to build the canister and check its hash |
| `VERIFICATION.md` | how to reproduce the build and run the checks, and the results on this commit |
| `PROVENANCE.md` | where this work comes from, and the commit map |
| `docs/TESTS.md` | every test and gate |
