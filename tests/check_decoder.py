"""Inspect actual packets delivered by the 0.2.15 ARM application to mock OMX.
Simulated input and scheduling only. The mock codec does not validate real pixels.
"""
from pathlib import Path
import contextlib
import hashlib
import io
import os
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
TEST = HERE / 'test_unit.py'
EXE = HERE.parent / 'build/pkg/Lysview.exe'
CASES=('combined_control','split_control','combined_reopen','split_reopen',
       'combined_immediate_idr','split_immediate_idr','auxiliary','changed_inline',
       'changed_split','pps_inline','sps_inline','reject_first_idr','missing_idr',
       'wait_for_pps','late_key','second_link')

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def one(case):
    assert case in CASES
    split=case.startswith('split_')
    control=case.endswith('_control') or case=='second_link'
    bare_first=case.endswith('_immediate_idr')
    binary = digest(EXE)
    src, marker, _ = TEST.read_text(encoding="utf-8").partition('print("----", STORY)')
    assert marker
    def replace(a,b):
        nonlocal src
        assert src.count(a)==1,a
        src=src.replace(a,b)
    replace('if STORY == "split_config" and n < 3:', 'if split and n < 3:')
    # The additional inputs vary framing, order and parameter-set contents.
    # The exact bytes are synthetic, as in the original unit tests.
    replace('            if STORY == "partial_frame":', r'''            idx=n-(2 if split else 0)
            key=b"\x25\x66\x77"
            sps,pps=settings(*c.size)
            updated=[sps[:3]+b'\x20'+sps[4:],pps[:-1]+b'\x84']
            if len(c.says)==1 and not control:
                if idx==(9 if bare_first else 12) and case not in ('missing_idr','late_key'):
                    units=[key]
                if case=='auxiliary':
                    if idx==9: units=[b'\x09\xf0']
                    if idx==10: units=[b'\x06\x01\x01\x80']
                if case=='changed_inline' and idx==12: units=updated+[key]
                if case=='changed_split':
                    if idx==9: units=[updated[0]]
                    if idx==10: units=[updated[1]]
                if case=='pps_inline' and idx==12: units=[updated[1],key]
                if case=='sps_inline' and idx==12: units=[sps,key]
                if case=='reject_first_idr' and idx==16: units=[key]
                if case=='wait_for_pps':
                    if idx==9: units=[updated[0]]
                    if idx==16: units=[updated[1],b'\x25\x11\x22']
                if case=='late_key' and idx==42: units=[key]
            if case=='second_link' and len(c.says)>1:
                if not n: units=[sps,key] # no PPS in this new session yet
                if n==6: units=[updated[1],b'\x25\x11\x22']
            if STORY == "partial_frame":''')
    old=next(l for l in src.splitlines() if 'elif n == "omx.empty":' in l)
    replace(old,r'''    elif n == "omx.empty":
        b = arg(1)
        assert dec.state == 3 and b in dec.buffers[0]
        data=bytes(uc.mem_read(u32(b+8),u32(b+0x10)))
        assert u32(b+0x40)==0x10
        parts=[x for x in data.split(b"\0\0\0\1") if x]
        units=[x[0]&31 for x in parts]
        reject=(not control and 5 <= len(trace) < 9) or (case=='reject_first_idr' and len(trace)==9)
        trace.append(dict(ms=now,omx=dec.opens,projection=Car.says.count(3),nal=units,rejected=reject,
                          headers=[x.hex() for x in parts if x[0]&31 in (7,8)],
                          slice_id=[x[:3].hex() for x in parts if x[0]&31==5]))
        if reject: r=0x80001001
        else: dec.inputs.append((data,b))''')
    with tempfile.TemporaryDirectory() as tmp:
        replace('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = '+repr(str(Path(tmp)/'case')))
        os.environ.update(PURE_PKG=str(EXE.parent),PURE_OMX_CAPACITY='1')
        sys.path.insert(0,str(TEST.parent))
        sys.argv=[str(TEST),'direct_rgba']
        data=dict(__name__='__main__',__file__=str(TEST),trace=[],case=case,
                  split=split,control=control,bare_first=bare_first)
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(src,str(TEST),'exec'),data)
            exec('connected();live()',data)
            if case=='second_link':
                exec('advance(300); Car.unplug(); advance(1400); Car.connect(); advance(4000)',data)
            elif case=='missing_idr':
                exec('advance(6500)',data)
            elif case=='late_key':
                exec('''advance(600)
assert Decoder.opens==2 and not any(x["omx"]==2 for x in trace)
Car.touch(1,(757,911),(757,911));advance(3)
press(3,1)
advance(330)
before_touches=list(Car.touches)
advance(900)''',data)
            else:exec('advance(1200)',data)
            exec('''assert props.get("pictureHeight")==856 and props["live"]==2,(props,Car.says,the_log()[-1500:])
Car.touches.clear()
Car.touch(1,(757,911),(757,911));advance(3);press(3,1);advance(300)
assert Car.touches==[(1,747,855),(0,747,855)],Car.touches
requests=list(Car.says)
place(2);advance(1800)
timers.clear()
threads.append(gui)
gui.wake,gui.then=now,lambda:0
assert until(lambda:gui not in threads,11000)
assert Decoder.received==Decoder.released and Decoder.opens==Decoder.freed
assert not Decoder.repeated and not Decoder.stale_draws
assert not Decoder.row_copies and not Decoder.uploads
assert all(bytes(uc.mem_read(a+n,16))==b"\\xA5"*16 for a,n in sizes.items())
''',data)
        trace=data['trace']
        opens=data['Decoder'].opens
        assert not data['fails'],out.getvalue()
        assert trace[0]['nal']==[7,8,5],trace[:1]
        assert opens==(1 if control and case!='second_link' else (3 if case=='missing_idr' else 2)),opens
        expected={'missing_idr':[3,6,3], 'second_link':[3,3]}.get(case,[3])
        assert data['requests']==expected,data['requests']
        assert len(trace)>14
        errors=[s for s in data['the_log']().splitlines() if 'does not take' in s or 'started anew' in s]
        assert len(errors)==(0 if control else (6 if case=='reject_first_idr' else 5)),errors
        second=[x for x in trace if x['omx']==2]
        if case=='missing_idr':
            assert not second
            second=[x for x in trace if x['projection']==2]
        assert bool(second)==(opens>1), (case,opens)
        if second:
            sps,pps=data['settings'](748,856)
            if case in ('changed_inline','changed_split','wait_for_pps'):sps=sps[:3]+b'\x20'+sps[4:]
            if case in ('changed_inline','changed_split','wait_for_pps','pps_inline','second_link'):pps=pps[:-1]+b'\x84'
            n=2 if case=='reject_first_idr' else 1
            for row in second[:n]:
                assert row['nal']==[7,8,5],row
                assert row['headers']==[sps.hex(),pps.hex()],row
            assert not second[n-1]['rejected'] and second[n]['nal']==[1],second[:n+1]
            if case in ('wait_for_pps','second_link'):
                assert second[0]['slice_id']==['251122'],second[0]
        if case=='late_key':assert not data['before_touches'],data['before_touches']
        assert digest(EXE) == binary
        print(case, "OK", flush=True)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("These tests require assertions. Start Python without -O.")
    if len(sys.argv) > 1:
        one(sys.argv[1])
    else:
        for case in CASES:
            subprocess.run([sys.executable, "-B", __file__, case], check=True)
        print("PASS", len(CASES), "/", len(CASES))
