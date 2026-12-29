"""Exercise overlapping camera returns on the compiled ARM application.

Run python -B tests/check_camera_cycles.py [case]. The simulated HMI and phone
do not exercise the vehicle, the real camera or the audio output.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CASES = {
    'ready_pair': 'second reverse while waiting to request a layout',
    'ready_owner': 'temporary owner precedes the second camera status by 120 ms',
    'ready_loan': 'generic loan precedes the second camera status by 120 ms',
    'ready_no_camera': 'temporary ownership never becomes a camera',
    'ready_call': 'temporary ownership becomes a call',
    'ready_cancel': 'cancel during the temporary loan',
    'ready_unplug': 'disconnect during the temporary loan',
    'ready_held': 'temporary owner never releases the window',
    'waiting_reverse': 'second reverse interrupts the first layout request',
    'waiting_will': 'second reverse interrupts the first full-screen transition',
    'waiting_late': 'second reverse starts after the first request expired',
    'waiting_cancel': 'cancel the first request before the second reverse',
    'waiting_call': 'call interrupts the request before a second reverse',
    'waiting_loan': 'owner arrives first while waiting for a grant',
    'granted_0': 'second reverse immediately after full grant',
    'granted_40': 'second reverse before projection acknowledgment settles',
    'granted_140': 'second reverse during phone start',
    'granted_270': 'second reverse before the first video packet',
    'granted_500': 'second reverse before first presentation',
    'granted_800': 'second reverse after first presentation',
    'granted_owner': 'second reverse preceded by owner after grant',
    'granted_slow': 'initial grant at 2.9 s, second reverse 250 ms later',
    'granted_hide': 'second camera returns through a hidden window',
    'granted_direct': 'second camera retains the full-screen grant',
    'granted_cancel': 'cancel immediately before the second reverse',
    'granted_call': 'call immediately before second reverse',
    'granted_cancel_during': 'cancel during the second reverse',
    'granted_unplug': 'unplug during the second reverse',
    'granted_held': 'second camera never releases display',
    'granted_no_grant': 'no second grant',
    'granted_late': 'late second grant',
    'granted_cancel_pending': 'cancel pending second grant',
    'granted_third': 'third reverse interrupts second startup',
    'keeping_cancel': 'camera kept full view but user cancels before the second reverse',
    'keeping_call': 'camera kept full view but call precedes the second reverse',
    'keeping_owner': 'camera kept full view and owner precedes the second reverse',
    'later_call': 'call interrupts the pending return before any layout request',
    'later_media': 'driver selects media while handback is pending',
    'later_invalid': 'unusable full-screen size while no request is active',
    'later_hidden': 'brief hide and confirmed direct grant before request',
    'later_cancel': 'cancel while waiting for a direct grant',
    'later_expiry': 'hidden window returns after handback expired',
    'keeping_release': 'camera kept the full layout on first handback',
    'paired_media': 'media then menu before a full grant',
    'paired_hidden_media': 'media then menu after an intermediate hide',
    'paired_hidden_invalid': 'hidden window becomes an invalid size without a valid grant',
    'paired_hide': 'intermediate hidden layout before a valid pair',
    'paired_480': 'intermediate 480-line layout before a valid pair',
    'paired_single': 'orphan full Did before a valid pair',
    'paired_cancel': 'cancel after an intermediate layout',
    'paired_call': 'call after an intermediate layout',
    'paired_late': 'intermediate layout must not reset the original deadline',
    'paired_hidden_only': 'intermediate hide without any full grant',
    'paired_single_only': 'unpaired full completion only',
    'paired_480_only': '480-line completion only',
}
BLOCK = {
    'paired_media', 'paired_hidden_media', 'paired_hidden_invalid',
    'keeping_cancel', 'keeping_call', 'later_call', 'later_media', 'later_invalid',
    'later_cancel', 'later_expiry',
    'ready_no_camera', 'ready_call', 'ready_cancel', 'ready_unplug', 'ready_held',
    'waiting_late', 'waiting_cancel', 'waiting_call', 'granted_cancel', 'granted_call',
    'granted_cancel_during', 'granted_unplug', 'granted_held', 'granted_no_grant',
    'granted_late', 'granted_cancel_pending', 'paired_cancel', 'paired_call',
    'paired_late', 'paired_hidden_only', 'paired_single_only', 'paired_480_only',
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def one(root, case, out):
    fixture = root / 'tests/test_unit.py'
    package = root / 'build/pkg'
    binary = digest(package / 'Lysview.exe')
    os.environ.update(PURE_PKG=str(package), PURE_OMX_CAPACITY='1')
    sys.path.insert(0, str(fixture.parent))
    sys.argv = [str(fixture), 'direct_rgba']
    src, marker, _ = fixture.read_text().partition('print("----", STORY)')
    assert marker
    script = HERE / 'camera_cycle_cases.py'
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
        key = 'UNIT = os.path.join(ROOT, "build", "test", STORY)'
        assert src.count(key) == 1
        src = src.replace(key, 'UNIT = ' + repr(str(Path(tmp) / 'test')))
        g = dict(__file__=str(fixture), __name__='probe', case=case, resume=case not in BLOCK)
        exec(compile(src, str(fixture), 'exec'), g)
        exec(compile(script.read_bytes(), str(script), 'exec'), g)
        assert digest(package / 'Lysview.exe') == binary
        result = dict(case=case, description=CASES[case], exe=binary, events=g['snapshots'],
                      failures=g['fails'], resumed=g['ok'], expected=case not in BLOCK)
        if out:
            (out / (case + '.json')).write_text(json.dumps(result, indent=2) + '\n')
            (out / (case + '.log')).write_text(g['the_log']())
        return result


def main():
    if not __debug__:
        raise SystemExit('Assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', nargs='?', choices=CASES)
    parser.add_argument('--project', type=Path, default=HERE.parent)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    root = args.project.resolve()
    if args.out:
        args.out.mkdir(exist_ok=True, parents=True)
    if args.case:
        result = one(root, args.case, args.out)
        print(args.case, 'FAILED ' + str(result['failures']) if result['failures'] else 'OK')
        return int(bool(result['failures']))
    binary = digest(root / 'build/pkg/Lysview.exe')

    def run(case):
        command = [sys.executable, '-B', __file__, '--project', str(root), case]
        if args.out:
            command += ['--out', str(args.out)]
        return subprocess.run(command, stdout=subprocess.PIPE, text=True)

    failures = 0
    with ThreadPoolExecutor(3) as pool:
        for job in pool.map(run, CASES):
            failures += int(bool(job.returncode))
            print(job.stdout.strip(), flush=True)
    assert digest(root / 'build/pkg/Lysview.exe') == binary
    print('Checked', len(CASES), 'camera cycles,', len(BLOCK), 'yield,', len(CASES)-len(BLOCK),
          'resume,', failures, 'failed', binary)
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
