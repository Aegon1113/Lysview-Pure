"""ARM fixture. Partial-window launches and temporary decoder refusal.
No external devices. Run after build.py with assertions enabled.
"""
import argparse, contextlib, hashlib, io, json, os, sys, tempfile
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent
FIXTURE = HERE/'test_unit.py'
FULL = (10,56,748,856,10,56,4)
SHORT = (10,424,748,480,10,424,4)
CASES = ('short-grant','short-expire','short-poll','short-call','short-retry',
         'short-unchanged','decoder-once','decoder-retry','decoder-hold','decoder-cancel')

def trial(s,case):
    c,d=s.Car,s.Decoder
    def snap(stage):
        events.append(dict(stage=stage,at=round(s.now),layout=s.layout,
            display=s.now_is('car','live','sessionWanted','sourceWidth','sourceHeight','pictureHeight','shortGrant'),
            asks=len(s.fullscreen_requests),starts=c.says.count(3),errors=s.rejected,opens=d.opens))
    def init():
        s.layout=SHORT if case.startswith('short') else FULL
        if case.startswith('decoder'):
            c.connect()
            s.advance(380)
    def native():
        return s.now_is('live','layoutState','pictureHeight','sourceWidth','sourceHeight')==(2,4,856,748,856)
    def quiet():
        return not c.says and not d.opens and not s.drawn.get('n') and not c.touches
    events=[]
    s.start(init,resume=False)
    snap('start')
    if case.startswith('short'):
        assert s.props['shortGrant']==1 and quiet() and len(s.fullscreen_requests)==1
        if case=='short-unchanged':
            s.place(3)
            s.advance(150)
        if case in ('short-expire','short-retry'):
            s.advance(3400)
            assert not s.props.get('autoWaiting') and len(s.fullscreen_requests)==1 and quiet()
        if case=='short-retry':
            s.emit('fullScreenAsked()')
            s.emit('fullScreenAsked()')
            s.advance(80)
            assert len(s.fullscreen_requests)==2 and quiet()
        if case=='short-call':
            c.menu(1)
            s.advance(200)
        if case=='short-poll':
            s.layout=FULL
        else:
            s.place(4)
        s.advance(700)
        snap('layout')
        assert s.props['shortGrant']==0 and quiet()
        c.connect()
        s.advance(3600)
        if case in ('short-poll','short-expire','short-call'):
            assert quiet() and not native() and not s.props.get('sessionWanted')
        else:
            assert native() and s.tap(757,911) and c.says.count(3)==1
    else:
        assert s.until(lambda:s.now_is('live','sourceHeight','sessionWanted')==(0,480,1) and not c.stream,17500)
        assert not d.opens and not s.drawn.get('n')
        snap('prompt')
        c.unplug()
        s.advance(700)
        assert s.now_is('car','size')==(1,2)
        s.deny=1 if case=='decoder-once' else 2
        c.connect()
        s.advance(6500)
        snap('replug')
        if case!='decoder-once':
            assert s.rejected==2 and s.now_is('live','pictureHeight','videoLocked')==(-4,0,0)
            n=c.says.count(3)
            s.advance(2300)
            assert c.says.count(3)==n and not c.touches and not d.opens
            if case=='decoder-retry':
                s.press(1,1)
                s.press(2,1)
                s.advance(3900)
            elif case=='decoder-cancel':
                s.press(2,0)
                s.place(3)
                s.place(4)
                s.advance(2500)
                assert c.says.count(3)==n and not s.props['sessionWanted']
        if case in ('decoder-once','decoder-retry'):
            assert native() and d.opens==1 and s.tap(757,911)
        else:
            assert not d.opens and not s.props.get('pictureHeight')
    snap('finish')
    c.unplug()
    s.advance(600)
    s.place(2)
    s.advance(1600)
    s.timers.clear()
    s.threads.append(s.gui)
    s.gui.wake,s.gui.then=s.now,lambda:0
    assert s.until(lambda:s.gui not in s.threads,11000)
    assert d.received==d.released and d.opens==d.freed
    assert not s.fails and not d.stale_draws and not d.repeated
    assert not d.row_copies and not d.uploads and not s.focus_requests
    return events

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    if not __debug__: parser.error('requires assertions')
    pkg=HERE.parent/'build/pkg'
    exe=hashlib.sha256((pkg/'Lysview.exe').read_bytes()).hexdigest()
    os.environ.update(PURE_PKG=str(pkg),PURE_OMX_CAPACITY='1')
    args.out.mkdir(parents=True,exist_ok=True)
    sys.argv=[str(FIXTURE),'direct_rgba']
    for case in CASES:
        with tempfile.TemporaryDirectory() as work:
            src=FIXTURE.read_text().split('print("----", STORY)')[0]
            for a,b in [('UNIT = os.path.join(ROOT, "build", "test", STORY)','UNIT = '+repr(str(Path(work)/'sim'))),
                        ('    advance(3500)\n\n\npress =','    advance(400)\n\n\npress ='),
                        ('    elif n == "OMX_GetHandle":','''    elif n == "OMX_GetHandle" and deny:
        globals()["deny"] -= 1
        globals()["rejected"] += 1
        w32(arg(0),0)
        return uc.reg_write(R[0],0x80001000)
    elif n == "OMX_GetHandle":''')]:
                assert src.count(a)==1
                src=src.replace(a,b)
            s=ModuleType('early_errors')
            s.__file__=str(FIXTURE)
            s.deny=s.rejected=0
            print('checking',case,flush=True)
            with contextlib.redirect_stdout(io.StringIO()):
                exec(compile(src,str(FIXTURE),'exec'),vars(s))
                try:
                    events=trial(s,case)
                finally:
                    (args.out/(case+'.log')).write_text(s.the_log())
            assert hashlib.sha256(s.exe).hexdigest()==exe
            (args.out/(case+'.json')).write_text(json.dumps(dict(case=case,events=events,exe=exe),indent=2)+'\n')
    print('PASS',len(CASES),exe)
if __name__=='__main__': main()
