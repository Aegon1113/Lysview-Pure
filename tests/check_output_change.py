"""Exercise live output-port notifications on the built ARM app.

Uses the existing offline Qt/OMX fixture. To compare with another build:
python -B tests/check_output_change.py --pkg /path/to/build/pkg --out result.json
Unmet image or resource checks return nonzero, including on a comparison build.
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType

HERE = Path(__file__).resolve().parent
MODES = ('direct_rgba', 'direct_bgra', 'show')
CASES = ('control', 'same', 'stride', 'slice', 'restore', 'late', 'reread', 'unplug',
         'unsupported', 'capacity', 'query_error', 'stale_instance', 'input_port',
         'corrupt', 'decode_only', 'config')
REJECT = ('unsupported', 'capacity', 'query_error')
FLAGS = {'corrupt': 8, 'decode_only': 4, 'config': 0x80}
# Every line has a recognizable Y value and neutral chroma, including
# padding. Comparing the NV12 samples catches a wrong stride / plane offset
# even if the import reads back the same (incorrectly addressed) bytes.
PROBE_LUMA = (0, 17, 140, 488, 855)
PROBE_UV = (0, 17, 180, 427)


def pattern(row, rows, bad=False):
    return (b''.join(bytes([172]) + bytes([48 + i % 83]) * (row - 1) for i in range(rows))
            + bytes([0 if bad else 128]) * (row * rows // 2))


def trial(pkg, mode, case, tmp):
    fixture = HERE / 'test_unit.py'
    os.environ.update(PURE_PKG=str(pkg), PURE_OMX_CAPACITY='1')
    sys.argv = [str(fixture), mode]
    s = ModuleType('video_fixture')
    s.__file__ = str(fixture)
    s.case, s.baseline = case, pattern(768, 864)
    s.feedback, s.submissions, s.rereads = [], {}, []
    s.phase = 0
    s.flags = FLAGS.get(case, 0)
    s.valid = s.baseline
    s.fault = pattern(768, 864, True)
    src, sep, _ = fixture.read_text().partition('print("----", STORY)')
    assert sep

    def replace(old, new):
        nonlocal src
        assert src.count(old) == 1, old
        src = src.replace(old, new)

    replace('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = ' + repr(str(tmp/'unit')))
    # Deliberately leave room for a legal runtime increase without reallocation.
    replace('p[6] = p[14] * p[15] * 3 // 2', 'p[6] = 1024 * 896 * 3 // 2')
    replace('dec.free_out.append(arg(1))', '''dec.free_out.append(arg(1))
            submissions[arg(1)] = phase''')
    replace('if n == "omx.get": w32(a, *p)', '''if n == "omx.get":
                w32(a, *p)
                if dec.state == 3 and p[2]:
                    assert current.name != 'callback'
                    rereads.append((round(now, 2), p[14], p[15]))
                    if case == 'query_error': r = 0x80001001
                    if case in ('reread', 'unplug') and len(rereads)==1:
                        return pause("OMX port query", now + 140)''')
    start = src.index('        for i in range(0, p[14] * p[13]')
    end = src.index('        if STORY == "short_output"', start)
    src = src[:start] + '''        bad = (case == 'late' and submissions[out] != phase) or (phase and flags)
        invalid = phase and d_.opens == 1 and case in ('unsupported','capacity','query_error')
        data = baseline if d_.opens > 1 else (fault if bad or invalid else valid)
        assert len(data) <= u32(out + 12)
        uc.mem_write(u32(out + 8), data)
        w32(out + 0x10, len(data))
        w32(out + 0x40, 0x10 | (flags if phase else 0))
        d_.made += 1
''' + src[end:]
    replace('        assert (w,h,fmt) == (192,1296,2)', '''        assert (w,h,fmt) == (192,1296,2)
        examine(addr, 768, False)
        examine(addr + 768 * 864, 768, True)''')
    old = '    elif n == "glTexSubImage2D": Decoder.uploads += 1'
    replace(old, '''    elif n in ("glTexSubImage2D", "glTexImage2D"):
        Decoder.uploads += 1
        chroma = arg(6) == 0x190a
        width = arg(4 if n == "glTexSubImage2D" else 3)
        examine(arg(8), width * (2 if chroma else 1), chroma)''')
    replace('    elif n == "glTexImage2D": Decoder.uploads += 1; drawn[arg(6)] = (arg(3), arg(4), bytes(uc.mem_read(arg(8), 8)))', '')

    def examine(addr, step, chroma):
        probes = PROBE_UV if chroma else PROBE_LUMA
        actual = [s.uc.mem_read(addr+i*step+2, 1)[0] for i in probes]
        expected = [128 if chroma else 48+i % 83 for i in probes]
        s.feedback.append((s.phase, s.Decoder.opens, 'UV' if chroma else 'Y', actual, actual == expected))

    s.examine = examine
    exec(compile(src, str(fixture), 'exec'), vars(s))
    d = s.Decoder

    def post(index=1, stale=False):
        s.pending.append((s.u32(d.cb), (d.comp, d.cookie + int(stale), 3, index, 0, 0)))

    def top():
        s.layout = (10, 56, 748, 856, 10, 56, 4)

    def ready():
        return s.now_is('car', 'live', 'layoutState', 'pictureHeight') == (2, 2, 4, 856)

    s.start(top, resume=False)
    s.Car.connect()
    assert s.until(ready, 5000), s.props
    s.advance(200)
    assert s.feedback and all(x[-1] for x in s.feedback), s.feedback[:2]
    if mode == 'direct_stall':
        d.stall = True
        assert s.until(lambda:d.trouble, 600) and d.imported
    base = d.imports
    s.phase = 1
    port = d.ports[1]
    if case in ('stride', 'late', 'restore', 'reread', 'unplug'):
        port[14] = 1024
        s.valid = pattern(1024, 864)
    elif case == 'slice':
        port[15] = 896
        s.valid = pattern(768, 896)
    elif case == 'unsupported':
        port[20] = 0x13
    elif case == 'capacity':
        port[6] *= 2
    if case not in FLAGS and case != 'control':
        post(0 if case == 'input_port' else 1, case == 'stale_instance')
    s.advance(50)
    if mode == 'direct_stall':
        assert d.imported and not d.released
    if case == 'reread':
        port[14], port[15] = 768, 896
        s.valid = pattern(768, 896)
        post()
    elif case == 'unplug':
        s.Car.unplug()
        s.advance(1300)
        s.Car.connect()
    elif case in FLAGS:
        s.advance(120)
        s.flags = 0
    s.advance(920)
    changed = len(s.feedback)
    ue = [x for x in s.feedback if x[0] == 1 and x[1] == 1]
    if case == 'restore':
        s.phase = 2
        port[14], port[15] = 768, 864
        s.valid = s.baseline
        post()
        s.advance(880)
    if case in REJECT:
        s.advance(2200)
    ok = ready()
    bad = [x for x in s.feedback if not x[-1]]
    mismatch = []
    if bad:
        mismatch.append('incorrect pixel addressing or invalid picture')
    expected = 0 if case in FLAGS or case in ('control','stale_instance','input_port') else 2 if case in ('restore','reread') else 1
    if len(s.rereads) != expected:
        mismatch.append('incorrect output query count')
    if case in REJECT:
        if ue or (ok and d.opens == 1):
            mismatch.append('incompatible output still published')
    else:
        if not ok or (len(s.feedback) <= changed and case == 'restore') or (not ue and case != 'unplug'):
            mismatch.append('no presentation after recovery')
        if case != 'unplug' and d.opens != 1:
            mismatch.append('unnecessary restart')
        if ok and not s.tap(757, 911):
            mismatch.append('corner touch failed')
    if case in ('same','control','stale_instance','input_port') and mode != 'show':
        if d.imports <= base or d.uploads or d.row_copies:
            mismatch.append('direct path lost')
    if mode != 'show' and case == 'restore' and d.imports == base:
        mismatch.append('direct return missing')
    if case == 'unplug' and d.opens < 2:
        mismatch.append('no replacement after unplug')
    report = dict(case=case, mode=mode, errors=mismatch, queries=s.rereads, samples=len(ue),
                  incorrect=len(bad), example=bad[:2], opens=d.opens, shown=ok,
                  imports=d.imports, uploads=d.uploads, row_copies=d.row_copies)
    s.place(2)
    s.advance(1800)
    s.timers.clear()
    s.threads.append(s.gui)
    s.gui.wake, s.gui.then = s.now, lambda: 0
    assert s.until(lambda: s.gui not in s.threads, 11000)
    assert d.received == d.released and d.opens == d.freed and d.drops == d.imports
    assert not d.repeated and not d.stale_draws and not s.fails
    assert all(bytes(s.uc.mem_read(a+n, 16)) == b'\xA5'*16 for a, n in s.sizes.items())
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pkg', type=Path, default=HERE.parent/'build/pkg')
    parser.add_argument('--case', choices=CASES)
    parser.add_argument('--mode', choices=MODES+('direct_stall',))
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    pkg = args.pkg.resolve()
    digest = hashlib.sha256((pkg/'Lysview.exe').read_bytes()).hexdigest()
    trials = []
    group = CASES if args.mode != 'direct_stall' else (
        'same','stride','slice','restore','late','reread','unplug','unsupported','capacity','query_error')
    for case in (args.case,) if args.case else group:
        for mode in (args.mode,) if args.mode else MODES:
            with tempfile.TemporaryDirectory() as work, contextlib.redirect_stdout(io.StringIO()):
                row = trial(pkg, mode, case, Path(work))
            trials.append(row)
            print(mode, case, row['errors'] or 'PASS', flush=True)
    assert digest == hashlib.sha256((pkg/'Lysview.exe').read_bytes()).hexdigest()
    failed = sum(bool(r['errors']) for r in trials)
    if args.out:
        args.out.write_text(json.dumps(dict(exe=digest, failed=failed, trials=trials), indent=2)+'\n')
    print(f'{len(trials)-failed}/{len(trials)} output change cases', digest)
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions are required')
    main()
