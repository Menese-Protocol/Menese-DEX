# Provenance

## Lineage

| Work | Dates | Where | What this repository takes from it |
|---|---|---|---|
| motoko-clmm, by Abdelrahman Emad: a Motoko port of Uniswap V3 core maths (Q64.96 tick maths, sqrt-price maths, swap step, tick bitmap) | 21 Mar 2026 (3 commits) | `Aboodtt404/motoko-clmm` | the first three commits of this repository, verbatim: his author name, email, dates, messages and files |
| Menese CLMM: concentrated-liquidity maths, pool and router for Motoko | 27 Mar to May 2026 | `Menese-Protocol/Menese-CLMM` | its changes to the ported maths files, one commit per milestone with the original dates (commits 4 to 7); the findings of its review and operation, as the ML-C lessons tests (`test/py/lessons.py`) |
| The Menese exchange | from 26 Nov 2026 | the development record (private) | everything after commit 7 |

The exchange's maths (`src/math/`) was written to follow Uniswap v3-core word for word, starting from Menese CLMM's
TickMath. The exchange's first commits move the three ported modules (TickMath, SqrtPriceMath, SwapMath) to
`src/math/` and then replace them, so `git log --follow src/math/TickMath.mo` runs back through Menese CLMM to the
port.

Menese Protocol releases Menese CLMM's maths files under the GNU General Public License v3.0 or later for this
repository (`LICENSE`, `NOTICE`). The v3-core files the maths follows are available under GPL-2.0-or-later and are
used here under its "or later" terms.

## References the work is checked against

| Work | Where | How it enters this repository |
|---|---|---|
| Uniswap v3-core, unmodified, at the commit in `oracle/V3_CORE_COMMIT` | `Uniswap/v3-core` | the reference implementation of gate 2 and gate 3 (`oracle/`) and of the transcriptions in `proofs/smt/` |
| ICRC-ME: a self-indexing ICRC-1/2/3 ledger | `Menese-Protocol/ICRC-ME` (public) | the ledger module each launch installs, approved by the DAO by hash |
| The public multidex issue tracker (123 issues) | `dfinity/public-multidex` (MIT) | its issue classes are tested here as lessons tests and feature lines (`docs/TESTS.md`) |

## How the history was made

The development record holds every step of the work, including its run logs and review notes. This repository is
built from it by a scripted, rerunnable pipeline: the same source commit gives the same files and the same commit ids.

- Commits 1 to 3 are the motoko-clmm commits, unchanged.
- Commits 4 to 7 carry Menese CLMM's maths files at four milestones, with that repository's author dates.
- Each later commit is one milestone of the exchange, with the author date of the development commit it maps to.
  Its `src/` is the development record's `src/` at that commit. Its other files are the published form, added at the
  milestone that introduced them.
- In every file and commit message, personal names, machine paths and internal process terms are replaced or
  removed. In `src/` a few comments are reworded where that requires it; the compiled module is the same as the
  development record's at the same `src/` (`VERIFICATION.md`). Other `src/` comments are as the development record
  has them.
  `VERIFICATION.md` says how to regenerate results.

Authors: commits 1 to 3 are Abdelrahman Emad's; every later commit is authored as `Menese DeFi Team`.
Abdelrahman Emad agreed to the publication of his three commits in this repository, under the GNU General Public
License v3.0 or later, with his authorship as recorded.

## Commit map

Source commit of the development record for this build: `ae9a935424647d83df09fe0b3d81f8a6272e9be4`.

| This repository | Source | Source commit |
|---|---|---|
| `e8f7306e9291` | `Aboodtt404/motoko-clmm` | `e8f7306e9291` |
| `1c9abf386567` | `Aboodtt404/motoko-clmm` | `1c9abf386567` |
| `8036cc5631ab` | `Aboodtt404/motoko-clmm` | `8036cc5631ab` |
| `d5907168cbd5` | `Menese-Protocol/Menese-CLMM` | `c81a2d2be32d` |
| `2abb09069f34` | `Menese-Protocol/Menese-CLMM` | `7315339fa784` |
| `f61a510a524a` | `Menese-Protocol/Menese-CLMM` | `0c87c520d2ec` |
| `7ac7d4b2cadd` | `Menese-Protocol/Menese-CLMM` | `35ddb13d69a8` |
| `c5531d9cd0a3` | development record | `534e540436fa` |
| `334b8c16943d` | development record | `a8e3faf7b3b0` |
| `7cd44c251b23` | development record | `a8e3faf7b3b0` |
| `4a3f41687ccc` | development record | `46de5ebeadff` |
| `947607193a5c` | development record | `b1d11f8f3329` |
| `0786ae865000` | development record | `cb582659820c` |
| `d3ae26be6bdd` | development record | `ff60aae647d9` |
| `7aef179fedda` | development record | `9ec9a16d983f` |
| `5495b29d0e85` | development record | `ce725d501d4d` |
| `45f54b067936` | development record | `e043c895f7c7` |
| `5b314ed502eb` | development record | `46ecbe396142` |
| `de7c7a27e1f3` | development record | `7fabcc6b1d85` |
| `ef80d21defb6` | development record | `7be7d6539906` |
| `899b56dd13d1` | development record | `e4f1c027835f` |
| `44cec19fdd50` | development record | `22839726451b` |
| `a073619a1c4d` | development record | `857cd249c660` |
| `a958a16972e5` | development record | `2b8fb6bc034b` |
| `b88fa99012e6` | development record | `cadc122357b9` |
| `00d192a51dfb` | development record | `3dcab1e11c4d` |
| this commit | development record | the source commit below |
