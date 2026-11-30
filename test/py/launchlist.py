"""A launch module is approved only when it is on ledgerModules (docs/TESTS.md,
LM-1 to LM-5). Each case runs in its own world (test/py/launchx.py LEnv: the pinned ICRC-ME module in use).
The modules approved here are the pinned module with one custom section appended: valid wasm, another SHA-256.

  XC_WASM=<wasm> python3 test/py/launchlist.py <run_dir>

LM-1 a module not on the list: the validator refuses it with the ruled text; the target traps; nothing is approved.
LM-2 add, then approve: while the money-settings change that adds it waits, the validator accepts it and names its
     entry; the target takes it; after the upload and the activation the module is in use.
LM-3 a waiting change leaves out a module on the list: approving that module is refused.
LM-4 a change that leaves out a module in use is refused (validator #Err, target trap, the pending list unchanged):
     (a) the module in use; (b) the approved module while its pieces upload; (c) the module a launch ledger runs,
     after the launch module has switched to another.
LM-5 a change that leaves out a module nothing uses is accepted and takes effect."""
import hashlib, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from xc import *
import xc
import launchx as LX
import launchwasm as LW

for n in ('current', 'pending', 'hash', 'name', 'ledgerModules', 'approved', 'received', 'held', 'ready', 'inUse'):
    xc.NAMES[f'_{idl_hash(n)}'] = n
LM = Rec({'hash': Blob, 'name': Text})
ModChange = Rec({'ledgerModules': Opt(Vec(LM))})
NOT_ON = 'is not on ledgerModules; add it through dao_fee_settings first'
ME = open(LX.ME_WASM, 'rb').read()
E8 = 10 ** 8


def leb(n):
    out = b''
    while True:
        b, n = n & 0x7f, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n: return out


def module(k):
    """the pinned module with a custom section 'menese:list-<k>' appended"""
    name = f'menese:list-{k}'.encode()
    body = leb(len(name)) + name + bytes([k]) * 32
    return ME + b'\x00' + leb(len(body)) + body


def world():
    return LX.LEnv([who(970 + i) for i in range(3)], graduationTarget=10 ** 10, launchSupply=10 ** 17, openingSec=10, launchFee=E8)


def current(e): return [{'hash': bytes(x['hash']), 'name': x['name']} for x in e.q(e.x, 'getLedgerModules')['current']]
def pending(e): return e.q(e.x, 'getLedgerModules')['pending']


def raw(e, m, tv):
    try: return 'ok', e.call(GOV, e.x, m, tv)
    except Exception as ex: return 'reject', str(ex)[:400]


def vf(e, lst): return e.call(GOV, e.x, 'validate_dao_fee_settings', (ModChange, {'ledgerModules': [lst]}))
def setf(e, lst): return raw(e, 'dao_fee_settings', (ModChange, {'ledgerModules': [lst]}))


def activate(e):
    ps = e.q(e.x, 'getPendingSettings')
    if ps:
        e.p.set_time(max(e.now(), ps[0]['at']) + 10 ** 9); e.run(2)
        e.call(GOV, e.x, 'activateSettings')


def vw(e, w): return e.call(GOV, e.x, 'validate_dao_launch_wasm', LW.arg_of(e, w))
def approve(e, w): return raw(e, 'dao_launch_wasm', LW.arg_of(e, w))
def approved(e): return e.q(e.x, 'launchWasmUpload')['approved']
def in_use(e):
    h = e.q(e.x, 'getLaunchWasmHash')
    return bytes(h[0]) if h else None


def lm1():
    e = world(); p1, info = [], {}
    w = module(1); h = hashlib.sha256(w).hexdigest()
    before = approved(e)
    v = vw(e, w); info['validator'] = str(v)[:300]
    if not ('Err' in v and NOT_ON in v['Err'] and h in v['Err']): p1.append(f'validator: {str(v)[:240]}')
    st, r = approve(e, w); info['target'] = (st, r[:300] if isinstance(r, str) else str(r)[:300])
    if st != 'reject' or NOT_ON not in r: p1.append(f'target: {st} {str(r)[:240]}')
    if approved(e) != before: p1.append(f'approved changed: {str(approved(e))[:200]}')
    return p1, info


def lm2():
    e = world(); p1, info = [], {}
    w = module(2); sha = hashlib.sha256(w).digest()
    st, r = setf(e, current(e) + [{'hash': sha, 'name': 'test module 2'}])
    if st != 'ok': p1.append(f'adding the module: {r}'); return p1, info
    if not pending(e): p1.append('no change waiting after adding the module')
    v = vw(e, w); info['validator'] = str(v)[:300]
    if not ('Ok' in v and 'on ledgerModules as "test module 2", in the money-settings change waiting' in v['Ok']): p1.append(f'validator while the change waits: {str(v)[:240]}')
    st, r = approve(e, w)
    if st != 'ok': p1.append(f'target refused: {str(r)[:240]}'); return p1, info
    for x in LW.upload(e, who(975), w):
        if 'ok' not in x: p1.append(f'upload: {x}')
    activate(e); e.run(4)
    if in_use(e) != sha: p1.append(f'in use {in_use(e).hex() if in_use(e) else None}, not the module added and approved')
    if not any(m['hash'] == sha for m in current(e)): p1.append('the module is not on the current list after the activation')
    info['in_use'] = in_use(e).hex() if in_use(e) else None
    return p1, info


def lm3():
    e = world(); p1, info = [], {}
    w = module(3); sha = hashlib.sha256(w).digest()
    st, r = setf(e, current(e) + [{'hash': sha, 'name': 'test module 3'}]); activate(e)
    if st != 'ok' or not any(m['hash'] == sha for m in current(e)): p1.append(f'setup: {r}'); return p1, info
    st, r = setf(e, [m for m in current(e) if m['hash'] != sha])
    if st != 'ok': p1.append(f'the change leaving it out was refused: {r}'); return p1, info
    v = vw(e, w); info['validator'] = str(v)[:300]
    if not ('Err' in v and NOT_ON in v['Err']): p1.append(f'validator: {str(v)[:240]}')
    st, r = approve(e, w)
    if st != 'reject' or NOT_ON not in r: p1.append(f'target: {st} {str(r)[:240]}')
    return p1, info


def refused_removal(e, lst, what, p1, info, tag):
    pend = pending(e)
    v = vf(e, lst); info[f'{tag} validator'] = str(v)[:300]
    if not ('Err' in v and 'leaves out' in v['Err'] and what in v['Err']): p1.append(f'{tag} validator: {str(v)[:240]}')
    st, r = setf(e, lst); info[f'{tag} target'] = (st, str(r)[:300])
    if st != 'reject' or 'leaves out' not in r: p1.append(f'{tag} target: {st} {str(r)[:240]}')
    if pending(e) != pend: p1.append(f'{tag}: the pending list changed')


def lm4():
    p1, info = [], {}
    me_sha = hashlib.sha256(ME).digest()
    # (a) the module in use
    e = world()
    refused_removal(e, [m for m in current(e) if m['hash'] != me_sha], 'the launch module in use', p1, info, '(a)')
    # (b) the approved module while its pieces upload (1 of 2 sent)
    e = world()
    w = module(4); sha = hashlib.sha256(w).digest()
    setf(e, current(e) + [{'hash': sha, 'name': 'test module 4'}]); activate(e)
    st, r = approve(e, w)
    if st != 'ok': p1.append(f'(b) setup: approval refused {r}')
    else:
        r1 = e.call(who(976), e.x, 'uploadLaunchWasm', (Blob, list(LW.cut(w)[0])))
        info['(b) first piece'] = str(r1)[:120]
        refused_removal(e, [m for m in current(e) if m['hash'] != sha], 'the approved launch module', p1, info, '(b)')
    # (c) a launch ledger's module, after the launch module has switched to another
    e = world()
    r = e.launch(e.users[0], 'List token', 'LST', 10_000)
    if 'ok' not in r: p1.append(f'(c) setup: launch {r}'); return p1, info
    lid = r['ok']['id']
    for _ in range(30):
        v = e.view(lid)
        if v and not any(str(v['stage']).startswith(x) for x in ('paying', 'creating', 'installing', 'verifying', 'handing')): break
        e.p.advance_time(2 * 10 ** 9); e.run(2)
    info['(c) launch stage'] = str(e.view(lid)['stage'])[:60]
    w = module(5); sha = hashlib.sha256(w).digest()
    setf(e, current(e) + [{'hash': sha, 'name': 'test module 5'}]); activate(e)
    st, r = approve(e, w)
    if st != 'ok': p1.append(f'(c) setup: approval refused {r}'); return p1, info
    for x in LW.upload(e, who(977), w): pass
    e.run(4)
    if in_use(e) != sha: p1.append(f'(c) setup: the new module is not in use ({in_use(e).hex() if in_use(e) else None})'); return p1, info
    refused_removal(e, [m for m in current(e) if m['hash'] != me_sha], f'the ledger of launch {lid}', p1, info, '(c)')
    return p1, info


def lm5():
    e = world(); p1, info = [], {}
    w = module(6); sha = hashlib.sha256(w).digest()
    setf(e, current(e) + [{'hash': sha, 'name': 'test module 6'}]); activate(e)
    lst = [m for m in current(e) if m['hash'] != sha]
    v = vf(e, lst); info['validator'] = str(v)[:300]
    if 'Ok' not in v: p1.append(f'validator: {str(v)[:240]}')
    st, r = setf(e, lst)
    if st != 'ok': p1.append(f'target: {r}')
    activate(e)
    if any(m['hash'] == sha for m in current(e)): p1.append('the module is still on the list after the activation')
    return p1, info


if __name__ == '__main__':
    run_dir = sys.argv[1]; os.makedirs(run_dir, exist_ok=True)
    t = time.time(); out, bad = {}, 0
    for name, f in (('LM-1', lm1), ('LM-2', lm2), ('LM-3', lm3), ('LM-4', lm4), ('LM-5', lm5)):
        t0 = time.time()
        try: p1, info = f()
        except Exception as ex:
            import traceback; traceback.print_exc()
            p1, info = [f'exception {type(ex).__name__}: {str(ex)[:300]}'], {}
        out[name] = {'pass': not p1, 'findings': p1, 'info': info}
        bad += bool(p1)
        print(f'RESULT {name} {"PASS" if not p1 else "FAIL"} ({time.time() - t0:.0f}s) {p1}', flush=True)
    json.dump(out, open(os.path.join(run_dir, 'launchlist.json'), 'w'), indent=1, default=str)
    print(f'RESULT {"PASS" if bad == 0 else "FAIL"}: {5 - bad} of 5 launch-module cases  ({time.time() - t:.0f}s)')
