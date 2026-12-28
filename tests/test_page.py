#!/usr/bin/env python3
# Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/tests/test_page.py
# Lysview Pure, modified 2026-12-28: Check layouts, clock boundaries, handoff, input and packaged icons.
# See SOURCES.md and NOTICE.txt for authors and licenses.
"""Drives the packaged page on a PC the way view/shell.cpp does on the unit.

  python build.py && python tests/test_page.py [folder for screenshots]

Needs PySide6. A PC has Qt 6, the unit Qt 5.1. test_unit.py runs the program itself."""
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

place(3); tell(car=1); look("home"); commands.clear()
tap("action"); check("full screen requested", full == [1])
place(4); look("ready"); did("opening has no side effects")
tap("action"); did("opt in", (1,1), (2,1))
look("waiting"); tap("action"); did("cancel while waiting", (2,0))
tell(car=2, size=1); look("connected"); tap("action"); did("play", (1,1),(2,1))
tell(live=1); look("requesting"); tap("action"); did("cancel request", (2,0))
tell(live=2, pictureHeight=480); look("small"); check("reconnect tip", part("again").isVisible())
tell(size=2, pictureHeight=856); look("playing"); check("no controls over picture", not part("action").isVisible())
tap("touch"); did("touch", (3,1))
tell(live=3, pictureHeight=0); look("reverse"); check("transparent, no input", not part("box").isVisible() and not part("touch").isEnabled())
frame = view.grabWindow()
check("camera handoff clears application pixels", frame.hasAlphaChannel() and all(frame.pixelColor(x,y).alpha() == 0 for x in range(20,750,19) for y in range(60,910,13)))
tap("touch"); did("no touch on reverse")
tell(live=2,pictureHeight=856); tap("touch"); did("resumes", (3,1))
place(3); did("home stops projection", (2,0))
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
    tell(car=1, live=0, videoLocked=0, localTime=first)
    image_ready(prefix + "-home", expected)
    look(prefix + "-home")
    place(4)
    tell(localTime=last)
    image_ready(prefix + "-ready", expected)
    look(prefix + "-ready")
    commands.clear()
    tap("action")
    did(prefix + " start", (1,1), (2,1))
    look(prefix + "-waiting")
    tap("action")
    did(prefix + " cancel", (2,0))
    tell(car=2, live=-4)
    check(prefix + " transient retry", part("action").isEnabled() and part("action").property("label") == "重试")
    look(prefix + "-retry")
    tap("action")
    did(prefix + " retry", (1,1), (2,1))
    tell(videoLocked=1)
    look(prefix + "-locked")
    check(prefix + " terminal locked", not part("action").isEnabled() and "退出" in root.property("detail"))
    tap("action")
    did(prefix + " terminal ignores taps")
    tell(videoLocked=0, live=2, pictureHeight=856, size=2)
    hidden_art(prefix + " projecting")
    check(prefix + " clear projection", not part("again").isVisible() and not part("action").isEnabled())
    tell(live=3, localTime=last.addDays(-1))
    hidden_art(prefix + " priority")
    transparent(prefix + " priority")
    before = QDateTime.currentDateTime()
    tell(live=0)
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

with open(os.path.join(PKG, "ManifestFile.ini"), encoding="utf-16") as f:
    manifest = f.read()
for field, expected in (("ApplicationCategory", 3), ("AudioOutputPriority", 1), ("ApplicationVersion", 7)):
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
