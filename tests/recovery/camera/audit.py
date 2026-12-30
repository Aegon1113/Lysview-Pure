"""ARM handback simulator for local 0.2.19. No target hardware or product changes."""
import sys,os,contextlib,io,tempfile,hashlib,types,json,subprocess,csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
HOME=Path(__file__).resolve().parent
ROOT=Path(os.getenv('HANDOFF_APP', HOME.parents[1]/'Lysview-Pure')).resolve()
FIXTURE=ROOT/'tests/test_unit.py'
PKG=ROOT/'build/pkg'
DIGEST=hashlib.sha256((PKG/'Lysview.exe').read_bytes()).hexdigest()
cases={
  'flight_media':[27,29,30,31,32,33,34],
  'flight_control':[30],
  'media':[0,20,100,200,300,500,990,1500,1700,2000,2600,2900,3200,4000,4800,7500],
  'media_normal':[0,*range(1,20),20,100,200,300,500,990,1500,1700,2000,2600,2900,3200,4000,4800,7500],
  'media_then_tile':[100,200,500,990,1500,2000,2600,4800],
  'early_static_control':[0,200,500,760,820,880,910,950,1100,1800],
  'late_tile':[550,700,790,810,850,1000,1150,1300,1900],
  'early_static':[0,200,500,760,820,880,910,950,1100,1800],
  'ordinary_regrant':[0,100,200,400,910],
  'cancel':[100,500,1000,2000,3100,4800],
  'call':[100,500,1000,2000,3100,4800]
}

def execute(g,kind,delay):
    g['kind']=kind;g['delay']=delay;g['observations']=[]
    exec((HOME/'case.py').read_text(),g)
    return {'kind':kind, 'delay':delay, 'status':g['status'],'requests':g['observations'][-1]['asks'],'presented':g['observations'][-1]['height'],'commands':g['observations'][-1]['cmds'],'tapped':g['tapped'],'events':g['observations'],'exe':DIGEST}

def one(kind,delay,out):
    assert hashlib.sha256((PKG/'Lysview.exe').read_bytes()).hexdigest()==DIGEST
    sys.path.insert(0,str(FIXTURE.parent))
    os.environ.update(PURE_PKG=str(PKG),PURE_OMX_CAPACITY='1')
    sys.argv=[str(FIXTURE),'direct_rgba']
    src,sep,_=FIXTURE.read_text().partition('print("----", STORY)')
    assert sep
    with tempfile.TemporaryDirectory(dir=HOME) as tmp,contextlib.redirect_stdout(io.StringIO()):
        unit='UNIT = os.path.join(ROOT, "build", "test", STORY)'
        frame='            n = sent[0];'
        assert src.count(unit)==src.count(frame)==1
        src=src.replace(unit,'UNIT = '+repr(str(Path(tmp)/'test')))
        src=src.replace(frame,'''            if paused:
                soon_done.append((now+33,picture))
                return
''' + frame)
        if kind.startswith('flight_'):
            submit='if files[arg(0)] == "event EVHANDLER_EVNAME_7": Car.woken = True'
            read='        a, size = arg(1), arg(3)\n        assert files[arg(0)] == "DiPO.exe"'
            assert src.count(submit)==src.count(read)==1
            src=src.replace(submit, submit.replace('Car.woken = True',
                'stamps.append(("submit",now,Car.get(0xC2ADC))); Car.woken = True'))
            src=src.replace(read,read+"""
        if begin and now-begin<650 and size==4 and a in (0xC2ADC,Car.SCREEN + 0x1C):
            tag="menu" if a==0xC2ADC else "owner"
            if Car.get(a)!=last.get(tag):
                reads.append([now,tag,Car.get(a)])
                last[tag]=Car.get(a)
""")
        g=dict(__file__=str(FIXTURE),__name__='probe',paused=False,
               stamps=[],reads=[],last={},begin=0)
        exec(compile(src,str(FIXTURE),'exec'),g)
        assert hashlib.sha256(g['exe']).hexdigest()==DIGEST
        result=execute(g,kind,delay)
        if kind.startswith('flight_'):
            result.update(stamps=g['stamps'],reads=g['reads'])
        (out/(kind+'-'+str(delay)+'.log')).write_text(g['the_log']())
        (out/(kind+'-'+str(delay)+'.json')).write_text(json.dumps(result,indent=2)+'\n')
    return result

if __name__=='__main__':
    out=HOME/sys.argv[1];out.mkdir(exist_ok=True)
    if len(sys.argv)>2:
        r=one(sys.argv[2],int(sys.argv[3]),out)
        print(json.dumps({k:v for k,v in r.items() if k not in ('events','exe','stamps','reads')}))
    else:
        def run(item):
            kind,delay=item
            return json.loads(subprocess.check_output([sys.executable,'-B',__file__,out.name,kind,str(delay)],text=True))
        trials=[(k,t) for k,v in cases.items() for t in v]
        with ThreadPoolExecutor(3) as pool,(out/'summary.csv').open('w') as f:
            writer=csv.writer(f)
            for i,r in enumerate(pool.map(run,trials)):
                if i==0:writer.writerow(r.keys())
                writer.writerow(r.values())
                print(*r.values(),flush=True)
