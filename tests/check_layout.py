"""Exercise window handoff, timer fallback and input gating in the ARM fixture.

Run python -B tests/check_layout.py after build.py. Each case runs in a
fresh process with a private temporary filesystem. No hardware is used.
"""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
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
CASES = (
    'startup', 'reject_1', 'reject_2', 'reject_3',
    'block_10', 'block_250', 'late_open', 'late_hold',
    'late_replug', 'short_poll', 'hold_poll', 'late_replug_retry',
    'disconnect_pending', 'control_touch', 'will_wait', 'did_only',
    'manual_poll', 'auto_poll', 'expired_hold_poll', 'reject_3_then_did_replug',
    'block_all',
)

def once(case):
    assert case in CASES
    binary = hashlib.sha256(EXE.read_bytes()).digest()
    os.environ.update(PURE_PKG=str(EXE.parent), PURE_OMX_CAPACITY="1")
    sys.argv = [str(TEST), "direct_rgba"]
    result = {}
    src, marker, _ = TEST.read_text(encoding="utf-8").partition('print("----", STORY)')
    assert marker

    def change(old, new):
        nonlocal src
        assert src.count(old) == 1, old
        src = src.replace(old, new)

    with tempfile.TemporaryDirectory() as tmp:
        change('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = '+repr(str(Path(tmp)/'app')))
        change('    elif n.startswith("?startTimer"): timers[','''    elif n.startswith("?startTimer") and reject_timer(arg(1)):
        rejections.append([now,arg(1)])
        r=0
    elif n.startswith("?startTimer"): timers[''')
        change('    elif n.startswith("?rootObject"): r = 0x7000F000',
               '    elif n.startswith("?rootObject"): r = 0x7000F000 if "source" in props else 0')

        rejections = []
        reject_first = int(case.split("_")[1]) if case.startswith("reject_") else 0

        def reject_timer(period):
            if case == "block_all":
                return len(rejections) < 4
            return period in (10, 250) and (
                len(rejections) < reject_first or case == "block_" + str(period)
            )

        namespace = dict(__file__=str(TEST), __name__="layout_trial", case=case,
                         result=result, rejections=rejections, reject_timer=reject_timer)
        with contextlib.redirect_stdout(io.StringIO()) as sink:
            exec(compile(src, str(TEST), "exec"), namespace)
            trial = HERE / "layout_cases.py"
            exec(compile(trial.read_bytes(), str(trial), "exec"), namespace)
        assert not namespace["fails"], sink.getvalue()
        assert not result["failed"] and result["closed"], (case, result["failed"])
        assert len(rejections) >= reject_first
        if case.startswith("block_"):
            assert rejections
    assert hashlib.sha256(EXE.read_bytes()).digest() == binary


def run(case):
    subprocess.run([sys.executable, "-B", __file__, case], check=True)
    print(case, "OK", flush=True)


if __name__ == "__main__":
    if not __debug__:
        sys.exit("These tests require assertions. Start Python without -O.")
    if len(sys.argv) > 1:
        once(sys.argv[1])
    else:
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(run, CASES))
        print("PASS", len(CASES), "/", len(CASES))
