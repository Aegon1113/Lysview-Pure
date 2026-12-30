"""Check both retained-input/idle-layout rounds and write the scenario table."""
import csv,hashlib,json
from pathlib import Path

from audit import CASES, MODES, EXTRA, SHA

assert __debug__
p=Path(__file__).resolve().parent
a,b=[(p/f'round-{i}.json').read_bytes() for i in (1,2)]
assert a==b
rows=json.loads(a)
assert len(rows)==len(CASES)*len(MODES)
assert {(r['name'],r['mode']) for r in rows}=={(name,mode) for name in CASES for mode in MODES}
failed=[]
with (p/'summary.csv').open('w',encoding='utf-8-sig') as fp:
 w=csv.writer(fp)
 w.writerow(['场景','模拟路径','来源','结果','检查点','模拟毫秒','界面状态','画面高度','应用触摸通知','转发点数','EGL查询失败数','要求'])
 for r in rows:
  assert r['drained'] and r['exe']==SHA
  k=r['name']
  if r['mode']=='show':assert r['uploads']
  else:assert r['imports'] and not r['uploads'] and not r['copies']
  samples={s['label']:s for s in r['samples']}
  e=samples.get('after_tap',r['samples'][-1])
  calls,points=e['probe_dispatch'],e['touches']
  full=(e['pictureHeight']==856 and e['live']==2 and e['layoutState']==4)
  before=samples['before']
  if k.endswith(('unplug','cancel','superseded')):
   ok=not calls and not points and not e['pictureHeight']
   reason='撤权、断线或新帧覆盖时禁止旧图交互'
   if k.endswith('superseded'):
    ok=ok and samples['new_update']['decoded']>before['decoded'] and samples['external_update']['pictureHeight']==856
  elif k=='new_swipe' or k.endswith('then_swipe'):
   first=k=='new_swipe'
   start=int(samples['gesture_start' if first else 'new_down']['ms'])&65535
   expected=[[int(j!=11),120+j*12,344] if first else [int(j!=11),190+j*11,354] for j in range(12)]
   ok=(full and len(calls)==1 and calls[0][1:]==[8,start] and points==expected)
   reason='新手势原始起点、12 个触点和抬起事件仅转发一次'
  elif k.startswith(('wrap_','overlap_')):
   ok=full and not calls and not points
   if k.startswith('wrap_') and k!='wrap_no_input':
    ok=ok and e['queued_touches']>0 and e['ms']-samples['gesture_start']['ms']>=65536
   if k=='wrap_twice_swipe':
    ok=ok and e['ms']-samples['gesture_start']['ms']>=2*65536
   if k.startswith('overlap_'):
    ok=ok and not samples['gesture_start']['pictureHeight'] and samples['gesture_end']['pictureHeight']==856
   reason='恢复前的输入或手势尾段均不可转发'
  else:
   ok=(full and len(calls)==1 and points==[[1,747,855],[0,747,855]] and
       samples['before_tap']['pictureHeight']==856 and not samples['before_tap']['probe_dispatch'] and
       samples['before_tap']['decoded']==before['decoded'] and samples['before_tap']['sent']==before['sent'] and
       e['draws']>before['draws'] and samples['external_update']['pictureHeight']==856)
   reason='无需额外送帧，自动呈现静止页并原生转发右下角点击'
  if not ok:failed.append((k,r['mode']))
  w.writerow([k,r['mode'],'新增' if k in EXTRA else '原复审','通过' if ok else '异常',e['label'],e['ms'],e['live'],e['pictureHeight'],calls,len(points),e['egl_misses'],reason])
assert not failed,failed
print('PASS',len(rows),'static layout and input cases in two identical rounds',SHA,hashlib.sha256(a).hexdigest())
