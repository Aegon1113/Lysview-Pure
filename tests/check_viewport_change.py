"""Replay HMI rectangle changes on the ARM build, including unpaired updates.

Run python -B tests/check_viewport_change.py [--pkg build/pkg] [--out directory].
Use the same test script with an earlier build/pkg for a direct comparison.
A mismatch exits nonzero and retains the observation when --out is specified.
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
from types import ModuleType

HERE = Path(__file__).resolve().parent
MODES = ('direct_rgba', 'direct_bgra', 'show')
FULL = (10, 56, 748, 856, 10, 56, 4)
MOVED = (14, 120, 748, 856, 0, 0, 4)
SECONDARY = {'wait-x': (0, 56), 'wait-y': (10, 499), 'wait-both': (0, 0),
             'playing': (8, 499), 'still': (0, 0)}
CASES = tuple(SECONDARY) + ('tile-top', 'tile-bottom', 'origin', 'size',
                            'tile-poll-full', 'did-only', 'will-only')


def replay(s, case):
    car, dec = s.Car, s.Decoder
    events, failures = [], []

    def expect(name, condition):
        if not condition:
            failures.append(name)

    def record(stage):
        events.append(dict(stage=stage, time=round(s.now, 1), layout=s.layout,
                           qml=s.now_is('safeX', 'safeY', 'safeWidth', 'safeHeight', 'freeY',
                                        'layoutState', 'live', 'sessionWanted', 'pictureHeight'),
                           draws=s.drawn.get('n', 0), last_view=s.drawn.get('at'),
                           taps=list(car.touches), starts=car.says.count(3)))

    def native(rect=FULL):
        return (s.now_is('safeX', 'safeY', 'safeWidth', 'safeHeight', 'freeY', 'layoutState',
                         'live', 'sessionWanted', 'sourceWidth', 'sourceHeight', 'pictureHeight')
                == (*rect[:4], rect[1], 4, 2, 1, 748, 856, 856)
                and s.drawn.get('at') == s.place_of(*rect[:4]))

    def click(x, y, expected):
        car.touches.clear()
        car.touch(5, (x, y), (x, y))
        s.advance(3)
        s.press(3, 1)
        s.advance(350)
        expect('touch %d,%d' % (x, y), car.touches == expected)
        record('tap')
        car.touches.clear()

    def corners(rect):
        x, y = rect[:2]
        for u, v in ((0, 0), (747, 855)):
            click(x + u, y + v, [(1, u, v), (0, u, v)])

    def launch():
        s.layout = FULL

    s.start(launch, resume=False)
    assert s.now_is('size', 'sessionWanted', 'car') == (2, 1, 1)
    record('wait')
    if case.startswith('wait-'):
        s.layout = (*FULL[:4], *SECONDARY[case], 4)
        s.advance(600)
        record('poll')
        expect('still waiting on same grant', s.now_is('live', 'sessionWanted') == (0, 1))
    car.connect()
    first = s.until(native, 4000)
    record('first')
    expect('native frame', first)
    if first:
        s.advance(250)
        if case in SECONDARY:
            if not case.startswith('wait-'):
                if case == 'still':
                    s.freeze = True
                    s.advance(120)
                sent = len(car.sent)
                s.layout = (*FULL[:4], *SECONDARY[case], 4)
                s.advance(800)
                record('poll')
                expect('grant retained', native())
                if case == 'still':
                    expect('no new source', sent == len(car.sent))
            corners(FULL)
            expect('native interaction', native() and car.says == [3] and dec.opens == 1)
        elif case in ('tile-top', 'tile-bottom'):
            s.place(3)
            s.advance(350)
            assert s.drawn['at'] == s.place_of(8, 499, 748, 397)
            record('tile')
            top = 320 if case == 'tile-top' else 611
            s.layout = (8, 320, 748, 576, 8, top, 3)
            s.advance(350)
            record('changed banner')
            expect('tile bounds', s.now_is('freeY', 'layoutState', 'pictureHeight') == (top, 3, 856))
            expect('tile crop', abs(dec.crop[1] - (896 - top) / 856) < 1e-5)
            s.views.clear()
            click(220, 700, [])
            target = s.place_of(8, top, 748, 896 - top)
            expect('only new tile rectangle', s.views and all(v == target for v in s.views))
            s.place(4)
            s.advance(450)
            expect('full after tile', native())
            corners(FULL)
        else:
            if case == 'tile-poll-full':
                s.place(3)
                s.advance(350)
                assert s.props['layoutState'] == 3 and s.props['pictureHeight'] == 856
                s.layout = FULL
            else:
                s.layout = (10, 56, 748, 480, 10, 56, 4) if case == 'size' else MOVED
                if case == 'did-only':
                    s.emit('notifyDidSetWidgetState()')
                elif case == 'will-only':
                    s.emit('notifyWillSetWidgetState()')
            # Allow one 250 ms layout poll. Missing Did must remain blocked
            # beyond the same-rectangle watchdog's 2500 ms recheck.
            s.advance(350)
            record('authority lost')
            expect('old picture retired', not s.props['pictureHeight'])
            s.views.clear()
            click(200, 300, [])
            s.advance(3000)
            record('still blocked')
            expect('no draw while blocked', not s.views and not s.props['pictureHeight'])
            expect('no input while blocked', not car.touches and not car.fingers)
            if case == 'will-only':
                s.emit('notifyDidSetWidgetState()')
            else:
                s.layout = MOVED
                s.emit('notifyWillSetWidgetState()')
                s.advance(100)
                s.emit('notifyDidSetWidgetState()')
            expect('paired return', s.until(lambda: native(MOVED), 4000))
            record('paired return')
            expect('no old view on return', s.views and all(v == s.place_of(*MOVED[:4]) for v in s.views))
            expect('no queued tap on return', not car.touches and not car.fingers)
            corners(MOVED)
        if s.STORY == 'show':
            expect('fallback upload', dec.uploads > 0)
        else:
            expect('direct texture', dec.imports and not dec.row_copies and not dec.uploads)
    expect('no implicit request', not s.fullscreen_requests)
    s.place(2)
    s.advance(1800)
    s.timers.clear()
    s.threads.append(s.gui)
    s.gui.wake, s.gui.then = s.now, lambda: 0
    assert s.until(lambda: s.gui not in s.threads, 11000)
    assert dec.received == dec.released and dec.opens == dec.freed
    assert not dec.repeated and not dec.stale_draws and not s.audio_calls and not s.focus_requests
    assert not s.fails, s.fails
    return dict(case=case, mode=s.STORY, exe=hashlib.sha256(s.exe).hexdigest(),
                events=events, failures=failures, stale_draws=dec.stale_draws)


def simulate(pkg, mode, case):
    fixture = HERE / 'test_unit.py'
    os.environ.update(PURE_PKG=str(pkg), PURE_OMX_CAPACITY='1')
    sys.argv = [str(fixture), mode]
    s = ModuleType('viewport')
    s.__file__ = str(fixture)
    s.freeze, s.views = False, []
    src, marker, _ = fixture.read_text().partition('print("----", STORY)')
    assert marker
    packet = '            n = sent[0];'
    draw = '        drawn["at"] = drawn["last"];'
    with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()):
        for old, new in [
            ('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = ' + repr(str(Path(temp) / 'trial'))),
            (packet, '            if freeze: return\n' + packet),
            (draw, '        views.append(drawn["last"])\n' + draw),
        ]:
            assert src.count(old) == 1
            src = src.replace(old, new)
        exec(compile(src, str(fixture), 'exec'), vars(s))
        return replay(s, case)


def main():
    if not __debug__:
        raise SystemExit('Assertions are required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pkg', type=Path, default=HERE.parent / 'build/pkg')
    parser.add_argument('--out', type=Path)
    parser.add_argument('--case', choices=CASES)
    parser.add_argument('--mode', choices=MODES)
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    pkg = args.pkg.resolve()
    if args.child:
        print(json.dumps(simulate(pkg, args.mode, args.case)))
        return
    digest = hashlib.sha256((pkg / 'Lysview.exe').read_bytes()).hexdigest()
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)

    def trial(pair):
        mode, case = pair
        proc = subprocess.run([sys.executable, '-B', __file__, '--pkg', str(pkg),
                               '--child', '--mode', mode, '--case', case],
                              capture_output=True, text=True)
        if proc.returncode:
            return dict(case=case, mode=mode, failures=[proc.stderr or 'exit ' + str(proc.returncode)])
        row = json.loads(proc.stdout)
        assert row['exe'] == digest and (row['mode'], row['case']) == pair
        if args.out:
            (args.out / f'{mode}-{case}.json').write_text(json.dumps(row, indent=2) + '\n')
        return row

    pairs = [(m, c) for m in MODES for c in CASES if (not args.mode or m == args.mode)
             and (not args.case or c == args.case)]
    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(trial, pairs))
    failed = [row for row in rows if row['failures']]
    for row in failed:
        print(row['mode'], row['case'], *row['failures'])
    print('FAIL' if failed else 'PASS', len(rows) - len(failed), '/', len(rows), digest)
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
