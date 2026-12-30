"""Re-enter reverse while the first authorized native picture is pending.

Run python -B tests/check_camera_first_frame.py [case] [--out directory].
These ARM simulations use the built application and the existing mock HMI,
decoder and phone. They do not exercise a real camera or audio route.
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
import types

HERE = Path(__file__).resolve().parent
DELAYS = (200, 2600, 3000, 3100, 4800, 6400, 7500)
RESUME = tuple('factory_' + str(t) for t in DELAYS) + (
    'ordinary', 'retained', 'same_layout', 'early_tile', 'owner_first', 'second_direct')
YIELD = ('cancel', 'call', 'unplug', 'media', 'old_tile', 'owner_only',
         'second_cancel', 'second_held', 'second_late', 'first_late')
CASES = RESUME + YIELD


def exercise(sim, case):
    car, decoder = sim.Car, sim.Decoder
    advance, until, place, check = sim.advance, sim.until, sim.place, sim.check
    asks = sim.fullscreen_requests
    events = []

    def record(stage):
        events.append(dict(stage=stage, at=round(sim.now), requests=len(asks),
                           commands=car.says[:], phone=car.phone(), stream=car.stream,
                           decoded=decoder.made, drawn=sim.drawn.get('n', 0),
                           height=sim.props['pictureHeight'], live=sim.props['live'],
                           layout=sim.props['layoutState'], wanted=sim.props['sessionWanted']))

    def native():
        return (sim.now_is('layoutState', 'safeWidth', 'safeHeight', 'car', 'live',
                           'sourceWidth', 'sourceHeight', 'pictureHeight', 'videoLocked')
                == (4, 748, 856, 2, 2, 748, 856, 856, 0)
                and sim.drawn.get('at') == sim.place_of(10, 56, 748, 856)
                and car.phone() and car.stream)

    sim.connected()
    sim.live()
    advance(400)
    assert native()
    record('native')
    car.menu(0)
    advance(220)
    if case != 'retained':
        place(3)
    advance(640)
    assert not decoder.use and not sim.props['pictureHeight'] and not asks
    record('camera')
    if case == 'ordinary':
        car.menu(6)
    else:
        car.car_takes(0)
        advance(20)
        car.menu(3)
    if case == 'retained':
        assert until(lambda: sim.props['live'] != 3, 1500) and not asks
    else:
        assert until(lambda: len(asks) == 1, 3500)
        if case == 'first_late':
            advance(3300)
        place(4)
    record('grant' if case != 'first_late' else 'late')
    delay = int(case.split('_')[1]) if case.startswith('factory_') else 3100 if case == 'ordinary' else 4800
    advance(delay)
    record('before_second')
    if case in ('ordinary', 'factory_7500'):
        check('first handback already presented', native())
    else:
        check('no intervening draw', not sim.props['pictureHeight']
              and events[-1]['drawn'] == events[1]['drawn'])
    if case == 'same_layout':
        place(4)
        advance(190)
    if case in ('old_tile', 'early_tile'):
        place(3)
        advance(1200 if case == 'old_tile' else 60)
    if case in ('owner_first', 'owner_only'):
        car.car_takes(2)
        advance(120)
    if case == 'cancel':
        sim.press(2, 0)
        advance(200)
    if case == 'unplug':
        car.unplug()
        advance(270)
    if case in ('call', 'media'):
        car.menu(1 if case == 'call' else 2)
        advance(220)
    if case != 'owner_only':
        car.menu(0)
    advance(220)
    if case not in ('second_direct', 'old_tile', 'early_tile'):
        place(3)
    advance(1000)
    if case == 'second_cancel':
        sim.press(2, 0)
    previous = 0 if case == 'retained' else 1
    check('respect priority owner', not decoder.use and not sim.props['pictureHeight']
          and len(asks) == previous and not car.fingers and not car.touches)
    record('second_owner')
    baseline = events[-1]
    if case != 'second_held':
        car.menu(6)
    expect = case in RESUME
    if (expect and case != 'second_direct') or case == 'second_late':
        previous += 1
        if until(lambda: len(asks) == previous, 3300):
            record('second_request')
            check('wait for paired full grant', not decoder.use and not sim.props['pictureHeight']
                  and car.says == baseline['commands'])
            if case == 'second_late':
                advance(3300)
            place(4)
    ok = until(native, 12000)
    check('expected native recovery or yield', ok == expect)
    if ok:
        advance(230)
        check('fresh native frame', native() and decoder.made > baseline['decoded']
              and sim.drawn['n'] > baseline['drawn'] and decoder.given[-1] in car.sent[-3:])
        check('native corner touch', sim.tap(757, 911) and native())
    else:
        check('no unauthorized projection', not decoder.use and not sim.props['pictureHeight']
              and car.says.count(3) == baseline['commands'].count(3))
    check('one request per eligible release', len(asks) == previous)
    check('direct texture', decoder.imports and not decoder.row_copies and not decoder.uploads)
    record('result')
    if car.phone():
        car.unplug()
    advance(1800)
    place(2)
    advance(1800)
    sim.timers.clear()
    sim.threads.append(sim.gui)
    sim.gui.wake, sim.gui.then = sim.now, lambda: 0
    exited = until(lambda: sim.gui not in sim.threads, 11000)
    check('clean exit', exited and decoder.received == decoder.released and
          decoder.opens == decoder.freed and not decoder.repeated and not decoder.stale_draws)
    check('no direct audio or focus', not sim.audio_calls and not sim.focus_requests)
    return dict(case=case, events=events, expected=expect, resumed=ok, failed=sim.fails)


def main():
    if not __debug__:
        raise SystemExit('Assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('case', nargs='?', choices=CASES)
    parser.add_argument('--project', type=Path, default=HERE.parent)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    root = args.project.resolve()
    pkg = root / 'build/pkg'
    binary = pkg / 'Lysview.exe'
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    if args.out:
        args.out.mkdir(exist_ok=True, parents=True)
    if args.case:
        fixture = root / 'tests/test_unit.py'
        src, marker, _ = fixture.read_text().partition('print("----", STORY)')
        unit = 'UNIT = os.path.join(ROOT, "build", "test", STORY)'
        assert marker and src.count(unit) == 1
        os.environ.update(PURE_PKG=str(pkg), PURE_OMX_CAPACITY='1')
        sys.path.insert(0, str(fixture.parent))
        sys.argv = [str(fixture), 'direct_rgba']
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            sim = types.ModuleType('camera_sim')
            sim.__file__ = str(fixture)
            src = src.replace(unit, 'UNIT = ' + repr(str(Path(tmp) / 'case')))
            exec(compile(src, str(fixture), 'exec'), vars(sim))
            row = exercise(sim, args.case)
            row['exe'] = digest
            if args.out:
                (args.out / (args.case + '.json')).write_text(json.dumps(row, indent=2) + '\n')
                (args.out / (args.case + '.log')).write_text(sim.the_log())
        assert digest == hashlib.sha256(binary.read_bytes()).hexdigest()
        print(args.case, 'FAILED ' + repr(row['failed']) if row['failed'] else 'OK')
        return int(bool(row['failed']))

    def run(case):
        cmd = [sys.executable, '-B', __file__, '--project', str(root), case]
        if args.out:
            cmd += ['--out', str(args.out)]
        return subprocess.run(cmd, stdout=subprocess.PIPE, text=True)

    failures = 0
    with ThreadPoolExecutor(3) as pool:
        for case, result in zip(CASES, pool.map(run, CASES)):
            print(result.stdout.strip() or (case + ' FAILED, exit ' + str(result.returncode)), flush=True)
            failures += bool(result.returncode)
    assert digest == hashlib.sha256(binary.read_bytes()).hexdigest()
    print('Checked', len(CASES), 'camera first-frame cases,', len(RESUME), 'resume,',
          len(YIELD), 'yield,', failures, 'failed', digest)
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
