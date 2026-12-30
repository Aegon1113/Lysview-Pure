"""Run the ARM application against simulated first-attachment UI sequences.

python -B tests/check_first_attach.py --out build/first-attach
python -B tests/check_first_attach.py --pkg PATH_TO_PREVIOUS_PKG --observe --out build/baseline

"phone" starts with a latched 748x480 connection and follows the actual replug
prompt. "app" starts without a phone. A grant is never inferred from a poll.
Observation mode reports differences and does not certify a build.
"""
import argparse
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from types import ModuleType

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "test_unit.py"
FULL = (10, 56, 748, 856, 10, 56, 4)
SCENARIOS = (
    "other", "media-at-open", "media-while-waiting", "media-during-attach",
    "initial-intermediate", "initial-immediate", "tile-grant", "tile-denied",
    "tile-expired", "tile-unpaired", "tile-poll", "tile-cancel",
    "yield-media", "call-to-media", "cancel-current",
)
CASES = tuple(f"{order}-{event}" for order in ("phone", "app") for event in SCENARIOS)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def simulate(s, result):
    case = result["case"]
    order, event = case.split("-", 1)
    c = s.Car
    starts = lambda: c.says.count(3)
    requests = lambda: len(s.fullscreen_requests)
    drawn = lambda: s.drawn.get("n", 0)
    shown = lambda: s.now_is("layoutState", "live", "sessionWanted", "sourceWidth",
                             "sourceHeight", "pictureHeight") == (4, 2, 1, 748, 856, 856)
    def mark(name):
        event_info = {k: s.props.get(k) for k in (
            "layoutState", "autoWaiting", "sessionWanted", "car", "live", "size",
            "sourceWidth", "sourceHeight", "pictureHeight", "refreshState", "videoLocked")}
        event_info.update(stage=name, time_ms=round(s.now, 2), phone=c.phone(),
                          signal=c.size, stream=c.stream, starts=starts(), requests=requests(),
                          draws=drawn(), viewport=s.drawn.get("at"), touches=list(c.touches))
        result["events"].append(event_info)

    def expect(name, condition):
        if name in result["checks"]:
            raise RuntimeError("Duplicate check: " + name)
        result["checks"][name] = bool(condition)
        if not condition:
            result["failed"].append(name)

    def on_start():
        if not event.startswith("initial-"):
            s.layout = FULL
        if event == "media-at-open":
            c.menu(2)
            s.advance(110)
        if order == "phone":
            c.connect()
            s.advance(380)
            expect("initial 480 latch", c.phone() and c.size == (748, 480))

    s.start(on_start, resume=False)
    mark("launched")
    if event.startswith("initial-"):
        expect("one initial full request", requests() == 1)
        if event == "initial-intermediate":
            s.place(3)
            s.advance(110)
            mark("intermediate tile")
        expect("ungranted launch idle", not starts() and not drawn() and not c.touches)
        s.place(4)
        s.advance(400)
        mark("initial paired grant")
    if order == "phone":
        # Allow one same-wire refresh, but never accept a 480px presentation.
        s.until(lambda: s.now_is("sourceHeight", "live", "sessionWanted") == (480, 0, 1)
                and not c.stream and starts(), 16500)
        s.advance(350)
        mark("replug prompt")
        expect("prompt retained", s.now_is("sourceWidth", "sourceHeight", "live", "sessionWanted")
               == (748, 480, 0, 1) and not c.stream)
        expect("no paint or input on 480", not drawn() and not c.touches and not s.Decoder.opens)
        c.unplug()
        s.advance(650)
    else:
        s.advance(400)
    mark("unattached")
    expect("first attachment prepared", s.now_is("car", "size", "sessionWanted", "live")
           == (1, 2, 1, 0) and not c.phone() and not drawn())
    before, prior_requests = starts(), requests()
    tile = event.startswith("tile-")
    if event == "media-while-waiting":
        c.menu(2)
        s.advance(390)
        mark("media while waiting")
        expect("waiting is visible", s.now_is("live", "sessionWanted") == (0, 1))
    if tile:
        s.place(3)
        s.advance(500)
        mark("tile while unattached")
        expect("idle tile does not request", requests() == prior_requests and starts() == before)
    c.connect()
    if event == "media-during-attach":
        s.advance(120)
        c.menu(2)
    s.advance(400)
    mark("physical attach")
    expect("native negotiation", c.phone() and c.size == (748, 856))

    if tile:
        s.until(lambda: requests() > prior_requests, 2200)
        s.advance(80)
        mark("await full grant")
        expect("one return request", requests() == prior_requests + 1)
        expect("no acquisition before grant", starts() == before and not drawn() and not c.touches)
        if event == "tile-grant":
            s.place(4)
        elif event == "tile-denied":
            s.place(3)
        elif event == "tile-expired":
            s.advance(3400)
            s.place(4)
        elif event == "tile-cancel":
            s.press(2, 0)
            s.advance(120)
            s.place(4)
        elif event == "tile-unpaired":
            s.layout = FULL
            s.emit("notifyDidSetWidgetState()")
        elif event == "tile-poll":
            s.layout = FULL
        mark("HMI response")

    if tile and event != "tile-grant":
        s.advance(6100)
        mark("no paired permission")
        expect("no repeated full request", requests() == prior_requests + 1)
        expect("no consent no projection", starts() == before and not drawn() and
               not s.props.get("pictureHeight") and not s.Decoder.opens and not c.touches)
    else:
        s.until(shown, 8000)
        s.advance(250)
        mark("first picture")
        expect("one fresh stream", starts() == before + 1 and c.stream)
        expect("only requested layouts", requests() == prior_requests + int(tile))
        expect("native presentation", shown() and s.drawn.get("at") == s.place_of(*FULL[:4]))
        expect("corner interaction", shown() and s.tap(757, 911))
        expect("zero copy", s.Decoder.imports and not s.Decoder.uploads and not s.Decoder.row_copies)
        mark("corner")
        if event in ("yield-media", "call-to-media", "cancel-current"):
            n = starts()
            c.touches.clear()
            if event == "cancel-current":
                s.press(2, 0)
                s.advance(550)
                s.place(4)
            else:
                if event == "call-to-media":
                    c.menu(1)
                    s.advance(1700)
                    mark("call")
                    expect("call has priority", s.now_is("live", "pictureHeight") == (3, 0))
                c.menu(2)
            s.advance(5300)
            if s.Decoder.opens:
                s.tap(757, 911)
            mark("user or OEM priority")
            expect("no automatic retake", starts() == n and requests() == prior_requests and
                   not c.touches and not s.props.get("pictureHeight"))
            if event != "cancel-current":
                expect("media has priority", s.props.get("live") == 3)
                c.menu(6)
                s.until(shown, 7000)
                mark("media released")
                expect("single handback", shown() and starts() == n + 1 and s.tap(757, 911))
            else:
                expect("cancel held", not s.props.get("sessionWanted"))

    c.unplug()
    s.advance(900)
    s.place(2)
    s.advance(1200)
    s.timers.clear()
    s.threads.append(s.gui)
    s.gui.wake, s.gui.then = s.now, lambda: 0
    expect("exit", s.until(lambda: s.gui not in s.threads, 11000))
    d = s.Decoder
    expect("drained", d.received == d.released and d.freed == d.opens and
           not d.stale_draws and not d.repeated)
    expect("no direct audio or focus calls", not s.audio_calls and not s.focus_requests)
    expect("fixture", not s.fails)


def once(args):
    case = args.case[0]
    exe = args.pkg / "Lysview.exe"
    result = dict(case=case, exe=sha(exe), checks={}, failed=[], events=[])
    os.environ.update(PURE_PKG=str(args.pkg), PURE_OMX_CAPACITY="1")
    sys.path.insert(0, str(HERE))
    sys.argv = [str(FIXTURE), "direct_rgba"]
    src, sep, _ = FIXTURE.read_text().partition('print("----", STORY)')
    unit = 'UNIT = os.path.join(ROOT, "build", "test", STORY)'
    assert sep and src.count(unit) == 1
    with tempfile.TemporaryDirectory(dir=args.out) as work:
        src = src.replace(unit, "UNIT = " + repr(str(Path(work) / "emulated")))
        if "-initial-" in case:
            # Return control to the fixture before the first 3 s grant expires.
            token = "    advance(3500)\n\n\npress ="
            assert src.count(token) == 1
            src = src.replace(token, "    advance(400)\n\n\npress =")
        s = ModuleType("first_attach_fixture")
        s.__file__ = str(FIXTURE)
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(src, str(FIXTURE), "exec"), vars(s))
            simulate(s, result)
        assert result["exe"] == hashlib.sha256(s.exe).hexdigest() == sha(exe)
        (args.out / (case + ".log")).write_text(s.the_log())
        (args.out / (case + ".json")).write_text(json.dumps(result, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pkg", type=Path, default=HERE.parent / "build/pkg")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--observe", action="store_true")
    parser.add_argument("--case", choices=CASES, action="append")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without -O")
    args.pkg = args.pkg.resolve()
    if args.out is None:
        build = HERE.parent / "build"
        build.mkdir(exist_ok=True)
        args.out = Path(tempfile.mkdtemp(prefix="first-attach-", dir=build))
    args.out = args.out.resolve()
    if args.out == args.pkg or args.pkg in args.out.parents:
        parser.error("Select a results directory outside the application package")
    args.out.mkdir(parents=True, exist_ok=True)
    if args.worker:
        once(args)
        return
    cases = list(dict.fromkeys(args.case or CASES))
    exe = args.pkg / "Lysview.exe"
    digest = sha(exe)

    def run(case):
        subprocess.run([sys.executable, "-B", __file__, "--worker", "--pkg", str(args.pkg),
                        "--out", str(args.out), "--case", case], check=True)
        row = json.loads((args.out / (case + ".json")).read_text())
        assert row["exe"] == digest and row["case"] == case
        return case, row["failed"]

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        checks = dict(pool.map(run, cases))
    assert sha(exe) == digest
    differences = {c: v for c, v in checks.items() if v}
    summary = dict(exe=digest, fixture=sha(FIXTURE), script=sha(Path(__file__)),
                   observed=args.observe, cases=len(cases), differences=differences,
                   matches=len(cases) - len(differences), checks=checks)
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    for case, misses in differences.items():
        print(case, ", ".join(misses))
    print("OBSERVATION" if args.observe else "FAIL" if differences else "PASS",
          summary["matches"], "/", len(cases), digest)
    if not args.observe and differences:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
