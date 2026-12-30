"""Exercise the compiled renderer when an EGL surface is replaced but
Qt reuses the context. Only the simulator's image readback changes.
No assumptions about the actual driver are made.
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
FIXTURE = HERE / "test_unit.py"
TILE = (8, 128, 748, 397)
FULL = (10, 112, 748, 856)

def observe(s, first, change, count):
    s.connected()
    s.live()
    s.advance(200)
    d = s.Decoder
    assert d.imports and d.order == first and s.reads == count
    stages = []
    for mode, order in ((3, change), (4, first)):
        s.emit("notifyWillSetWidgetState()")
        s.advance(100)
        s.layout = (8,320,748,576,8,499,3) if mode == 3 else (10,56,748,856,10,56,4)
        s.import_mode = order
        before = s.reads
        start = s.drawn["n"]
        s.emit("notifyDidSetWidgetState()")
        s.advance(800)
        assert s.props.get("pictureHeight") == 856 and s.drawn["n"] > start
        assert s.drawn["at"] == (TILE if mode == 3 else FULL)
        assert abs(d.crop[1] - (397 / 856 if mode == 3 else 1)) < 0.0001
        if change in ("uv-lost","uv-gap"):
            ok = d.uploads > 0 and not d.imported
        else:
            ok = d.order == order and d.uploads == 0 and d.row_copies == 0 and s.reads-before == count
        stages.append(dict(surface=mode, expected=order, compiled=d.order,
                           probes=s.reads-before, copies=d.row_copies, uploads=d.uploads,
                           viewport=s.drawn["at"], crop=d.crop, ok=ok))
        if mode == 3:
            assert not s.tap(300,620,told=False) and not s.Car.touches
        else:
            assert s.tap(757,911)
    s.place(2)
    s.advance(1400)
    s.timers.clear()
    s.threads.append(s.gui)
    s.gui.wake,s.gui.then=s.now,lambda:0
    assert s.until(lambda:s.gui not in s.threads,11000)
    assert not s.fails and d.received==d.released and d.freed==d.opens
    assert not d.stale_draws and not d.repeated and not d.imported
    return stages

def run(pkg, first, change, count):
    os.environ.update(PURE_PKG=str(pkg), PURE_OMX_CAPACITY="1")
    sys.argv = [str(FIXTURE), "direct_"+first]
    src = FIXTURE.read_text().split('print("----", STORY)')[0]
    with tempfile.TemporaryDirectory() as work:
        replacements = [
            ('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = '+repr(str(Path(work)/'unit'))),
            ('        if STORY == "direct_bgra": data[::4],data[2::4] = data[2::4],data[::4]',
             '''        globals()["reads"] += 1
        if import_mode == "bgra" or (import_mode == "uv-gap" and STORY == "direct_bgra"): data[::4],data[2::4] = data[2::4],data[::4]
        if import_mode == "uv-lost" and arg(1) >= 864: data[:] = bytes(768)
        if import_mode == "uv-gap" and arg(1) >= 864 and arg(1)-864 not in (0,214,427):
            assert data == bytes([128])*768
            data[:] = bytes(768)'''),
        ]
        # The default simulated decoder only writes the first UV line.
        # Initialize the entire original chroma plane to neutral gray so
        # unwritten memory cannot match a zeroed imported texture.
        uv_write = r'        uc.mem_write(u32(out + 8) + p[14] * p[15], b"\xC0" * 8)'
        replacements.append((uv_write, uv_write.replace('b"\\xC0" * 8',
                            'bytes([128]) * (p[14] * p[15] // 2)')))
        for old,new in replacements:
            assert src.count(old)==1
            src=src.replace(old,new)
        s=ModuleType('import_handoff')
        s.__file__=str(FIXTURE)
        s.import_mode=first
        s.reads=0
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(src,str(FIXTURE),'exec'),vars(s))
            stages=observe(s,first,change,count)
        assert hashlib.sha256(s.exe).hexdigest()==hashlib.sha256((pkg/'Lysview.exe').read_bytes()).hexdigest()
        return dict(first=first, change=change, stages=stages, passed=all(x['ok'] for x in stages))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pkg',type=Path,default=HERE.parent/'build/pkg')
    parser.add_argument('--observe',action='store_true')
    parser.add_argument('--legacy-seven', action='store_true', help="observe a seven-row reference build")
    parser.add_argument('--out',type=Path)
    args=parser.parse_args()
    if not __debug__: parser.error("requires assertions")
    pkg=args.pkg.resolve()
    digest=hashlib.sha256((pkg/'Lysview.exe').read_bytes()).hexdigest()
    if args.legacy_seven and not args.observe: parser.error("use --observe with --legacy-seven")
    trials=[run(pkg,a,b,7 if args.legacy_seven else 9) for a in ('rgba','bgra') for b in ('rgba','bgra','uv-lost','uv-gap')]
    count=sum(t['passed'] for t in trials)
    if args.out:
        args.out.write_text(json.dumps(dict(exe=digest, cases=trials),indent=2)+'\n')
    print('OBSERVED' if args.observe else 'CHECKED',count,'/',len(trials),'EGL handoffs',digest)
    if not args.observe: assert count==len(trials)

if __name__=='__main__': main()
