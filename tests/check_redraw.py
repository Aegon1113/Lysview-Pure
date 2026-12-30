"""Reproduce missing EGL context/display callbacks with one new frame.
Run python -B tests/check_redraw.py [--out directory] on the built ARM app.
No extra frameSwapped or afterRendering calls are supplied by this test.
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
SINGLE = tuple(f'{position}-{ms}' for position in ('cold', 'reverse', 'still')
               for ms in (0, 250, 500, 1200))
GUARDS = ('cancel', 'camera', 'unplug', 'tile', 'persistent')
CASES = SINGLE + GUARDS + ('display', 'static-layout')


def run(s, case):
    car, dec = s.Car, s.Decoder
    pos, delay = case.split('-') if case in SINGLE else ('still', 500)
    pause = 10000 if case == 'persistent' else int(delay)
    events = []

    def top():
        s.layout = (10, 56, 748, 856, 10, 56, 4)

    def ready():
        return (s.now_is('car', 'live', 'layoutState', 'sessionWanted', 'pictureHeight',
                         'sourceWidth', 'sourceHeight') == (2, 2, 4, 1, 856, 748, 856)
                and s.drawn.get('at') == s.place_of(10, 56, 748, 856))

    def record(where):
        row = dict(stage=where, time=round(s.now, 1), sent=len(car.sent), decoded=dec.made,
                   draws=s.drawn.get('n', 0), height=s.props.get('pictureHeight'),
                   live=s.props.get('live'), rejected=len(s.misses), touches=list(car.touches))
        events.append(row)
        return row

    s.start(top, resume=False)
    car.connect()
    assert s.until(lambda: car.stream, 5000)
    if pos != 'cold':
        assert s.until(ready, 5000)
        s.advance(900)
        if pos == 'reverse':
            car.menu(0)
            s.advance(250)
            s.place(3)
            s.advance(900)
            car.menu(6)
            assert s.until(lambda: len(s.fullscreen_requests) == 1, 4000)
            s.place(4)
            assert s.until(lambda: car.stream, 5000)
        else:
            s.limit = len(car.sent)
            s.advance(500)
            assert ready()
    if case == 'static-layout':
        s.place(4)
        s.advance(800)
    else:
        s.limit = len(car.sent) + 1
    # Start timing the fault at the first actual EGL lookup. Session
    # handback can use most of 250 ms before Qt has a frame to draw.
    # An observation after the context has returned tests the wrong state.
    s.deadline = s.now + (400 if pause else 0)
    start = record('before')
    if pause:
        assert s.until(lambda: bool(s.misses), 400), record('no EGL interruption')
        s.deadline = s.misses[0] + pause
        s.advance(20)
        assert s.now + 15 < s.deadline, events
        missing = record('missing')
        assert not missing['height'] and missing['draws'] == start['draws'], events
        car.touch(1, (120, 125), (120, 125))
        s.advance(3)
        s.press(3, 1)
        s.advance(12)
        assert not car.touches and not car.fingers
    if case in GUARDS:
        if case == 'camera':
            car.menu(0)
        elif case == 'unplug':
            car.unplug()
        elif case == 'tile':
            s.place(3)
        elif case == 'cancel':
            s.press(2, 0)
        s.advance(2300)
        stopped = record('no presentation')
        assert stopped['draws'] == start['draws'] and not stopped['height'], events
        assert not s.tap(757, 911) and not car.fingers and not car.touches
        if case == 'persistent':
            s.advance(4100)
            ended = record('expired')
            assert 2 <= stopped['rejected'] <= 28 and ended['rejected'] == stopped['rejected'], events
            assert ended['live'] == -5 and not ended['height'], events
        else:
            assert not s.fullscreen_requests
    else:
        assert s.until(lambda: ready() and s.drawn['n'] > start['draws'], 1650), record('missed redraw')
        shown = record('presented')
        assert shown['time'] >= s.deadline - 1 and shown['time'] - s.deadline < 450, events
        assert not car.touches and not car.fingers
        assert shown['sent'] == s.limit and shown['decoded'] == start['decoded'] + int(case != 'static-layout'), events
        s.advance(6800)
        assert ready() and s.drawn['n'] == shown['draws'] and len(car.sent) == s.limit, events
        assert s.tap(757, 911) and len(car.fingers) == 1 and ready()
        record('confirmed corner')
        if s.STORY == 'show':
            assert dec.uploads
        else:
            assert dec.imports and not dec.row_copies and not dec.uploads
    s.place(2)
    s.advance(1800)
    s.timers.clear()
    s.threads.append(s.gui)
    s.gui.wake, s.gui.then = s.now, lambda: 0
    assert s.until(lambda: s.gui not in s.threads, 11000)
    assert dec.received == dec.released and dec.opens == dec.freed
    assert not dec.repeated and not dec.stale_draws and not s.audio_calls and not s.focus_requests
    assert not s.fails, s.fails
    assert all(bytes(s.uc.mem_read(a+n, 16)) == b'\xA5'*16 for a, n in s.sizes.items())
    return dict(exe=hashlib.sha256(s.exe).hexdigest(), case=case, mode=s.STORY, events=events,
                drained=True, misses=s.misses, imports=dec.imports, uploads=dec.uploads, copies=dec.row_copies)


def simulate(app, mode, case):
    fixture = HERE / 'test_unit.py'
    os.environ.update(PURE_PKG=str(app / 'build/pkg'), PURE_OMX_CAPACITY='1')
    s = ModuleType('redraw')
    s.__file__ = str(fixture)
    s.limit, s.deadline, s.misses = None, 0, []
    sys.argv = [str(fixture), mode]
    src, sep, _ = fixture.read_text().partition('print("----", STORY)')
    assert sep
    target, value = ('Display', 3) if case == 'display' else ('Context', 4)
    egl = f'    elif n == "eglGetCurrent{target}":'
    packet = '            n = sent[0];'
    unit = 'UNIT = os.path.join(ROOT, "build", "test", STORY)'
    with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()):
        for old, new in [
            (unit, 'UNIT = ' + repr(str(Path(temp) / 'case'))),
            (packet, '''            if limit is not None and len(c.sent) >= limit:
                soon_done.append((now+33, picture))
                return
''' + packet),
            (egl + f' r = {value}', egl + f'''
        if now < deadline:
            misses.append(round(now, 1))
            r = 0
        else:
            r = {value}''')]:
            assert src.count(old) == 1
            src = src.replace(old, new)
        exec(compile(src, str(fixture), 'exec'), vars(s))
        return run(s, case)


def main():
    if not __debug__:
        raise SystemExit('Assertions are required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=MODES)
    parser.add_argument('--case', choices=CASES)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--app', type=Path, default=HERE.parent)
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    app = args.app.resolve()
    if args.child:
        print(json.dumps(simulate(app, args.mode, args.case)))
        return
    if args.out:
        args.out.mkdir(exist_ok=True, parents=True)
    digest = hashlib.sha256((app / 'build/pkg/Lysview.exe').read_bytes()).hexdigest()

    def trial(pair):
        mode, case = pair
        proc = subprocess.run([sys.executable, '-B', __file__, '--app', str(app), '--child',
                               '--mode', mode, '--case', case], text=True, capture_output=True)
        if proc.returncode:
            return pair, proc.stderr or 'child exit ' + str(proc.returncode)
        row = json.loads(proc.stdout)
        assert row['exe'] == digest and (row['mode'], row['case']) == pair
        if args.out:
            (args.out / (mode + '-' + case + '.json')).write_text(json.dumps(row, indent=2) + '\n')
        return pair, None

    tests = [(m, c) for m in MODES for c in CASES if (not args.mode or m == args.mode)
             and (not args.case or c == args.case)]
    failed = []
    with ThreadPoolExecutor(3) as pool:
        for pair, error in pool.map(trial, tests):
            print(*pair, error or 'OK', flush=True)
            if error:
                failed.append(pair)
    assert not failed, failed
    print('PASS', len(tests), 'EGL redraw and ownership cases', digest)


if __name__ == '__main__':
    main()
