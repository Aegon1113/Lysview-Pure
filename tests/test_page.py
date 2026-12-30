#!/usr/bin/env python3
# Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/tests/test_page.py
# Lysview Pure, modified 2026-12-30: Exercise automatic entry, cancellation, frame visibility and native gestures.
# See SOURCES.md and NOTICE.txt for authors and licenses.
"""Drives the packaged page on a PC the way view/shell.cpp does on the unit.

  python build.py && python tests/test_page.py [folder for screenshots]

Needs PySide6. A PC has Qt 6, the unit Qt 5.1. test_unit.py runs the program itself."""
import codecs
import configparser
import os
import re
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QDateTime, QObject, QPoint, QTime, Qt, QUrl, qInstallMessageHandler  # noqa: E402
from PySide6.QtGui import QGuiApplication, QFont, QImage  # noqa: E402
from PySide6.QtQuick import QQuickItem, QQuickView  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

PKG = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "build", "pkg")
SHOTS = sys.argv[1] if len(sys.argv) > 1 else None
warnings, failed, commands, full = [], [], [], []


def broken(*what):                                             # else Qt keeps the program alive after an error
    traceback.print_exception(*what); sys.stdout.flush(); os._exit(1)


sys.excepthook = broken


def check(what, ok, seen=""):
    print(("ok    " if ok else "FAILED") + " " + what + ("" if ok else "   " + str(seen)))
    if not ok:
        failed.append(what)


app = QGuiApplication(sys.argv[:1])
if sys.platform == "darwin": app.setFont(QFont("PingFang SC"))
qInstallMessageHandler(lambda kind, where, text: warnings.append(text))
view = QQuickView()
view.setResizeMode(QQuickView.SizeRootObjectToView)
view.setColor(Qt.transparent)
view.resize(768, 1024)
view.setSource(QUrl.fromLocalFile(os.path.join(PKG, "qml", "main.qml")))
view.show()
root = view.rootObject()


def part(name, among=None):
    """by its name, also inside a Repeater, which findChild does not see"""
    for item in [root] if among is None else among.childItems():
        found = item if item.objectName() == name else part(name, item)
        if found: return found


root.command.connect(lambda what, value: commands.append((what, value)))
root.fullScreenAsked.connect(lambda: full.append(1))


def tell(**values):
    for k, v in values.items():
        root.setProperty(k, v)
    QTest.qWait(60)


def place(state):
    """what the test car's unit said for the home screen and for full view"""
    x, y, w, h, free = (8, 320, 748, 576, 499) if state == 3 else (10, 56, 748, 856, 56)
    tell(safeX=x, safeY=y, safeWidth=w, safeHeight=h, freeY=free, layoutState=state)


def look(name):
    """a screenshot, and whether every visible text and button is inside the app's place and clear of the others"""
    box, areas = part("box"), []
    inside = box.mapRectToScene(box.boundingRect())

    def walk(item):
        if not item.isVisible():
            return
        text = item.property("text")
        if text or item.property("label"):
            r = item.mapRectToScene(item.boundingRect())
            if text:
                check(name + ": text fits its column: " + text.replace("\n", " "),
                      item.property("contentWidth") <= item.width() + 1, item.property("contentWidth"))
            r.setWidth(min(r.width(), item.property("contentWidth") or r.width()))
            check("%s: inside: %s" % (name, text or item.property("label")), inside.contains(r) and not item.property("truncated"), r)
            areas.append((r, text or item.property("label")))
        if not item.property("label"):
            for c in item.childItems():
                walk(c)
    walk(box)
    for i, (a, s) in enumerate(areas):
        for b, t in areas[i + 1:]:
            if a.intersects(b):
                check("%s: '%s' and '%s' are apart" % (name, s, t), False, (a, b))
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        view.grabWindow().save(os.path.join(SHOTS, name + ".png"))


def tap(name):
    item = part(name)
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, item.mapToScene(QPoint(int(item.width() / 2), int(item.height() / 2))).toPoint())
    QTest.qWait(30)



def did(label, *expected):
    check(label, commands == list(expected), commands)
    commands.clear()


def inactive_area(name):
    # MouseArea has a distinct QML enabled property in addition to QQuickItem.isEnabled().
    area = part(name)
    return not area.isVisible() and not area.property("enabled")


def visible_texts(item):
    if not item.isVisible():
        return []
    own = [item.property("text")] if item.property("text") else []
    return own + [s for child in item.childItems() for s in visible_texts(child)]


def plain_video_base():
    # QML is rendered here without the app's GL afterRendering callback.
    # Any lettering, counters, buttons or posters left underneath would
    # change at least one pixel of the plain background.
    box = part("box")
    rgba = view.grabWindow().convertToFormat(QImage.Format_RGBA8888)
    rect = box.mapRectToScene(box.boundingRect()).toRect()
    ratio = rgba.devicePixelRatio()
    region = rgba.copy(*(round(v * ratio) for v in rect.getRect()))
    return (not region.isNull() and
            bytes(region.constBits()) == bytes(box.property("color").getRgb()) * region.width() * region.height())


# Startup, link changes and grants come from the shell. Rendering the same state
# repeatedly or returning from an OEM surface must not post a second request.
tell(autoWaiting=1)
place(3)
for state in (3, 4):
    place(state)
    for link in (0, 1, 2):
        tell(car=link)
        look("entry-%d-%d" % (state,link))
        check("automatic entry %d/%d has no extra button" % (state,link),
              root.property("entering") and not part("action").isVisible() and
              not part("action").isEnabled() and inactive_area("touch") and inactive_area("previewTap"))
        check("automatic entry %d/%d shows the connection state" % (state,link),
              root.property("headline") == ("正在连接 CarPlay" if link==2 else "等待 CarPlay 连接") and
              "暂停" not in root.property("detail"))
        tap("action")
        did("automatic entry does not request a second projection")
        check("shell owns the only full-screen request", not full)
tell(car=1,sessionWanted=1,autoWaiting=0,size=2)
look("auto-waiting")
check("waiting for a phone needs no play or prepare action",
      root.property("waiting") and "自动进入" in root.property("detail") and
      part("action").property("secondary") and part("action").width() <= 248)
tell(car=2,live=1)
look("auto-connecting")
check("automatic link no longer asks for a manual start",
      root.property("connecting") and root.property("actionLabel")=="取消连接")
tell(live=2,sourceWidth=748,sourceHeight=856,pictureHeight=0)
check("the waiting page stays up until the first draw", not root.property("showing") and inactive_area("touch"))
tell(pictureHeight=856)
check("first draw switches straight to the video without QML text", root.property("showing") and
      part("touch").isVisible() and not visible_texts(root))
for state in (3,4,3,4):
    place(state)
    check("no extra application text over a native frame at layout %d" % state,
          not visible_texts(root) and not part("action").isVisible() and
          part("touch").isVisible() == (state==4) and part("previewTap").isVisible() == (state==3))
    check("no QML progress, counters or retained artwork at layout %d" % state,plain_video_base())
did("waiting, connection, native frame and preview generate no extra command")
check("no extra request when entering or alternating layouts", not full)
tell(car=1,live=0,sessionWanted=0,sourceWidth=0,sourceHeight=0,pictureHeight=0,size=0)
place(3); tell(car=1); look("home"); commands.clear()
check("detached tile can explicitly request full screen", root.property("actionLabel") == "进入全屏")
tap("action"); did("tile requests preparation only, not immediate playback", (4,1))
check("no duplicate full request from QML", not full)
tell(car=2); tap("action"); check("already linked tile only requests full view",full==[1])
tell(car=1)
place(4); look("ready"); did("opening has no side effects")
check("manual resume after opt-out", root.property("actionLabel") == "继续连接")
for mismatch in (dict(safeHeight=480), dict(safeWidth=744), dict(freeY=72),
                 dict(safeX=-1), dict(safeY=-1), dict(safeX=21), dict(safeY=169, freeY=169)):
    tell(**mismatch)
    check("layout not granted " + str(mismatch), not root.property("fullGranted") and
          not part("action").isEnabled() and inactive_area("touch"))
    tap("action")
    did("no connection without valid native grant")
    place(4)
# The standalone dimensions above never authorize a request. The shell
# explicitly confirms when a short window can ask for the native area.
tell(safeHeight=480, shortGrant=1)
for fault in (0, -2, -4):
    tell(car=2,live=fault)
    look("short-grant-"+str(fault))
    check("short window keeps error detail", {0:"748×480", -2:"C2", -4:"V4"}[fault] in root.property("detail"))
    check("valid short rectangle permits only a layout request", root.property("requestArea") and
          part("action").isEnabled() and not root.property("fullGranted") and inactive_area("touch"))
    n=len(full)
    tap("action")
    check("short window only asks HMI",len(full)==n+1 and not commands)
full.clear()
tell(autoWaiting=1,live=0)
check("short window asks once while waiting", "正在申请" in root.property("detail") and
      not part("action").isVisible() and inactive_area("touch"))
tell(shortGrant=0,car=1,live=0,autoWaiting=0)
place(4)
# A finger held over the old primary button must not hit Cancel when the
# automatic start arrives first, even where both buttons overlap.
key = part("action")
point = key.mapToScene(QPoint(int(key.width()/2),int(key.height()/2))).toPoint()
QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, point)
tell(sessionWanted=1)
QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, point)
did("held resume tap cannot cancel automatic start")
tell(sessionWanted=0)
tap("action"); did("resume explicitly", (1,1), (2,1))
tell(sessionWanted=1)
check("pending session is cancellable", root.property("waiting") and root.property("actionLabel") == "取消连接")
check("wait until prepared", "稍候" in root.property("detail") and not root.property("frameReady"))
look("preparing")
tell(size=2)
check("requested size indicates preparation only", "USB" in root.property("detail")
      and not root.property("showing") and inactive_area("touch"))
check("waiting page only asks for the cable", "自动进入" in root.property("detail") and
      "点击" not in root.property("detail") and "原生全屏" not in " ".join(visible_texts(root)))
look("waiting"); tap("action"); did("cancel while waiting", (2,0))
tell(sessionWanted=0)
check("cancel confirmed with no link edge", not root.property("waiting") and root.property("actionLabel") == "继续连接")
tell(car=2, size=1); look("connected")
check("phone already present after cancel", root.property("actionLabel") == "继续连接" and "插拔" not in root.property("detail"))
check("cancelled connection remains paused until resumed", "暂停" in root.property("detail"))
tap("action"); did("play", (1,1),(2,1))
tell(sessionWanted=1, live=1); look("requesting"); tap("action"); did("cancel request", (2,0))
tell(sessionWanted=0, live=0)
tap("action"); did("play after cancel", (1,1),(2,1))
tell(sessionWanted=1, live=2, size=2, pictureHeight=0)
look("before-first-frame")
check("first frame pending keeps the panel", root.property("connecting") and part("lake").isVisible() and
      part("action").isEnabled() and inactive_area("touch"))
tap("touch"); did("no touch before first frame")
tell(pictureHeight=856)
check("stale picture height cannot confirm an unknown source", not root.property("showing") and inactive_area("touch"))
for sw, sh in ((748,480), (744,856), (752,864), (748,852)):
    tell(sourceWidth=sw, sourceHeight=sh, pictureHeight=0)
    look("source-%dx%d" % (sw, sh))
    detail = root.property("detail")
    check("state identifies actual and required dimensions", "%d×%d" % (sw, sh) in detail
          and "原生 748×856" in detail and "插拔" not in detail)
    check("mismatch stays cancellable", part("action").isEnabled() and root.property("actionLabel") == "取消连接")
    tell(pictureHeight=856)
    check("no stretched output or interactive overlay", not root.property("showing") and
          part("lake").isVisible() and inactive_area("touch"))
    tap("touch"); did("rejected source never forwards a tap")
    place(3)
    check("non-native frame cannot preview", not root.property("preview") and inactive_area("previewTap")
          and inactive_area("touch"))
    place(4)
for refresh, reason in ((1, "保持 USB"), (2, "有效的视频信号"), (3, "全屏首帧"),
                        (4, "本次投屏已暂停"), (5, "未响应投屏")):
    tell(car=2, live=int(refresh == 1), refreshState=refresh, sessionWanted=1,
         sourceWidth=0, sourceHeight=0, pictureHeight=0)
    look("refresh-%d" % refresh)
    message = root.property("detail")
    check("refresh %d is accurate and cancellable" % refresh,
          reason in message and "480" not in message and ("断开" in message) == (refresh != 1)
          and root.property("actionLabel") == "取消连接" and inactive_area("touch"))
tell(refreshState=0, sourceWidth=748, sourceHeight=480, pictureHeight=0)
tell(car=2,live=0,sourceWidth=748,sourceHeight=480,pictureHeight=0,sessionWanted=1)
look("native-not-negotiated")
check("rejected session identifies an actual short signal and a cable remedy", root.property("headline") == "等待全屏信号" and
      "748×480" in root.property("detail") and "断开" in root.property("detail") and "再插入" in root.property("detail") and inactive_area("touch"))
tap("action"); did("cancel while waiting for native dimensions", (2,0))
tell(sessionWanted=0, live=0, sourceWidth=0, sourceHeight=0)
tap("action"); did("restart after explicit cancellation", (1,1),(2,1))
tell(sessionWanted=1, live=2, sourceWidth=748, sourceHeight=856)
check("native source alone cannot confirm presentation", root.property("nativeSource") and
      not root.property("frameReady") and inactive_area("touch") and "首帧" in root.property("detail"))
tell(pictureHeight=480)
check("a stale short frame is blocked", not root.property("frameReady") and inactive_area("touch"))
tell(size=1, pictureHeight=856)
check("visible native frame outranks size preference", root.property("showing") and part("touch").isVisible())
tell(size=2); look("playing"); check("no controls over picture", not part("action").isVisible())
check("native input matches granted app rectangle", part("touch").mapRectToScene(part("touch").boundingRect()) ==
      part("box").mapRectToScene(part("box").boundingRect()))
for x,y in ((10,56),(757,56),(10,911),(757,911),(384,484),(9,56),(758,911),(10,55),(757,912)):
    QTest.mouseClick(view, Qt.LeftButton, Qt.NoModifier, QPoint(x, y))
    QTest.qWait(15)
    expected = [(3,1)] if 10 <= x < 758 and 56 <= y < 912 else []
    did("QML touch bounds %d,%d" % (x,y), *expected)
tell(safeHeight=480)
check("layout shrink hides active projection", not root.property("showing") and inactive_area("touch"))
tap("action"); did("cancel survives reduced viewport", (2,0))
tell(sessionWanted=0)
place(4)
check("cancel rejects stale live frame", not root.property("showing") and inactive_area("touch"))
tell(sessionWanted=1, pictureHeight=0)
check("new grant waits for current frame", not root.property("showing") and inactive_area("touch"))
tell(pictureHeight=856)
tap("touch"); did("touch", (3,1))
tell(live=3, pictureHeight=0); look("reverse"); check("transparent, no input", not part("box").isVisible() and not part("touch").isEnabled())
frame = view.grabWindow()
check("camera handoff clears application pixels", frame.hasAlphaChannel() and all(frame.pixelColor(x,y).alpha() == 0 for x in range(20,750,19) for y in range(60,910,13)))
tap("touch"); did("no touch on reverse")
tell(live=2)
check("return waits for a fresh frame", part("action").isVisible() and inactive_area("touch"))
tell(live=2,pictureHeight=856); tap("touch"); did("resumes", (3,1))
tell(live=-5)
check("stale video disables full input immediately", not root.property("showing") and inactive_area("touch")
      and root.property("headline") == "画面未更新" and part("action").property("label") == "重新连接")
look("stale-native")
tap("touch"); did("no tap on stale picture")
tap("action"); did("reconnect from stale page", (5,1))
tell(live=3)
tap("action"); did("priority suppresses reconnect")
tell(live=2, videoLocked=2)
check("late GPU completion is distinct from a permanent block", not part("action").isEnabled()
      and inactive_area("touch") and root.property("headline") == "等待画面恢复"
      and "自动恢复" in root.property("detail"))
tell(live=-5, videoLocked=1)
check("unsafe decoder cannot be restarted", not part("action").isEnabled() and root.property("headline") == "视频已停用")
tap("action"); did("no reconnect while decoder unavailable")
tell(live=2, videoLocked=0, pictureHeight=0)
check("new stream still needs fresh native presentation", inactive_area("touch"))
tell(pictureHeight=856)
check("stale recovery restores unobstructed full input", part("touch").isVisible() and not part("action").isVisible())
place(3); did("home preserves live session")
check("live preview only", root.property("preview") and not part("action").isVisible() and not part("touch").isVisible() and not part("touch").property("enabled"))
before_full = len(full)
tell(pictureHeight=0)
check("missing preview frame restores tile panel", part("action").isVisible() and part("lake").isVisible()
      and inactive_area("previewTap") and inactive_area("touch")
      and part("box").property("color").name() != "#000000")
tap("previewTap")
check("waiting tile never forwards a picture tap", len(full) == before_full and not commands)
tell(pictureHeight=856)
check("tile resumes with no overlay", root.property("preview") and not part("action").isVisible()
      and part("box").property("color").name() != "#000000")
tap("previewTap")
check("preview opens full view once", len(full) == before_full + 1 and not commands)
previewPoint = part("previewTap").mapToScene(QPoint(140, 100)).toPoint()
QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, previewPoint)
QTest.qWait(app.styleHints().mousePressAndHoldInterval() + 220)
QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, previewPoint)
did("preview long press reconnects once", (5,1))
check("long press does not issue a second full request", len(full) == before_full + 1)
QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, previewPoint)
tell(live=3)
QTest.qWait(app.styleHints().mousePressAndHoldInterval() + 120)
QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, previewPoint)
check("interrupted preview hold cannot request full view", len(full) == before_full + 1 and not commands)
tell(live=3)
tap("previewTap")
check("interruption hides preview", not part("box").isVisible() and len(full) == before_full + 1)
tell(live=2,car=2)
place(2)
check("collapsed tile has no preview", not part("previewTap").isEnabled() and not root.property("preview"))
place(4)
tell(car=1)
check("link loss beats stale live frame", root.property("waiting") and inactive_area("touch") and
      part("action").isEnabled() and not root.property("showing"))
tell(live=0, pictureHeight=0)
place(3)
check("waiting tile only opens full view", root.property("actionLabel") == "进入全屏" and inactive_area("previewTap"))
place(4)
check("pending intent survives tile round trip", root.property("waiting") and root.property("actionLabel") == "取消连接")
tell(car=2)
check("phone return retains cancellation until frame", root.property("connecting") and not root.property("waiting")
      and root.property("actionLabel") == "取消连接")
tell(live=-3, sourceWidth=748, sourceHeight=480)
check("frame timeout permits retry without cable prompt", root.property("actionLabel") == "重试"
      and not root.property("otherSource") and "插拔" not in root.property("detail")
      and "重新连接" not in root.property("detail"))
did("handoff and phone return never send a duplicate start")
tap("action"); did("explicit retry after frame timeout", (1,1),(2,1))
tell(car=1, live=-3)
check("error outranks pending request even during detach", not root.property("waiting") and root.property("actionLabel") == "重试")
tell(car=2, live=2, sourceWidth=748, sourceHeight=856, pictureHeight=856, videoLocked=1)
check("video lock wins over stale picture", not root.property("showing") and inactive_area("touch")
      and not part("action").isEnabled())
tell(sessionWanted=0, live=0, sourceWidth=0, sourceHeight=0, pictureHeight=0, videoLocked=0)
for mode in (3,4):
    place(mode)
    for link in (-3,-2,-1,0,1,2):
        tell(car=link,live=0); look("layout%d-link%d" % (mode,link))
        check("only allow recognised unit", part("action").isEnabled() == (link > 0))
    for err in (-1,-2,-3,-4):
        tell(live=err); look("layout%d-error%d" % (mode,err))
for mode in (3, 4):
    place(mode)
    for prior in (0, 1):
        tell(car=2, live=prior)
        tell(live=3, pictureHeight=0)
        commands.clear()
        seen = len(full)
        tap("action")
        frame = view.grabWindow()
        check("hidden action stays inert %s/%s" % (mode, prior), not commands and len(full) == seen)
        check("transparent at handoff %s/%s" % (mode, prior), frame.hasAlphaChannel() and
              all(frame.pixelColor(x, y).alpha() == 0 for x in range(20,750,19) for y in range(60,910,13)))
# Test both sides of the clock change in the real packaged QML. The clock property
# is set only after making the panel visible, which also re-reads local time.
lake = part("lake")
clock = root.findChild(QObject, "clock")
def image_ready(name, expected):
    for _ in range(100):
        if lake.property("sourceSize").width() > 0:
            break
        QTest.qWait(20)
    check(name + ": correct lake", lake.isVisible() and
          lake.property("source").fileName() == expected + ".png" and
          lake.property("sourceSize").width() == lake.property("sourceSize").height() == 748)
    check(name + ": clock active", clock.property("running"))

def hidden_art(name):
    check(name + ": background released", not lake.isVisible() and lake.property("source").isEmpty())
    check(name + ": clock stopped", not clock.property("running"))

def transparent(name):
    frame = view.grabWindow()
    rgba = frame.convertToFormat(QImage.Format_RGBA8888)
    check(name + ": all pixels transparent", frame.hasAlphaChannel() and
          not any(bytes(rgba.constBits())[3::4]))

def stamp(hour, minute, second=0, ms=0):
    return QDateTime(QDateTime.currentDateTime().date(), QTime(hour, minute, second, ms))

place(4)
tell(car=1, live=0, videoLocked=0)
commands.clear()
for h, m, art in ((0,0,"sunset"), (5,59,"sunset"), (6,0,"sunrise"), (15,59,"sunrise"),
                  (16,0,"sunset"), (23,59,"sunset")):
    tell(localTime=stamp(h, m, 21, 500))
    image_ready("local time %02d:%02d" % (h,m), art)
    check("tick aligns with next minute %02d:%02d" % (h,m), clock.property("interval") == 38500)
did("clock alone never requests projection")

# Verify a real timer tick refreshes the sample without a page change.
before = QDateTime.currentDateTime()
tell(localTime=stamp(5, 59, 59, 800).addDays(-1))
for _ in range(100):
    if root.property("localTime") >= before:
        break
    QTest.qWait(10)
check("clock tick re-samples local time", before <= root.property("localTime") <= QDateTime.currentDateTime())

for prefix, expected, first, last in (("sun", "sunrise", stamp(6,0), stamp(15,59)),
                                      ("dusk", "sunset", stamp(16,0), stamp(5,59))):
    place(3)
    tell(car=1, live=0, sessionWanted=0, sourceWidth=0, sourceHeight=0, pictureHeight=0, size=0, videoLocked=0, localTime=first)
    image_ready(prefix + "-home", expected)
    look(prefix + "-home")
    place(4)
    tell(localTime=last)
    image_ready(prefix + "-ready", expected)
    look(prefix + "-ready")
    commands.clear()
    tap("action")
    did(prefix + " start", (1,1), (2,1))
    tell(sessionWanted=1, size=2)
    look(prefix + "-waiting")
    tap("action")
    did(prefix + " cancel", (2,0))
    tell(car=2, live=-4, sessionWanted=0)
    check(prefix + " transient retry", part("action").isEnabled() and part("action").property("label") == "重试")
    look(prefix + "-retry")
    tap("action")
    did(prefix + " retry", (1,1), (2,1))
    tell(videoLocked=1)
    look(prefix + "-locked")
    check(prefix + " terminal locked", not part("action").isEnabled() and "退出" in root.property("detail"))
    tap("action")
    did(prefix + " terminal ignores taps")
    tell(videoLocked=0, sessionWanted=1, live=2, sourceWidth=748, sourceHeight=856, pictureHeight=856, size=2)
    hidden_art(prefix + " projecting")
    check(prefix + " clear projection", part("again") is None and not part("action").isEnabled())
    tell(live=3, localTime=last.addDays(-1))
    hidden_art(prefix + " priority")
    transparent(prefix + " priority")
    before = QDateTime.currentDateTime()
    tell(live=0, sessionWanted=0, pictureHeight=0, sourceWidth=0, sourceHeight=0)
    check(prefix + " clock re-read on return", before <= root.property("localTime") <= QDateTime.currentDateTime())
    tell(localTime=last.addSecs(60))
    image_ready(prefix + " across priority boundary", "sunset" if prefix == "sun" else "sunrise")
    did(prefix + " priority return never requests projection")

# A held finger must not turn into a new action after the OEM UI takes ownership.
for mode in (3, 4):
    place(mode)
    tell(car=2, live=0)
    action = part("action")
    point = action.mapToScene(QPoint(30, 30)).toPoint()
    commands.clear(); full.clear()
    QTest.mousePress(view, Qt.LeftButton, Qt.NoModifier, point)
    tell(live=3)
    transparent("press interrupted " + str(mode))
    tell(live=0)
    QTest.mouseRelease(view, Qt.LeftButton, Qt.NoModifier, point)
    check("interrupted press discarded " + str(mode), not commands and not full, (commands, full))

for mode in (2, 0):
    place(mode)
    hidden_art("layout " + str(mode))
    transparent("layout " + str(mode))

with open(os.path.join(PKG, "ManifestFile.ini"), "rb") as f:
    raw = f.read()
check("manifest UTF-16LE BOM", raw.startswith(codecs.BOM_UTF16_LE))
manifest = raw.removeprefix(codecs.BOM_UTF16_LE).decode("utf-16-le")
check("manifest CRLF only", manifest.endswith("\r\n") and not re.search(r"(?<!\r)\n|\r(?!\n)", manifest))
settings = configparser.ConfigParser(interpolation=None)
settings.read_string(manifest)
check("manifest v0.2.19", settings["Framework"]["BuildVersion"] == '"v0.2.19"')
check("manifest Release", settings["Framework"]["AppStatus"] == '"Release"')
for field, expected in (("ApplicationCategory", 3), ("AudioOutputPriority", 1), ("ApplicationVersion", 21)):
    check("packaged %s = %d" % (field, expected), re.search(r"(?m)^%s\s*=\s*%d\s*$" % (field, expected), manifest))
with open(os.path.join(PKG, "Lysview.exe"), "rb") as f:
    executable = f.read().lower()
for name in ("requestActivate@", "waveInOpen", "waveOutOpen", "RequestAudioInput",
             "RequestAudioOutput", "RequestSetMuteStatus", "SetVolume", "ReleaseAudio"):
    check("no symbol " + name, all(name.lower().encode(enc) not in executable for enc in ("ascii", "utf-16-le")))
check("only pure QML", set(os.listdir(os.path.join(PKG, "qml"))) ==
      {"main.qml","Theme.js","Key.qml","sunrise.png","sunset.png"})
for key, icon, side in (("IconPath", "app_pane", 84), ("IconPathOTA", "icon", 84),
                        ("IconPathMinimized", "mini", 80), ("AppIcon", "tile_icon", 176)):
    pic = QImage(os.path.join(PKG, icon + ".png"))
    check(icon + " manifest", re.search(r'(?m)^' + key + r'\s*=\s*"' + icon + r'\.png"\s*$', manifest))
    check(icon + " dimensions and alpha", pic.width() == pic.height() == side and
          pic.pixelColor(0,0).alpha() == 0 and pic.pixelColor(side//2, side//2).alpha() == 255)
check("one application", [x for x in os.listdir(PKG) if x.lower().endswith(".exe")] == ["Lysview.exe"] and not os.path.exists(os.path.join(PKG, "ca.pem")))
check("no warnings", not warnings, warnings)
sys.exit(1 if failed else 0)
