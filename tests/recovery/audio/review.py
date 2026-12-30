"""0.2.19 ARM application review, isolated timing and priority handback probes."""
import sys, os, tempfile, subprocess, json, contextlib, io, hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType
Q=Path(__file__).resolve().parent
APP=Path(os.getenv('HANDOFF_APP', Q.parents[1]/'Lysview-Pure')).resolve()
EXPECTED=hashlib.sha256((APP/'build/pkg/Lysview.exe').read_bytes()).hexdigest()
OUT=Q/os.getenv('HANDOFF_OUT','results')
def simulate(s,case):
    c=s.Car
    events=[]
    def mark(stage):
        events.append(dict(stage=stage,ms=round(s.now),starts=c.says.count(3),menu=c.get(0xC2ADC),requests=len(s.fullscreen_requests),stream=c.stream,visible_height=s.props.get('pictureHeight'),state=s.props.get('live'),layout=s.props.get('layoutState'),wanted=s.props.get('sessionWanted'),draws=s.drawn.get('n'),playing_frames=len(c.sent),opens=s.Decoder.opens,closes=s.Decoder.freed))
    s.connected()
    s.live()
    s.advance(2700)
    mark('active')
    assert events[-1]['visible_height']==856 and events[-1]['starts']==1
    initial, release, delay = case.split('-')
    delay=int(delay)
    if initial in ('call','camera'):
        c.menu(1 if initial=='call' else 0)
        s.advance(3500)
        mark('priority')
        assert events[-1]['visible_height']==0 and events[-1]['starts']==1
    elif initial=='unplug':
        c.unplug();s.advance(1900);mark('unplugged')
    elif initial=='drop':
        c.stop();s.advance(delay);mark('stopped')
    else: assert initial=='plain'
    if release in ('factory','handback','other','replug'):
        if release=='handback':
            # Simulate an OEM release from a temporary priority loan.
            # This is also used by tests/check_camera_first_frame.py.
            c.car_takes(0);s.advance(20)
        if release=='replug': c.connect()
        else: c.menu(3 if release in ('factory','handback') else 6)
        s.advance(delay);mark('handoff')
    if release=='recover':
        c.menu(6);s.advance(6400);mark('normal-return')
    else:
        previous=c.says.count(3)
        c.menu(2);s.advance(100);mark('media-selected')
        s.advance(5300);mark('media-held')
        tap=s.tap(757,911)
        mark('media-touch');events[-1]['touch']=tap
        assert not tap and not c.touches
        for row in events[-3:]:
            assert row['starts']==previous and row['menu']==2 and not row['requests']
            assert row['layout']==4 and row['state']==3 and not row['visible_height']
        c.menu(6);s.advance(6100);mark('after-media')
    final=events[-1]
    assert final['starts']==(2 if release=='recover' else previous+1)
    assert final['visible_height']==856 and final['layout']==4 and final['state']==2
    assert final['stream'] and s.props['sourceWidth']==748 and s.props['sourceHeight']==856
    assert s.tap(757,911)
    final['corner_after_return']=True
    assert s.Decoder.imports>0 and not s.Decoder.uploads and not s.Decoder.row_copies
    c.unplug()
    s.advance(1800);s.place(2);s.advance(1400)
    s.timers.clear();s.threads.append(s.gui);s.gui.wake,s.gui.then=s.now,lambda:0
    assert s.until(lambda:s.gui not in s.threads,11000)
    assert s.Decoder.received==s.Decoder.released and s.Decoder.freed==s.Decoder.opens
    assert not s.Decoder.repeated and not s.Decoder.stale_draws and not s.fails
    assert not s.audio_calls and not s.focus_requests
    return dict(case=case,events=events,audio=s.audio_calls,activate=s.focus_requests,drained=True,exe=hashlib.sha256(s.exe).hexdigest())
def run(case):
    test=APP/'tests/test_unit.py'
    os.environ.update(PURE_PKG=str(APP/'build/pkg'),PURE_OMX_CAPACITY='1')
    sys.path.insert(0,str(test.parent));sys.argv=[str(test),'direct_rgba']
    src,sep,_=test.read_text().partition('print("----", STORY)')
    unit='UNIT = os.path.join(ROOT, "build", "test", STORY)'
    assert sep and src.count(unit)==1
    with tempfile.TemporaryDirectory(dir=Q) as td, contextlib.redirect_stdout(io.StringIO()):
        src=src.replace(unit,'UNIT='+repr(str(Path(td)/'test')))
        s=ModuleType('review_sim');s.__file__=str(test)
        exec(compile(src,str(test),'exec'),vars(s))
        r=simulate(s,case)
        assert r['exe']==EXPECTED
        (OUT/(case+'.json')).write_text(json.dumps(r,indent=2)+'\n')
        (OUT/(case+'.log')).write_text(s.the_log())
    print(case,[(item['stage'],item['starts'],item['visible_height'], item.get('touch')) for item in r['events'] if item['stage'] in ('handoff','normal-return','media-touch','after-media')])
if __name__=='__main__':
    assert hashlib.sha256((APP/'build/pkg/Lysview.exe').read_bytes()).hexdigest()==EXPECTED
    (OUT).mkdir(exist_ok=True)
    if len(sys.argv)>1: run(sys.argv[1])
    else:
        labels=[f'{phase}-{way}-{gap}' for phase in ('call','camera') for way in ('factory','handback','other') for gap in (400,750,850,1000,1500,2300,3300,4800)]
        labels+=['plain-media-0','call-media-0','camera-media-0','call-recover-0','camera-recover-0'] 
        labels+=[f'drop-media-{gap}' for gap in (400,620,700,850,1000,1100,1300,2200)]
        labels+=[f'unplug-replug-{gap}' for gap in (50,130,250,350,650,800,1800)]
        def one(case):return subprocess.check_output([sys.executable,'-B',__file__,case],text=True)
        with ThreadPoolExecutor(3) as pool:
            for result in pool.map(one,labels):print(result.strip(),flush=True)
