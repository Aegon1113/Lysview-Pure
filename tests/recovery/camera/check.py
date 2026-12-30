"""Run 0.2.19 camera and media handback ARM checks twice, preserving per-stage observations.

Run python -B qa/camera/check.py. A single suite can be selected with
--suite audio or --suite camera. These are simulations, without hardware audio.
"""
from pathlib import Path
import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys

BASE = Path(__file__).resolve().parents[1]
APP = Path(os.environ.get('HANDOFF_APP', BASE.parent/'Lysview-Pure')).resolve()
EXE = APP/'build/pkg/Lysview.exe'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_suite(name, sha, rounds):
    folder = BASE/name
    count = 113 if name == 'camera' else 68
    for turn in range(1, rounds+1):
        target = folder/('results'+str(turn))
        env = dict(os.environ, HANDOFF_APP=str(APP), HANDOFF_OUT=target.name)
        command = [sys.executable, '-B']
        if name == 'camera':
            command += [str(folder/'audit.py'),target.name]
        else:
            command += [str(folder/'review.py')]
        with (folder/f'round{turn}.txt').open('w') as output:
            subprocess.run(command,env=env,cwd=folder,stdout=output,check=True)
        cases = sorted(target.glob('*.json'))
        assert len(cases) == count and digest(EXE) == sha
        assert all(json.loads(f.read_bytes())['exe'] == sha for f in cases)
        files = {f.name:digest(f) for f in sorted(target.iterdir()) if f.is_file()}
        if turn == 1:
            baseline = files
        else:
            assert files == baseline, name
        print(f'PASS {name} {count} round {turn} {sha}',flush=True)
    out = dict(suite=name,exe=sha,rounds=rounds,count=count,files=files)
    if name == 'audio':
        rows = []
        for file in cases:
            result = json.loads(file.read_bytes())
            events = result['events']
            first = next((i for i,e in enumerate(events) if e['stage']=='media-selected'), None)
            end = events[-1]
            assert not result['audio'] and not result['activate'] and result['drained']
            extra = blocked = height = ''
            if first is not None:
                blocked = int(events[-2]['touch'])
                height = events[-2]['visible_height']
                extra = events[-2]['starts'] - events[first-1]['starts']
                assert (extra,blocked,height) == (0,0,0)
            rows.append([file.stem, extra, blocked, height, end['visible_height'],
                         int(end['corner_after_return']),len(result['audio']),len(result['activate'])])
        assert len([v for v in rows if v[1]==0])==66
        with (folder/'cases.csv').open('w',encoding='utf-8-sig') as f:
            writer=csv.writer(f)
            writer.writerow(['测试代号','媒体页新增申请','媒体页转发触摸','媒体页画面高度',
                             '交还后画面高度','交还后触摸','直接音频调用','窗口激活'])
            writer.writerows(rows)
        out.update(media=66,control=2,media_retake=0,physical_audio='unobserved')
    else:
        observed = [json.loads(f.read_bytes())['status'] for f in cases]
        totals = {s:observed.count(s) for s in set(observed)}
        assert totals == {'resumed':33,'yielded':78,'remained in tile':2}, totals
        out.update(counts=totals,edge_cases=19,flight_media=7,flight_control=1)
    (folder/'summary.json').write_text(json.dumps(out,sort_keys=True,indent=2)+'\n')


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Checks require Python assertions')
    parser = argparse.ArgumentParser()
    parser.add_argument('--rounds',type=int,default=2,choices=(1,2))
    parser.add_argument('--suite',choices=('camera','audio'))
    args=parser.parse_args()
    sha=digest(EXE)
    for name in ([args.suite] if args.suite else ['camera','audio']):
        check_suite(name,sha,args.rounds)
