"""Retry logging (docs/TESTS.md): R18-1, a forced transport error shows one retry line per
call and the calls succeed; R18-2, the same calls without it show none.
  python3 test/py/pic_retry_test.py <run_dir>            the engine harness wasm is V3STEP_WASM
The error is a requests ConnectionError raised by the client's session before the request is sent, on the first
HTTP request of one update (stepAt) and of one query (repeats)."""
import json, os, subprocess, sys
HERE = os.path.dirname(os.path.abspath(__file__))


def child(force):
    sys.path.insert(0, HERE)
    import requests
    import v3step as V
    from pic import Pic, ret_blob
    pic = Pic(); cid = pic.install(V.WASM)
    sess = pic.p.server.request_client
    real = sess.post
    left = {'n': 0}
    def post(*a, **k):
        if left['n'] > 0:
            left['n'] -= 1
            raise requests.exceptions.ConnectionError('forced transport error (R18 proof), raised before sending')
        return real(*a, **k)
    sess.post = post
    if force: left['n'] = 1
    r = ret_blob(pic.update(cid, 'stepAt', V.step_at_arg(0, b'')))
    if force: left['n'] = 1
    n = V.repeats(pic, cid)
    print(json.dumps({'force': force, 'update_reply_bytes': len(r), 'repeats': n, 'retries': {f'{k} {m}': v for (k, m), v in pic.retries.items()}}), flush=True)


def main():
    out = sys.argv[1]; os.makedirs(out, exist_ok=True)
    res, ok = {}, True
    for name, force in (('R18-1 forced error', True), ('R18-2 no forced error', False)):
        p = subprocess.run([sys.executable, os.path.abspath(__file__), '--child', '1' if force else '0'], capture_output=True, text=True)
        open(os.path.join(out, f'{name.split()[0]}-stderr.txt'), 'w').write(p.stderr)
        lines = [l for l in p.stderr.splitlines() if l.startswith('pic retry:')]
        want = ['pic retry: update stepAt attempt 1 of 8 failed', 'pic retry: query repeats attempt 1 of 8 failed'] if force else []
        got = [l.split(': ConnectionError')[0] for l in lines]
        facts = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 and p.stdout.strip() else None
        good = p.returncode == 0 and got == want and facts is not None and facts['repeats'] == 0
        res[name] = {'exit': p.returncode, 'retry_lines': lines, 'child': facts, 'pass': good}
        ok &= good
        print(f'{name}: {"pass" if good else "FAIL"}: exit {p.returncode}, retry lines {lines}, child {facts}', flush=True)
    json.dump(res, open(os.path.join(out, 'pic_retry.json'), 'w'), indent=1)
    print(f'RESULT {"PASS" if ok else "FAIL"}: retry logging: R18-1 and R18-2', flush=True)


if __name__ == '__main__':
    if len(sys.argv) > 2 and sys.argv[1] == '--child': child(sys.argv[2] == '1')
    else: main()
