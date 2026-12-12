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
   In every other state a written payout is sent again at its next try (5 s after it is written, at most 30 minutes
   after the previous attempt), when the cycles balance covers the call.
3. **What an exit refuses** is only what is not the caller's to take: a position or claim of someone else, a
   position under a launch lock or an owner's time lock, an amount at or below the ledger fee (it stays owed and
   is paid with the next payout in that token).

Checked by `test/py/a43_exits.py`: each exit under the 16 combinations of pause, pool breaker, token breaker and
delisting, before and after an upgrade.

## Upgrades and the interface

4. **Every upgrade is announced first.** The exchange refuses an upgrade (its `preupgrade` fails, so the install
   leaves the running module and its state as they were) unless the DAO announced it and its window is open:
   `dao_announce_upgrade` (function 1210) names the module's SHA-256, and the window opens `upgradeNoticeSec` after the announcement
   (a money setting: 3 to 14 days, 7 by default). `getUpgradeNotice` shows the announced hash and the second the
   window opens. Each upgrade clears the notice. The one other door, `dao_open_upgrade_now` (function 1211), is a
   critical proposal (67% of the votes cast) that opens the window at once, for an emergency; anything less pauses
   the exchange (exits stay open, rule 1) and announces the upgrade. The check reads two stored fields and the time,
   with no call and no allocation, so an announced upgrade always passes it.
5. **The interface only grows.** No method, argument field, reply field or variant case that an integrator reads is
   removed or changed incompatibly. New methods, new optional argument fields, new reply fields and new reply variant
   cases may be added. A reply variant case read through an `opt` (for example a receipt's `outcome`) decodes as
   `null` in a client built against an earlier interface, as the Candid specification's rule for `opt` sets; every
   other case decodes as before. `dao/installed.did` is the interface of the module the DAO installed last (until the
   first installation, the release `c2bd652d`), and CI runs `didc check` of the built interface against it on every
   push: a breaking change fails the build.

Checked by `test/py/a58_notice.py` (rule 4: an upgrade with no notice, inside the window, at its opening, through the
emergency door, and the notice cleared after each) and by the `interface` step of `.github/workflows/verify.yml`
(rule 5).
