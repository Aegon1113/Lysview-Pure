"""Exercise the built ARM app with a simulated phone and HMI.
Run python -B tests/check_handback.py [case]. Each simulation runs in a
private directory and process. No hardware, audio output or USB is used.
"""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
TEST = HERE / 'test_unit.py'
PKG = HERE.parent / 'build/pkg'
EXE = PKG / 'Lysview.exe'

STILL = ('moving','five_seconds','six_seconds','fifteen_seconds','one_minute',
         'direct_bgra','upload','page_turn','unowned_press','tile_idle','tile_back',
         'camera','call','unplug','stream_ended','no_first_frame','wait_for_idr')

SCENARIOS={
    'early_direct':'先隐藏再报告倒车，交还后 1.53 秒直接授权全屏',
    'early_direct_fast':'先隐藏再报告倒车，交还后 0.35 秒直接授权全屏',
    'normal':'正序退到已授权卡片',
    'early_tile':'卡片完成后 60 ms 才报告倒车',
    'early_hidden':'临时隐藏完成后 60 ms 才报告倒车',
    'early_will':'布局变更开始后 420 ms 才报告倒车',
    'hold_full':'全屏不动，只报告倒车和结束',
    'flash_full':'倒车期间临时返回全屏又退回卡片',
    'flash_after':'倒车结束后 200 ms 临时返回全屏又退回卡片',
    'grant_tile':'申请后回告原卡片，再成对确认全屏',
    'grant_resize':'申请后回告卡片高度变化，再成对确认全屏',
    'grant_orphan':'申请后先收到孤立完成，再成对确认全屏',
    'grant_repeat':'申请后连续两次开始，接着确认全屏',
    'grant_wait':'授权在 2.4 秒后到达',
    'hidden':'隐藏时暂缓，恢复可见卡片后申请',
    'hidden_slow':'倒车结束后隐藏 4.2 秒再返回卡片',
    'near_full':'倒车时先回已授权全屏后正常交还',
    'preloan':'先报优先占用再报倒车',
    'factory':'原厂已释放优先占用后返回原厂投影',
    'quiet_then_reverse':'全屏静止 7.5 秒后倒车，正常回到卡片',
    'long_camera':'倒车持续 14 秒再回到卡片',
    'grant_moving':'申请后先收到变更开始，延时后完成',
    'factory_menu':'从原厂投影经菜单交还',
    'after_request_reverse':'已发起全屏申请但尚未确认时再次挂倒挡',
}
GUARD={
    'early_direct_expired':'先隐藏再报告倒车，交还后 7.8 秒才收到全屏',
    'early_direct_cancel':'先隐藏再报告倒车，交还后取消，再直接授权全屏',
    'early_direct_unpaired':'先隐藏再报告倒车，交还后仅收到全屏完成',
    'no_grant':'未收到授权',
    'single':'仅收到全屏完成通知',
    'poll':'只轮询到全屏',
    'invalid':'全屏区域实际为 748×480',
    'cancel':'退出倒车前已取消',
    'cancel_wait':'申请后手动取消',
    'late':'授权超过 3 秒',
    'media':'退出倒车后主动进入媒体',
    'call':'倒车转来电',
    'call_wait':'申请后转来电',
    'unplug':'倒车期间拔线',
    'camera_stays':'摄像头一直未交还',
    'previous_tile':'倒车前一直在卡片',
    'previous_hidden':'倒车前已有一段时间收起应用',
    'ext_loan':'只报告临时占用，未报告倒车',
    'factory_priority':'原厂切到投影但仍然报告优先占用',
    'early_hidden_stays':'刚收起应用 60 ms 就倒车，退出后未获得任何可见布局',
    'early_tile_cancel':'退到卡片后主动取消，再倒车',
    'after_release_cancel':'回到卡片并确认结束倒车后立即取消',
    'grant_call_during':'申请后布局开始与完成通知之间来电',
    'grant_tile_only':'申请后只回告卡片，后续无全屏授权',
    'double_will_only':'申请后连续两次开始，无完成通知',
    'grant_tile_late':'申请后先回告卡片，全屏授权超过最初的 3 秒',
    'early_hidden_poll':'刚收起应用就倒车，结束后只轮询到卡片，无布局确认',
}


def run(name):
    stationary = name.startswith('still_')
    case = name[6:] if stationary else name
    if case not in (STILL if stationary else (*SCENARIOS, *GUARD)):
        raise ValueError(name)
    os.environ.update(PURE_PKG=str(PKG), PURE_OMX_CAPACITY='1')
    story = {'direct_bgra': 'direct_bgra', 'upload': 'show'}.get(case,'direct_rgba')
    sys.argv = [str(TEST), story]
    source, marker, _ = TEST.read_text().partition('print("----", STORY)')
    assert marker

    def replace(old, new):
        nonlocal source
        assert source.count(old) == 1, old
        source = source.replace(old, new)

    with tempfile.TemporaryDirectory() as tmp:
        replace('UNIT = os.path.join(ROOT, "build", "test", STORY)', 'UNIT = '+repr(str(Path(tmp)/'case')))
        g = dict(__file__=str(TEST), __name__='probe', case=case, expected=case in SCENARIOS)
        script = HERE / 'camera_cases.py'
        if stationary:
            script = HERE / 'still_cases.py'
            g.update(result={}, still=False, page_frames=[], observations=[], permit_key=False)
            replace('            n = sent[0];', '''            if still and not (case == 'page_turn' and len(c.touches) == 2 and not page_frames):
                soon_done.append((now+33,picture))
                return
            if still: page_frames.append(now)
            n = sent[0];''')
            replace('            if STORY == "partial_frame":', r'''            if case=='wait_for_idr' and permit_key:
                units=settings(*c.size)+[b"\x25\x44\x55"]
            elif case=='wait_for_idr':
                units[-1]=b"\x21"+units[-1][1:]
            if STORY == "partial_frame":''')
            replace('    elif n.startswith("?setProperty"): props[cstr(arg(1))] = i32(arg(2)); r = 1', '''    elif n.startswith("?setProperty"):
        name,val=cstr(arg(1)),i32(arg(2))
        if name in ('live','pictureHeight','layoutState','car','sessionWanted','videoLocked') and props.get(name)!=val:
            observations.append((round(now,2),name,val))
        props[name] = val
        r=1''')
        with contextlib.redirect_stdout(io.StringIO()) as report:
            exec(compile(source, str(TEST), 'exec'), g)
            exec(compile(script.read_bytes(), str(script), 'exec'), g)
        failed = g['fails'] + g['result'].get('failed', [])
        assert not failed, (case, failed, report.getvalue())


def invoke(case):
    subprocess.run([sys.executable, '-B', __file__, case], check=True)
    return case


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions are required')
    if len(sys.argv) == 2:
        run(sys.argv[1])
    else:
        before = hashlib.sha256(EXE.read_bytes()).hexdigest()
        cases = ['still_' + case for case in STILL] + list(SCENARIOS) + list(GUARD)
        assert len(set(cases)) == len(cases)
        with ThreadPoolExecutor(3) as pool:
            for case in pool.map(invoke, cases):
                print(case, 'OK', flush=True)
        assert hashlib.sha256(EXE.read_bytes()).hexdigest() == before
        print('PASS', len(STILL), 'static,', len(SCENARIOS), 'resume,', len(GUARD), 'yield', before)
