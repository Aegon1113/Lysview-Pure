"""Exercise startup scheduling and tile actions in the local ARM test fixture.
The fault injection only changes the in-memory simulator, never the executable.
Run after build.py with python tests/check_startup.py.
"""
from pathlib import Path
import os, sys, tempfile, hashlib, io, json, contextlib, subprocess
from concurrent.futures import ThreadPoolExecutor

HERE=Path(__file__).resolve().parent
TEST=HERE/'test_unit.py'
CASES=('startup','reject_1','reject_3','reject_8','early_did','early_pair',
       'early_shift','early_tile','early_will','tap','hold','tap_tap',
       'hold_tap','hold_hold','tap_timeout','hold_timeout','tap_denied',
       'hold_denied','hold_cancel','hold_unplug')
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def once(case):
    assert case in CASES
    exe=HERE.parent/'build/pkg/Lysview.exe'
    os.environ.update(PURE_PKG=str(exe.parent),PURE_OMX_CAPACITY='1')
    sys.path.insert(0,str(TEST.parent))
    sys.argv=[str(TEST),'direct_rgba']
    result=dict(case=case,exe=digest(exe),fixture=digest(TEST))
    src=TEST.read_text().split('print("----", STORY)')[0]
    def change(old,new):
        nonlocal src
        assert src.count(old)==1,old
        src=src.replace(old,new)
    with tempfile.TemporaryDirectory(dir=exe.parents[1]) as tmp:
        change('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = '+repr(str(Path(tmp)/'app')))
        change('    elif n.startswith("?startTimer"): timers[','''    elif n.startswith("?startTimer") and arg(1)==10 and len(rejections)<reject_first:
        rejections.append(now)
        r=0
    elif n.startswith("?startTimer"): timers[''')
        change('    elif n.startswith("?rootObject"): r = 0x7000F000',
               '    elif n.startswith("?rootObject"): r = 0x7000F000 if "source" in props else 0')
        # Stop at setSource, while the shell is connected but root is null.
        # Deliver the notification on the GUI stack prior to resuming setSource.
        change('    elif n.startswith("?setSource"): props["source"] = wstr(u32(arg(1)))',
               '''    elif n.startswith("?setSource") and case.startswith("early_"):
        return pause("before_qml",NEVER)
    elif n.startswith("?setSource"): props["source"] = wstr(u32(arg(1)))''')
        change('    check(EXE + " starts", run(gui) == "exec")','''    phase=run(gui)
    if case.startswith("early_"):
        assert phase=="before_qml" and "source" not in props
        if case!="early_did": emit("notifyWillSetWidgetState()")
        if case!="early_will": emit("notifyDidSetWidgetState()")
        props["source"]="main.qml"
        phase=run(gui)
    check(EXE + " starts",phase=="exec")''')
        g=dict(__file__=str(TEST),__name__='ui_trial',case=case,result=result,
               reject_first=int(case.split('_')[1]) if case.startswith('reject_') else 0,rejections=[])
        with contextlib.redirect_stdout(io.StringIO()) as sink:
            exec(compile(src,str(TEST),'exec'),g)
            trial=HERE/'startup_cases.py'
            exec(compile(trial.read_bytes(),str(trial),'exec'),g)
        assert not g['fails'],sink.getvalue()
    assert digest(exe)==result['exe']
    return result

def run():
    def proc(case):
        return json.loads(subprocess.check_output([sys.executable,'-B',__file__,case]))
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows=list(pool.map(proc,CASES))
    for row in rows:
        print(row['case'], row['failed'] or 'OK')
    assert all(not row['failed'] for row in rows)
    print('PASS',len(rows),'startup and preview scenarios')

if __name__=='__main__':
    if len(sys.argv)==1:
        run()
    else:
        print(json.dumps(once(sys.argv[1])))
