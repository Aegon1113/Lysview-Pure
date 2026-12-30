"""Reproduce the 0.2.19 ARM checks on a fresh, private copy of build/pkg.
Usage: python -B tests/check_recovery.py [camera|audio|static|gpu]
Each suite runs twice. Raw results stay in a unique directory below build/.
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    if not __debug__:
        raise SystemExit('Regression requires assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', nargs='?', default='all',
                        choices=('all', 'camera', 'audio', 'static', 'gpu'))
    suite = parser.parse_args().suite
    orig = ROOT/'build/pkg'
    exe = 'Lysview.exe'
    digest = sha(orig/exe)
    work = Path(tempfile.mkdtemp(prefix='recovery-19-', dir=ROOT/'build'))
    app = work/'Lysview-Pure'
    scripts = work/'qa'
    print('ARM', digest, 'results', scripts, flush=True)
    shutil.copytree(orig, app/'build/pkg')
    shutil.copytree(ROOT/'tests/recovery', scripts, ignore=shutil.ignore_patterns('__pycache__'))
    (app/'tests').mkdir()
    for path in (ROOT/'tests').glob('*.py'):
        shutil.copy2(path, app/'tests'/path.name)
    env = dict(os.environ)
    for key in ('PURE_PKG', 'HANDOFF_APP', 'HANDOFF_OUT', 'PURE_18_STATIC_APP', 'PYTHONOPTIMIZE'):
        env.pop(key, None)

    def run(folder, script, *args):
        assert sha(app/'build/pkg'/exe) == digest
        subprocess.run([sys.executable, '-B', script, *args], cwd=scripts/folder,
                       check=True, env=env)

    if suite in ('all', 'camera', 'audio'):
        run('camera', 'check.py', *([] if suite == 'all' else ['--suite', suite]))
    if suite in ('all', 'static'):
        for i in (1, 2):
            run('static', 'audit.py', f'round-{i}.json')
        run('static', 'verify.py')
    if suite in ('all', 'gpu'):
        for i in (1, 2):
            run('gpu', 'probe.py', f'results{i}')
        run('gpu', 'summarize.py')
    assert sha(orig/exe) == sha(app/'build/pkg'/exe) == digest
    print('PASS', suite, digest, scripts)


if __name__ == '__main__':
    main()
