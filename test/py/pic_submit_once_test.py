"""Proof of docs/TESTS.md, on the engine harness (V3STEP_WASM).
  python3 test/py/pic_submit_once_test.py <run_dir>           PIC_OLD=<dir>: the plant, the pic.py in <dir>
Each case is a child process with one fault at the HTTP session, by endpoint:
  P1 read/ingress_status inside an update: the real read, then a 500
  P2 update/tick inside an update: the real tick, then a 500
  P3 update/submit_ingress_message: a 409 (busy), nothing sent
  P4 update/submit_ingress_message: the real submit, then a 500
  P5 no fault
  P6 a GET read (read/topology): a 409, nothing sent, then the real read (docs/TESTS.md, "pic.py's busy wait")
  P7 read/ingress_status inside an update: 30 busy (409) answers in a row, then the real read
The update is stepAt(0, one op). repeats() counts a second run of the same chunk; stepAt(1, one op) is accepted only
if the first chunk ran exactly once (base == applied)."""
import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))
OP = b''.join(((v % (1 << 256)).to_bytes(32, 'big')) for v in (9, 3000, 0, 0, 0, 1 << 96, 6))   # create a pool


def child(case):
    if os.environ.get('PIC_OLD'): sys.path.insert(0, os.environ['PIC_OLD'])
    sys.path.insert(1, HERE)
    import requests
    import pic as PIC          # first: v3step puts its own directory first on sys.path before it imports pic
    import v3step as V
    assert V.Pic is PIC.Pic, 'v3step and this test use different pic.py copies'
    pic = PIC.Pic(); cid = pic.install(V.WASM)
    sess = pic.p.server.request_client
    real = sess.post
    facts = {'case': case}
    want = {'P1': ('read/ingress_status', 'after'), 'P2': ('update/tick', 'after'),
            'P3': ('update/submit_ingress_message', 'busy'), 'P4': ('update/submit_ingress_message', 'after'),
            'P7': ('read/ingress_status', 'busy30'), 'P9': ('read/ingress_status', 'started'), 'P10': ('update/tick', 'started')}.get(case)
    armed = {'on': False}; left = {'n': 30}

    def fake(code):
        r = requests.Response(); r.status_code = code; r._content = b'{"forced": "fault for the submit-once proof"}'
        r.headers['Content-Type'] = 'application/json'; return r

    def post(url, *a, **k):
        if armed['on'] and want and want[1] == 'busy30' and url.endswith('/' + want[0]):
            left['n'] -= 1
            if left['n'] == 0: armed['on'] = False
            return fake(409)
        if armed['on'] and want and url.endswith('/' + want[0]):
            armed['on'] = False
            if want[1] == 'busy': return fake(409)
            if want[1] == 'started':
                if want[0] == 'update/tick': real(url, *a, **k)
                r_ = requests.Response(); r_.status_code = 202; r_._content = b'{"state_label": "AAAA", "op_id": "forced started"}'
                r_.headers['Content-Type'] = 'application/json'; return r_
            real(url, *a, **k); return fake(500)
        return real(url, *a, **k)
    sess.post = post
    real_get = sess.get
    get_armed = {'on': case == 'P6'}
    def get(url, *a, **k):
        if get_armed['on'] and url.endswith('/read/topology'):
            get_armed['on'] = False; return fake(409)
        return real_get(url, *a, **k)
    sess.get = get
    if case == 'P6':
        facts['topology_read'] = bool(pic.p._instance_get('read/topology'))
    armed['on'] = True
    try:
        r = PIC.ret_blob(pic.update(cid, 'stepAt', V.step_at_arg(0, OP)))
        facts['reply_bytes'] = len(r)
    except Exception as x:
        facts['raised'] = f'{type(x).__name__}: {str(x)[:160]}'
    armed['on'] = False
    for _ in range(10): pic.p.tick()
    facts['repeats'] = V.repeats(pic, cid)
    try:
        pic.update(cid, 'stepAt', V.step_at_arg(1, OP)); facts['next_base_accepted'] = True
    except Exception as x:
        facts['next_base_accepted'] = False; facts['next_base_error'] = str(x)[:160]
    print(json.dumps(facts), flush=True)


def leak():
    """P8 (docs/TESTS.md, "pic.py: the wrapper kept every PocketIC instance alive"): 30 Pic objects built and dropped one at a
    time, with no gc.collect(): the server's live instances must not grow by more than 1"""
    if os.environ.get('PIC_OLD'): sys.path.insert(0, os.environ['PIC_OLD'])
    sys.path.insert(1, HERE)
    import requests
    import pic as PIC
    base = PIC.Pic(); url = base.p.server.url
    live = lambda: sum(1 for x in requests.get(url + '/instances').json() if x != 'Deleted')
    n0 = live()
    for _ in range(30):
        q = PIC.Pic(); q.p.tick(); del q
    print(json.dumps({'case': 'P8', 'live_before': n0, 'live_after': live()}), flush=True)


def main():
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    old = bool(os.environ.get('PIC_OLD'))
    res, ok = {}, True
    for case in ('P1', 'P2', 'P3', 'P4', 'P5', 'P6', 'P7', 'P8', 'P9', 'P10'):
        p = subprocess.run([sys.executable, os.path.abspath(__file__), '--child', case], capture_output=True, text=True)
        open(os.path.join(out, f'{case}-stderr.txt'), 'w').write(p.stderr)
        lines = [l for l in p.stderr.splitlines() if l.startswith('pic retry:') or l.startswith('pic: submit')]
        f = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 and p.stdout.strip() else None
        if f is None: good, why = False, f'child exit {p.returncode}: {p.stderr[-300:]}'
        elif case == 'P8':
            grew = f['live_after'] - f['live_before']
            good, why = grew <= 1, f'live instances grew by {grew} (at most 1)'
        elif case == 'P4':
            good = 'AmbiguousSubmit' in f.get('raised', '') and f['repeats'] == 0 and f['next_base_accepted'] and \
                len(lines) == 1 and 'ambiguous' in lines[0]
            why = 'stopped, not resent, ran once'
        else:
            n_lines = {'P1': 1, 'P2': 1, 'P3': 2, 'P5': 0, 'P6': 2, 'P7': 2, 'P9': 2, 'P10': 0}[case]
            good = 'reply_bytes' in f and f['repeats'] == 0 and f['next_base_accepted'] and len(lines) == n_lines
            if case == 'P6': good = good and f.get('topology_read') is True
            if case in ('P3', 'P6', 'P7', 'P9'): good = good and not any('gave up' in l for l in lines) and 'busy cleared' in lines[-1]
            why = f'{n_lines} retry line(s), the reply, ran once'
        res[case] = {'facts': f, 'lines': lines, 'want': why, 'pass': good}
        ok &= good
        print(f'{case}: {"pass" if good else "FAIL"}: {f}; lines {lines}', flush=True)
    json.dump({'old': old, 'cases': res}, open(os.path.join(out, 'pic_submit_once.json'), 'w'), indent=1)
    if old:
        p1 = res['P1']['facts'] or {}
        shown = p1.get('repeats') == 1 or not p1.get('next_base_accepted', True)
        p8 = res.get('P8', {}).get('facts') or {}
        print(f'plant P8: live instances grew by {p8.get("live_after", 0) - p8.get("live_before", 0)}', flush=True)
        print(f'RESULT {"FAIL" if shown else "PASS"}: plant (pic.py before the change): P1 {"ran the chunk twice" if shown else "showed no double run"} '
              f'(repeats {p1.get("repeats")}, next base accepted {p1.get("next_base_accepted")})', flush=True)
    else:
        print(f'RESULT {"PASS" if ok else "FAIL"}: pic.py submits an update once and waits out a busy instance: P1 to P7', flush=True)


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[1] == '--child': leak() if sys.argv[2] == 'P8' else child(sys.argv[2])
    else: main()
