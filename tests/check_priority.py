"""Run the built ARM app with simulated call, camera and media interruptions.

Run python -B tests/check_priority.py [--case call_fault] after build.py.
Optional --app points at another source tree with its own compiled package.
Optional --out records per-case observations, application logs and hashes.
These checks exercise video return and detect direct audio/focus requests.
They cannot establish physical sound, routing, microphone or remote playback.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CASES = (
    'call', 'camera', 'call_camera', 'camera_call', 'call_reverse_call',
    'call_tile', 'camera_call_tile', 'call_detach', 'call_replug', 'call_cancel',
    'call_media', 'camera_call_media', 'call_popup', 'camera_popup',
    'call_in_tile_replug', 'call_release_tile', 'call_return_camera',
    'call_return_call', 'full_media',
)
TRANSIENT = (
    'call', 'camera', 'call_camera', 'camera_call', 'call_reverse_call',
    'call_replug', 'call_media', 'camera_call_media', 'call_popup',
    'camera_popup', 'full_media',
)
GUARDS = ('call', 'camera', 'call_camera', 'camera_call')
TESTS = (CASES + tuple(s + '_fault' for s in TRANSIENT)
         + tuple(s + '_double' for s in GUARDS)
         + tuple(s + '_abort' for s in GUARDS))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def simulate(app, name):
    fixture = app / 'tests/test_unit.py'
    pkg = app / 'build/pkg'
    exe = pkg / 'Lysview.exe'
    digest = sha(exe)
    sequence = HERE / 'priority_cases.py'
    case, mode = name, 'normal'
    for suffix in ('fault', 'double', 'abort'):
        if name.endswith('_' + suffix):
            case, mode = name.removesuffix('_' + suffix), suffix
            break
    os.environ.update(PURE_PKG=str(pkg), PURE_OMX_CAPACITY='1')
    sys.path.insert(0, str(fixture.parent))
    sys.argv = [str(fixture), 'direct_rgba']
    with tempfile.TemporaryDirectory() as tmp:
        src, stop, _ = fixture.read_text().partition('print("----", STORY)')
        unit = 'UNIT = os.path.join(ROOT, "build", "test", STORY)'
        assert stop and src.count(unit) == 1
        src = src.replace(unit, 'UNIT = ' + repr(str(Path(tmp) / 'sim')))
        if mode != 'normal':
            # Injection is confined to this private copy of the mock driver.
            key = 'elif n == "OMX_GetHandle":'
            assert src.count(key) == 1
            src = src.replace(key, '''elif n == "OMX_GetHandle" and Decoder.opens == 1 and len(fault_times) < max_faults:
        fault_times.append(now)
        r = 0x80001001
    ''' + key)
        env = dict(__name__='priority_sim', __file__=str(fixture), case=case,
                   test_mode=mode, fault_times=[], max_faults=2 if mode == 'double' else 1)
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(src, str(fixture), 'exec'), env)
            exec(compile(sequence.read_bytes(), str(sequence), 'exec'), env)
        record = env['result']
        record.update(case=name, exe=digest, fixture=sha(fixture),
                      failed=env['fails'], audio=env['audio_calls'],
                      activation=env['focus_requests'])
        assert sha(exe) == digest
        return dict(record=record, log=env['the_log']())


def main():
    if not __debug__:
        raise SystemExit('Assertions are required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', type=Path, default=HERE.parent)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--case', choices=TESTS)
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    app = args.app.resolve()
    if args.child:
        assert args.case
        print(json.dumps(simulate(app, args.case)))
        return
    if args.out:
        args.out.mkdir(exist_ok=True, parents=True)
    digest = sha(app / 'build/pkg/Lysview.exe')

    def invoke(name):
        cmd = [sys.executable, '-B', __file__, '--child', '--app', str(app), '--case', name]
        result = json.loads(subprocess.check_output(cmd, text=True))
        row = result['record']
        assert row['case'] == name and row['exe'] == digest
        if args.out:
            (args.out / (name + '.json')).write_text(json.dumps(row, indent=2) + '\n')
            (args.out / (name + '.log')).write_text(result['log'])
        return row

    names = (args.case,) if args.case else TESTS
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(invoke, names))
    for row in rows:
        print(row['case'], row['outcome'], row['starts'], row['faults'], row['failed'])
    bad = [r['case'] for r in rows if r['failed'] or r['outcome'] != r['expected']]
    if bad:
        raise SystemExit('FAILED ' + ', '.join(bad))
    print('PASS', len(rows), 'priority handbacks and guards', digest)


if __name__ == '__main__':
    main()
