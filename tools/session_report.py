"""Summarise local Pure 0.2.19 logs without exporting raw lines or coordinates."""
import argparse
import re
from collections import Counter
from pathlib import Path

STAGES = {"connection": "连接阶段", "playback": "播放阶段", "handoff": "系统接管期间", "idle": "空闲期间"}
MARKERS = (
    ("[wire] still 748x480", "源仍为 748×480，等待旧投屏释放"),
    ("[wire] requesting one fresh projection", "同一连接重新申请投屏一次"),
    ("[wire] release or permission unconfirmed", "未确认释放或授权，停止重试"),
    ("[wire] cancelled by link", "连接、全屏或系统优先级改变，取消重试"),
    ("[wire] received native SPS", "重新取流后收到原生尺寸和关键帧，尚需确认绘制"),
    ("[wire] no usable native key", "重新取流仍未收到可用的原生关键帧"),
    ("[wire] refresh not acknowledged", "重新申请投屏未获应答，等待新连接"),
    ("[wire] received delayed key", "同一视频流收到迟到的关键帧"),
    ("[wire] no usable key frame after same-stream", "同一视频流改正尺寸后仍缺少关键帧"),
    ("[entry] foreground open", "前台打开应用，等待 CarPlay 连接"),
    ("[entry] full view ready", "全屏已确认，开始自动等待或连接"),
    ("[entry] receiver lost", "首帧前服务中断，等待重新连接"),
    ("[entry] retry first decoder", "首次解码器打开失败，自动重试一次"),
    ("[session] disconnected while awaiting", "等待投屏应答时拔线"),
    ("[session] resuming after interrupted", "已开始处理应答期间的新连接"),
    ("[session] cancelled current link", "已取消当前连接，等下次插线"),
    ("[session] new link, requesting", "新连接已申请全屏，等待车机授权"),
    ("[session] link return granted", "新连接的全屏申请已获车机确认"),
    ("[session] link return not granted", "新连接未获得有效全屏确认"),
    ("[session] link return expired", "全屏申请超时或被原厂界面接管"),
    ("[session] projection service returned", "投屏服务重启后重新准备"),
    ("[native] corrected source", "同一连接恢复原生信号，等待新帧"),
    ("[video] parked idle decoder", "缓冲回调完整，解码器短暂待命"),
    ("[video] resumed idle decoder", "复用已确认空闲的解码器"),
    ("[video] reclaimed isolated decoder", "旧解码器和缓冲已确认回收"),
    ("[video] isolated idle decoder", "旧解码器已隔离，缓冲尚未确认归还"),
    ("[video] independent decoder denied", "驱动拒绝独立解码器"),
    ("[video] independent decoder", "新解码器就绪，音频状态仍未知"),
    ("[video] refused alias", "已拒绝重复的旧解码器句柄"),
    ("[video] replacement conflicts", "新旧缓冲重叠，已停用视频"),
    ("[video] exit with isolated decoder", "退出时仍有隔离资源"),
    ("[session] phone connected, audio route unobserved", "手机已连接，系统音频路由未知"),
    ("[session] requested fresh projection", "用户请求重建投屏，音频状态待确认"),
    ("[session] retry decoder once", "恢复投屏时重试一次解码器"),
    ("[session] no fresh video", "画面未更新，已停止转发触摸"),
    ("[session] fresh video after quiet period", "已重新收到视频帧"),
    ("[view] previous layout revalidated", "原有布局经连续核实后恢复"),
    ("[video] late shutdown confirmation", "已收到延迟的解码器关闭确认"),
    ("[car] vehicle UI released with video unavailable", "原厂界面已归还，视频停用"),
    ("[session] video unavailable", "视频不可用，已停止自动重试"),
    ("[video] shutdown not confirmed", "退出时未确认解码资源已归还"),
    ("[native] prepare requested on tile", "已申请全屏，等待车机授权"),
    ("[native] user preparation confirmed", "车机已授予原生尺寸的显示区域"),
    ("[native] pending preparation cancelled", "本次全屏申请已取消"),
    ("[native] presented 748x856", "原生全屏首帧已绘制"),
    ("[native] no native frame", "本次未收到可用的原生帧，停止投屏"),
    ("[session] stream flag down", "流状态变为非活跃"),
    ("[car] once more: the stream has ended", "持续断流后重试"),
    ("[car] once more: a piece is missing", "数据缺失后重试"),
    ("[car] once more: no picture came", "首帧超时"),
    ("[car] once more: pictures come", "解码停滞"),
    ("[car] suspending for vehicle UI 0", "倒车界面接管"),
    ("[car] suspending for vehicle UI 1", "电话界面接管，通话音频状态未知"),
    ("[car] suspending for vehicle UI 2", "原厂媒体界面接管，暂停自动投屏"),
    ("[car] suspending for vehicle UI", "系统界面接管"),
    ("[car] vehicle UI released", "系统界面释放"),
    ("[view] camera released, requesting previous full view once", "倒车后申请恢复全屏"),
    ("[session] camera return granted", "倒车后收到全屏授权，等待原生帧"),
    ("[session] camera returned directly", "倒车后直接交还全屏，等待原生帧"),
    ("[session] waiting for paired full camera return", "收到过渡布局，继续等待全屏授权"),
    ("[session] camera matched preceding full view", "倒车与前次全屏已关联"),
    ("[session] camera return cancelled", "倒车恢复已取消或超时"),
    ("[screen] EGL ownership changed during import", "图形环境切换中失去缓冲归属，停止绘制"),
    ("[view] entering the event loop", "应用进入事件循环"),
    ("[view] exit ", "应用事件循环已退出"),
    ("[session] waiting for video queue", "等待本次连接的视频队列"),
    ("[session] video queue ready", "视频队列已就绪"),
    ("[car] once more: missing key frame after return", "恢复后持续缺少关键帧，重试视频"),
    ("[video] waiting for late picture reader", "等待渲染线程归还缓冲"),
    ("[video] late picture reader released", "渲染线程已归还缓冲"),
    ("[video] timed out waiting for picture reader", "读取超时，保留未确认的缓冲"),
    ("[video] cleaned up expired picture reader", "超时后仅清理，未恢复投屏"),
    ("[video] retry default decoder pool", "增强池不可用，重试默认缓冲池"),
    ("[screen] slow direct rendering", "零拷贝超时，确认完成后改用纹理上传"),
    ("[screen] retry EGL image destroy", "重试释放 EGL 图像，等待明确确认"),
    ("[screen] EGL image release failed", "EGL 释放失败，禁止复用缓冲"),
    ("[screen] waiting for GPU completion after deadline", "等待图形处理完成，继续隔离缓冲"),
    ("[screen] GPU wait ended", "图形处理等待结束，仍需确认画面"),
    ("[screen] awaiting renderer", "渲染停滞"),
    ("[session] car reclaimed screen during camera handback", "相机交还时原厂收回画面，取消自动投屏"),
    ("[session] camera release followed by a delayed tile", "相机退出后收到延迟缩窗"),
    ("[screen] rendering stalled", "渲染停滞"),
    ("[car] DiPO.exe has ended", "原厂接收进程结束"),
    ("[car] read interrupted", "暂时无法读取会话"),
    ("[screen] first picture drawn", "已绘制首帧"),
    ("[car] given up after", "连接重试结束"),
)

def event(line):
    coded = re.search(r"\[native\] coded (\d{1,4}x\d{1,4}), crop origin (\d{1,3}),(\d{1,3})",line)
    if coded:
        return f"编码网格 {coded[1]}，可见区起点 ({coded[2]}, {coded[3]})"
    rejected = re.search(r"\[native\] rejected (\d{1,4}x\d{1,4}),", line)
    if rejected:
        if rejected[1] == "0x0":
            return "无法确认视频源尺寸"
        return f"未采用视频源 {rejected[1]}"
    pref = re.search(r"\[native\] request state ([0-3]), connected=([01])",line)
    if pref:
        return ("默认尺寸", "下一次连接才请求原生尺寸", "已准备原生尺寸，等待实收帧", "下一次恢复默认尺寸")[int(pref[1])]
    link = re.search(r"\[session\] link (up|down) during (connection|playback|handoff|idle), requested=[01]", line)
    if link:
        return "检测到连接" if link[1] == "up" else STAGES[link[2]] + "断线"
    shape = re.search(r"\[view\] source (\d{1,4}x\d{1,4}), viewport (\d{1,4}x\d{1,4})", line)
    if shape:
        return f"视频源 {shape[1]}，显示区域 {shape[2]}"
    back = re.search(r"\[session\] stream returned in (\d{1,10}) ms", line)
    if back:
        return f"流状态恢复，间隔 {back[1]} 毫秒"
    return next((desc for marker, desc in MARKERS if marker in line and
                 (not marker[-1].isdigit() or re.search(re.escape(marker) + r"(?!\d)", line))), None)

def report(path):
    totals = Counter()
    with path.open("r", encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            time = re.match(r"^\s*(\d{1,12}\.\d{3})\s", line)
            # The writer and the exception handler can bypass the normal
            # timestamp prefix. Never echo register values or stack details.
            record = line[time.end():].lstrip() if time else line.lstrip()
            if record.startswith("ERROR [crash]"):
                totals["异常记录"] += 1
                continue
            issue = re.match(r"ERROR \[log\] (\d{1,10}) (lines lost|disk attempts failed)\b", record)
            if issue:
                totals["丢失行数" if issue[2] == "lines lost" else "写入失败次数"] += int(issue[1])
                continue
            if not time:
                continue
            desc = event(line)
            if desc:
                totals[desc] += 1
                print(f"{time[1]:>10} s   {desc}")
    problems = ("异常记录", "丢失行数", "写入失败次数")
    if any(totals[k] for k in problems):
        print("  ".join(f"{k} {totals[k]}" for k in problems))
        print("记录可能不完整，未记录的中断无法排除。")
    if not totals.keys() - set(problems):
        print("未找到可识别的会话事件，无法判断是否断线。")
    else:
        print("  ".join(f"{stage}断线 {totals[stage + '断线']} 次" for stage in STAGES.values()))
        print(f"持续断流后重试 {totals['持续断流后重试']} 次，渲染停滞 {totals['渲染停滞']} 次")
    return totals

if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="从本地日志生成连接和画面事件时间线。结果仅代表应用观察到的状态。")
    cli.add_argument("logs", type=Path, nargs="+", help="已导出的 view-*.log 文件")
    args = cli.parse_args()
    for i, path in enumerate(args.logs, 1):
        print(f"\n第 {i} 份日志")
        try:
            report(path)
        except OSError as e:
            cli.error(f"第 {i} 份日志无法读取 ({e.strerror})")
