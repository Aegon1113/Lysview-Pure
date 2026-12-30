"""Check the local log summary after running tests/test_unit.py."""
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.session_report import report

for case, expected in [
    ("prepare_tile", {"已申请全屏，等待车机授权":1,"车机已授予原生尺寸的显示区域":1,
                      "编码网格 752x864，可见区起点 (0, 0)":1,"原生全屏首帧已绘制":1}),
    ("prepare_denied", {"本次全屏申请已取消":1, "原生全屏首帧已绘制":0}),
    ("prepare_native", {"原生全屏首帧已绘制":1,"未采用视频源 748x480":0}),
    ("small", {"未采用视频源 748x480":1,"原生全屏首帧已绘制":1}),
    ("short_twice", {"未采用视频源 748x480":2,"原生全屏首帧已绘制":0}),
    ("width_mismatch", {"未采用视频源 744x856":1,"原生全屏首帧已绘制":0}),
    ("connect_unplug", {"连接阶段断线": 1, "播放阶段断线": 1}),
    ("stream_glitch", {"流状态变为非活跃": 1, "持续断流后重试": 0}),
    ("broken", {"持续断流后重试": 2}),
    ("reverse_tile", {"倒车后申请恢复全屏": 1, "播放阶段断线": 0})
]:
    print("ARM 模拟", case)
    totals = report(next((ROOT / "build/test" / case).rglob("view-*.log")))
    assert all(totals[key] == value for key, value in expected.items()), totals
print("PASS 10 / 10")

# Writer warnings are untimed. Preserve counts without exposing exception
# addresses or claiming that a diagnostic-only log proves an intact session.
from contextlib import redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory

with TemporaryDirectory() as folder:
    sample = Path(folder) / "view-0001.log"
    initial = "  3.777 [screen] first picture drawn at 10,56 748x856, window 768x1024\r\n"
    lost = "ERROR [log] 14 lines lost here: too many at once\r\n"
    fault = "ERROR [crash] code 1 at deadbeef, address 0 0\r\n"
    io_error = "ERROR [log] 2 disk attempts failed before recovery\r\n"
    for raw, expected in [
        (initial, (0, 0, 0)), (initial + lost, (0, 14, 0)),
        (initial + fault, (1, 0, 0)), (initial + lost + fault, (1, 14, 0)),
        (fault, (1, 0, 0)), (lost + lost + fault + io_error, (1, 28, 2)),
        (initial + "  4.000 " + fault + io_error, (1, 0, 2)),
    ]:
        sample.write_bytes(raw.encode("utf-8-sig"))
        output = StringIO()
        with redirect_stdout(output):
            totals = report(sample)
        text = output.getvalue()
        assert tuple(totals[k] for k in ("异常记录", "丢失行数", "写入失败次数")) == expected
        assert "deadbeef" not in text and ("记录可能不完整" in text) == any(expected)
        assert ("无法判断是否断线" in text) == (not raw.startswith(initial))
print("PASS 7 / 7 diagnostics")

from tools.session_report import event
for line, label in [
    ("[session] camera returned directly to authorized full view", "倒车后直接交还全屏，等待原生帧"),
    ("[session] waiting for paired full camera return", "收到过渡布局，继续等待全屏授权"),
    ("[session] camera matched preceding full view", "倒车与前次全屏已关联"),
    ("[session] camera return cancelled by timeout or interruption", "倒车恢复已取消或超时"),
    ("ERROR [screen] EGL ownership changed during import", "图形环境切换中失去缓冲归属，停止绘制"),
    ("[view] entering the event loop", "应用进入事件循环"),
    ("[view] exit 0", "应用事件循环已退出"),
    ("[session] retry decoder once after reconnect", "恢复投屏时重试一次解码器"),
]:
    assert event(line) == label, line
print("PASS 8 / 8 handback and exit markers")

for line, label in [
    ("[car] suspending for vehicle UI 1", "电话界面接管，通话音频状态未知"),
    ("[car] suspending for vehicle UI 2", "原厂媒体界面接管，暂停自动投屏"),
    ("[car] suspending for vehicle UI 10", "系统界面接管"),
    ("[screen] waiting for GPU completion after deadline", "等待图形处理完成，继续隔离缓冲"),
    ("[screen] GPU wait ended, awaiting confirmed picture", "图形处理等待结束，仍需确认画面"),
    ("[session] camera release followed by a delayed tile", "相机退出后收到延迟缩窗"),
]:
    assert event(line) == label, line
print("PASS 6 / 6 recovery markers")
