"""Run the packaged ARM application with simulated failures in the log writer.

Only the local test fixture changes. A normal file is compared with retries
at the byte boundary, including the case where only the flush needs retrying.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import contextlib
import io
import subprocess
import sys

HERE = Path(__file__).resolve().parent
DRIVER = HERE / 'test_unit.py'
CASES = ('normal', 'short', 'zero', 'write', 'flush', 'event', 'create',
         'directory', 'blocked', 'blocked_flush', 'blocked_create')


def check(case):
    source = DRIVER.read_text().partition('print("----", STORY)')[0]
    def replace(a, b):
        nonlocal source
        assert source.count(a) == 1, a
        source = source.replace(a, b)
    with TemporaryDirectory() as tmp:
        replace('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = ' + repr(str(Path(tmp)/'unit')))
        replace('    elif n == "CreateEventW":', '''    elif n == "CreateEventW" and fault == "event" and not counters["event"]:
        counters["event"] += 1
        r = 0
    elif n == "CreateEventW":''')
        replace('        p = changes(name) if w else real(name)', '''        p = changes(name) if w else real(name)
        if w and name.endswith(".log") and "view-" in name:
            counters["opens"] += 1
            if fault == "blocked_create" or (fault == "create" and counters["opens"] == 1):
                p = os.path.dirname(p)  # simulated open fails on a directory''')
        replace('    elif n == "WriteFile":', '''    elif n == "WriteFile" and getattr(files[arg(0)], "name", "").endswith(".log"):
        counters["writes"] += 1
        amount = arg(2)
        fail = fault == "blocked" or (fault == "write" and counters["writes"] == 1)
        if fail or (fault == "zero" and counters["writes"] == 1):
            amount = 0
        elif fault == "short" and counters["writes"] == 1:
            amount = 7
        if amount:
            files[arg(0)].write(bytes(uc.mem_read(arg(1), amount)))
        w32(arg(3), amount)
        r = int(not fail)
    elif n == "WriteFile":''')
        replace('    elif n == "FlushFileBuffers":', '''    elif n == "FlushFileBuffers" and getattr(files[arg(0)], "name", "").endswith(".log"):
        counters["flushes"] += 1
        files[arg(0)].flush()
        r = int(not (fault == "blocked_flush" or (fault == "flush" and counters["flushes"] == 1)))
    elif n == "FlushFileBuffers":''')
        counters = dict(writes=0, flushes=0, opens=0, event=0)
        env = dict(__name__='probe', __file__=str(DRIVER), fault=case, counters=counters)
        sys.argv = [str(DRIVER), 'show']
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(source, str(DRIVER), 'exec'), env)
            folder = Path(env['real'](env['HOME'] + 'data\\out'))
            def seed():
                if case == 'directory':
                    (folder / 'view-0001.log').mkdir()
            env['start'](seed, resume=False)
            assert not env['fails']
            for f in env['files'].values():
                if hasattr(f, 'close'):
                    f.close()
        path = folder / ('view-0002.log' if case == 'directory' else 'view-0001.log')
        if case == 'blocked_create':
            assert not path.exists() and 2 <= counters['opens'] <= 10
            return
        raw = path.read_bytes()
        if case == 'blocked':
            assert raw == b'' and 2 <= counters['writes'] <= 9 and not counters['flushes']
            return
        if case == 'blocked_flush':
            assert counters['writes'] == 1 and 2 <= counters['flushes'] <= 9
        if case == 'directory':
            assert (folder / 'view-0001.log').is_dir()
        if case == 'event':
            assert counters['event'] == 1
        assert raw.count(b'[log] run ') == 1 and raw.endswith(b'\r\n')
        assert raw.split(b'\r\n')[0].split(b'[log] run')[0].endswith(b' ')
        if case != 'blocked_flush':
            assert raw.count(b'[view] entering the event loop') == 1
            assert raw.count(b'1 disk attempts failed before recovery') == int(case in ('short','zero','write','flush'))
            if case == 'create':
                assert counters['opens'] == 2
        assert all(b'\r' not in line and b'\n' not in line for line in raw.split(b'\r\n'))


if __name__ == '__main__':
    if len(sys.argv) == 2:
        check(sys.argv[1])
    else:
        for c in CASES:
            subprocess.run([sys.executable, '-B', __file__, c], check=True)
            print(c, 'OK', flush=True)
        print('PASS', len(CASES), 'log writer scenarios')
