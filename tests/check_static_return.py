"""Static CarPlay pages during a layout change, on the compiled ARM program.

Run python -B tests/check_static_return.py [--out path] after build.py.
The simulated phone emits one page update only after a complete tap. Exercise
both direct colour orders and the upload path, including loss of ownership.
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
GUARDS = ('cancel', 'camera', 'unplug')
CASES = ('normal', 'idle', 'same', 'tile', 'tile_active', 'same_active',
         'mid_transition', 'new_on_return', 'long_idle_tile', 'repeat_same',
         'clock_wrap', 'superseded_timeout') + GUARDS


def exercise(s, case):
    car, decoder = s.Car, s.Decoder
    events = []

    def record(stage):
        item = {k: s.props.get(k) for k in ('car', 'live', 'layoutState', 'pictureHeight',
                                           'sessionWanted', 'sourceWidth', 'sourceHeight')}
        item.update(stage=stage, ms=round(s.now, 1), sent=len(car.sent), decoded=decoder.made,
                    draws=s.drawn.get('n', 0), opens=decoder.opens, starts=car.says.count(3),
                    touches=list(car.touches), page_turns=len(s.page_turns))
        events.append(item)
        return item

    def full_frame():
        return (s.now_is('car', 'live', 'layoutState', 'sessionWanted', 'pictureHeight',
                         'sourceWidth', 'sourceHeight') == (2, 2, 4, 1, 856, 748, 856)
                and s.drawn.get('at') == s.place_of(10, 56, 748, 856))

    def first_view():
        s.layout = (10, 56, 748, 856, 10, 56, 4)

    s.start(first_view, resume=False)
    car.connect()
    assert s.until(full_frame, 4000)
    s.advance(350)
    s.still = case not in ('normal', 'tile_active', 'same_active')
    s.advance(1000)
    before = record('initial')
    assert full_frame() and car.says == [3] and decoder.opens == 1
    changed = case not in ('normal', 'idle')
    if case in ('long_idle_tile', 'clock_wrap'):
        s.advance(30000)
        quiet = record('before_tile')
        assert full_frame() and quiet['sent'] == before['sent'] and quiet['draws'] == before['draws']
    if case == 'repeat_same':
        s.place(4)
        first = record('first_layout')
        assert not first['pictureHeight']
        assert s.until(lambda: full_frame() and s.drawn['n'] > first['draws'], 1600)
        s.advance(200)
        returned = record('first_confirmed')
        assert full_frame() and returned['sent'] == before['sent']
        assert returned['decoded'] == before['decoded'] and not car.fingers and not car.touches
    if case.startswith('tile') or case in ('long_idle_tile', 'clock_wrap'):
        s.place(3)
        s.advance(200)
        assert s.props['layoutState'] == 3
    if case in ('mid_transition', 'superseded_timeout'):
        # Deliver an update while the HMI has withdrawn the layout. The
        # previously displayed pixels are no longer a valid still page.
        s.emit('notifyWillSetWidgetState()')
        s.one_update = True
        s.advance(200)
        assert len(car.sent) == before['sent'] + 1 and decoder.made > before['decoded']
        s.emit('notifyDidSetWidgetState()')
    elif changed:
        s.place(4)
    granted = record('after_layout')
    if changed and s.still:
        assert not granted['pictureHeight']
        car.touch(9 if case == 'long_idle_tile' else 1, (100, 120), (100, 120))
        s.advance(3)
        s.press(3, 1)
        s.advance(47)
        assert not car.touches and not car.fingers and not s.page_turns

    if case in GUARDS:
        if case == 'cancel':
            s.press(2, 0)
        elif case == 'camera':
            car.menu(0)
        else:
            car.unplug()
        s.advance(2400)
        stop = record('yield')
        assert not stop['pictureHeight'] and not decoder.use
        assert stop['draws'] == granted['draws'] and not s.tap(757, 911)
        assert not car.fingers and not car.touches and not s.page_turns
        assert car.says.count(3) == 1 and not s.fullscreen_requests
    else:
        if case in ('mid_transition', 'superseded_timeout'):
            s.advance(1600)
            hidden = record('superseded')
            assert hidden['draws'] == granted['draws'] and not hidden['pictureHeight']
            assert not s.tap(757, 911) and not car.fingers and not car.touches
        if case in ('new_on_return', 'mid_transition', 'superseded_timeout'):
            if case == 'superseded_timeout':
                s.advance(5000)
                timeout = record('bounded_wait')
                assert timeout['live'] == -5 and not timeout['pictureHeight']
                assert not car.fingers and not car.touches
            s.one_update = True
        if changed:
            assert s.until(lambda: full_frame() and s.drawn['n'] > granted['draws'],
                           1550 if s.still else 1600), record('missed_return')
        s.advance(200)
        restored = record('confirmed')
        assert full_frame() and not car.touches and not car.fingers and not s.page_turns
        if s.still:
            assert restored['sent'] == granted['sent'] + int(case in ('new_on_return', 'mid_transition', 'superseded_timeout'))
            if case in ('long_idle_tile', 'repeat_same'):
                assert restored['sent'] == before['sent'] and restored['decoded'] == before['decoded']
        s.advance(30000 if s.still else 1000)
        late = record('late')
        assert full_frame() and not car.fingers and not car.touches
        if s.still:
            assert late['sent'] == restored['sent'] and late['draws'] == restored['draws']
        down_ms = int(s.now)
        assert s.tap(757, 911) and len(car.fingers) == 1
        if case == 'clock_wrap':
            assert down_ms > 65535 and s.named == [(1, down_ms & 65535)]
        tap = record('corner')
        assert full_frame() and tap['draws'] > late['draws']
        if s.still:
            assert len(s.page_turns) == 1 and tap['sent'] == late['sent'] + 1
            assert tap['decoded'] == late['decoded'] + 1
        s.still = False
        s.advance(1300)
        final = record('moving')
        assert full_frame() and final['draws'] > tap['draws'] and not s.fullscreen_requests
        assert car.says == [3] and decoder.opens == 1 and not decoder.freed

    if s.STORY == 'show':
        assert decoder.uploads
    else:
        assert decoder.imports and not decoder.row_copies and not decoder.uploads
    s.place(2)
    s.advance(1800)
    s.timers.clear()
    s.threads.append(s.gui)
    s.gui.wake, s.gui.then = s.now, lambda: 0
    assert s.until(lambda: s.gui not in s.threads, 11000)
    assert decoder.received == decoder.released and decoder.opens == decoder.freed
    assert not decoder.repeated and not decoder.stale_draws
    assert not s.audio_calls and not s.focus_requests and not s.fails
    assert all(bytes(s.uc.mem_read(a+n, 16)) == b'\xA5'*16 for a, n in s.sizes.items())
    return dict(case=case, mode=s.STORY, events=events, drained=True, imports=decoder.imports,
                uploads=decoder.uploads, row_copies=decoder.row_copies, named=s.named)


def simulate(app, mode, case):
    fixture = HERE / 'test_unit.py'
    src, stop, _ = fixture.read_text().partition('print("----", STORY)')
    unit = 'UNIT = os.path.join(ROOT, "build", "test", STORY)'
    packet = '            n = sent[0];'
    assert stop and src.count(unit) == src.count(packet) == 1
    os.environ.update(PURE_PKG=str(app / 'build/pkg'), PURE_OMX_CAPACITY='1')
    sys.argv = [str(fixture), mode]
    s = ModuleType('static_sim')
    s.__file__ = str(fixture)
    s.still, s.one_update, s.page_turns = False, False, []
    s.named = []
    if case == 'clock_wrap':
        # The original mock uses unsigned >= on truncated milliseconds.
        # Model a receiver selecting the current contact across a wrap.
        # Assert the exact ID and 16-bit timestamp supplied by the ARM app
        # as well as the delivered coordinates. No product hooks change.
        mark = '        c.fingers.append(finger);'
        match = 'if f == finger and when >= since:'
        assert src.count(mark) == src.count(match) == 1
        src = src.replace(mark, '        named.append((finger, since))\n' + mark)
        src = src.replace(match, 'if f == finger and ((when - since) & 65535) <= 1500:')

    src = src.replace(packet, '''            global one_update
            if still:
                if one_update:
                    one_update = False
                elif len(c.touches) == 2 and not page_turns:
                    page_turns.append(now)
                else:
                    soon_done.append((now+33, picture))
                    return
''' + packet)
    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
        src = src.replace(unit, 'UNIT = ' + repr(str(Path(tmp) / 'case')))
        exec(compile(src, str(fixture), 'exec'), vars(s))
        row = exercise(s, case)
        row['exe'] = hashlib.sha256(s.exe).hexdigest()
        return row


def main():
    if not __debug__:
        raise SystemExit('Assertions are required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=CASES)
    parser.add_argument('--mode', choices=MODES)
    parser.add_argument('--app', type=Path, default=HERE.parent)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    app = args.app.resolve()
    if args.child:
        assert args.mode and args.case
        print(json.dumps(simulate(app, args.mode, args.case)))
        return
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256((app / 'build/pkg/Lysview.exe').read_bytes()).hexdigest()

    def run(pair):
        mode, case = pair
        cmd = [sys.executable, '-B', __file__, '--child', '--app', str(app),
               '--mode', mode, '--case', case]
        data = json.loads(subprocess.check_output(cmd, text=True))
        assert data['exe'] == digest and (data['mode'], data['case']) == pair
        if args.out:
            (args.out / (mode + '-' + case + '.json')).write_text(json.dumps(data, indent=2) + '\n')
        return mode, case

    tests = [(m, c) for m in MODES for c in CASES
             if (not args.mode or m == args.mode) and (not args.case or c == args.case)]
    with ThreadPoolExecutor(3) as pool:
        for mode, case in pool.map(run, tests):
            print(mode, case, 'OK', flush=True)
    print('PASS', len(tests), 'static return and guard cases', digest)


if __name__ == '__main__':
    main()
