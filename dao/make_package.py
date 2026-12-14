#!/usr/bin/env python3
"""Writes the MPV DAO proposal package for the exchange, in the form of the
package that registered the SNS functions 1000 to 1014.

  python3 dao/make_package.py <exchange .did of the built module>

Every payload is encoded here with didc from the built module's interface. A payload whose argument still
has a value to fill (<...>) carries the didc command instead of bytes; the argument is in the file, and the
package test (test/py/gate_g.py) encodes it with test values in place of the markers."""
import hashlib, os, re, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
DID = os.path.abspath(sys.argv[1])
GOV, ROOT = 'c7nfk-eiaaa-aaaaq-aafja-cai', 'cwoow-saaaa-aaaaq-aafiq-cai'
X = '<exchange canister id>'
FORUM = '<forum thread URL>'
LEDGERS = [('ICP', 'ryjl3-tyaaa-aaaaa-aaaba-cai'), ('ckUSDC', 'xevnm-gaaaa-aaaar-qafnq-cai'),
           ('ckBTC', 'mxzaz-hqaaa-aaaar-qaada-cai'), ('MENES', 'drgmr-ayaaa-aaaab-aereq-cai')]
CRIT = 'yes (20% of all voting power and 67% of the votes cast)'
NONCRIT = 'no (3% of all voting power and 50% of the votes cast)'


def didc(t, v):
    out = subprocess.run(['didc', 'encode', '-d', DID, '-t', t, v], capture_output=True, text=True)
    if out.returncode != 0: raise SystemExit(f'didc refused {t} {v[:120]}: {out.stderr}')
    return bytes.fromhex(out.stdout.strip())


def blob(b): return ''.join(f'\\{x:02x}' for x in b)


def filled(v): return re.search(r'<[^<>\n]{1,80}>', v) is None


FUNCS = [  # id, method, name, description, topic of its calls, critical
    (1200, 'dao_settings', 'Exchange: change trading settings',
     'Changes the exchange\'s trading settings within the hard limits written in its code: tick cap, large-order line, instant-lane cap, round length, routing hubs, limits per token, owner and round, call timeouts, deadlines, claim retries, the launch opening round\'s length and caps, how often DAO fees are forwarded, and the standing orders\' average-price window, limits per owner and per pool, shortest DCA interval, longest life and executions per check. A change takes effect after the settings delay. Settings that move money or set charges are refused here; they have their own critical function. The validator refuses a value outside the limits and describes the change, old value to new.',
     'ApplicationBusinessLogic', False),
    (1201, 'dao_fee_settings', 'Exchange: change fees and money settings',
     'Changes the settings that set charges or move money: fee levels, the DAO\'s part of pool fees, the launch curve fee, the launch creator\'s share of pool fees, the launch fee, the launch pool\'s fee level, the launch quote token, graduation target and supply, the controller of launch ledgers, the fee splitter the DAO\'s fees are sent to, the standing-order execution fee, the ledger modules a token may be listed on (module hashes known to refuse a repeated transfer), the listings each launcher may make in any 24 hours, the longest reservation of a new token\'s first pools, and the settings delay itself. A change takes effect after the settings delay. The validator refuses a value outside the hard limits and describes the change, old value to new.',
     'CriticalDappOperations', True),
    (1202, 'dao_list_token', 'Exchange: list or delist a token',
     'Lists a token by its ledger canister id with the smallest position allowed in it, or delists it. A delisted token takes no new pools, swaps or positions; every exit stays open. The validator reads the ledger\'s fee, decimals, symbol and module hash, and shows them with the name of the ledger implementation. A ledger whose module hash is not on the exchange\'s list of ledger modules is refused, by the validator and again when the proposal executes. A listing may also name a reservation (reserveFor: a holder and a number of seconds, at most maxReserveSec, a money setting of function 1201): until it ends, only the holder opens a pool that contains the token, at any fee level and against any token; joining a pool and every exit stay open. A reservation that holds is only shortened, for the same holder (seconds = 0 ends it); a launcher\'s listing reserves the token for the launcher for maxReserveSec.',
     'ApplicationBusinessLogic', False),
    (1203, 'dao_pause', 'Exchange: pause or resume',
     'Pauses or resumes new swaps, positions, launches and standing orders (their placement, checks and executions) on the exchange. Exits, claims, sales on a launch curve, and the cancels and expiries of standing orders are never paused.',
     'ApplicationBusinessLogic', False),
    (1204, 'dao_breaker', 'Exchange: set or clear a token breaker',
     'Stops new swaps in one token, with a reason, or clears that stop. Exits stay open.',
     'ApplicationBusinessLogic', False),
    (1205, 'dao_launch_wasm', 'Exchange: approve the launch ledger module',
     'Approves the module every new launch ledger is installed with, by its SHA-256, its size and the SHA-256 of each 1,000,000-byte piece. Anyone may upload the pieces, in any order; the exchange keeps a piece only if its SHA-256 is listed, puts the module in use only if the joined pieces match the module\'s SHA-256, and launches already being built keep the module they started with.',
     'CriticalDappOperations', True),
    (1206, 'dao_pay', 'Exchange: pay from the DAO\'s exchange fees',
     'Pays an amount of one token from the DAO\'s exchange fees (launch fees, curve fees, standing-order execution fees and the DAO\'s part of pool fees) to an account. Tokens the fee splitter shares are sent to it without a proposal; this function moves the others.',
     'TreasuryAssetManagement', True),
    (1207, 'dao_register_launcher', 'Exchange: register a launcher',
     'Registers a launcher (a principal that opens pools, such as a launch service) with its largest share, in basis points of the DAO\'s part of pool fees: from 1 to maxLauncherShareBps (a money setting of function 1201). Only a registered launcher may name a share when it opens a pool. The share goes to an account the launcher names, is fixed at the opening (nobody can raise it afterwards), and comes out of the DAO\'s part of that pool\'s fees only; the LPs\' part is unchanged. A pool\'s share is at most the launcher\'s largest share and at most maxLauncherShareBps. Registering a launcher again changes its largest share for the pools it opens from then on. With canList = true the launcher may also list a token the exchange has never listed (launcherListToken), after the checks of function 1202 (the ledger answers its fee, decimals and symbol, its module is on ledgerModules, its block log can be read), at most maxLaunchListingsPerDay listings in any 24 hours (a money setting of function 1201); the token names the launcher that listed it. Relisting a delisted token, delisting and the smallest position stay with function 1202. Registered without canList, or again without it, the launcher lists no tokens. The validator refuses an anonymous or management principal, the exchange itself, and a share of 0 or above maxLauncherShareBps, and describes the change.',
     'CriticalDappOperations', True),
    (1208, 'dao_remove_launcher', 'Exchange: remove a launcher',
     'Removes a launcher: the pools it opens from then on take no share, and it lists no more tokens. The shares of the pools it already opened stay, with their accounts and basis points, and the tokens it listed stay listed. The validator refuses a principal that is not a registered launcher.',
     'CriticalDappOperations', True),
    (1209, 'dao_set_position_cap', 'Exchange: set one owner\'s position cap',
     'Sets the number of positions one owner (a principal) may hold, from 1 to 100,000, in place of maxPositionsPerOwner (a trading setting of function 1200), or returns the owner to maxPositionsPerOwner. The cap is checked when the owner opens or adds a new position and when it accepts a position offered to it; increasing a position it holds is not a new position. Positions the owner already holds stay when its cap is lowered or cleared; it adds no new one until it holds fewer than its cap. No token moves. The validator refuses a cap of 0 or above 100,000, an anonymous or management principal, the exchange itself, and clearing a cap the owner does not have, and states the old cap, the new one and the positions the owner holds.',
     'ApplicationBusinessLogic', False),
    (1210, 'dao_announce_upgrade', 'Exchange: announce an upgrade',
     'Announces an upgrade of the exchange to a module, by its SHA-256 (the hash the install proposal shows), with a reason. The exchange refuses every upgrade unless one was announced and its window is open: the window opens upgradeNoticeSec after this proposal executes (a money setting of function 1201: 3 to 14 days, 7 by default), and an upgrade before then fails in the exchange itself and leaves it as it was. Each upgrade clears the notice, so every upgrade needs its own. A new announcement replaces the one before and starts its window again. getUpgradeNotice shows the announced hash and the second the window opens, so anyone can check that the install proposal installs the announced module. The validator refuses a hash that is not 32 bytes and a reason outside 1 to 2,000 characters, and states the hash, the notice and the reason.',
     'ApplicationBusinessLogic', False),
    (1211, 'dao_open_upgrade_now', 'Exchange: open the upgrade window now (emergency)',
     'Opens the upgrade window at once for a module, by its SHA-256, without the notice of upgradeNoticeSec, with a reason. For an emergency only: anything less pauses the exchange (function 1203, which keeps every exit open) and announces the upgrade (function 1210). Each upgrade clears the window. The validator refuses a hash that is not 32 bytes and a reason outside 1 to 2,000 characters, and states the hash and the reason.',
     'CriticalDappOperations', True),
    (1212, 'dao_ease_pool_open', 'Exchange: make opening a pool easier, at once',
     'Lowers, in force when the proposal executes, any of: the pool opening fee in dollars (poolOpenFeeUsd), its MENES fallback, floor and ceiling (poolFeeMenesFallback, poolFeeMenesMin, poolFeeMenesMax), the least value of a new pool with a priced coin (poolOpenMinUsd), and the least value of a priced pool that routes through other pools pass through (routeMinUsd). A lower value only makes opening a pool cheaper or easier, or lets a smaller pool take routed swaps; it raises nothing anyone pays and holds back no one\'s funds, so it needs no settings delay. Every raise, and every other setting, goes through functions 1200 and 1201 with the settings delay. The validator refuses a raise, a value equal to the one in force, any other setting, values outside the hard limits (poolFeeMenesMin <= fallback <= poolFeeMenesMax), and any call while a pool-opening change waits for its delay; it states each change, old value to new. Settings waiting for their delay are left as they are.',
     'ApplicationBusinessLogic', False),
]
REG_FILE = {1207: 20, 1208: 21, 1209: 22, 1210: 23, 1211: 24, 1212: 25}  # registered after 02 like 1200-1206; numbered after the templates so no file moves
LAST_ID = FUNCS[-1][0]
ARG_T = {'dao_settings': 'Change', 'dao_fee_settings': 'Change', 'dao_list_token': 'ListArg', 'dao_pause': 'bool',
         'dao_breaker': 'BreakerArg', 'dao_launch_wasm': 'WasmArg', 'dao_pay': 'PayArg',
         'dao_register_launcher': 'LauncherArg', 'dao_remove_launcher': 'principal', 'dao_set_position_cap': 'PositionCapArg',
         'dao_announce_upgrade': 'UpgradeArg', 'dao_open_upgrade_now': 'UpgradeArg', 'dao_ease_pool_open': 'Change'}


def head(n, title, ptype, topic, critical, after, alongside):
    return f"""# {n:02d}. {title}

| | |
|---|---|
| Proposal type | `{ptype}` |
| Topic | {topic} |
| Critical | {critical} |
| Submit after | {after} |
| Can be open at the same time as | {alongside} |
"""


def blocks(title, summary):
    return f"""
## Title (submitted)

```text
{title}
```

## URL (submitted)

```text
{FORUM}
```

## Summary (submitted)

```text
{summary.strip()}

The exchange's design, its tests and every proposal of this package in order: {FORUM}
```
"""


def payload(action):
    return f"""
## Payload

The `Proposal` record for SNS governance `{GOV}` (`manage_neuron`, `MakeProposal`). Title, URL and summary are the blocks above.

```candid
record {{
  title = "<the title block>";
  url = "{FORUM}";
  summary = "<the summary block>";
  action = opt variant {{ {action} }};
}}
```
"""


def checks(before, after):
    b = '\n'.join(f'- {x}' for x in before); a = '\n'.join(f'- {x}' for x in after)
    return f"""
## Checks before submitting

{b}

## After it executes

{a}
"""


def execute(fid, method, arg):
    """the payload of an ExecuteGenericNervousSystemFunction, and the lines the summary quotes"""
    t = f'({ARG_T[method]})'
    if filled(arg):
        b = didc(t, arg)
        assert len(b) <= 70000
        h = hashlib.sha256(b).hexdigest()
        pl = f'blob "{blob(b)}"'
        quote = f"""Payload: {arg}, function {fid} ({method}).
SHA-256 of the payload {h}, {len(b)} bytes. Reproduce: didc encode -d exchange.did -t '{t}' '{arg}' | xxd -r -p | sha256sum"""
    else:
        pl = f'blob "<didc encode -d exchange.did -t \'{t}\' of the argument>"'
        quote = f"""Payload: {arg}, function {fid} ({method}).
SHA-256 of the payload <payload sha256>. Reproduce: didc encode -d exchange.did -t '{t}' '<the argument above>' | xxd -r -p | sha256sum"""
    action = f"""ExecuteGenericNervousSystemFunction = record {{
    function_id = {fid} : nat64;
    payload = {pl};
  }}"""
    return action, quote


files = {}

files['00-preconditions.md'] = f"""# 00. Preconditions (not a proposal)

All reads are anonymous queries (`--identity anonymous`). Each must pass before 01 is submitted. Save every
output next to the submission record.

| # | Check | Read | Pass |
|---|---|---|---|
| 1 | Governance is in normal mode | `dfx canister --network ic call --query {GOV} get_mode '(record {{}})'` | `mode = opt (1 : int32)` |
| 2 | Function ids 1200-{LAST_ID} are free | `… call --query {GOV} list_nervous_system_functions '()'` | no id in 1200-{LAST_ID} among the functions or the reserved ids (1000-1016 belong to the private-swaps package, 1100-1103 to the fee splitter) |
| 3 | The empty exchange canister exists | `dfx canister --network ic info {X}` | controllers = `{ROOT}` only; module hash None |
| 4 | The fee splitter is a dapp of the DAO | `… call --query {ROOT} list_sns_canisters '(record {{}})'` | `<fee splitter id>` among `dapps` |
| 5 | The fee splitter shares the tokens the exchange will forward | `… call --query <fee splitter id> books '()'` | ICP listed (ckBTC when its shielded ledger is registered) |

The empty exchange canister of check 3 is created by the team (SNS governance cannot create canisters), with
cycles for its first launches and SNS root as its only controller from the start, so nothing can be
installed in it except by the DAO. It must hold cycles for every launch ledger it creates (`launchCycles`
each, paid for by the launch fee).
"""

files['01-register-exchange.md'] = head(1, 'Register the exchange with the DAO', 'RegisterDappCanisters', 'DappCanisterManagement', NONCRIT, '00 checked', 'none') + blocks(
    'Register the exchange with the DAO', f"""
Registers canister {X} with the DAO. It is the canister that will run the Menese exchange: concentrated-liquidity pools for every pair, large orders settled in rounds at one price, and token launches on a bonding curve that graduate into a locked pool.

The canister was created with SNS root ({ROOT}) as its only controller and no code installed. Anyone can check both: `dfx canister --network ic info {X}` shows the controllers and an empty module hash. Registering makes it a dapp of the DAO: from then on only DAO proposals can install or change its code.

The next proposal installs its code, paused. Nothing trades until a later proposal resumes it.""") + payload(f"""RegisterDappCanisters = record {{
    canister_ids = vec {{ principal "{X}" }};
  }}""") + checks([f'`dfx canister --network ic info {X}`: controllers = `{ROOT}` only, module hash = None.',
                   f'`list_sns_canisters` on `{ROOT}` does not yet list it.'],
                  [f'`list_sns_canisters` on `{ROOT}` lists it among `dapps`.'])

INIT_T = '(record { governance : principal; paused : opt bool })'
INIT_V = f'(record {{ governance = principal "{GOV}"; paused = opt true }})'
init = didc(INIT_T, INIT_V)
files['02-install-exchange.md'] = head(2, 'Install the exchange, paused', 'UpgradeSnsControlledCanister, mode 1', 'DappCanisterManagement', NONCRIT, '01 executed', 'none') + blocks(
    'Install the exchange, paused', f"""
Installs the code of the Menese exchange ({X}), registered by the previous proposal. It starts paused, with no tokens listed: nothing can trade until later proposals list tokens and resume it.

What it holds: the tokens people put into pools, orders waiting for a round, launch curves and payouts on their way. Its books (reserves, orders waiting and payouts owed, per token) equal its ledger balances, and anyone can read both with the `books` query. Nobody holds a key to it: SNS governance is its only governance, and SNS root its only controller.

MODULE HASH: from the reproducible build of <commit>
Source: <public repository URL> at commit <commit>. Build: <build command>. The module is gzipped (gzip -n -9) because it is over the 2,000,000-byte limit for module plus argument; the gzipped module's SHA-256 must equal the hash above.

Install argument (the proposal shows only its SHA-256 and length):
{INIT_V}
SHA-256 {hashlib.sha256(init).hexdigest()}, {len(init)} bytes. Reproduce: didc encode -t '{INIT_T}' '{INIT_V}' | xxd -r -p | sha256sum""") + payload(f"""UpgradeSnsControlledCanister = record {{
    canister_id = opt principal "{X}";
    new_canister_wasm = blob "<the gzipped module, gzip -n -9>";
    canister_upgrade_arg = opt blob "{blob(init)}";
    mode = opt (1 : int32);              // 1 = install
    canister_upgrade_options = null;
    chunked_canister_wasm = null;
  }}""") + checks(['The release is public: source at the commit, the build command, the gzipped module and its SHA-256; two people rebuild it and get the same hash.',
                   'The gzipped module plus the argument is under 2,000,000 bytes (`MAX_INSTALL_CODE_WASM_AND_ARG_SIZE`).',
                   'The governance gate (test/py/gate_g.py) passed for this exact module.'],
                  [f'`dfx canister --network ic info {X}`: module hash = the hash in the summary.',
                   f'`getSettings` answers; `books` is empty; a `swap` is refused with "trading paused".'])

n = 3
for fid, method, name, desc, topic, crit in FUNCS:
    n = REG_FILE.get(fid, n)
    fn = f'{n:02d}-register-function-{fid}.md'
    files[fn] = head(n, f'Register DAO function {fid}: {name}', 'AddGenericNervousSystemFunction', 'CriticalDappOperations', CRIT, '02 executed', f'03-09, 20-{REG_FILE[LAST_ID]}') + \
        f"\nThe function it registers is on **{topic}** ({'critical' if crit else 'not critical'}).\n" + blocks(
        f'Register DAO function {fid}: {name}', f"""
Registers `{method}` of the exchange ({X}) as DAO function {fid}.

What it does: {desc}

Topic: {topic} ({'critical: 20% of all voting power and 67% of the votes cast' if crit else 'not critical: 3% of all voting power and 50% of the votes cast'}).
Every call goes first to `validate_{method}` on the same canister, which refuses what the target would refuse. The target refuses by failing, so a refused change never shows as executed.""") + payload(f"""AddGenericNervousSystemFunction = record {{
    id = {fid} : nat64;
    name = "{name}";
    description = opt "{desc.replace('"', "'")}";
    function_type = opt variant {{ GenericNervousSystemFunction = record {{
      target_canister_id = opt principal "{X}";
      target_method_name = opt "{method}";
      validator_canister_id = opt principal "{X}";
      validator_method_name = opt "validate_{method}";
      topic = opt variant {{ {topic} }};
    }} }};
  }}""") + checks([f'`list_nervous_system_functions`: no function with id {fid}.',
                   f'The installed module\'s candid has `{method}` and `validate_{method}`.'],
                  [f'`list_nervous_system_functions` lists id {fid} as above.'])
    n += 1


def exec_file(n, slug, title, fid, method, arg, text, after, alongside, before_checks, after_checks, template=False):
    func = next(f for f in FUNCS if f[0] == fid)
    action, quote = execute(fid, method, arg)
    name = f'{n:02d}-{"template-" if template else ""}{slug}.md'
    files[name] = head(n, title, f'ExecuteGenericNervousSystemFunction (function {fid})', func[4], CRIT if func[5] else NONCRIT, after, alongside) + \
        f"\n## Argument\n\n```candid-arg\n{ARG_T[method]}\n{arg}\n```\n" + blocks(title, text + '\n\n' + quote) + payload(action) + checks(before_checks, after_checks)


exec_file(10, 'approve-launch-module', 'Approve the launch ledger module', 1205, 'dao_launch_wasm',
          '(record { sha256 = blob "<launch module sha256, as \\\\xx bytes>"; size = <launch module size>; pieces = vec { <launch module piece sha256s, in order, each as blob> } })', """
Approves the module every new token launch installs as its ledger: ICRC-ME, a self-indexing ICRC-1/2/3 ledger, built from <ICRC-ME public repository URL> at commit <ICRC-ME commit>. Each launch ledger is created by the exchange with a fixed supply minted once to the launch's curve, no minting after that, and its controller handed to <launch controller, decision 10>.

The module is cut every 1,000,000 bytes, and the argument lists each piece's SHA-256 in order. After execution anyone may upload the pieces (`uploadLaunchWasm`), in any order; the exchange keeps a piece only if its SHA-256 is listed in this proposal, and puts the module in use only if the joined pieces match the module's SHA-256 and size. Launches cannot start before a module is in use.""",
          '03-09 executed', '11, 12-15', ['The module is rebuilt from the public source by two people and gives the hash, the size and the piece hashes in the argument (`split -b 1000000 -d` and `sha256sum` of each piece, in order).'],
          ['`launchWasmUpload` shows the approved hash and pieces; after the upload, `held` is all true and `inUse` = the approved hash.'])

exec_file(11, 'money-settings', 'Set the exchange fees and the fee splitter', 1201, 'dao_fee_settings',
          '(record { feeSplitter = opt opt principal "<fee splitter id>"; daoFeeDen = opt 5; feeTiers = opt vec { 500; 3000; 10000 }; launchQuote = opt principal "ryjl3-tyaaa-aaaaa-aaaba-cai"; graduationTarget = opt 100_000_000_000; curveFeeBps = opt 100; creatorFeeBps = opt 5000; ledgerModules = opt vec { record { hash = blob "\\51\\f4\\be\\01\\0f\\23\\06\\41\\37\\de\\fa\\cd\\62\\7f\\fb\\ec\\02\\4c\\51\\33\\21\\0c\\68\\ca\\3b\\80\\ab\\8f\\25\\71\\01\\d6"; name = "ICP ledger (ryjl3, as of 2026-11-28)" }; record { hash = blob "\\35\\4d\\d6\\ec\\fd\\c7\\2b\\54\\09\\80\\5b\\31\\de\\a2\\2c\\9d\\b1\\1d\\f6\\e1\\40\\95\\a5\\a6\\89\\24\\eb\\63\\53\\5e\\6d\\8a"; name = "ICRC-1 ledger (ckBTC mxzaz, as of 2026-11-28)" }; record { hash = blob "\\39\\0e\\22\\37\\76\\40\\74\\8f\\5a\\63\\fc\\35\\d5\\06\\80\\d2\\7a\\05\\d3\\e9\\a0\\5c\\1c\\25\\c4\\06\\1c\\ac\\eb\\da\\4c\\56"; name = "ICRC-1 ledger (ckUSDC xevnm, as of 2026-11-28)" }; record { hash = blob "\\06\\9f\\d5\\50\\99\\aa\\d8\\c7\\c6\\50\\57\\df\\43\\52\\f6\\95\\84\\b3\\91\\06\\9d\\42\\12\\22\\47\\ea\\20\\1c\\ff\\bc\\52\\4e"; name = "ICRC-ME ecf19ec (launch ledgers)" }; record { hash = blob "<MENES ledger module hash, read from drgmr>"; name = "MENES ledger (drgmr)" } } })', """
Sets the exchange's charges and where the DAO's fees go. The values are the DAO's decisions 4, 10 and 11, each within the hard limits in the exchange's code: the DAO's part is 1/5 of each pool fee and liquidity providers keep 4/5; new pools may use the 0.05%, 0.3% and 1% fee levels; launches are quoted in ICP (ryjl3-tyaaa-aaaaa-aaaba-cai) and graduate when the curve has raised 1,000 ICP; the launch curve fee is 1%; a launch's creator receives 50% of the locked pool's trading fees. They take effect after the settings delay, before trading is resumed.

The fee splitter (<fee splitter id>) receives the DAO's exchange fees in every token it shares, without further proposals, at most once a day; its own design splits them between staked MPV, the MENES buy-back, the DAO treasury and the voters.

It also sets the ledger modules the exchange accepts when a token is listed: the four it starts with (the ICP, ckBTC and ckUSDC ledgers' modules as installed on 2026-11-28, and the launch ledger module) and the MENES ledger's module, so that proposal 15 can list MENES. A token is listed only when its ledger's module hash, read through the management canister when the listing executes, is on this list.""",
          '03-09 executed', '10, 12-15', ['`validate_dao_fee_settings` with this argument gives `Ok`, and its text shows each value as intended.',
           'The MENES entry\'s hash is the module hash of drgmr-ayaaa-aaaab-aereq-cai read on the day of the proposal (`dfx canister info drgmr-ayaaa-aaaab-aereq-cai --network ic`), and each other entry\'s hash is the module hash its name gives, read the same way.'],
          ['`getPendingSettings` shows the new values and their time; after it, `getSettings` shows them and `getLedgerModules` shows the five entries.'])

n = 12
for sym, led in LEDGERS:
    exec_file(n, f'list-{sym.lower()}', f'List {sym} on the exchange', 1202, 'dao_list_token',
              f'(record {{ ledger = principal "{led}"; minPosition = <smallest {sym} position, in ledger units>; delist = false }})', f"""
Lists {sym} on the exchange by its ledger canister id {led}. Tokens are identified by their ledger, never by name. The exchange reads the ledger's fee, decimals, symbol and module hash when this executes, and lists it only if the module hash is on its list of ledger modules (proposal 11); the validator shows them in this proposal, with the module's name.

The smallest position allowed in {sym} is in the argument. While the exchange is paused nothing trades; pools in {sym} can be opened once it is resumed.""",
              '03-09 executed', '10, 11, 12-15', [f'`icrc1_fee`, `icrc1_decimals` and `icrc1_symbol` on {led} answer; the validator text shows the same values.',
               f'The module hash of {led} (`dfx canister info {led} --network ic`) is the one the validator text names, and it is on `getLedgerModules`.'],
              [f'`listTokens` shows {sym} with its fee and smallest position.'])
    n += 1

exec_file(16, 'resume-trading', 'Open the exchange', 1203, 'dao_pause', '(false)', """
Resumes the exchange: swaps, pools and launches open. The settings of proposal 11 are in effect, the listed tokens of proposals 12 to 15 can be traded, and launches can start once the module of proposal 10 is uploaded.

To stop again: a proposal calling function 1203 with true (pause), or 1204 to stop one token.""",
          '10, 11 (and its delay), 12-15 executed', 'none', ['`getSettings` shows the values of 11; `listTokens` shows the tokens of 12-15.'],
          ['`swap` of a small amount in a listed pair works and `books` stays equal to the ledger balances.'])

exec_file(17, 'change-round-length', 'Change the round length', 1200, 'dao_settings', '(record { roundSec = opt <seconds, 3 to 300> })', """
Example of a trading-settings change: the length of a round in which large orders settle at one price. Any field of the trading settings can be given; fields left out keep their value.""",
          'when needed', 'any', ['`validate_dao_settings` gives `Ok` and shows old and new values.'], ['`getSettings` shows the new value after the delay.'], template=True)
exec_file(18, 'token-breaker', 'Stop new swaps in one token', 1204, 'dao_breaker', '(record { ledger = principal "<token ledger>"; on = true; reason = "<reason>" })', """
Example: stops new swaps in one token (for a ledger that misbehaves). Exits stay open. The same function with on = false clears it.""",
          'when needed', 'any', ['The token is listed and its breaker is off.'], ['`listTokens` shows the breaker on with the reason.'], template=True)
exec_file(19, 'pay-dao-fees', 'Pay out DAO exchange fees in a token the fee splitter does not share', 1206, 'dao_pay',
          '(record { token = principal "<token ledger>"; amount = <amount>; to = record { owner = principal "<account owner>"; subaccount = null } })', """
Example: pays DAO exchange fees in a token the fee splitter does not share to an account the DAO chooses.""",
          'when needed', 'any', ['`daoFees` shows at least the amount for the token (book and pools together).'], ['The account received the amount less one ledger fee.'], template=True)

for name, body in files.items():
    open(os.path.join(HERE, name), 'w').write(body)
shutil.copy(DID, os.path.join(HERE, 'exchange.did'))
print('\n'.join(sorted(files)))
