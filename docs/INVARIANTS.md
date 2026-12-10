# Invariants

Rules the exchange keeps across upgrades. Changing any of them is a breaking change: an upgrade that changes one
says so in its release notes and in the DAO vote that installs it.

## Exits

The exits are `removeLiquidity`, `collectFees`, `takeClaim`, `mergeClaims`, `cancelOrder`, `collectShare` and
selling back to a launch curve (`launchSell`).

1. **An exit always commits.** Whatever the pause, a pool's breaker, a token's breaker or a token's delisting, an
   exit that its owner is entitled to is accepted: the position is burned or its fees are taken out, the order is
   cancelled, and the payouts (legs) are written in the same message. No setting, breaker or governance action
   refuses an exit.
2. **A payout's delivery waits only in two named cases.**
   - *Doubt to a ledger whose module is no longer listed.* A payout whose first attempt's outcome is unknown, to a
     ledger whose module is not on `ledgerModules` any more, is not repeated until that doubt is settled: by the
     module returning to the list, by a balance reading, or by governance. The balance reading is taken only when
     nothing else is in flight in that token: when the exchange's books minus the ledger balance equal the sum of the
     doubtful payouts, each is marked paid; any other difference leaves them for governance. The reading never sends
     a payout. `getReconciliations` shows each token's last reading.
   - *A ledger audit shortfall, or a payout found applied twice.* When a token's ledger holds less than the
     exchange's books, or the duplicate watch finds a second block for one payout, that token's payouts
     stop until governance clears its breaker: paying from a short ledger would let the first claimants take the
     others' tokens.
   In every other state a written payout is sent by the next sweep.
3. **What an exit refuses** is only what is not the caller's to take: a position or claim of someone else, a
   position under a launch lock or an owner's time lock, an amount at or below the ledger fee (it stays owed and
   is paid with the next payout in that token).

Checked by `test/py/a43_exits.py`: each exit under the 16 combinations of pause, pool breaker, token breaker and
delisting, before and after an upgrade.
