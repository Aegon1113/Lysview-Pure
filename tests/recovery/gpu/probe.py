"""Exercise the unmodified ARM executable with simulated Qt, EGL, OMX and HMI events.

Run python -B probe.py results1, python -B probe.py results2, then python -B summarize.py.
Pass --pkg DIR to exercise another build/pkg with the same emulated environment.
"""
import argparse
import concurrent.futures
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
APP = HERE.parents[1] / 'Lysview-Pure'
FIXTURE = APP / 'tests/test_unit.py'
MODES = ('direct_rgba', 'direct_bgra', 'show')
POSITIONS = ('cold', 'still', 'reverse')
REVOKE = ('camera', 'unplug', 'cancel')


def matrix():
    # Original 115 timings from the 0.2.17 review, followed by ownership guards.
    review = []
    guards = []
    for mode in MODES:
        for pos in POSITIONS:
            for delay in (500, 1650, 1700, 1750, 1770, 1800, 2100):
                review.append((mode, pos, 'egl', delay))
            for dropped in (0, 1, 2):
                review.append((mode, pos, 'qt', dropped))
        for delay in (2000, 2400, 2600, 3300):
            review.append((mode, 'still', 'flow', delay))
        review.append((mode, 'still', 'last', 1900))
        for delay in (5300, 9000):
            guards.append((mode, 'still', 'flow', delay))
        for event in REVOKE:
            guards.append((mode, 'still', 'qt_' + event, 300))
    for pos in ('still', 'reverse'):
        for delay in (200, 720, 780, 1200, 2400):
            review.append(('direct_stall', pos, 'finish', delay))
        for delay in (2600, 3800, 9000):
            guards.append(('direct_stall', pos, 'finish', delay))
        for event in REVOKE:
            guards.append(('direct_stall', pos, 'finish_' + event, 1900))
    for delay in (780, 2600, 9000):
        guards.append(('direct_stall', 'still', 'stream_finish', delay))
    assert len(review) == 115 and len(guards) == 30
    # In a long outage, the newest real output must have its own retry window.
    for mode in MODES:
        for delay in (3300, 9000):
            guards.append((mode, 'still', 'last', delay))
        for pos in POSITIONS:
            guards.append((mode, pos, 'qt', 10))
        guards.extend(((mode, 'still', 'qt_block', 10000),
                       (mode, 'still', 'qt_flow', 5300),
                       (mode, 'still', 'qt_last', 3300)))
    guards.extend(('direct_stall', pos, 'finish_' + event, 9000)
                  for pos in ('still', 'reverse') for event in REVOKE)
    assert len(guards) == 60
    return review, guards


def name(item):
    mode, pos, kind, delay = item
    return f'{kind}-{delay}-{pos}-{mode}'


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def simulate(pkg, mode, pos, kind, delay):
    delay = int(delay)
    os.environ.update(PURE_PKG=str(pkg), PURE_OMX_CAPACITY='1')
    sys.path.insert(0, str(FIXTURE.parent))
    sys.argv = [str(FIXTURE), mode]
    src, stop, _ = FIXTURE.read_text().partition('print("----", STORY)')
    assert stop
    s = ModuleType('probe')
    s.__file__ = str(FIXTURE)
    s.limit, s.start_time, s.gap, s.drops, s.delay = None, None, 0, 0, delay
    s.probes, s.missed, s.lost = [], [], []
    s.leases, s.commands, s.drop_before = [], [], None
    with tempfile.TemporaryDirectory(dir=HERE) as tmp, contextlib.redirect_stdout(io.StringIO()):
        # Patch the simulated environment in memory. Do not edit the product or original fixture.
        for a, b in [
            ('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = ' + repr(str(Path(tmp) / 'arm'))),
            ('            n = sent[0];', '''            if limit is not None and len(c.sent) >= limit:
                soon_done.append((now+33,picture))
                return
            n = sent[0];'''),
            ('    elif n == "eglGetCurrentContext": r = 4', '''    elif n == "eglGetCurrentContext":
        if start_time is not None:
            if not probes or probes[-1] != now: probes.append(now)
            if now - probes[0] < gap:
                missed.append(now)
                r = 0
            else: r = 4
        else: r = 4'''),
            ('        if updates: updates = 0; emit("afterRendering()"); emit("frameSwapped()")', '''        if updates:
            updates = 0
            if start_time is not None and Decoder.made > base_dec and (
                  len(lost) < drops or (drop_before is not None and now < drop_before)):
                lost.append(now)
            else:
                emit("afterRendering()")
                emit("frameSwapped()")'''),
            ('if STORY == "direct_stall" and Decoder.stall:', 'if STORY == "direct_stall" and Decoder.sim_gpu_wait:'),
            ('        if Decoder.stall:\n            Decoder.render', '        if getattr(Decoder,"sim_gpu_wait",False):\n            Decoder.render'),
            ('            Decoder.stall = False\n            Decoder.trouble = True\n            return pause("GPU busy", now + 460)', '''            Decoder.sim_gpu_wait = False
            Decoder.trouble = True
            leases.append([now, now + delay, Decoder.imported, None])
            return pause("GPU busy", now + delay)'''),
            ('        assert Decoder.finished and Decoder.imported and arg(1) == 42', '''        assert Decoder.finished and Decoder.imported and arg(1) == 42
        if leases and leases[-1][-1] is None:
            assert now >= leases[-1][1] and Decoder.imported == leases[-1][2]
            leases[-1][-1] = now'''),
            ('    elif n == "glDrawArrays":', '''    elif n == "glDrawArrays":
        if start_time is not None:
            commands.append([round(now, 2), Decoder.made, bool(Decoder.imported), list(drawn["last"])])'''),
        ]:
            assert src.count(a) == 1, a
            src = src.replace(a, b)
        exec(compile(src, str(FIXTURE), 'exec'), vars(s))
        exe = hashlib.sha256(s.exe).hexdigest()
        assert exe == digest(pkg / 'Lysview.exe')
        c, d = s.Car, s.Decoder
        d.sim_gpu_wait = False
        rows, dispatches = [], []
        original = c.name_finger

        def dispatch(n, f, t):
            dispatches.append(dict(ms=round(s.now, 1), finger=f, timestamp=t,
                                   GPU_lease=bool(d.imported), draws=s.drawn.get('n', 0), decoded=d.made))
            return original(n, f, t)

        c.name_finger = dispatch

        def snap(label):
            row = dict(stage=label, time=round(s.now, 1), sent=len(c.sent), decoded=d.made,
                       draws=s.drawn.get('n', 0), height=s.props.get('pictureHeight'),
                       live=s.props.get('live'), locked=s.props.get('videoLocked'), layout=s.props.get('layoutState'),
                       requests=len(s.fullscreen_requests), video_starts=c.says.count(3), imports=d.imports,
                       drops=d.drops, uploads=d.uploads, copies=d.row_copies, pending=bool(d.imported),
                       source=[s.props.get('sourceWidth'), s.props.get('sourceHeight')],
                       stream=c.stream, touches=list(c.touches))
            rows.append(row)
            return row

        def full():
            s.layout = (10, 56, 748, 856, 10, 56, 4)

        s.start(full, resume=False)
        c.connect()
        assert s.until(lambda: c.stream, 5000)
        if pos != 'cold':
            assert s.until(lambda: s.props.get('pictureHeight') == 856, 5000)
            s.advance(900)
            if pos == 'reverse':
                c.menu(0)
                s.advance(250)
                s.place(3)
                s.advance(900)
                c.menu(6)
                assert s.until(lambda: len(s.fullscreen_requests) == 1, 4000)
                s.place(4)
                assert s.until(lambda: c.stream, 5000)
            else:
                s.limit = len(c.sent)
                s.advance(500)
        base = snap('start')
        s.base_dec = base['decoded']
        s.limit = None if kind in ('flow', 'qt_flow', 'stream_finish') else len(c.sent) + 1
        s.start_time = s.now
        if kind == 'qt':
            s.drops = delay
        if kind.startswith('qt_'):
            s.drop_before = s.now + delay
        if kind in ('flow', 'egl', 'last'):
            s.gap = delay
        if 'finish' in kind:
            d.sim_gpu_wait = True
        if kind in ('last', 'qt_last'):
            s.limit = None
            assert s.until(lambda: len(s.missed) + len(s.lost) > 0, 500)
            s.advance(delay - 330)
            s.limit = len(c.sent) + 1
        assert s.until(lambda: d.made > base['decoded'], 600)
        s.advance(85)
        snap('early')
        revoked = kind.rsplit('_', 1)[-1] in REVOKE
        if revoked:
            if kind.endswith('_camera'):
                c.menu(0)
            elif kind.endswith('_unplug'):
                c.unplug()
            else:
                s.press(2, 0)
            s.advance(200)
            snap('revoking')
        elif kind in ('finish', 'stream_finish') or kind.startswith('qt'):
            s.tap(757, 911)
            snap('early_touch')
        s.advance(3100)
        snap('settled')
        s.tap(757, 911)
        snap('touch')
        s.advance(3600)
        snap('long_wait')
        # Includes a second click only for a first click made during a long outage.
        if kind == 'qt_block':
            # No synthetic callback at the end of starvation. Let Qt resume, then feed new data.
            s.advance(2400)
            snap('returned')
        if delay == 9000:
            s.advance(3900)
            snap('returned')
        if (kind in ('flow', 'qt_flow') and delay >= 3300) or (kind in ('finish', 'stream_finish') and delay >= 3800):
            s.tap(757, 911)
            snap('late_touch')
        s.gap = 0
        if kind not in ('flow', 'qt_block'):
            s.emit('afterRendering()')
            s.emit('frameSwapped()')
            s.advance(120)
            snap('external_redraw')
        s.limit = None
        s.advance(1100)
        snap('more_video')
        if s.props.get('videoLocked'):
            c.unplug()
            s.advance(1000)
            c.connect()
            s.advance(3800)
            snap('reattach')
        s.place(2)
        s.advance(1800)
        s.timers.clear()
        s.threads.append(s.gui)
        s.gui.wake, s.gui.then = s.now, lambda: 0
        assert s.until(lambda: s.gui not in s.threads, 11000)
        assert d.received == d.released and d.opens == d.freed and not d.repeated and not d.imported
        assert d.imports == d.drops == d.finishes and not d.stale_draws
        assert not s.fails and not s.audio_calls and not s.focus_requests
        assert all(bytes(s.uc.mem_read(a+n, 16)) == b'\xA5' * 16 for a, n in s.sizes.items())
        return dict(exe=exe, mode=mode, pos=pos, kind=kind, delay=delay, samples=rows, first_egl=s.probes[:1],
                    misses=s.missed, skipped=s.lost, dispatches=dispatches, drained=True, commands=s.commands,
                    viewport=s.place_of(10, 56, 748, 856), leases=s.leases, headers=d.released, decoders=d.freed,
                    log=[t for t in s.the_log().splitlines() if '[screen]' in t or '[session]' in t][-25:])


def main():
    if not __debug__:
        raise SystemExit('Assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path, nargs='?', default=Path('results1'))
    parser.add_argument('--pkg', type=Path, default=APP / 'build/pkg')
    parser.add_argument('--jobs', type=int, default=3)
    parser.add_argument('--case', help='name substring')
    parser.add_argument('--edges', action='store_true', help='run the last 30 extended guards only')
    parser.add_argument('--child', nargs=4, help=argparse.SUPPRESS)
    args = parser.parse_args()
    pkg = args.pkg.resolve()
    if args.child:
        print(json.dumps(simulate(pkg, *args.child)))
        return
    folder = HERE / args.out
    folder.mkdir(parents=True, exist_ok=True)
    review, guards = matrix()
    source = guards[-30:] if args.edges else review + guards
    cases = [t for t in source if not args.case or args.case in name(t)]
    assert cases
    exe = digest(pkg / 'Lysview.exe')

    def run(item):
        key = name(item)
        result = subprocess.run([sys.executable, '-B', __file__, '--pkg', str(pkg), '--child', *map(str, item)],
                                capture_output=True, text=True, timeout=100)
        if result.returncode:
            print(key, 'exit', result.returncode, result.stderr[-1800:], flush=True)
            return None
        record = json.loads(result.stdout)
        assert record['exe'] == exe
        (folder / (key + '.json')).write_text(json.dumps(record, indent=2) + '\n')
        samples = {r['stage']: r for r in record['samples']}
        a, b, t, l, v = [samples[x] for x in ('start', 'settled', 'touch', 'long_wait', 'more_video')]
        row = [key, b['decoded']-a['decoded'], b['draws']-a['draws'], b['height'],
               t['touches'], l['live'], v['height'], v['locked']]
        print(*row, flush=True)
        return row

    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(run, cases))
    assert all(rows) and digest(pkg / 'Lysview.exe') == exe
    if args.edges and (folder / 'summary.json').exists():
        collected = {row[0]: row for row in json.loads((folder / 'summary.json').read_text())}
        collected.update({row[0]: row for row in rows})
        summary = [collected[name(t)] for t in review + guards if name(t) in collected]
    else:
        summary = rows
    (folder / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print('Collected', len(rows), 'cases without unsafe release', exe)


if __name__ == '__main__':
    main()
