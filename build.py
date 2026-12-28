#!/usr/bin/env python3
# Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/build.py
# Lysview Pure, modified 2026-12-28: Build the CarPlay-only app and size Tahoe artwork. Drop web and USB packaging.
# See SOURCES.md and NOTICE.txt for authors and licenses.
"""Lysview - builds the car app.

  python build.py            build/pkg: the app folder as it sits on the unit
Needs `pip install ziglang pillow`."""
import glob
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "ihu"))
import manifest  # noqa: E402
import toolchain  # noqa: E402

SDK = os.path.join(HERE, "ihu", "openihu")
OUT = os.path.join(HERE, "build")
PKG = os.path.join(OUT, "pkg")
CONF = manifest.read_conf(os.path.join(HERE, "app.conf"))


def compile_all(cc, flags, sources, objdir):
    """compiles all of them, several at a time; returns the objects"""
    def one(src):
        obj = os.path.join(objdir, os.path.splitext(os.path.basename(src))[0] + ".o")
        r = subprocess.run(cc + flags + ["-c", "-o", obj, src], capture_output=True, text=True)
        return obj, r.returncode, r.stderr.strip()
    with ThreadPoolExecutor(os.cpu_count() or 4) as pool:
        done = list(pool.map(one, sources))
    for _, _, said in done:
        if said: print(said)
    if any(bad for _, bad, _ in done):
        sys.exit("FAILED")
    return [obj for obj, _, _ in done]


def program():
    """CarPlay-only view"""
    tc = toolchain.Ihu(SDK, OUT)
    view = os.path.join(HERE, "view")
    tc.imports("coredll", [os.path.join(SDK, "spec", "coredll.spec"), os.path.join(view, "coredll_more.spec")])
    flags = tc.cflags + ["-Wall", "-Wextra", "-Wframe-larger-than=3900", "-I" + os.path.join(HERE, "ihu", "libc"), "-ffile-prefix-map=%s=." % HERE, '-DAPP_VERSION="%s"' % CONF["VersionName"]]
    tc.cxx_imports("qt", os.path.join(view, "qt.imports"))
    objdir = os.path.join(OUT, "view")
    shutil.rmtree(objdir, ignore_errors=True)
    os.makedirs(objdir)
    c = compile_all(tc.cc, flags, sorted(glob.glob(view + "/*.c")), objdir)
    cxx = compile_all(tc.cxx, flags + tc.cxxflags, sorted(glob.glob(view + "/*.cpp")), objdir)
    return tc.link(CONF["ViewProcess"], c + cxx, ["coredll", "qt"])


def artwork():
    """Package the approved, unmodified Tahoe PNGs at the sizes used by Sensus."""
    assets = os.path.join(HERE, "assets")
    with Image.open(os.path.join(assets, "A1-mist.png")) as lamp:
        for name, side, share in (("app_pane", 84, 0.68), ("icon", 84, 0.68),
                                  ("mini", 80, 0.8), ("tile_icon", 176, 0.8)):
            # Same transparent margins and corner profile as the original HMI icons.
            inner = round(side * share)
            edge = Image.new("L", (inner * 4, inner * 4))
            ImageDraw.Draw(edge).rounded_rectangle((0, 0, edge.width-1, edge.height-1),
                                                   edge.width * 30 / 128, fill=255)
            icon = Image.new("RGBA", (side, side))
            inset = (side - inner) // 2
            size = (inner, inner)
            tile = lamp.resize(size, Image.Resampling.LANCZOS)
            tile.putalpha(edge.resize(size, Image.Resampling.LANCZOS))
            icon.paste(tile, (inset, inset))
            icon.save(os.path.join(PKG, name + ".png"))
    # Keep both original compositions and cap decoded size at the native display width.
    for moment in ("sunrise", "sunset"):
        with Image.open(os.path.join(assets, "B1-" + moment + ".png")) as lake:
            lake.resize((748, 748), Image.Resampling.LANCZOS).save(
                os.path.join(PKG, "qml", moment + ".png"))


def package():
    exe = program()
    shutil.rmtree(PKG, ignore_errors=True)
    os.makedirs(os.path.join(PKG, "qml"))
    for name in ("main.qml", "Key.qml", "Theme.js"):
        shutil.copy(os.path.join(HERE, "qml", name), os.path.join(PKG, "qml"))
    artwork()
    shutil.copy(exe, PKG)
    os.makedirs(os.path.join(PKG, "licenses"))
    shutil.copy(os.path.join(HERE, "LICENSE"), os.path.join(PKG, "licenses", "GPL-2.0.txt"))
    shutil.copy(os.path.join(HERE, "ihu", "openihu", "LICENSE"), os.path.join(PKG, "licenses", "openihu.txt"))
    shutil.copy(os.path.join(HERE, "NOTICE.txt"), os.path.join(PKG, "licenses"))
    manifest.write_manifest(CONF, os.path.join(PKG, "ManifestFile.ini"))
    print("package folder %s (%d kB)" % (PKG, sum(os.path.getsize(f) for f in glob.glob(PKG + "/**/*.*", recursive=True)) // 1024))


if __name__ == "__main__":
    if len(sys.argv)!=1: sys.exit(__doc__)
    package()
