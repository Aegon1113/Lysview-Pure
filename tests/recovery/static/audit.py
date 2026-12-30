"""Replay retained queues and stationary-page layouts on the compiled ARM app."""
import contextlib,io,sys,os,subprocess,json,hashlib,tempfile
from pathlib import Path
from types import ModuleType
from concurrent.futures import ThreadPoolExecutor
HERE=Path(__file__).resolve().parent
APP=Path(os.environ.get('PURE_18_STATIC_APP', HERE.parents[1]/'Lysview-Pure')).resolve()
TEST=APP/'tests/test_unit.py'
EXE=APP/'build/pkg/Lysview.exe'
SHA=hashlib.sha256(EXE.read_bytes()).hexdigest()
CASES=['repeat_250','tile_250','repeat_250_before','repeat_250_after','repeat_250_noegl','repeat_nogap_905','repeat_nogap_910','repeat_nogap_915','repeat_nogap_920','tile_30s','repeat_early','repeat_during','repeat_after','tile_during','tile_after','repeat_during_superseded','repeat_during_cancel','repeat_during_unplug','wrap_blocked_swipe','wrap_blocked_tap','wrap_no_input','overlap_swipe','new_swipe','no_gap','no_gap_repeat','gap_one','gap_one_unplug']
MODES=['direct_rgba','show','direct_bgra']
EXTRA=['overlap_pressed_swipe','overlap_interleaved_swipe','overlap_then_swipe',
       'wrap_twice_swipe','wrap_then_swipe','wrap_delayed_press_tap']
CASES+=EXTRA
def example(s,case):
    c,d=s.Car,s.Decoder
    observations=[]
    def record(label):
        row=dict(label=label,ms=round(s.now,1), sent=len(c.sent), decoded=d.made,draws=s.drawn.get('n',0),
                 starts=c.says[:],opens=d.opens,queued_touches=(c.get(c.THREAD+0x10C)-c.get(c.THREAD+0x108))//20,
                 probe_dispatch=list(s.probe_dispatch),touches=c.touches[:],egl_misses=len(s.probe_misses))
        row.update({k:s.props.get(k) for k in ('live','pictureHeight','layoutState','sessionWanted','videoLocked','car')})
        observations.append(row)
        return row
    def visible():
        return s.now_is('car','live','layoutState','pictureHeight','sourceWidth','sourceHeight')==(2,2,4,856,748,856)
    def top():s.layout=(10,56,748,856,10,56,4)
    initial=s.Car.name_finger
    def probe_dispatch(n,finger,since):
        s.probe_dispatch.append([round(s.now,1),finger,since])
        return initial(n,finger,since)
    c.name_finger=probe_dispatch
    s.start(top,resume=False);c.connect();assert s.until(visible,4000)
    s.advance(350);s.probe_pause=True;s.advance(1000);base=record('before')
    assert visible() and base['draws']==base['sent']
    if case.startswith(('wrap_', 'overlap_')) or case=='new_swipe':
        s.place(4);s.advance(120);record('waiting')
        if case.startswith('overlap_'):s.advance(740)
        if case=='new_swipe':s.advance(1050)
        if case.endswith('swipe'):
            c.touch(8,*[(130+j*12,400) for j in range(12)])
        if case.endswith('_tap'):c.touch(8,(185,335),(185,335))
        record('gesture_start' if case!='wrap_no_input' else 'no_input')
        if case=='overlap_pressed_swipe':
            s.advance(90);s.press(3,1);s.advance(70)
        elif case=='overlap_interleaved_swipe':
            # A second contact is the latest retained point at the grant.
            s.advance(51);c.touch(9,(320,370),(320,370));s.advance(109)
        else:s.advance(160)
        record('gesture_end')
        s.advance(1500);record('restored')
        if case.startswith('wrap_'):
            s.advance(62500);record('before_wrap')
            if case=='wrap_delayed_press_tap':
                s.advance(600);s.press(3,1);s.advance(1200)
            else:s.advance(1800)
            record('after_wrap')
            if case=='wrap_twice_swipe':
                s.advance(65536);record('after_second_wrap')
        if case.endswith('then_swipe'):
            assert not c.touches and not s.probe_dispatch
            # Same finger, fresh down and a distinct start. No synthetic
            # receiver timestamp fixes are needed to select this gesture.
            c.touch(8,*[(200+j*11,410) for j in range(12)])
            record('new_down');s.advance(700);record('new_swipe_delivered')
        assert visible()
    else:
        if case=='tile_30s':
            s.place(3); s.advance(30000); record('tile_30s');s.place(4)
        else:
            s.place(3 if case.startswith('tile') else 4)
            if '250' in case:
                s.probe_start=s.now+850
                s.probe_deadline=s.now+(0 if case.endswith('noegl') else 1100)
                s.advance(800 if case.endswith('before') else (1200 if case.endswith('after') else 975))
            elif 'nogap_' in case:
                s.advance(int(case[-3:]))
            else:
                s.probe_deadline=s.now+(1450 if case not in ('no_gap','no_gap_repeat') else 0)
                s.advance(500 if case=='repeat_early' else (1680 if case.endswith('after') else 1120))
            record('before_next_layout')
            if case.endswith('superseded'):
                s.probe_once=True;s.advance(80);record('new_update')
            if case.endswith('cancel'):s.press(2,0)
            elif case.endswith('unplug'):c.unplug()
            elif case not in ('no_gap','gap_one'):s.place(4)
        s.advance(1800);record('stable')
        s.advance(6500);record('before_tap')
        hit=s.tap(757,911);record('after_tap')
        if case.endswith(('cancel','unplug','superseded')):assert not hit
        if not case.endswith(('cancel','unplug')):
            s.probe_once=True;s.advance(500);record('external_update')
    assert not d.stale_draws and not d.repeated and not s.fails
    s.place(2);s.advance(1800);s.timers.clear();s.threads.append(s.gui)
    s.gui.wake,s.gui.then=s.now,lambda:0
    assert s.until(lambda:s.gui not in s.threads,11000)
    assert d.received==d.released and d.opens==d.freed and not s.fails
    assert not s.audio_calls and not s.focus_requests
    return dict(name=case,mode=s.STORY,exe=hashlib.sha256(s.exe).hexdigest(),samples=observations,probe_misses=s.probe_misses,
                drained=True, imports=d.imports,uploads=d.uploads,copies=d.row_copies,
                log=[line for line in s.the_log().splitlines() if any(t in line for t in ['revalidating static','fresh video','[touch]','presented 748x856'])])
def child(mode,case):
    assert hashlib.sha256(EXE.read_bytes()).hexdigest()==SHA
    os.environ.update(PURE_PKG=str(EXE.parent),PURE_OMX_CAPACITY='1')
    sys.path.insert(0,str(TEST.parent));sys.argv=[str(TEST),mode]
    src=TEST.read_text().partition('print("----", STORY)')[0]
    packet='            n = sent[0];'
    s=ModuleType('probe');s.__file__=str(TEST)
    s.probe_pause=False;s.probe_once=False;s.probe_start=0;s.probe_deadline=0;s.probe_misses=[];s.probe_dispatch=[]
    with tempfile.TemporaryDirectory(dir=HERE) as temp,contextlib.redirect_stdout(io.StringIO()):
        for a,b in [('UNIT = os.path.join(ROOT, "build", "test", STORY)','UNIT = '+repr(str(Path(temp)/'unit'))),
            (packet,'''            global probe_once
            if probe_pause and not probe_once:
                soon_done.append((now + 33, picture))
                return
            probe_once = False
'''+packet),
            ('    elif n == "eglGetCurrentContext": r = 4','''    elif n == "eglGetCurrentContext":
        if probe_start <= now < probe_deadline:
            probe_misses.append(round(now,1))
            r=0
        else:
            r=4''')]:
            assert src.count(a)==1,a
            src=src.replace(a,b)
        exec(compile(src,str(TEST),'exec'),vars(s))
        return example(s,case)
def batch(case):
    mode,name=case
    cmd=[sys.executable,'-B',__file__,mode,name]
    p=subprocess.run(cmd,capture_output=True,text=True)
    if p.returncode:raise ValueError((case,p.stderr))
    row=json.loads(p.stdout);assert row['exe']==SHA
    end=next((r for r in row['samples'] if r['label']=='after_tap'),row['samples'][-1])
    print(mode,name,'height',end['pictureHeight'],'live',end['live'],'draws',end['draws'],'probe_dispatch',end['probe_dispatch'],'touches',len(end['touches']),'probe_misses',end['egl_misses'],flush=True)
    return row
if __name__=='__main__':
    assert __debug__
    if len(sys.argv)==3 and sys.argv[1] in MODES:
        print(json.dumps(child(*sys.argv[1:])))
    else:
        modes=MODES if len(sys.argv)<3 else MODES[:1]
        with ThreadPoolExecutor(3) as pool:
            data=list(pool.map(batch,[(m,c) for m in modes for c in CASES]))
        save=HERE/(sys.argv[1] if len(sys.argv)>1 else 'results.json')
        save.write_text(json.dumps(data,indent=2)+'\n')
        print('Completed',len(data),hashlib.sha256(save.read_bytes()).hexdigest())
