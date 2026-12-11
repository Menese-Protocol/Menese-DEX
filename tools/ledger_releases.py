"""New DFINITY ledger modules, checked and drafted as proposals for ledgerModules (function 1201).

  python3 tools/ledger_releases.py --out <dir> [--last N | --since-days D] [--sns] [--planted <wasm>]
                                   [--exchange <canister id>] [--issue]

Sources:
  - the dfinity/ic GitHub releases tagged ledger-suite-icrc-*: the newest N (--last), or those published in the
    last D days (--since-days, the weekly workflow uses 8); for each, ic-icrc1-ledger.wasm.gz and
    ic-icrc1-ledger-u256.wasm.gz;
  - with --sns, the SNS ledger SNS-W publishes now (get_latest_sns_version_pretty), downloaded with get_wasm.
For each module:
  1. its SHA-256 is taken from the release's SHA256SUMS and from the table in its release notes (SNS-W: the hash it
     publishes), and checked against the downloaded file; a mismatch is red;
  2. a module already on ledgerModules is reported as already listed, with no draft;
  3. otherwise test/py/ledger_release_check.py runs on it in PocketIC (a repeated icrc1_transfer and
     icrc2_transfer_from refused as Duplicate with one block each, the block log read back, the exchange listing
     it and paying out and pulling through it with the books equal); red: no draft;
  4. green: a draft proposal for function 1201 that adds it to ledgerModules, in the dao/ files' format, with its
     payload encoded by didc from dao/exchange.did.
ledgerModules is read from the exchange with --exchange (getLedgerModules, an anonymous query), else from
src/Settings.mo's ledgerModulesDefault. --planted adds a module of the test ledger's interface (the planted module
of test/plants/ledger_applies_repeat.py) as if it had been released, to show a red. --issue opens one GitHub issue
per draft (gh, the workflow's token); the DAO still votes on each: nothing here submits a proposal.
Writes <out>/report.json and <out>/report.md, and one <out>/draft-*.md per green module. Exit 1 if any module is red."""
import argparse, datetime, hashlib, json, os, re, subprocess, sys, tempfile, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = 'dfinity/ic'
SNSW = 'qaa6y-5yaaa-aaaaa-aaafa-cai'
ASSETS = ['ic-icrc1-ledger.wasm.gz', 'ic-icrc1-ledger-u256.wasm.gz']


def gh_json(path):
    req = urllib.request.Request(f'https://api.github.com/{path}', headers={'Accept': 'application/vnd.github+json'})
    tok = os.environ.get('GITHUB_TOKEN')
    if tok: req.add_header('Authorization', f'Bearer {tok}')
    with urllib.request.urlopen(req, timeout=120) as r: return json.load(r)


def fetch(url, dest):
    req = urllib.request.Request(url, headers={'Accept': 'application/octet-stream'})
    with urllib.request.urlopen(req, timeout=600) as r, open(dest, 'wb') as f: f.write(r.read())
    return dest


def releases(last, since_days):
    out, page = [], 1
    cut = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=since_days) if since_days else None
    while page <= 10:
        rs = gh_json(f'repos/{REPO}/releases?per_page=100&page={page}')
        if not rs: break
        for r in rs:
            if not r['tag_name'].startswith('ledger-suite-icrc-') or r.get('draft') or r.get('prerelease'): continue
            at = datetime.datetime.fromisoformat(r['published_at'].replace('Z', '+00:00'))
            if cut and at < cut: return out
            out.append(r)
            if last and len(out) >= last: return out
        if cut and datetime.datetime.fromisoformat(rs[-1]['published_at'].replace('Z', '+00:00')) < cut: break
        page += 1
    return out


def modules_from_src():
    s = open(os.path.join(ROOT, 'src/Settings.mo')).read()
    body = s[s.index('func ledgerModulesDefault'):s.index('];', s.index('func ledgerModulesDefault'))]
    out = []
    for h, n in re.findall(r'hash = "((?:\\[0-9a-f]{2}){32})";\s*name = "([^"]*)"', body):
        out.append((h.replace('\\', ''), n))
    if not out: raise SystemExit('no ledgerModulesDefault entries read from src/Settings.mo')
    return out, 'src/Settings.mo ledgerModulesDefault'


def dfx_raw(canister, method, arg, query=True):
    with tempfile.TemporaryDirectory() as d:
        cmd = ['dfx', 'canister', '--network', 'ic', 'call', '--identity', 'anonymous'] + (['--query'] if query else []) + [canister, method, arg, '--output', 'raw']
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=600, cwd=d)
    if out.returncode: raise SystemExit(f'{method} on {canister}: {out.stderr[-400:]}')
    return bytes.fromhex(out.stdout.strip())


def candid():
    sys.path.insert(0, os.path.join(ROOT, 'test/py'))
    import xc
    for n in ('current', 'pending', 'hash', 'name', 'wasm', 'canister_type'):
        xc.NAMES[f'_{xc.idl_hash(n)}'] = n
    return xc


def modules_from_exchange(cid):
    xc = candid()
    v = xc.dec(dfx_raw(cid, 'getLedgerModules', '()'))
    return [(bytes(m['hash']).hex(), m['name']) for m in v['current']], f'getLedgerModules on {cid}'


def sns_ledger(work):
    """(hash, path) of the SNS ledger SNS-W publishes now"""
    xc = candid()
    raw = dfx_raw(SNSW, 'get_latest_sns_version_pretty', '(null)')
    pairs = xc.dec(raw)
    h = next(p[1] for p in (pairs if isinstance(pairs, list) else pairs[0]) if p[0] == 'Ledger')
    blob = ''.join('\\%02x' % b for b in bytes.fromhex(h))
    v = xc.dec(dfx_raw(SNSW, 'get_wasm', f'(record {{ hash = blob "{blob}" }})'))
    w = bytes(v['wasm'][0]['wasm'])
    path = os.path.join(work, f'sns-ledger-{h[:16]}.wasm.gz')
    open(path, 'wb').write(w)
    return h, path


def check(path, kind, did, run_dir):
    env = dict(os.environ, XC_WASM=os.environ.get('XC_WASM', os.path.join(ROOT, '.build/exchange.wasm')))
    cmd = [sys.executable, os.path.join(ROOT, 'test/py/ledger_release_check.py'), path, kind, run_dir] + ([did] if did else [])
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=3600, cwd=ROOT)
    try: res = json.load(open(os.path.join(run_dir, 'ledger_release_check.json')))
    except Exception: res = {'pass': False, 'lines': {}, 'error': (p.stdout + p.stderr)[-800:]}
    res['log'] = [l for l in p.stdout.splitlines() if l.startswith('  line') or l.startswith('ledger_release_check')]
    return res


def draft(m, listed, src, out):
    """a 1201 proposal adding the module to ledgerModules, in the dao/ files' format"""
    new = listed + [(m['sha256'], m['name'])]
    if len(new) > 32: return None, f'ledgerModules holds {len(listed)} entries; adding one passes the limit of 32: remove an unused one first'
    vec = '; '.join(f'record {{ hash = blob "{"".join(chr(92) + h[i:i + 2] for i in range(0, 64, 2))}"; name = "{n}" }}' for h, n in new)
    arg = f'(record {{ ledgerModules = opt vec {{ {vec} }} }})'
    enc = subprocess.run(['didc', 'encode', '-d', os.path.join(ROOT, 'dao/exchange.did'), '-t', '(Change)', arg], capture_output=True, text=True)
    if enc.returncode: return None, f'didc: {enc.stderr[:300]}'
    payload = bytes.fromhex(enc.stdout.strip())
    title = f'Add {m["name"]} to the ledger modules'
    summary = (f'Adds the ledger module {m["sha256"]} ({m["name"]}) to ledgerModules, the list of modules a token\'s ledger may run to be '
               f'listed on the exchange: modules known to refuse a repeated transfer. Source: {m["source"]}. The SHA-256 was checked against '
               f'{m["published"]} and against the downloaded file. Before this draft, the module was installed in PocketIC and passed '
               f'test/py/ledger_release_check.py: a repeated icrc1_transfer and a repeated icrc2_transfer_from were refused as Duplicate with '
               f'one block each, the block log read back, and the exchange listed it, paid out and pulled through it with the books equal '
               f'(lines {", ".join(k + " " + ("green" if v else "RED") for k, v in sorted(m["check"]["lines"].items()))}).\n\n'
               f'The list after this change keeps every entry of the list read from {src} and adds this one. A money setting: it takes effect '
               f'after the settings delay.\n\nPayload: {arg}, function 1201 (dao_fee_settings).\nSHA-256 of the payload '
               f'{hashlib.sha256(payload).hexdigest()}. Reproduce: didc encode -d exchange.did -t \'(Change)\' \'<the argument above>\' | xxd -r -p | sha256sum')
    blob = ''.join('\\%02x' % b for b in payload)
    text = f"""# Add a ledger module: {m['name']}

| | |
|---|---|
| Proposal type | `ExecuteGenericNervousSystemFunction (function 1201)` |
| Topic | CriticalDappOperations |
| Critical | yes (20% of all voting power and 67% of the votes cast) |
| Submit after | read `getLedgerModules` again: the list must still be the one below, without this module |
| Can be open at the same time as | no other change of ledgerModules |

## Argument

```candid-arg
Change
{arg}
```

## Title (submitted)

```text
{title}
```

## URL (submitted)

```text
{m['url']}
```

## Summary (submitted)

```text
{summary}
```

## Payload

```candid
record {{
  title = "{title}";
  url = "{m['url']}";
  summary = "<the summary block>";
  action = opt variant {{ ExecuteGenericNervousSystemFunction = record {{
    function_id = 1201 : nat64;
    payload = blob "{blob}";
  }} }};
}}
```

## Checks before submitting

- `getLedgerModules` (anonymous query): `current` is the list in the argument without the new entry, `pending` is null.
- `validate_dao_fee_settings` with the argument gives `Ok` and names the module added.

## After it executes

- `getLedgerModules`: after the settings delay, `current` holds {m['sha256']}.
"""
    name = f'draft-{re.sub(r"[^A-Za-z0-9.-]+", "-", m["id"])}.md'
    open(os.path.join(out, name), 'w').write(text)
    return name, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--last', type=int)
    ap.add_argument('--since-days', type=int)
    ap.add_argument('--sns', action='store_true')
    ap.add_argument('--planted')
    ap.add_argument('--exchange')
    ap.add_argument('--issue', action='store_true')
    a = ap.parse_args()
    if not a.last and not a.since_days and not a.planted and not a.sns: raise SystemExit('name --last, --since-days, --sns or --planted')
    out = os.path.abspath(a.out); os.makedirs(out, exist_ok=True)
    work = os.path.join(out, 'work'); os.makedirs(work, exist_ok=True)
    listed, src = modules_from_exchange(a.exchange) if a.exchange else modules_from_src()
    on = {h: n for h, n in listed}
    mods = []
    if a.last or a.since_days:
        for r in releases(a.last, a.since_days):
            tag = r['tag_name']
            assets = {x['name']: x['browser_download_url'] for x in r['assets']}
            d = os.path.join(work, tag); os.makedirs(d, exist_ok=True)
            if 'SHA256SUMS' not in assets:
                mods.append({'id': tag, 'name': tag, 'state': 'red', 'why': 'the release has no SHA256SUMS'}); continue
            sums = dict((l.split()[1].lstrip('*'), l.split()[0]) for l in open(fetch(assets['SHA256SUMS'], os.path.join(d, 'SHA256SUMS'))).read().splitlines() if l.strip())
            did = fetch(assets['ledger.did'], os.path.join(d, 'ledger.did')) if 'ledger.did' in assets else None
            for asset in ASSETS:
                m = {'id': f'{tag}-{asset}', 'name': f'ICRC-1 ledger {tag[len("ledger-suite-icrc-"):]}{" u256" if "u256" in asset else ""}',
                     'source': f'{r["html_url"]} ({asset})', 'url': r['html_url'], 'kind': 'icrc', 'did': did,
                     'published': 'the release\'s SHA256SUMS and the table in its release notes'}
                if asset not in assets or asset not in sums:
                    m.update(state='red', why=f'{asset} or its SHA256SUMS line is missing'); mods.append(m); continue
                p = fetch(assets[asset], os.path.join(d, asset))
                got = hashlib.sha256(open(p, 'rb').read()).hexdigest()
                m.update(sha256=got, path=p, published_sha256=sums[asset], in_notes=sums[asset] in (r.get('body') or ''))
                if got != sums[asset]: m.update(state='red', why=f'the file hashes to {got}, SHA256SUMS says {sums[asset]}')
                elif not m['in_notes']: m.update(state='red', why='the hash is not in the release notes\' table')
                mods.append(m)
    if a.sns:
        h, p = sns_ledger(work)
        got = hashlib.sha256(open(p, 'rb').read()).hexdigest()
        m = {'id': f'sns-ledger-{h[:16]}', 'name': f'SNS ledger (SNS-W, {h[:8]})', 'source': f'SNS-W {SNSW} get_latest_sns_version_pretty',
             'url': f'https://dashboard.internetcomputer.org/canister/{SNSW}', 'kind': 'icrc', 'sha256': got, 'path': p, 'published_sha256': h,
             'published': 'the hash SNS-W publishes', 'did': next((x['did'] for x in mods if x.get('did')), None)}
        if got != h: m.update(state='red', why=f'get_wasm gave a module hashing to {got}, SNS-W publishes {h}')
        mods.append(m)
    if a.planted:
        p = os.path.abspath(a.planted)
        mods.append({'id': 'planted-' + os.path.basename(p), 'name': 'planted module (test ledger interface)', 'source': p, 'url': '', 'kind': 'test',
                     'sha256': hashlib.sha256(open(p, 'rb').read()).hexdigest(), 'path': p, 'published': 'the file itself', 'did': None})
    seen = {}
    for m in mods:
        if m.get('state') == 'red': continue
        if m['sha256'] in on:
            m.update(state='already listed', why=f'on ledgerModules as "{on[m["sha256"]]}"'); continue
        if m['sha256'] in seen:
            m.update(state=seen[m['sha256']]['state'], why=f'the same module as {seen[m["sha256"]]["id"]}', draft=None); continue
        if m['kind'] == 'icrc' and not m.get('did'):
            m.update(state='red', why='no ledger.did to encode its install argument'); continue
        m['check'] = check(m['path'], m['kind'], m.get('did'), os.path.join(work, 'check-' + m['id']))
        if not m['check']['pass']:
            m.update(state='red', why='the release check is red: ' + ' '.join(m['check']['log'][-1:]) ); seen[m['sha256']] = m; continue
        name, err = draft(m, listed, src, out)
        m.update(state='draft' if name else 'red', draft=name, why=err or 'the release check is green')
        seen[m['sha256']] = m
    rep = {'ledgerModules read from': src, 'entries': len(listed), 'modules': [{k: v for k, v in m.items() if k not in ('path', 'did')} for m in mods]}
    json.dump(rep, open(os.path.join(out, 'report.json'), 'w'), indent=1, default=str)
    md = [f'# Ledger modules checked\n\nledgerModules read from {src} ({len(listed)} entries).\n', '| Module | SHA-256 | Result | Why | Draft |', '|---|---|---|---|---|']
    for m in mods: md.append(f'| {m["name"]} | `{m.get("sha256", "")[:16]}…` | {m["state"]} | {m.get("why", "")} | {m.get("draft") or ""} |')
    open(os.path.join(out, 'report.md'), 'w').write('\n'.join(md) + '\n')
    print('\n'.join(md), flush=True)
    if a.issue:
        for m in mods:
            if m.get('draft'):
                subprocess.run(['gh', 'issue', 'create', '--repo', os.environ['GITHUB_REPOSITORY'], '--title', f'Ledger module for ledgerModules: {m["name"]}',
                                '--body-file', os.path.join(out, m['draft'])], check=True)
    sys.exit(1 if any(m['state'] == 'red' and not m['id'].startswith('planted-') for m in mods) else 0)


if __name__ == '__main__':
    main()
