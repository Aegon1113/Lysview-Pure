#!/usr/bin/env python3
# Upstream: https://github.com/Lystic317/lysviewv2.0/blob/3d4481ffd7759bb0c4a5098dffde387fb5875c3f/tests/test_unit.py
# Emulation fixtures via aaayd/SensusAuto, tests/emulate.py (GPL v2).
# Lysview Pure, modified 2026-12-28: Model decoder isolation, delayed callbacks and finite driver capacity.
# Lysview Pure, modified 2026-12-29: Opt-in per-header Idle callbacks and timed FreeBuffer returns.
# See SOURCES.md and NOTICE.txt for authors and licenses.
"""Runs Lysview.exe, the very file for the unit, in an ARM emulator.

  python build.py && python tests/test_unit.py [story] [-v]        needs: pip install "unicorn>=2"

Windows CE, Qt, OpenGL ES and the decoder are stand-ins, from SensusAuto's tests/emulate.py (GPL 2.0). The unit's CarPlay program, its menu,
its player and the iPhone are stand-ins too, made after what the programs of an IHU 3.2 do. So this shows that the program does what it
should with them, not that the unit behaves like them. Time is made up."""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

STORIES = ["tile_preview", "direct_rgba", "direct_bgra", "direct_mismatch", "direct_failure", "direct_small_pool", "direct_stall", "direct_extra_pool", "tile_cancel", "tile_call", "show", "small", "menu", "jam", "silent", "nothing", "gone", "stale", "other", "closed", "refused", "back", "busy", "leave", "own", "faster", "clock", "swipes", "broken", "early", "again", "partial", "dirty", "closebusy", "camera_loop", "cancel", "paused_start", "cold", "camera_during_request","calls_and_camera", "loan_before_status", "native_media", "touch_takeover", "delayed_hmi", "short_interruption", "startup_priority", "unchanged_display","sticky_camera","prompt_overlay","explicit_media","loan_on_start", "missing_ui"]
STORIES += ["reverse_tile", "reverse_denied", "reverse_cancel", "reverse_reentry",
            "call_to_tile", "stream_glitch", "connect_moving", "connect_unplug", "full_gestures", "tile_tall", "camera_hidden", "camera_home",
            "camera_then_call", "unconfirmed_camera", "moving_camera", "fullscreen_grant", "reverse_unplug", "manual_return", "stale_press", "reverse_sweep"]
STORIES += ["prepare_native", "width_mismatch", "aligned_only", "short_then_native",
            "native_then_short", "short_twice", "native_edges", "shifted_grant", "late_opt_in", "crop_origin", "short_idle", "cold_no_grant"]
STORIES += ["prepare_tile","prepare_denied","prepare_camera","prepare_late_phone","prepare_cancel"]
STORIES += ["icon_ready","icon_ignored","icon_reopen"]
from test_stress import STRESS, FAULTS
if len(sys.argv) < 2 or sys.argv[1] not in STORIES + STRESS + FAULTS:
    with ThreadPoolExecutor(min(len(STORIES), os.cpu_count() or 1)) as pool:       # each story is a program of its own
        done = list(pool.map(lambda s: subprocess.run([sys.executable, __file__, s] + sys.argv[1:], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT), STORIES))
    print("".join(d.stdout for d in done), end="")
    sys.exit("FAILED" if any(d.returncode for d in done) else 0)

from unicorn import Uc, UcError, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB  # noqa: E402
from unicorn.arm_const import *  # noqa: E402, F403

STORY, VERBOSE = sys.argv[1], "-v" in sys.argv
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.environ.get("PURE_PKG", os.path.join(ROOT, "build", "pkg"))
UNIT = os.path.join(ROOT, "build", "test", STORY)
HOME = "\\HDD3\\Qt\\0x000000EB\\"
EXE = "Lysview.exe"
STUBS, HEAP, HEAP_SIZE, STACKS, STACK, BACK, SHARED = 0x70000000, 0x20000000, 0x08000000, 0x60000000, 0x100000, 0x700FFF00, 0x58000000
R = [UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3]
NEVER = float("inf")


def real(path): return os.path.join(UNIT, *[p for p in path.split("\\") if p])


def put(path, data=b""):
    os.makedirs(os.path.dirname(real(path)), exist_ok=True)
    open(real(path), "wb").write(data)


shutil.rmtree(UNIT, ignore_errors=True)
shutil.copytree(PKG, real(HOME + "app"))

# ---- the processor and its memory ----
uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A15)
uc.reg_write(UC_ARM_REG_C1_C0_2, uc.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))
uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
u32 = lambda a: struct.unpack("<I", uc.mem_read(a, 4))[0]
i32 = lambda a: struct.unpack("<i", uc.mem_read(a, 4))[0]
s32 = lambda v: v - (1 << 32) if v >> 31 else v
w32 = lambda a, *v: uc.mem_write(a, struct.pack("<%dI" % len(v), *[x & 0xFFFFFFFF for x in v]))
wput = lambda a, t: uc.mem_write(a, t.encode("utf-16le") + b"\0\0")
for at, n in ((HEAP, HEAP_SIZE), (STUBS, 0x100000), (STACKS, 32 * STACK), (SHARED, 0x100000)): uc.mem_map(at, n)
heap_at, sizes, spare = HEAP, {}, {}


def cstr(a):
    b = b""
    while b"\0" not in b: b += bytes(uc.mem_read(a + len(b), 16))
    return b[:b.index(b"\0")].decode("latin-1")


def wstr(a, n=None):
    out = ""
    while n is None or len(out) < n:
        c = struct.unpack("<H", uc.mem_read(a + 2 * len(out), 2))[0]
        if n is None and not c: break
        out += chr(c)
    return out


def alloc(n):
    global heap_at
    n = max(8, (n + 7) & ~7)
    if spare.get(n): a = spare[n].pop(); uc.mem_write(a, b"\0" * n)
    else:
        a, heap_at = heap_at, heap_at + n + 16
        assert heap_at < HEAP + HEAP_SIZE, "out of memory"
        uc.mem_write(a + n, b"\xA5" * 16)                # a fence behind each block
    sizes[a] = n
    return a


# ---- the program ----
exe = open(os.path.join(PKG, EXE), "rb").read()
pe = struct.unpack_from("<I", exe, 0x3C)[0]
opt = pe + 24
entry, base = struct.unpack_from("<I", exe, opt + 16)[0], struct.unpack_from("<I", exe, opt + 28)[0]
uc.mem_map(base, (struct.unpack_from("<I", exe, opt + 56)[0] + 0xFFF) & ~0xFFF)
for i in range(struct.unpack_from("<H", exe, pe + 6)[0]):
    vs, va, rs, ro = struct.unpack_from("<4I", exe, opt + struct.unpack_from("<H", exe, pe + 20)[0] + 40 * i + 8)
    uc.mem_write(base + va, exe[ro:ro + min(rs, vs)])
names, by_name = [], {}


def stub(name):
    if name not in by_name:
        by_name[name] = STUBS + 4 * len(names)
        uc.mem_write(by_name[name], b"\x70\x47\x00\xbf")      # bx lr
        names.append(name)
    return by_name[name] | 1


o = base + struct.unpack_from("<I", exe, opt + 104)[0]
while u32(o + 12):
    ilt, iat, k = base + (u32(o) or u32(o + 16)), base + u32(o + 16), 0
    while u32(ilt + 4 * k):
        n = cstr(base + u32(ilt + 4 * k) + 2)
        w32(iat + 4 * k, alloc(32) if n.startswith("?staticMetaObject") else stub(n))
        k += 1
    o += 20

# ---- threads: one runs until it waits ----
now, stop, in_call, ended = 1000.0, None, 0, None
threads, current, stacks, born, pending = [], None, list(range(32)), [], []


class Thread:
    def __init__(self, fn, args, name):
        self.name, self.wake, self.on, self.then, self.waits_for = name, now, None, None, None
        self.place = stacks.pop(0)
        for r in R: uc.reg_write(r, 0)
        for r, a in zip(R, args): uc.reg_write(r, a & 0xFFFFFFFF)
        sp = STACKS + STACK * (self.place + 1) - 64
        for i, a in enumerate(args[4:]): w32(sp + 4 * i, a)
        uc.reg_write(UC_ARM_REG_SP, sp)
        uc.reg_write(UC_ARM_REG_LR, BACK | 1)
        uc.reg_write(UC_ARM_REG_PC, fn)
        self.ctx, self.pc = uc.context_save(), fn


def run(t, result=None):
    global current, stop
    current, stop = t, None
    uc.context_restore(t.ctx)
    if result is not None: uc.reg_write(R[0], result & 0xFFFFFFFF)
    try: uc.emu_start(t.pc, BACK)
    except UcError as e:
        print("CRASH in", t.name, e, "pc %x lr %x sp %x" % tuple(uc.reg_read(r) for r in (UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_SP)))
        raise
    if stop is None:
        if getattr(t, "idle_notice", None) is not None:
            # A command alone is not a state acknowledgement. The matching
            # callback must actually have run before a fault can be isolated.
            assert t.idle_notice == Decoder.idle_notice
            Decoder.idle_confirmed = True
        if getattr(t, "loaded_notice", None) is not None:
            assert t.loaded_notice == Decoder.loaded_notice and not any(Decoder.buffers.values())
            Decoder.loaded_notice = None
            Decoder.loaded_at.append(now)
        t.wake = NEVER
        if t in threads: threads.remove(t); stacks.append(t.place)
        return "ended"
    t.pc, t.ctx = uc.reg_read(UC_ARM_REG_LR), uc.context_save()
    if stop != "Wait": t.waits_for = None
    return stop


def pause(why, until_, on=None, then=None):
    global stop
    assert not in_call, "the first thread waits in " + why
    assert not held, "asleep with the unit's lock %s" % held
    stop = why
    current.wake, current.on, current.then = until_, on, then
    if why == "simulation: stalled release":
        assert until_ == NEVER and not on and not then
        Decoder.freeze("hung")
    uc.emu_stop()


def call(fn, *args):
    """a function of the program on the first thread, which waits in exec()"""
    global in_call, current
    before, current = current, gui
    uc.context_restore(gui.ctx)
    for r, v in zip(R, args): uc.reg_write(r, v & 0xFFFFFFFF)
    uc.reg_write(UC_ARM_REG_LR, BACK | 1)
    in_call = 1
    uc.emu_start(fn, BACK)
    in_call = 0; current = before
    return uc.reg_read(R[0])


# ---- the stand-ins ----
files, events, next_handle, locks, last_error, held, soon_done = {}, {}, 100, {}, 0, [], []
props, links, timers, drawn, updates, tiles = {}, {}, {}, {}, 0, []
layout = (0, 0, 0, 0, 0, 0, 0)
running, free_mb = ["nk.exe", "QtArbiter.exe", "DiPO.exe", EXE], 2000
MAY_WRITE = re.compile(r"\\HDD3\\Qt\\0x000000EB\\data", re.I)


class Decoder:
    comp, cb, state, ports, buffers, inputs, free_out, given, made, freed, delay, deaf, ready = 0, 0, 1, {}, {0: [], 1: []}, [], [], [], 0, 0, 0, False, 0
    use, open_ = "", 0
    cookie = received = released = opens = repeated = 0
    fail_alloc = stall = trouble = suppress = False
    gpu_valid = True
    stale_draws = 0
    render = None
    imported = bound_image = finished = imports = finishes = drops = uploads = row_copies = 0
    crop = order = None

    # No normal test can silently open a second live component. A fault
    # test explicitly selects a second component, no capacity, or a bogus
    # duplicate handle. The original failure test defaults to refusal.
    capacity = os.environ.get("PURE_OMX_CAPACITY", "1" if STORY == "release_failed" else "")
    assert capacity in ("", "1", "2", "alias")
    retained, _frozen = [], {}
    denied = aliases = replacements = late_callbacks = 0
    idle_notice = None
    idle_confirmed = False

    # Optional *driver behaviours*, enabled by the dedicated resource tests
    # only. Existing cases continue to receive no per-header Idle callbacks.
    # A returned header is still allocated. Count release only when the
    # corresponding FreeBuffer invocation has actually completed.
    idle_returns = "none"
    idle_batches = []
    strict_loaded = False
    loaded_notice = None
    loaded_delay_ms = 0
    loaded_at, freed_at = [], []
    free_delay_ms = delay_index = 0
    pending_free = None
    timed_frees = []

    @classmethod
    def return_idle(cls):
        assert cls.idle_returns in ("all", "minus-one")
        inp = [b for _, b in cls.inputs]
        out = cls.free_out[:]
        assert len(set(inp + out)) == len(inp + out)
        assert all(b in cls.buffers[0] for b in inp)
        assert all(b in cls.buffers[1] and u32(b+8) != cls.imported for b in out)
        if cls.idle_returns == "minus-one":
            assert out
            out.pop()  # deliberately omit one FillBufferDone
        cls.idle_batches.append((now, len(inp), len(out), len(cls.free_out)-len(out)))
        for b in inp:
            pending.append((u32(cls.cb+4), (cls.comp, cls.cookie, b)))
        for b in out:
            w32(b+0x10, 0)  # no picture payload for a returned empty slot
            w32(b+0x40, 0)
            pending.append((u32(cls.cb+8), (cls.comp, cls.cookie, b)))
        cls.inputs.clear()
        del cls.free_out[:len(out)]

    @classmethod
    def finish_free(cls, owner, port, b):
        assert cls.use and cls.comp == owner and cls.state == 1
        assert b in cls.buffers[port] and u32(b+8) != cls.imported
        cls.buffers[port].remove(b)
        recycle(u32(b+8)); recycle(b); cls.released += 1
        if cls.strict_loaded and not any(cls.buffers.values()):
            assert cls.loaded_notice and cls.loaded_notice[:2] == (owner, cls.cookie)
            notice = (u32(cls.cb), cls.loaded_notice)
            if cls.loaded_delay_ms:
                soon_done.append((now + cls.loaded_delay_ms, lambda: pending.append(notice)))
            else:
                pending.append(notice)
        return 0

    @classmethod
    def timed_return(cls, owner, port, b):
        start, worker = now, current
        cls.pending_free = (owner, port, b)
        before = cls.fingerprint([owner, b, u32(b+8)])
        def complete():
            assert worker in threads and cls.pending_free == (owner, port, b)
            assert cls.fingerprint(before) == before and now >= start + cls.free_delay_ms
            cls.pending_free = None
            cls.timed_frees.append((start, now, cls.released))
            return cls.finish_free(owner, port, b)
        return pause("simulation: slow release", now + cls.free_delay_ms, then=complete)

    @staticmethod
    def fingerprint(addresses):
        return {a: hashlib.sha256(uc.mem_read(a, sizes[a])).digest() for a in addresses}

    @classmethod
    def freeze(cls, reason):
        if not cls.capacity: return
        assert cls.use and cls.comp == arg(0) and cls.state == 1
        assert cls.idle_confirmed and cls.idle_notice[:2] == (cls.comp, cls.cookie)
        assert arg(2) in cls.buffers[arg(1)] and not cls.imported
        assert cls.comp not in cls._frozen
        headers = cls.buffers[0] + cls.buffers[1]
        addresses = [cls.comp] + headers + [u32(b+8) for b in headers]
        assert len(set(addresses)) == len(addresses)
        assert all(set(addresses).isdisjoint(t["memory"]) for t in cls._frozen.values())
        # Store the real mocked allocations, not just a counter. Do not free
        # them, wake a stalled thread, zero a buffer or claim completion.
        cls._frozen[cls.comp] = dict(memory=cls.fingerprint(addresses), buffers=cls.buffers,
                                     ports=cls.ports, inputs=cls.inputs, free_out=cls.free_out,
                                     worker=current if reason == "hung" else None)
        cls.retained.append(dict(handle=cls.comp, cookie=cls.cookie, cb=cls.cb, reason=reason,
                                 count=len(headers), at=now))
        cls.use = ""

    @classmethod
    def retained_count(cls):
        return sum(t["count"] for t in cls.retained)

    @classmethod
    def check_retained(cls):
        for r in cls.retained:
            old = cls._frozen[r["handle"]]
            assert cls.fingerprint(old["memory"]) == old["memory"], "retired allocation changed"
            worker = old["worker"]
            if worker:
                assert worker in threads and worker.wake == NEVER and not worker.on
            if cls.use:
                assert cls.comp != r["handle"] and cls.cookie != r["cookie"]
                assert cls.comp not in old["memory"]
                assert all(b not in old["memory"] and u32(b+8) not in old["memory"]
                           for b in cls.buffers[0] + cls.buffers[1])
        return True

    @classmethod
    def inject_late(cls):
        """Queue the retired instance's callbacks. Only ARM code may ignore them."""
        assert cls.use and cls.state == 3 and cls.retained
        r = cls.retained[0]
        h, cookie, cb = r["handle"], r["cookie"], r["cb"]
        b = cls._frozen[h]["buffers"]
        pending.extend([(u32(cb), (h, cookie, 0, 0, 1, 0)),
                        (u32(cb+4), (h, cookie, b[0][0])),
                        (u32(cb+8), (h, cookie, b[1][0]))])
        cls.late_callbacks += 3


def arg(i): return uc.reg_read(R[i]) if i < 4 else u32(uc.reg_read(UC_ARM_REG_SP) + 4 * (i - 4))


def handle(v):
    global next_handle
    next_handle += 4
    files[next_handle] = v
    return next_handle


def changes(path):
    assert ".." not in path.split("\\") and (path.lower()==(HOME+"data").lower() or path.lower().startswith((HOME+"data\\").lower())), "it writes to " + path
    return real(path)


def find_data(a, d, name):
    p = os.path.join(d, name)
    uc.mem_write(a, b"\0" * 560)
    w32(a, 0x10 if os.path.isdir(p) else 0x80); w32(a + 28, 0, os.stat(p).st_size)
    wput(a + 40, name)


def omx_state(d, new):
    previous = d.state
    d.state = new
    item = (u32(d.cb), (d.comp, d.cookie, 0, 0, new, 0))
    if previous == 3 and new == 2:
        d.idle_notice = item[1]
        d.idle_confirmed = False
        if d.idle_returns != "none": d.return_idle()
    if new == 1 and d.strict_loaded:
        assert previous == 2 and not d.loaded_notice and any(d.buffers.values())
        d.loaded_notice = item[1]
        return  # complete only after every allocated buffer has been freed
    if new == 2 and d.stall:
        soon_done.append((now + (2850 if STORY == "idle_timeout" else 1550), lambda: pending.append(item)))
    else:
        pending.append(item)

def recycle(address):
    assert all(address not in old["memory"] for old in Decoder._frozen.values())
    size = sizes.pop(address)
    assert bytes(uc.mem_read(address + size, 16)) == b"\xA5" * 16, "red zone overwritten before free"
    spare.setdefault(size, []).append(address)


focus_requests,fullscreen_requests,audio_calls=[],[],[]

def on_call(_uc, at, _size, _):
    global updates, last_error
    n = names[(at - STUBS) // 4]
    r = 0
    if n.startswith("?requestActivate@"): focus_requests.append(now)
    if n.startswith("?requestFullScreenView@"): fullscreen_requests.append(now)
    if any(k in n.lower() for k in ("wavein","waveout","requestaudio","releaseaudio","setmutestatus","audiovolume","audiopriority")): audio_calls.append(n)
    if n.startswith("omx."): dec = Decoder; assert dec.use and dec.comp == arg(0)
    elif n == "OMX_Deinit": assert not Decoder.use and not Decoder.retained
    if n == "EnterCriticalSection":
        o = locks.get(arg(0))
        assert o is None or o[0] is current, "%s waits for a lock that %s holds while it sleeps" % (current.name, o[0].name)
        locks[arg(0)] = (current, (o[1] if o else 0) + 1); return
    if n == "LeaveCriticalSection":
        o = locks[arg(0)]; assert o[0] is current
        locks[arg(0)] = (current, o[1] - 1) if o[1] > 1 else None; return
    if n == "GetTickCount": r = int(now)
    elif n == "LocalAlloc":
        if Decoder.fail_alloc and arg(1) == 748 * 856 * 3 // 2:
            Decoder.fail_alloc = False
            Decoder.trouble = True
        else: r = alloc(arg(1))
    elif n == "LocalFree": recycle(arg(0))
    elif n == "memcpy":
        if arg(2) == 748: Decoder.row_copies += 1
        uc.mem_write(arg(0), bytes(uc.mem_read(arg(1), arg(2))))
        if STORY == "hold_copy" and Decoder.stall and arg(2) == 748:
            Decoder.stall = False
            Decoder.trouble = True
            uc.reg_write(R[0], arg(0))
            return pause("copy in progress", now + 450)
        return
    elif n == "Sleep": return pause("Sleep", now + max(1, arg(0)))
    elif n == "CreateEventW": r = handle("event " + (wstr(arg(3)) if arg(3) else "")); events[r] = bool(arg(2))
    elif n == "CreateMutexW": r = handle("mutex " + (wstr(arg(2)) if arg(2) else ""))
    elif n == "ReleaseMutex": held.remove(files[arg(0)]); r = 1
    elif n == "EventModify":
        events[arg(0)] = arg(1) == 3; r = 1
        if files[arg(0)] == "event DIPOQUEUEEVENT": events[arg(0)] = False; Car.signal()
        if files[arg(0)] == "event UI_FUNCDB_SERVER_FUNCWAIT_07": Car.signalled = True
        if files[arg(0)] == "event EVHANDLER_EVNAME_7": Car.woken = True
    elif n == "WaitForSingleObject":
        e, ms = arg(0), arg(1)
        if files[e] == "mutex UI_FUNCDB_QUEUE_SYNC_FUNCTION_07" and Car.locked:
            def ours(): held.append(files[e]); return 0
            return pause("Wait", now + ms, lambda: not Car.locked, lambda: 258 if Car.locked else ours())
        if files[e][:5] == "mutex": held.append(files[e]); uc.reg_write(R[0], 0); return      # pause() sees to it that none is held in sleep

        def end():
            if events.get(e): events[e] = False; return 0
            return 258
        current.waits_for = files[e]
        return pause("Wait", NEVER if ms == 0xFFFFFFFF else now + ms, lambda: events.get(e), end)
    elif n in ("GetLocalTime", "GetSystemTime"): uc.mem_write(arg(0), struct.pack("<8H", 2026, 12, 6, 26, 12, 30, 15, 0))
    elif n == "GetLastError": r = last_error
    elif n == "SetLastError": last_error = arg(0)
    elif n == "GetDiskFreeSpaceExW": uc.mem_write(arg(1), struct.pack("<Q", free_mb << 20)); r = 1
    elif n == "GetModuleFileNameW": wput(arg(1), HOME + "app\\" + EXE); r = len(HOME) + 4 + len(EXE)
    elif n == "CreateFileMappingW": r = handle(wstr(arg(5))); last_error = 183 if files[r] in Car.shared else 0
    elif n == "MapViewOfFile": r = Car.shared[files[arg(0)]]
    elif n == "UnmapViewOfFile": assert arg(0) in Car.shared.values(); r = 1
    # files
    elif n == "CreateFileW":
        name, w, how = wstr(arg(0)), arg(1) & 0x40000000, arg(4)
        p = changes(name) if w else real(name)
        try:
            r = handle(open(p, "rb" if not w else "r+b" if how == 3 or how == 4 and os.path.exists(p) else "w+b"))
        except OSError: r, last_error = 0xFFFFFFFF, 2
    elif n == "ReadFile": d = files[arg(0)].read(arg(2)); uc.mem_write(arg(1), d); w32(arg(3), len(d)); r = 1
    elif n == "WriteFile": files[arg(0)].write(bytes(uc.mem_read(arg(1), arg(2)))); w32(arg(3), arg(2)); r = 1
    elif n == "SetFilePointer": files[arg(0)].seek(s32(arg(1)), arg(3)); r = files[arg(0)].tell()
    elif n == "GetFileSize":
        f = files[arg(0)]
        if f.writable(): f.flush()
        r = os.fstat(f.fileno()).st_size
    elif n == "FlushFileBuffers": files[arg(0)].flush(); r = 1
    elif n in ("CloseHandle", "CloseToolhelp32Snapshot", "FindClose"):
        f = files.pop(arg(0), None); r = 1
        if hasattr(f, "close"): f.close()
    elif n in ("DeleteFileW", "MoveFileW", "CreateDirectoryW"):
        p = changes(wstr(arg(0)))
        try: os.remove(p) if n[0] == "D" else os.mkdir(p) if n[0] == "C" else os.rename(p, changes(wstr(arg(1)))); r = 1
        except OSError: pass
    elif n == "GetFileAttributesW": p = real(wstr(arg(0))); r = 0xFFFFFFFF if not os.path.exists(p) else 0x10 if os.path.isdir(p) else 0x80
    elif n == "FindFirstFileW":
        d, _, pat = wstr(arg(0)).rpartition("\\")
        d = real(d); pat = pat.rstrip("*").lower()
        got = sorted(f for f in os.listdir(d) if f.lower().startswith(pat)) if os.path.isdir(d) else []
        if got: find_data(arg(1), d, got[0]); r = handle([d, got[1:]])
        else: r = 0xFFFFFFFF
    elif n == "FindNextFileW":
        d, rest = files[arg(0)]
        if rest: find_data(arg(1), d, rest.pop(0)); r = 1
    elif n == "wsprintfW":
        f, k, out, i = wstr(arg(1)), 2, "", 0
        while i < len(f):
            if f[i] != "%": out += f[i]; i += 1; continue
            j = i + 1
            while f[j] in "0123456789": j += 1
            out += wstr(arg(k)) if f[j] == "s" else ("%" + f[i + 1:j + 1]) % arg(k); k += 1; i = j + 1
        wput(arg(0), out); r = len(out)
    # programs and libraries
    elif n == "CreateThread":
        if STORY == "missing_thread" and sum(x == "thread" for x in files.values()) == 4:
            Decoder.trouble = True
        else:
            r = handle("thread"); born.append((arg(2), arg(3))); arg(5) and w32(arg(5), 0x500)
    elif n in ("CeSetThreadPriority", "AddVectoredExceptionHandler"): r = 1
    elif n == "LoadLibraryW":
        dll = wstr(arg(0))
        r = 0 if STORY == "missing_ui" and dll.lower() == "iviextension.dll" else handle(dll)
    elif n == "GetProcAddressW": r = stub(wstr(arg(1)))
    elif n == "??_FIPI_ExternalInterface@@QAAXXZ": uc.mem_write(arg(0), b"\1" * 0x600); Car.interface = arg(0)
    elif n == "?GetInstance@IPI_ExternalInterface@@KAPAV1@XZ": r = Car.interface
    elif n == "CreateToolhelp32Snapshot": r = handle([list(enumerate(running)), 0])
    elif n in ("Process32First", "Process32Next"):
        have, i = s = files[arg(0)]
        s[1] += 1
        if i < len(have): a = arg(1); assert u32(a) == 564, u32(a); r = 1; w32(a + 8, 0x100 + have[i][0]); wput(a + 36, have[i][1])
    # the unit's CarPlay program
    elif n == "OpenProcess": assert arg(2) == Car.ID; r = 0 if STORY == "closed" else handle("DiPO.exe"); last_error = 5
    elif n == "ReadProcessMemory":
        a, size = arg(1), arg(3)
        assert files[arg(0)] == "DiPO.exe"
        if Car.lives and Car.LOW <= a and a + size <= Car.HIGH: uc.mem_write(arg(2), bytes(Car.mem[a:a + size])); w32(arg(4), size); r = 1
    elif n == "WriteProcessMemory":
        a, size = arg(1), arg(3); assert files[arg(0)] == "DiPO.exe"
        assert a >= 0xC0000, "it writes into the code: %x" % a
        if STORY in ("partial", "dirty") and a == Car.TOLD + 0x10 and not Car.failed:
            Car.failed = True
        elif STORY == "dirty" and Car.failed and a == Car.TOLD + 0x18: pass
        elif Car.lives and STORY != "refused": Car.mem[a:a + size] = uc.mem_read(arg(2), size); Car.written.append((a, size)); w32(arg(4), size); r = 1
    elif n == "?NotifyTouchEvent@IPI_DiPO@@SA?AW4IPI_RESULT@@EPAKK@Z":
        assert Car.interface, "IPILib without its object: the program would end here"
        Car.name_finger(arg(0), u32(arg(1)), arg(2))
    # the decoder
    elif n == "OMX_FreeHandle":
        dec = Decoder
        assert dec.use and dec.comp == arg(0) and not any(dec.buffers.values())
        assert not dec.pending_free and not dec.loaded_notice
        dec.freed += 1; dec.freed_at.append(now); dec.use = ""; recycle(dec.comp)
    elif n == "OMX_GetHandle":
        assert cstr(arg(1)) == "OMX.RENESAS.VIDEO.DECODER.H264"
        dec = Decoder
        if dec.use and dec.capacity == "1" and dec.pending_free:
            # The original, time-limited FreeBuffer is still executing.
            # A failed acquisition must not clear that call or its handle.
            assert dec.state == 1 and dec.idle_confirmed and dec.comp == dec.pending_free[0]
            dec.denied += 1
            w32(arg(0), 0)
            return uc.reg_write(R[0], 0x80001000)
        assert not dec.use, "attempted to reopen over a live OMX instance"
        if dec.retained:
            assert dec.check_retained()
            if dec.capacity == "alias":
                dec.aliases += 1
                w32(arg(0), dec.retained[0]["handle"])
                return uc.reg_write(R[0], 0)
            if dec.capacity == "1" or len(dec.retained) >= 2:
                dec.denied += 1
                w32(arg(0), 0)
                return uc.reg_write(R[0], 0x80001000)
            assert dec.capacity == "2" and arg(2) and all(arg(2) != r["cookie"] for r in dec.retained)
            if not dec.replacements: dec.replacements = 1
        dec.use = "used"; dec.cookie = arg(2); dec.opens += 1
        dec.idle_notice, dec.idle_confirmed = None, False
        c = dec.comp = alloc(0x80); dec.cb = arg(3); dec.state = 1; dec.inputs = []; dec.free_out = []; dec.buffers = {0: [], 1: []}
        dec.ports = {0: [0x60, 0, 0, 0, 4, 2, 0x80000] + [0] * 17, 1: [0x60, 0, 1, 1, 6, 4, 1 << 20] + [0] * 17}
        if STORY in ("direct_small_pool", "direct_extra_pool"): dec.ports[1][5] = 5
        for off, f in ((0x14, "omx.command"), (0x18, "omx.get"), (0x1C, "omx.set"), (0x38, "omx.allocate"), (0x3C, "omx.free"), (0x40, "omx.empty"), (0x44, "omx.fill")): w32(c + off, stub(f))
        w32(arg(0), c)
    elif n == "omx.command": omx_state(dec, arg(2)) if arg(2) != 2 or dec.state == 3 else setattr(dec, "want_idle", True)
    elif n in ("omx.get", "omx.set"):
        what, a = arg(1), arg(2)
        if what == 0x01000004: w32(a + 8, 2, 0)
        elif what == 0x02000001:
            p = dec.ports[u32(a + 8)]
            if n == "omx.get": w32(a, *p)
            else:
                p[:] = struct.unpack("<24I", uc.mem_read(a, 96))
                if p[2]:
                    p[6] = p[14] * p[15] * 3 // 2
                    if STORY == "direct_small_pool" and p[4] > 6:
                        Decoder.trouble = True
                        r = 0x80001001
    elif n == "omx.allocate":
        if STORY.startswith("direct_") and arg(2) and heap_at % 16: alloc(8)
        b = alloc(0x4C); w32(b, 0x4C, 0, alloc(arg(4)), arg(4)); w32(arg(1), b); dec.buffers[arg(2)].append(b); dec.received += 1
        if sum(len(x) for x in dec.buffers.values()) == sum(p[4] for p in dec.ports.values()): omx_state(dec, 2)
    elif n == "omx.free":
        assert dec.state == 1
        b = arg(2)
        assert not dec.pending_free and b in dec.buffers[arg(1)] and u32(b + 8) != Decoder.imported
        if dec.free_delay_ms and dec.released == dec.delay_index and not dec.timed_frees:
            return dec.timed_return(arg(0), arg(1), b)
        if STORY == "release_failed" and not dec.trouble:
            dec.trouble = True
            r = 0x80001001
            dec.freeze("error")
        else:
            r = dec.finish_free(arg(0), arg(1), b)
    elif n == "omx.fill":
        assert u32(arg(1) + 8) != Decoder.imported
        if arg(1) not in dec.buffers[1] or arg(1) in dec.free_out:
            dec.repeated += 1
        else:
            dec.free_out.append(arg(1))
    elif n == "omx.empty": b = arg(1); assert dec.state == 3 and b in dec.buffers[0]; dec.inputs.append((bytes(uc.mem_read(u32(b + 8), u32(b + 0x10))), b)); assert u32(b + 0x40) == 0x10
    # Qt
    elif n == "?fromWCharArray@QString@@SA?AV1@PBGH@Z": t = wstr(arg(1), arg(2)); a = alloc(2 * len(t) + 2); wput(a, t); w32(arg(0), a); r = arg(0)
    elif n.startswith("?utf16@"): r = u32(arg(0))
    elif n.startswith("?fromLocalFile"): w32(arg(0), u32(arg(1))); r = arg(0)
    elif n.startswith("?setSource"): props["source"] = wstr(u32(arg(1)))
    elif n == "??0QVariant@@QAA@H@Z": w32(arg(0), arg(1)); r = arg(0)
    elif n == "??0QVariant@@QAA@ABVQString@@@Z": w32(arg(0), u32(arg(1))); r = arg(0)
    elif n.startswith("?setProperty"): props[cstr(arg(1))] = i32(arg(2)); r = 1
    elif n.startswith("?rootObject"): r = 0x7000F000
    elif n.startswith("?connect@"): links[cstr(arg(2))[1:]] = (arg(3), cstr(arg(4))[1:], arg(5)); w32(arg(0), 1); r = arg(0)
    elif n.startswith("?startTimer"): timers[len(timers) + 1] = [arg(1), now + arg(1), arg(0)]; r = len(timers)
    elif n.startswith("?killTimer"): timers[arg(1)][1] = NEVER
    elif n.startswith("?timerId"): r = u32(arg(0))
    elif n.startswith("?update@"): updates += 1
    elif n.startswith("?exec@"): return pause("exec", NEVER)
    elif n == "?getWidgetAttribute@QIVIBuiltInSystemUI@@QBA?AUSystemUI_LayoutInfo@@XZ": w32(arg(1), *layout); r = arg(1)
    elif n.startswith("?requestGetStartUp"): w32(arg(1), int(resume_session), 0, 0, 0); r = arg(1)
    elif n.startswith("?registerApp"): tiles.append(wstr(u32(arg(1))))
    elif n.startswith("??0"): r = arg(0)
    # EGL imports only exist in dedicated direct-render scenarios.
    elif n == "eglGetProcAddress" and STORY.startswith("direct_"): r = stub(cstr(arg(0)))
    elif n == "eglGetCurrentDisplay": r = 3
    elif n == "eglGetCurrentContext": r = 4
    elif n == "eglCreateImageKHR":
        assert not Decoder.imported and arg(2) == 0x30b0
        w,h,fmt,addr = struct.unpack("<4I", uc.mem_read(arg(3),16))
        assert (w,h,fmt) == (192,1296,2)
        assert addr in [u32(b+8) for b in Decoder.buffers[1] if b not in Decoder.free_out]
        Decoder.imports += 1
        if STORY != "direct_failure":
            Decoder.imported = addr
            Decoder.finished = False
            r = 42
    elif n == "glEGLImageTargetTexture2DOES":
        assert arg(1) == 42 and Decoder.imported
        Decoder.bound_image = True
    elif n == "glGenFramebuffers": w32(arg(1), 21)
    elif n == "glCheckFramebufferStatus": r = 0x8cd5
    elif n == "glReadPixels":
        assert Decoder.bound_image and arg(2) == 192 and arg(3) == 1
        data = bytearray(uc.mem_read(Decoder.imported + arg(1)*768, 768))
        if STORY == "direct_bgra": data[::4],data[2::4] = data[2::4],data[::4]
        if STORY == "direct_mismatch": data[1] ^= 1
        uc.mem_write(arg(6), bytes(data))
    elif n == "glFinish":
        Decoder.finished = True
        Decoder.finishes += 1
        if STORY == "direct_stall" and Decoder.stall:
            Decoder.stall = False
            Decoder.trouble = True
            return pause("GPU busy", now + 460)
    elif n == "eglDestroyImageKHR":
        assert Decoder.finished and Decoder.imported and arg(1) == 42
        Decoder.imported = Decoder.bound_image = 0
        Decoder.drops += 1
        r = 1
    elif n == "glShaderSource":
        source = cstr(u32(arg(2)))
        if source.startswith("#define ORDER "): Decoder.order = source.split()[2]
    elif n == "glGetUniformLocation": r = {"crop": 7, "dims": 8, "raster": 9}.get(cstr(arg(1)), 1)
    elif n == "glUniform2fv" and arg(0) == 7: Decoder.crop = struct.unpack("<2f",uc.mem_read(arg(2),8))
    # OpenGL ES
    elif n in ("glGetShaderiv", "glGetProgramiv"): w32(arg(2), 1)
    elif n == "glGetIntegerv": w32(arg(1), *((0, 0, 768, 1024) if arg(0) == 0x0BA2 else (4,) if arg(0) == 0x0CF5 else (7,)))
    elif n == "glGetBooleanv" and arg(0)==0x0C23: w32(arg(1), 0x01010101)
    elif n == "glGetVertexAttribiv": w32(arg(2), {0x8623:4,0x8625:0x1406}.get(arg(1),0))
    elif n == "glGetVertexAttribPointerv": w32(arg(2), 0)
    elif n in ("glCreateShader", "glCreateProgram"): r = 5
    elif n == "glGenTextures": w32(arg(1), *([11,12] if arg(0) == 2 else [13])); Decoder.gpu_valid = True
    elif n in ("glIsProgram", "glIsTexture"): r = int(Decoder.gpu_valid)
    elif n == "glVertexAttribPointer" and STORY == "slow_render" and Decoder.stall:
        Decoder.stall = False
        Decoder.trouble = True
        return pause("delayed drawing", now + 1850)
    elif n == "glTexSubImage2D": Decoder.uploads += 1
    elif n == "glTexImage2D": Decoder.uploads += 1; drawn[arg(6)] = (arg(3), arg(4), bytes(uc.mem_read(arg(8), 8)))
    elif n == "glViewport": drawn["last"] = tuple(arg(i) for i in range(4))
    elif n == "glDrawArrays":
        if not Decoder.gpu_valid or (Decoder.trouble and current is Decoder.render): Decoder.stale_draws += 1
        drawn["at"] = drawn["last"]; drawn["n"] = drawn.get("n", 0) + 1; drawn["when"] = now
    uc.reg_write(R[0], int(r) & 0xFFFFFFFF)


# ---- the unit's CarPlay program DiPO.exe, the menu, the player, and an iPhone ----
def bits(*parts): return "".join(format(v, "0%db" % n) for v, n in parts)
def ue(v): return "0" * (len(bin(v + 1)) - 3) + bin(v + 1)[2:]


def settings(w, h, left=0, top=0):
    """H.264's settings (SPS, PPS) for this size, as an iPhone made them"""
    mw, mh = (w + 15) // 16, (h + 15) // 16
    b = bits((100, 8), (0, 8), (31, 8)) + ue(0) + ue(1) + ue(0) + ue(0) + "00" + ue(0) + ue(2) + ue(4) + "0" + ue(mw - 1) + ue(mh - 1) + "11" + "1" + ue(left//2) + ue((mw * 16 - w - left) // 2) + ue(top//2) + ue((mh * 16 - h - top) // 2) + "0" + "1"
    b += "0" * (-len(b) % 8)
    raw = bytes(int(b[i:i + 8], 2) for i in range(0, len(b), 8))
    return [b"\x27" + re.sub(b"\0\0(?=[\0-\3])", b"\0\0\3", raw), b"\x28\xee\x3c\x80"]


class Car:
    failed = False
    LOW, HIGH, ID, RING = 0x10000, 0x300000, 0x102, 0x70800
    CLIENT, SCREEN, INPUT, THREAD, LIST, TOLD = 0x200000, 0x201000, 0x202000, 0x203000, 0x204000, 0x205000
    UNIT, OURS = (748, 480, 134, 86, 8, 60), (748, 856, 134, 153, 8, 30)
    mem, lives, written, says, asked_menu, asked_phone, fingers, sent, lost = bytearray(HIGH), True, [], [], [], [], [], [], 0
    signalled, woken, locked, waits, todo, busy, slow = False, False, False, False, [], 0, 0
    answers, plays, phone_sends, stream, size, touches = True, True, True, False, None, []
    interface, event_set, player, played = 0, False, "none", 0      # player: "waits" for the ring's event, "reads", "failed", "none"
    shared = {"UI_FUNCDB_SHAREDINFO_MEMORY": SHARED, "UI_FUNCDB_QUEUE_FUNCTION_07": SHARED + 0x8000, "DIPOQUEUEMEM": SHARED + 0x20000}
    LISTED, QUEUE, DATA = SHARED + 4, SHARED + 0x8000, SHARED + 0x20000

    def get(a): return struct.unpack_from("<I", Car.mem, a)[0]
    def put(a, *v): struct.pack_into("<%dI" % len(v), Car.mem, a, *v)

    def begin():
        c, total = Car, 0x811C9DC5
        for i in range(0x1A000 // 4 - 1): total = total * 0x01000193 & 0xFFFFFFFF                      # its code is zeros here, and a last word that makes the sum right
        c.put(0x38000 - 4, total ^ (0x4971FD1F * pow(0x01000193, -1, 1 << 32) & 0xFFFFFFFF) if STORY != "other" else 1)
        c.put(0xC2ADC, 6); c.put(0xD038C, c.CLIENT); c.put(0xD0390, 1); c.put(0xD03A8, c.SCREEN, c.INPUT); c.mem[0xD03BC] = 1
        c.put(c.CLIENT + 0x2C, 0); c.put(c.CLIENT + 0x3C, c.CLIENT + 0x100); c.put(c.CLIENT + 0x160, *c.UNIT); c.put(c.INPUT + 0xC, 10, 424, 748, 480)
        c.locked, c.waits, c.todo = False, False, []; c.hum()
        w32(c.LISTED + 0x80, 9)
        for i in range(9): wput(c.LISTED + 0x88 + 128 * i, "DIPO" if i == 7 else "PROGRAM%d" % i); wput(c.LISTED + 0x1488 + 128 * i, "EVHANDLER_EVNAME_%d" % i); w32(c.LISTED + 0x2888 + 4 * i, c.ID if i == 7 else 0x200 + i)
        w32(c.QUEUE, 0x10410, 0x10400, 12, 12, 0)                   # as the last call left it
        w32(c.DATA, 0x11435612, 0x70700, 0x70700, 0, 2)             # so that the first pictures go over its end

    def connect():
        """the first iPhone is told what the settings say; that is noted down (_SetupAirPlay), and all that follow are told what is noted"""
        c = Car
        if not c.get(c.CLIENT + 0x2C): w, h, wm, hm, _, rate = struct.unpack_from("<6I", c.mem, c.CLIENT + 0x160); c.put(c.TOLD + 0xC, 8, rate, 0, w, h, wm, hm); c.put(c.CLIENT + 0x2C, c.TOLD)
        c.size = struct.unpack_from("<2I", c.mem, c.TOLD + 0x18); c.put(0xD0390, 2)
        soon_done.append((now + 300, lambda: c.put(0xD0390, 4)))
    def unplug(): Car.put(0xD0390, 1); Car.put(Car.SCREEN + 0x1C, 0); Car.stop()
    def phone(): return Car.get(0xD0390) in (3, 4)

    def round():
        """DiPO.exe's one thread for calls and events (UI_FunctionDBServer::DoAction, NEventHandler::EventWaitLoop). After a call it waits for the
        caller's second signal, without a limit, and does nothing else"""
        c, q = Car, Car.QUEUE
        if now < c.busy or c.locked or not c.answers: return
        if c.waits:
            if not c.signalled: return
            c.signalled = c.waits = False; c.woken = True
        if not c.woken: return
        if u32(q + 16):
            assert u32(q + 16) == 1 and (u32(q + 8), u32(q + 12), u32(q + 20)) == (8, 0, 0), "another function: %s" % [u32(q + 4 * i) for i in range(7)]
            v = u32(q + 24); c.says.append(v); slow, c.slow = c.slow, 0
            c.todo += [lambda: setattr(c, "busy", now + slow), lambda: c.said(v)]; w32(q + 8, 0, 0); w32(q + 16, 4)
            c.locked = True; soon_done.append((now + 2, c.answered)); return
        c.woken = False
        while c.todo and now >= c.busy: c.todo.pop(0)()
        c.woken = bool(c.todo)

    def hum(): Car.woken = True; soon_done.append((now + 700, Car.hum))      # there is always something else for it
    def answered(): Car.signalled = Car.locked = False; Car.waits = True
    def event(what): Car.todo.append(what); Car.woken = True
    def menu(v): Car.waits = False; Car.event(lambda: Car.said(v))      # the menu's own call, with both signals

    def said(v):
        """notifyApplicationScreenStatus"""
        c, before = Car, Car.get(0xC2ADC)
        if v != before:
            owner, popup = c.get(c.SCREEN + 0x1C), c.get(c.SCREEN + 0x58) == 3 and v == 5
            if popup: pass
            elif v in (2, 4, 6): c.car_takes(0)
            elif v in (0, 1): c.car_takes(2)
            elif v == 3 and owner != 3: c.mem[0xD03B9] = 1
            if not popup: c.put(c.SCREEN + 0x58, v)
            c.put(0xC2ADC, v)
        if not c.phone(): return
        c.put(c.INPUT + 0x38, int(v == 3))
        if v == 3 and not c.get(c.INPUT + 8): c.put(c.INPUT + 8, c.THREAD); c.mem[c.THREAD + 0xF0:c.THREAD + 0x100] = c.mem[c.INPUT + 0xC:c.INPUT + 0x1C]; c.put(c.THREAD + 0x108, c.LIST, c.LIST, c.LIST + 2000)
        if c.mem[0xD03B9]:
            c.mem[0xD03B9] = 0
            if not c.mem[0xD03BC] and c.get(0xD0398) == 0: c.asked_phone.append(now); soon_done.append((now + 300, lambda: c.event(c.phone_takes)))
        if v != 3 or not c.mem[0xD03ED]: c.mem[0xD03BC] = 0

    def car_takes(owner): Car.put(Car.SCREEN + 0x1C, owner); Car.stop()

    def phone_takes():
        """notifyModesChanged: the phone has the screen"""
        c = Car
        if not c.phone(): return
        if c.get(c.SCREEN + 0x1C) in (0, 1): c.asked_menu.append(True); c.put(c.SCREEN + 0x1C, 3)      # the menu would switch to the unit's own CarPlay view
        if not c.phone_sends or c.stream: return
        c.stream, c.mem[0xD03ED], c.player = True, 1, "waits"
        assert not u32(c.DATA + 20), "the player would end at once: the last one's stop is still set"
        sent = [0]

        def picture():
            if not c.stream: return
            n = sent[0]; sent[0] += 1
            units = (settings(*c.size) if not n else []) + [(b"\x21" if n else b"\x25") + bytes([1 + (len(c.sent) * 7 + i) % 255 for i in range(200)]) * (n % 7 * 9 + 1 if n else 150) + b"\7" * (n % 4)]
            # A real session can return a stream different from the requested size.
            change = {"crop_origin": {0: (748,856,2,4)}, "width_mismatch": {0: (744,856)}, "aligned_only": {0: (752,864)},
                      "short_then_native": {0: (748,480), 18: (748,856)},
                      "native_then_short": {32: (748,480)},
                      "short_twice": {0: (748,480)}}.get(STORY,{}).get(n)
            if change:
                units = settings(*change) + [b"\x25\x55\x66\x77"]
            if STORY == "large_packet" and not n:
                units[-1] += b"\xaa" * 160000
            if STORY == "split_config" and n < 3:
                units = [settings(*c.size)[n]] if n < 2 else [b"\x25\x66\x77"]
            if STORY == "partial_frame":
                units[-1] = bytes([0x21 if Decoder.suppress else 0x25]) + units[-1][1:]
            wait = c.write(struct.pack("<Q", 0), b"".join(struct.pack(">I", len(u)) + u for u in units))      # each with its length in front
            if not wait: c.sent.append(b"".join(b"\0\0\0\1" + u for u in units))
            soon_done.append((now + (wait or 33), picture))
        soon_done.append((now + 200, picture))

    def stop():
        c = Car
        if c.stream and c.player == "waits": w32(c.DATA + 20, 1); c.signal(); soon_done.append((now + 40, c.stopped))
        c.stream = False; c.mem[0xD03ED] = 0
    def stopped(): assert Car.player == "none" and not u32(Car.DATA + 20), "the player waits for its end for ever"

    def signal():
        """the ring's event: one of those who wait is woken, the most urgent one, and that is not the player"""
        mine = [t for t in threads if t.waits_for == "event DIPOQUEUEEVENT" and t.on]
        if mine: next(events.__setitem__(e, True) for e, f in files.items() if f == "event DIPOQUEUEEVENT")
        elif Car.player == "waits": Car.player = "reads"; soon_done.append((now + 1, Car.play))
        else: Car.event_set = True

    def play():
        """as DipoSourceFilter.dll reads the ring, and the unit's decoder what it gets"""
        c, h = Car, Car.DATA
        assert not [x for x in held if "DIPOQUEUE" in x]
        if not u32(h + 12):
            if u32(h + 20): w32(h + 20, 0); c.player = "none"; return
            c.player = "waits"
            if c.event_set: c.event_set = False; c.signal()
            return
        if not c.plays: return
        got, two = u32(h + 8), []
        for _ in range(2):
            got %= c.RING; n = u32(h + 24 + got); got += 4
            two.append(bytes(uc.mem_read(h + 24 + (got + i) % c.RING, 1)[0] for i in range(min(n, 40)))); got += n + 3 & ~3
            if got > c.RING: got -= c.RING
            w32(h + 12, u32(h + 12) - 4 - (n + 3 & ~3))
        assert len(two[0]) == 8 and len(two[1]) > 8, "half a pair for the player: %s" % two
        w32(h + 8, got); c.played += 1
        if two[1][4] == 0x27 and two[1][4:4 + len(settings(748, 480)[0])] != settings(748, 480)[0]: c.player = "failed"; return
        c.play()

    def write(*records):
        """as DipoClient.dll writes the ring"""
        c, h = Car, Car.DATA
        need = sum(4 + (len(r) + 3 & ~3) for r in records)
        assert not [x for x in held if "DIPOQUEUE" in x]
        if c.RING - u32(h + 12) < need: c.lost += 1; return 500
        for r in records:
            at = u32(h + 4)
            if at == c.RING: at = 0
            w32(h + 24 + at, len(r)); at += 4; w32(h + 4, at)
            pad, part = -len(r) % 4, c.RING - at
            w32(h + 12, u32(h + 12) + 4 + len(r) + pad)
            uc.mem_write(h + 24 + at, r[:part]); uc.mem_write(h + 24, r[part:])
            w32(h + 4, at + len(r) + pad if len(r) <= part else len(r) + pad - part)
        c.signal()
        return 0

    def touch(finger, *points):
        """a finger as the touch thread sees it: ten milliseconds from point to point, the last one lets go"""
        c, t = Car, Car.THREAD

        def one(x, y, down):
            ax, ay, w, h = struct.unpack_from("<4I", c.mem, t + 0xF0)
            if not (ax <= x < ax + w and ay <= y < ay + h): x, y, down = ax, ay, 0
            if c.get(t + 0x100) == finger:
                c.touches.append((down, x - ax, y - ay))
                if not down: c.put(t + 0x100, 0)
            else: end = c.get(t + 0x10C); c.put(end, finger, int(now) & 0xFFFF, down, x, y); c.put(t + 0x10C, end + 20)
        for i, (x, y) in enumerate(points): soon_done.append((now + 10 * i, lambda x=x, y=y, d=int(i < len(points) - 1): one(x, y, d)))

    def name_finger(n, finger, since):
        c, t = Car, Car.THREAD
        assert n == 1 and c.get(c.INPUT + 0x38), "touches are not wanted"
        c.fingers.append(finger); ax, ay = struct.unpack_from("<2I", c.mem, c.INPUT + 0xC)
        if not c.get(t + 0x100): c.put(t + 0x100, finger)
        for at in range(c.get(t + 0x108), c.get(t + 0x10C), 20):
            f, when, down, x, y = struct.unpack_from("<5I", c.mem, at)
            if f == finger and when >= since:
                c.touches.append((down, x - ax, y - ay))
                if not down: c.put(t + 0x100, 0)
        c.put(t + 0x10C, c.get(t + 0x108))


uc.hook_add(UC_HOOK_CODE, on_call, begin=STUBS, end=STUBS + 0xEFFF)


def decode(d_):
    while d_.state == 3 and d_.inputs and d_.free_out and now >= d_.ready:
        d_.ready = now + d_.delay
        d, b = d_.inputs.pop(0)
        d_.given.append(d)
        pending.append((u32(d_.cb + 4), (d_.comp, d_.cookie, b)))
        if d_.deaf: continue
        out, p = d_.free_out.pop(0), d_.ports[1]
        for i in range(0, p[14] * p[13], p[14] * 100): uc.mem_write(u32(out + 8) + i, b"\x51" * 8)
        uc.mem_write(u32(out + 8) + p[14] * p[15], b"\xC0" * 8)
        if STORY.startswith("direct_"): uc.mem_write(u32(out + 8), bytes([d_.made % 32, 34, 87, 43]))
        w32(out + 0x10, p[14] * p[15] * 3 // 2); w32(out + 0x40, 0x10); d_.made += 1
        if STORY == "short_output" and d_.suppress:
            w32(out + 0x10, 8)
        callback = (u32(d_.cb + 8), (d_.comp, d_.cookie, out))
        pending.append(callback)
        if STORY == "duplicate_output" and not d_.trouble:
            d_.trouble = True
            pending.append(callback)


# ---- Qt's side of the signals: the slot is found by name in the program's hand-written meta-object, as Qt does it ----
SCRATCH = alloc(256)


def emit(signal, *values):
    receiver, slot, _how = links[signal]
    meta = call(u32(u32(receiver)), receiver)
    strings, data = u32(meta + 4), u32(meta + 8)
    text = lambda i: bytes(uc.mem_read(strings + 16 * i + i32(strings + 16 * i + 12), i32(strings + 16 * i + 4))).decode()
    ids = {text(u32(data + 4 * (u32(data + 20) + 5 * i))) + "()": i for i in range(u32(data + 16))}
    w32(SCRATCH, 0, *[SCRATCH + 64 + 4 * i for i in range(len(values))])
    if values: w32(SCRATCH + 64, *values)
    if STORY in ("slow_render", "direct_stall") and signal == "afterRendering()":
        if Decoder.render in threads: return
        if Decoder.stall:
            Decoder.render = Thread(u32(meta + 12), (receiver, 0, ids[slot], SCRATCH), "render")
            threads.append(Decoder.render)
            return
    call(u32(meta + 12), receiver, 0, ids[slot], SCRATCH)


def advance(ms):
    """lets the unit run for this long"""
    global now, updates
    end = now + ms
    while True:
        decode(Decoder)
        Car.round()
        for x in sorted((x for x in soon_done if x[0] <= now), key=lambda x: x[0]): soon_done.remove(x); x[1]()
        while pending:
            fn, a = pending.pop(0)
            callback_thread = Thread(fn, a, "callback")
            if a == Decoder.idle_notice:
                callback_thread.idle_notice = a
            if a == Decoder.loaded_notice:
                callback_thread.loaded_notice = a
            threads.append(callback_thread)
        while born: fn, a = born.pop(0); threads.append(Thread(fn, (a,), "thread at %x" % fn))
        ran = False
        runnable = list(threads)
        if STORY in STRESS and len(runnable) > 1:
            scheduler.shuffle(runnable)
        for t in runnable:
            if t in threads and (t.wake <= now or (t.on and t.on())):
                then, t.on, t.then = t.then, None, None
                run(t, then() if then else None); ran = True
        for i, t in list(timers.items()):
            if t[1] <= now: t[1] = now + t[0]; w32(SCRATCH + 128, i); call(u32(u32(t[2]) + 24), t[2], SCRATCH + 128)
        if updates: updates = 0; emit("afterRendering()"); emit("frameSwapped()")
        if ran and any(t.wake <= now or (t.on and t.on()) for t in threads) or born or pending: continue
        if now >= end: return
        soon = [end] + [t.wake for t in threads if t.wake > now] + [t[1] for t in timers.values() if t[1] > now] + [x[0] for x in soon_done]
        soon += [Decoder.ready] * (Decoder.ready > now)
        now = max(now + .01, min(soon))


def until(what, ms=20000):
    end = now + ms
    while now < end and not what(): advance(50)
    return bool(what())


def place(state):
    global layout
    layout = {2: (0, 0, 0, 0, 0, 0, 2), 3: (8, 320, 748, 576, 8, 499, 3), 4: (10, 56, 748, 856, 10, 56, 4)}[state]
    emit("notifyWillSetWidgetState()"); advance(100); emit("notifyDidSetWidgetState()")


def the_log():
    d = real(HOME + "data\\out")
    return "".join(open(os.path.join(d, f), encoding="latin-1", newline="").read() for f in sorted(os.listdir(d)) if re.match(r"view-\d+\.log", f))


fails = []


def check(what, ok, detail=""):
    print(("ok    " if ok else "FAILED") + " " + what + ("" if ok else "   " + str(detail)))
    if not ok: fails.append(what)


def start(before=lambda: None, resume=True):
    # The manual/legacy cases start at an already restored tile. Cold icon
    # launches use resume=False and supply the OEM grant as a separate event.
    global gui, layout, resume_session
    resume_session = resume
    os.makedirs(real("\\HDD7\\Qt"));
    for old in ("SD2#APL#DiPO.exe", "programs.txt", "copy-0001.log"): put(HOME + "data\\out\\" + old, b"old")
    layout = (8, 320, 748, 576, 8, 499, 3)
    cmd = alloc(256); wput(cmd, '0x00000004 0x000000EB "" "" 0:3:1:0:0x0a:2')
    Car.begin(); before()
    gui = Thread(base + entry, (1, 0, cmd), "first thread")
    check(EXE + " starts", run(gui) == "exec")
    advance(3500)


press = lambda what, value: emit("command(int,int)", what, value)
now_is = lambda *names: tuple(props.get(n) for n in names)
place_of = lambda x, y, w, h: (x, 1024 - y - h, w, h)              # OpenGL counts from the bottom
picture_size = lambda: struct.unpack_from("<6I", Car.mem, Car.CLIENT + 0x160)
told = lambda: struct.unpack_from("<4I", Car.mem, Car.TOLD + 0x18)      # what each further iPhone gets


def connected(first_size=True):
    """full view, and an iPhone connected; first_size False: before the app was started"""
    start(before=(lambda: None) if first_size else Car.connect); place(4); advance(300); check("no startup write", not Car.written); press(1, 1); advance(600)
    if first_size: check("the size is set", now_is("car", "size") == (1, 2) and picture_size() == Car.OURS, (props, picture_size())); Car.connect(); advance(1200)


def live(where=(10, 56, 748, 856), source_h=856):
    drawn.pop("at", None); press(2, 1); advance(250)
    check("the page says that it asks", props["live"] == 1, props)
    check("the picture comes, in its place", until(lambda: "at" in drawn and props.get("pictureHeight") == source_h, 5000) and drawn["at"] == place_of(*where) and now_is("live", "pictureHeight") == (2, source_h), (drawn, props))


def interrupted_full(status=0):
    connected(); live(); advance(300)
    Car.menu(status); advance(180)
    check("priority owner suppresses stream before layout changes", props["live"] == 3 and not Decoder.use)
    place(3); advance(700)
    check("no HMI or touch requests while interrupted", not fullscreen_requests and not Car.fingers)
    check("first-frame guard is closed", props["pictureHeight"] == 0)

def reverse_tile():
    interrupted_full()
    Car.menu(6); advance(780)
    check("camera release is debounced", not fullscreen_requests and props["live"] == 3)
    check("one request after the camera lets go", until(lambda: len(fullscreen_requests) == 1, 1500))
    advance(550)
    check("wait for full confirmation without starting projection", Car.says == [3] and not Decoder.use)
    place(4); advance(15)
    check("no touch from the previous session", not Car.fingers and props["pictureHeight"] == 0)
    check("back to full without user input", until(lambda: props["pictureHeight"] == 856, 4000) and
          drawn["at"] == place_of(10,56,748,856) and Car.says == [3,3] and len(fullscreen_requests)==1)
    check("touch resumes after the new draw", tap())

def reverse_denied():
    interrupted_full()
    Car.menu(6); advance(6700)
    check("refused full view does not loop or draw", len(fullscreen_requests)==1 and Car.says==[3] and
          not Car.fingers and not Decoder.use and props["pictureHeight"]==0)
    place(2); advance(250); place(4); advance(2600)
    check("explicit collapse cancels future playback", not props["sessionWanted"] and Car.says==[3])

def reverse_cancel():
    interrupted_full()
    press(2,0); Car.menu(6); advance(2500); place(4); advance(2000)
    check("user cancellation wins", not fullscreen_requests and not Decoder.use and not props["sessionWanted"])

def reverse_reentry():
    interrupted_full()
    Car.menu(6); advance(500); Car.menu(0); advance(1000)
    check("second reverse blocks restoration", not fullscreen_requests and not Decoder.use and props["live"]==3)
    Car.menu(6); advance(1900)
    check("one request after final release", len(fullscreen_requests)==1 and not Decoder.use)

def call_to_tile():
    interrupted_full(1)
    Car.menu(6); advance(2200)
    check("call release on home never forces full screen", not fullscreen_requests and not Decoder.use)

def connect_moving():
    connected(); press(2,1); advance(120)
    emit("notifyWillSetWidgetState()"); advance(180)
    check("the original request is held without a second request or draw",
          Car.says==[3] and props["live"]==3 and not drawn.get("n") and not Car.fingers,
          (Car.says,props))
    emit("notifyDidSetWidgetState()")
    check("a pending connection survives a brief change", until(lambda: props.get("pictureHeight")==856,4000)
          and len(Car.says)==1 and Decoder.opens==1, props)

def connect_unplug():
    connected(); press(2,1); advance(120); Car.unplug(); advance(600)
    check("disconnect while connecting remains cancellable", now_is("car","sessionWanted","pictureHeight")== (1,1,0), props)
    n = len(Car.says)
    check("initial connect was requested before unplug", Car.says.count(3)==1 and Decoder.opens==0,Car.says)
    Car.connect()
    check("recover once on actual reconnection", until(lambda: props["pictureHeight"]==856, 5000)
          and Decoder.opens==1 and Car.says[n:]==[3],(props,Car.says))
    advance(500); Car.unplug(); advance(450)
    check("disconnect while playing releases frames", not Decoder.use and not props["pictureHeight"] and not Car.fingers)
    n=len(Car.says)
    press(2,0); Car.connect(); advance(2500)
    check("cancel ends this session, new link awaits one real layout grant", not props["sessionWanted"]
          and len(fullscreen_requests)==1 and len(Car.says)==n and Car.says.count(3)==2 and Decoder.opens==1, (props,Car.says))
    check("disconnect stage is recorded", "link down during connection" in the_log() and "link down during playback" in the_log())

def stream_glitch():
    connected(); live(); advance(250)
    before = drawn["n"]
    Car.mem[0xD03ED]=0; advance(1000); Car.mem[0xD03ED]=1; advance(350)
    check("frames take precedence over a stale stream flag", drawn["n"] > before+24 and len(Car.says)==1 and
          Decoder.opens==1 and not Decoder.freed and props["live"]==2, props)
    check("glitch is logged separately", "stream returned in" in the_log())

def crop_origin():
    connected(); live(); advance(350)
    check("source crop stays independent of HMI origin", "[native] coded 752x864, crop origin 2,4" in the_log()
          and drawn["at"]==place_of(10,56,748,856) and Decoder.row_copies>0)
    check("padded SPS never shifts app touch",tap(10,56) and tap(757,911))

def short_idle():
    connected(first_size=False); press(2,1); expect_mismatch()
    advance(30000)
    check("no short-feed playback in a prolonged 480 session",not Car.stream and not Car.fingers and not Decoder.opens and
          Car.says.count(3)==1 and the_log().count("no native frame, releasing current session")==1)
    check("mismatch is visible and cancellable without a timer loop",now_is("sourceHeight","live","pictureHeight","sessionWanted")==(480,0,0,1))

def cold_no_grant():
    global layout
    start(); layout=(10,56,748,480,10,56,4)
    emit("notifyWillSetWidgetState()");advance(100);emit("notifyDidSetWidgetState()")
    press(1,1);press(2,1);advance(300);Car.connect();advance(900)
    check("incorrect initial layout cannot request playback",not props["sessionWanted"] and not Car.written and
          not Car.says and not Decoder.opens and not Car.fingers)

def full_gestures():
    connected(); live()
    for cycle in range(2):
        if cycle:
            place(3); advance(450); place(4)
            check("native feed republished after preview",until(lambda:props["pictureHeight"]==856,2000))
        area=(10,56,748,856)
        check("native source, input rectangle and viewport agree",
              now_is("sourceWidth","sourceHeight","pictureHeight")== (748,856,856) and
              drawn["at"]==place_of(*area) and struct.unpack_from("<4I",Car.mem,Car.THREAD+0xF0)==area and
              struct.unpack_from("<4I",Car.mem,Car.INPUT+0xC)==area,props)
        for x,y in [(10,56),(757,56),(757,911),(10,911),(384,484)]:
            check("native tap %d,%d" % (x,y),tap(x,y),Car.touches)
        Car.touches.clear()
        pts=[(384,60+i*42) for i in range(21)]
        Car.touch(9,*pts);advance(25);press(3,1);advance(600)
        check("full-height swipe has no scaling",Car.touches==[(int(i!=20),x-10,y-56) for i,(x,y) in enumerate(pts)],Car.touches)

def expect_mismatch(width=748,height=480):
    check("observed visible SPS dimensions",until(lambda: now_is("sourceWidth","sourceHeight")== (width,height),4500),props)
    check("no full presentation for other dimensions",not props.get("pictureHeight") and not drawn.get("n") and
          not Decoder.opens and not Car.fingers and props["sessionWanted"]==1,props)
    Car.touch(7,(90,515),(90,540),(90,600)); press(3,1); advance(120)
    check("short stream rejects press and swipe",not Car.fingers and not Car.touches)

def begin_prepare():
    start();press(4,1);press(4,1);advance(250)
    check("a tile tap only requests one layout",len(fullscreen_requests)==1 and not Car.written
          and not props["sessionWanted"] and not Car.says, (fullscreen_requests,props))

def prepare_tile():
    begin_prepare();place(4)
    check("native preference ready before first attach",until(lambda:now_is("sessionWanted","size","car")== (1,2,1),1200),props)
    check("waiting is not a confirmed source",not props.get("sourceWidth") and not props.get("pictureHeight"))
    Car.connect()
    check("one tap initiated a native first session",until(lambda:props.get("pictureHeight")==856,4500)
          and now_is("sourceWidth","sourceHeight")== (748,856) and Car.says==[3] and Car.size==(748,856),props)
    check("confirmed bottom-right of native canvas",tap(757,911))

def prepare_denied():
    begin_prepare();advance(3300);place(4);advance(850)
    check("late full grant cannot revive stale consent",not Car.written and not props["sessionWanted"] and len(fullscreen_requests)==1)

def prepare_camera():
    begin_prepare();Car.menu(0);advance(160);place(4);Car.menu(6);advance(1900)
    check("camera cancels a pending prepare",not props["sessionWanted"] and not Car.written and not Car.says)

def prepare_late_phone():
    begin_prepare();Car.connect();advance(650)
    check("link before grant cannot start video on tile",not Car.written and not Car.says and not props["pictureHeight"])
    place(4);advance(850)
    check("link change preserves the one request, short source stays hidden", props["sessionWanted"] and
          Car.says==[3] and len(fullscreen_requests)==1 and not props["pictureHeight"] and not Car.fingers)
    advance(4900);Car.unplug();advance(900);Car.connect()
    check("native next connection enters without a second tap",until(lambda:props["pictureHeight"]==856,4500)
          and Car.size==(748,856) and tap(757,911))

def prepare_cancel():
    begin_prepare();press(2,0);advance(100);place(4);advance(900)
    check("manual cancellation revokes pending preparation",not props["sessionWanted"] and not Car.written)

def prepare_native():
    start();place(4);advance(240)
    check("idle launch has no pending gesture or video",not Car.written and not Car.says and not props["pictureHeight"])
    press(1,1);press(2,1)
    check("user prepares native size before attaching",until(lambda:now_is("size","sessionWanted","car")== (2,1,1),2000),props)
    check("a requested size alone publishes nothing",not any(props.get(k) for k in ("sourceWidth","sourceHeight","pictureHeight")) and not Car.says)
    Car.connect();advance(350);press(3,1)
    check("no pre-frame tap",not Car.fingers and not props["pictureHeight"])
    check("first session is actually native",until(lambda:props["pictureHeight"]==856,4500) and Car.size==(748,856) and
          now_is("sourceWidth","sourceHeight")== (748,856) and Car.says==[3],props)
    check("first new contact is 1:1",tap(757,911))
    advance(400)
    check("separate request, source and presentation evidence",all(k in the_log() for k in
          ("[native] request state 2", "[view] source 748x856", "[native] presented 748x856")),the_log()[-220:])

def width_mismatch():
    connected();press(2,1);expect_mismatch(744,856);advance(4600)
    check("no retry loop or false full grant",Car.says.count(3)==1 and not Decoder.opens and not drawn.get("n") and not props.get("pictureHeight"),Car.says)
    press(2,0);advance(350)
    check("cancel clears observed mismatch",now_is("sessionWanted","sourceWidth","sourceHeight")== (0,0,0),props)

def aligned_only():
    connected();press(2,1);expect_mismatch(752,864);advance(2000)
    check("uncropped block alignment is never a native image",not Decoder.opens and not props["pictureHeight"])

def short_then_native():
    connected();press(2,1);expect_mismatch()
    check("corrected SPS is accepted within the same session",
          until(lambda:props["pictureHeight"]==856,3500) and now_is("sourceWidth","sourceHeight")== (748,856)
          and Decoder.opens==1 and Car.says==[3],(props,Car.says))
    check("old touch never replays on size transition",not Car.fingers)
    check("new native frame enables new bottom-right tap",tap(757,911))

def native_then_short():
    connected();live()
    check("downgrade is reported",until(lambda:props["sourceHeight"]==480,2500),props)
    n=drawn["n"]
    Car.touch(8,(400,555),(400,680));press(3,1);advance(3200)
    check("downgrade revokes touch and picture",drawn["n"]==n and not props["pictureHeight"] and not Car.fingers
          and not Decoder.use and Decoder.freed==1,props)
    check("no full-size retry loop",Car.says.count(3)==1,Car.says)

def short_twice():
    connected();press(2,1);expect_mismatch();advance(2600)
    check("full-size preference does not override the actual stream",props["size"]==2 and props["sourceHeight"]==480 and Car.says.count(3)==1,props)
    Car.unplug();advance(850);Car.connect();expect_mismatch();advance(5000)
    check("a second 480 session stays blocked",not Decoder.opens and not drawn.get("n") and Car.says.count(3)==2 and not Car.fingers,Car.says)

def native_edges():
    connected();live();advance(200)
    for x,y in [(9,56),(758,56),(10,55),(757,912),(758,912)]:
        n=len(Car.fingers)
        check("exclusive edge %d,%d rejected"%(x,y),not tap(x,y) and not Car.touches and len(Car.fingers)==n,Car.touches)
    check("valid edge remains reachable",tap(757,911))

def shifted_grant():
    global layout
    connected();live()
    layout=(14,120,748,856,14,120,4)
    emit("notifyWillSetWidgetState()");advance(100);emit("notifyDidSetWidgetState()");advance(450)
    check("translated native viewport has correct GL orientation",drawn["at"]==place_of(14,120,748,856),drawn["at"])
    for x,y in [(14,120),(761,975),(370,431)]:
        Car.touches.clear();Car.touch(2,(x,y),(x,y));advance(3);press(3,1);advance(350)
        check("translated origin is subtracted once",Car.touches==[(1,x-14,y-120),(0,x-14,y-120)],Car.touches)

def late_opt_in():
    start(Car.connect);place(4);advance(300);press(1,1);press(2,1)
    expect_mismatch();advance(3300)
    check("no renegotiation by enlarging the previous source",not Decoder.opens and Car.says.count(3)==1 and not Car.fingers)
    press(2,0);advance(400);Car.unplug();advance(550);Car.connect();advance(2500)
    check("cancel prevents a later automatic session",not Decoder.opens and Car.says.count(3)==1)


def tile_tall():
    global layout
    connected(); live()
    layout = (8,320,748,576,8,320,3)
    emit("notifyWillSetWidgetState()"); advance(90); emit("notifyDidSetWidgetState()"); advance(500)
    check("the entire granted tile is covered", drawn["at"]==place_of(8,320,748,576) and abs(Decoder.crop[1]-576/856)<1e-5)
    Car.touch(2,(50,355),(58,381)); press(3,1); advance(200)
    check("no forwarded tap in tall tile",not Car.fingers)

def camera_hidden():
    connected(); live(); Car.menu(0); advance(150)
    place(2); Car.menu(6); advance(1600)
    check("a hidden app never requests full view", not fullscreen_requests and not Decoder.use)
    place(3); advance(650)
    check("restoration requires a visible grant", len(fullscreen_requests)==1 and Car.says==[3])
    place(4); check("full confirmed after a temporary hide",until(lambda:props["pictureHeight"]==856,4000))

def camera_home():
    connected(); live(); place(3); advance(800)
    Car.menu(0); advance(1000); Car.menu(6); advance(3000)
    check("previous tile stays a tile after the camera", not fullscreen_requests and not Decoder.use and Car.says==[3])

def camera_then_call():
    interrupted_full(); Car.menu(1); advance(1100); Car.menu(6); advance(2000)
    check("a different priority view cancels auto-return", not fullscreen_requests and not Decoder.use)

def unconfirmed_camera():
    connected(); live(); Car.car_takes(2); advance(180); place(3); advance(400)
    Car.car_takes(0); advance(2000)
    check("an unknown loan cannot trigger a full-screen request", not fullscreen_requests and not Decoder.use)

def reverse_unplug():
    interrupted_full(); Car.unplug(); advance(250); Car.menu(6); advance(1400)
    check("camera release while detached cannot request full screen", not fullscreen_requests and Car.says==[3])
    Car.connect(); advance(2200)
    check("only a new link requests a grant, never a stale camera return",
          len(fullscreen_requests)==1 and Car.says==[3] and not Decoder.use and not Car.fingers)

def moving_camera():
    global layout
    connected(); live(); advance(400)
    emit("notifyWillSetWidgetState()"); advance(40); Car.menu(0); advance(150)
    layout = (8,320,748,576,8,499,3)
    emit("notifyDidSetWidgetState()"); advance(200)
    check("camera between Will and Did suppresses playback", not Decoder.use and not fullscreen_requests)
    Car.menu(6); advance(1700)
    check("a camera during the transition restores only once", len(fullscreen_requests)==1 and not Decoder.use)

def fullscreen_grant():
    global layout
    connected(); live(); advance(500)
    layout = (12,64,744,840,12,64,4)
    emit("notifyWillSetWidgetState()"); advance(100); emit("notifyDidSetWidgetState()"); advance(400)
    area=layout[:4]
    n=drawn["n"]
    Car.touch(1,(130,165),(130,165)); press(3,1); advance(250)
    check("wrong full size releases picture and input", drawn["n"]==n and not props["pictureHeight"] and
          not Car.fingers and not Decoder.use,props)
    layout = (10,56,0,0,0,0,4)
    emit("notifyWillSetWidgetState()"); advance(70); emit("notifyDidSetWidgetState()"); advance(310)
    n=drawn["n"]; advance(300)
    check("an invalid full grant cannot keep a stale picture active", not props["pictureHeight"] and drawn["n"]==n and not Decoder.use)

def manual_return():
    interrupted_full(); Car.menu(6)
    check("camera released before the user tap",until(lambda:props["live"]==0,1500))
    emit("fullScreenAsked()"); advance(1700)
    check("manual tap consumes pending return",len(fullscreen_requests)==1 and not Decoder.use)
    place(4)
    check("manual return starts only after confirmation",until(lambda:props["pictureHeight"]==856,4000))

def stale_press():
    connected(first_size=False); press(2,1); expect_mismatch(); advance(300)
    Car.touch(6,(510,770),(510,770)); advance(1); Car.unplug(); advance(800)
    press(3,1); Car.connect()
    check("replacement stream is native height", until(lambda:props["pictureHeight"]==856,5000))
    advance(400)
    check("no replayed finger after reconnect", not Car.fingers and not Car.touches)
    check("new bottom-corner press accepted",tap(756,910))

def reverse_sweep():
    connected(); live()
    for n in range(12):
        Car.menu(0); advance(120); place(3); advance(350); Car.menu(6)
        assert until(lambda: len(fullscreen_requests)==n+1,2000)
        assert not Decoder.use and not Car.fingers and len(Car.says)==n+1
        place(4); assert until(lambda:props["pictureHeight"]==856,4000)
        assert Decoder.opens==n+2 and Decoder.freed==n+1 and len(Car.says)==n+2
    place(2); advance(500)
    check("12 camera-to-tile cycles, all buffers returned",
          len(fullscreen_requests)==12 and Decoder.freed==13 and Decoder.received==Decoder.released and
          not Decoder.repeated and not Car.fingers)

def tile_preview():
    connected(); live()
    for _ in range(8):
        place(3); n = drawn["n"]; advance(400)
        assert drawn["n"] > n + 6 and drawn["at"] == place_of(8,499,748,397)
        assert abs(Decoder.crop[1] - 397/856) < 1e-5
        Car.touch(5, (220,550),(290,570),(350,620)); press(3,1); advance(120)
        assert not Car.fingers
        place(4); advance(200)
        assert drawn["at"] == place_of(10,56,748,856) and Decoder.crop == (1,1)
        assert not Car.fingers
    check("tile transitions reuse one decoder and never forward touch", Decoder.opens == 1 and Car.says == [3])
    place(3); advance(200); Car.menu(0); advance(150); n = drawn["n"]; advance(400)
    check("camera clears tile", props["live"] == 3 and drawn["n"] == n and not Decoder.use)
    Car.menu(6); advance(1800)
    check("no projection request from home after takeover", Car.says == [3] and not Decoder.use)
    place(4); advance(2400)
    check("return to full view after takeover", props["live"] == 2 and Decoder.opens == 2, props)
    place(2); advance(800)
    check("collapsed tile releases decoder", props["live"] == 0 and not Decoder.use and Decoder.received == Decoder.released)

def direct_rgba():
    connected(); live(); advance(900)
    place(3); advance(400)
    check("live tile using imported decoder memory", Decoder.imports > 25 and drawn["at"] == place_of(8,499,748,397), Decoder.imports)
    check("no staging or texture uploads", not Decoder.row_copies and not Decoder.uploads, (Decoder.row_copies,Decoder.uploads))
    check("image lifetime bounded", Decoder.drops == Decoder.imports == Decoder.finishes and not Decoder.repeated)
    Car.menu(1); advance(450)
    check("no outstanding buffers", Decoder.received == Decoder.released and not Decoder.use)
    check("channel order verified", Decoder.order == ("bgra" if STORY == "direct_bgra" else "rgba"))
direct_bgra = direct_rgba

def direct_extra_pool():
    direct_rgba()
    check("two spare decoder slots negotiated", Decoder.ports[1][4] == 7)

def tile_cancel():
    start(); place(4); advance(300); press(1,1); press(2,1); advance(300)
    place(3); advance(700); Car.connect(); advance(900)
    check("no auto start on tile while waiting", not Car.says and not Decoder.use)
    place(4); advance(800)
    check("waiting was cancelled", not Car.says and not Decoder.use and props["live"] == 0)

def tile_call():
    connected(); live(); place(3); advance(450)
    Car.menu(1); advance(200); n = drawn["n"]
    Car.touch(3, (80,600), (150,680)); press(3,1); advance(500)
    check("call suppresses tile frames and input", props["live"] == 3 and not Car.fingers and drawn["n"] == n)
    Car.menu(6); advance(1400)
    check("home never reclaims projection after call", Car.says == [3] and not Decoder.use and Decoder.received == Decoder.released)


def direct_mismatch():
    connected(); live(); advance(800)
    if STORY == "direct_small_pool": check("driver refused more slots", Decoder.trouble and Decoder.ports[1][4] == 6)
    check("one failed probe or no spare buffers", Decoder.imports == int(STORY != "direct_small_pool"), Decoder.imports)
    check("fallback continues to draw", Decoder.uploads > 15 and Decoder.row_copies > 748 and drawn["n"] > 15)
    Car.menu(0); advance(500)
    check("fallback releases buffers", not Decoder.imported and not Decoder.repeated and Decoder.received == Decoder.released)
direct_failure = direct_small_pool = direct_mismatch

def direct_stall():
    connected(); live(); Decoder.stall = True
    assert until(lambda: Decoder.trouble, 500)
    Car.menu(0); advance(120)
    check("retain OMX pool until GPU finish", Decoder.imported and not Decoder.released and props["live"] == 3)
    advance(500)
    check("retire GPU lease before shutdown", Decoder.received == Decoder.released and not Decoder.imported)
    Car.menu(6); advance(2200)
    check("fresh import after restart", Decoder.opens == 2 and props["live"] == 2 and not Decoder.repeated)

def show():
    legacy=r"\HDD3\Qt\0x000000B9\data\out\view-0001.log"
    put(legacy,b"previous app")
    connected()
    check("the old Lysview folder is untouched",open(real(legacy),"rb").read()==b"previous app")
    check("shown on the page: size and iPhone", now_is("car", "size", "live") == (2, 2, 0), props)
    check("log rotation leaves other files alone", sorted(os.listdir(real(HOME + "data\\out"))) == ["SD2#APL#DiPO.exe", "copy-0001.log", "programs.txt", "view-0001.log"])
    check("nothing is said to the unit unasked", not Car.says and not any(a < 0x200000 for a, n in Car.written), (Car.says, Car.written))
    live(); advance(20000)
    check("the unit is told once that CarPlay is on the screen, and its menu is not asked to switch", Car.says == [3] and not Car.asked_menu, (Car.says, Car.asked_menu))
    check("and still knows what the menu itself said", Car.get(0xC2ADC) == 6)
    check("the unit's player gets none of the large pictures, and goes on waiting", Car.played == 0 and Car.player == "waits" and Car.lost == 0, (Car.played, Car.player, Car.lost))
    n = len(Decoder.given)
    check("every picture reaches the decoder, whole and in order, also over the end of the ring", n > 550 and Decoder.given == Car.sent[:n] and len(Car.sent) - n < 4, (n, len(Car.sent)))
    check("30 a second on the screen, in whole blocks for the decoder", drawn["n"] > 550 and Decoder.ports[1][12:14] == [752, 864] and drawn[0x1909][:2] == (748, 856), (drawn["n"], Decoder.ports[1]))
    area = (10, 56, 748, 856)
    check("touches are taken where the picture is", struct.unpack_from("<4I", Car.mem, Car.INPUT + 0xC) == area == struct.unpack_from("<4I", Car.mem, Car.THREAD + 0xF0))
    Car.touch(5, (110, 156), (110, 156)); advance(3); press(3, 1); advance(300)
    check("a short tap", Car.touches == [(1, 100, 100), (0, 100, 100)] and Car.fingers == [5], (Car.touches, Car.fingers))
    Car.touches.clear(); way = [(200 + 5 * i, 700 - 10 * i) for i in range(40)]
    Car.touch(5, *way); advance(25); press(3, 1); advance(600)
    check("a swipe of the same finger, from its very start, and nothing of the tap", Car.touches == [(int(i < 39), x - 10, y - 56) for i, (x, y) in enumerate(way)], Car.touches)
    Car.touches.clear(); press(3, 1); advance(1000); check("a press that the unit does not have does nothing", not Car.touches and len(Car.fingers) == 2)
    place(3); advance(1500)
    check("home keeps live stream", Car.says == [3] and Car.stream and props["live"] == 2)
    check("touch geometry restored on home", struct.unpack_from("<4I", Car.mem, Car.INPUT + 0xC) == (10, 424, 748, 480) and not Decoder.freed)
    place(4); advance(300)
    check("full view reuses decoder", props["live"] == 2 and Car.says == [3] and Decoder.opens == 1)
    os.makedirs(real("\\UH1")); place(3); advance(7000); check("nothing is written to a stick", not os.listdir(real("\\UH1")))
    check("DiPO.exe is called with both signals, and let go at once", not Car.waits and max(int(x) for x in re.findall(r"(?:done|taken in) after (\d+) ms", the_log())) < 20, re.findall(r".* after \d+ ms", the_log()))
    Car.unplug(); advance(600)
    check("the player was let go", Car.player == "none")


def small():
    connected(first_size=False)
    check("an existing 480 session and a pending native request are distinct", now_is("car","size")==(2,1) and picture_size()==Car.UNIT,props)
    press(2,1);expect_mismatch();advance(2300)
    check("the short source is released exactly once",not Decoder.opens and Car.says.count(3)==1 and not props["pictureHeight"],Car.says)
    Car.unplug();advance(1500)
    check("next session is prepared but unconfirmed",now_is("car","size","live","sourceWidth","sourceHeight")== (1,2,0,0,0) and not Decoder.opens,props)
    Car.connect()
    check("new link actually delivers 748x856",until(lambda:props["pictureHeight"]==856,6000) and
          drawn.get("at")==place_of(10,56,748,856) and now_is("sourceWidth","sourceHeight")== (748,856),props)
    check("touch only after genuine frame",not Car.fingers and tap(757,911))


def missing_ui():
    start()
    check("no fallback layout without vehicle UI", not props.get("safeWidth"), props)
    press(1, 1); press(2, 1); advance(800)
    check("no activation or writes without vehicle UI", not (Car.written or Car.says or focus_requests))
    check("missing UI logged", "IVIExtension.dll cannot be loaded" in the_log())


def loan_before_status():
    connected(); live(); advance(350)
    # Original UI has borrowed the screen, but the status tag still says OTHER.
    n=len(Car.says)
    Car.car_takes(2); advance(150)
    check("owner change alone blanks projection", props["live"]==3 and not Decoder.use, (props["live"],Decoder.use))
    Car.menu(1); advance(400); Car.menu(0); advance(200); Car.menu(1); advance(600)
    check("no reactivation across continuous priority changes", len(Car.says)==n and not Car.fingers)
    Car.menu(6); advance(760)
    check("no early reacquisition", len(Car.says)==n)
    check("one resume after normal owner returns", until(lambda: props["live"]==2,4500) and len(Car.says)==n+1)


def native_media():
    connected(); live(); advance(500)
    n=len(Car.says)
    Car.menu(2); advance(2300)
    check("native media screen left alone", len(Car.says)==n and not Decoder.use and props["live"]==3, (Car.says,props["live"],Decoder.use))
    Car.menu(1); advance(350); Car.menu(2); advance(1800)
    check("hangup to native media does not steal screen",len(Car.says)==n and props["live"]==3, Car.says)
    Car.menu(6)
    check("resume once after leaving media",until(lambda:props["live"]==2,5000) and len(Car.says)==n+1,Car.says)


def touch_takeover():
    connected(); live(); advance(300)
    # Simulate the OEM changing both touch rectangles in the same handoff.
    a=(21,100,310,475); b=(32,110,325,470)
    Car.said(0)
    Car.put(Car.INPUT+0xc,*a); Car.put(Car.THREAD+0xf0,*b)
    m=len(Car.written); advance(420)
    values=lambda: (struct.unpack_from("<4I",Car.mem,Car.INPUT+0xc),struct.unpack_from("<4I",Car.mem,Car.THREAD+0xf0))
    check("no coordinate writes over camera",not Car.written[m:] and values()==(a,b), (Car.written[m:],values()))
    Car.menu(6); check("resumes with fresh video",until(lambda:props["live"]==2,4500)); advance(300)
    press(2,0); advance(900)
    check("input and thread restore their own rectangles",values()==(a,b),values())


def delayed_hmi():
    connected(); live(); advance(300)
    emit("notifyWillSetWidgetState()")
    check("immediate transparent page before state arrives",props.get("live")==3 and props.get("pictureHeight")==0, now_is("live","pictureHeight"))
    advance(400)
    check("page stays transparent before Did",props["live"]==3, props["live"])
    Car.menu(1); advance(250); emit("notifyDidSetWidgetState()"); advance(1100)
    check("call still blocks output after Did", props["live"]==3 and not Decoder.use)
    Car.menu(6)
    check("resumes after Did and call release",until(lambda:props["live"]==2,5000))


def short_interruption():
    connected(); live(); advance(300)
    n=len(Car.says)
    Car.menu(0); advance(300)
    Car.menu(6); advance(355)
    Car.menu(1); advance(85)
    Car.menu(6); advance(695)
    check("short call resets debounce after reverse",len(Car.says)==n and props["live"]==3, (Car.says,props["live"]))
    check("resumes once after last handoff",until(lambda:props["live"]==2,5000) and len(Car.says)==n+1)


def startup_priority():
    start(lambda:Car.menu(1)); advance(250)
    check("startup during call never forces activation", not focus_requests, focus_requests)
    emit("fullScreenAsked()"); advance(500)
    check("ignore stale fullscreen events during call",not fullscreen_requests,fullscreen_requests)
    Car.menu(0); advance(350); Car.menu(6); advance(1200)
    emit("fullScreenAsked()")
    check("explicit fullscreen is available after release",len(fullscreen_requests)==1,fullscreen_requests)


def unchanged_display():
    # A spoken prompt with no screen transition is invisible to this display-only
    # process. This checks unsolicited control requests, not the car's mixer.
    connected(); live(); advance(300)
    start_frames=drawn["n"]; n=len(Car.says); m=len(Car.written)
    advance(6200)
    check("uninterrupted video without new screen requests",drawn["n"]>start_frames+100 and len(Car.says)==n,drawn["n"]-start_frames)
    check("unchanged foreground does not cause new writes",not Car.written[m:],Car.written[m:][:4])
    check("no direct audio API calls",not audio_calls,audio_calls)


def sticky_camera():
    connected(); live(); advance(350)
    n=len(Car.says); Car.menu(0); advance(300)
    Car.put(0xC2ADC,6)  # the foreground field updates before the loan ends
    advance(1700)
    check("ordinary status cannot override an outstanding camera loan", props["live"]==3 and len(Car.says)==n and Car.get(Car.SCREEN+0x1c)==2,(Car.says,props["live"]))
    Car.car_takes(0); advance(600)
    check("yield continues during release debounce",len(Car.says)==n)
    check("one recovery after both sources agree",until(lambda:props["live"]==2,5000) and len(Car.says)==n+1)


def prompt_overlay():
    connected(); live(); advance(300)
    n=len(Car.says)
    Car.menu(5); advance(250)
    check("overlay hides Pure even if the video stream continues",props["live"]==3 and not Decoder.use and Car.stream)
    Car.menu(0); advance(200); Car.menu(1); advance(500)
    check("prompt to camera to call gives no extra requests",len(Car.says)==n and not Car.fingers)
    Car.unplug(); advance(450); Car.menu(6); advance(1700)
    check("unplug during call returns to idle", props["live"]==0 and not Decoder.use and len(Car.says)==n, props)


def explicit_media():
    connected(); Car.menu(2); advance(700)
    check("explicit start from native media possible",props["live"]==0 and not Car.says)
    live()
    check("no repeated media requests on unchanged status",len(Car.says)==1)
    Car.menu(1); advance(250); Car.menu(2); advance(2050)
    check("hangup never triggers automatic media takeover",len(Car.says)==1 and props["live"]==3,Car.says)
    Car.menu(6); check("only return to neutral restores video",until(lambda:props["live"]==2,5000) and len(Car.says)==2)


def loan_on_start():
    connected(); Car.car_takes(1); advance(400)
    check("a loan at rest has no controls",props["live"]==3)
    press(2,1); advance(1200)
    check("stale opt-in during loan rejected",not Car.says,Car.says)
    Car.car_takes(0); advance(2000)
    check("no delayed activation after a blocked tap",not Car.says,Car.says)

def calls_and_camera():
    connected(); live()
    for incoming, interrupt in [(1,0),(0,1),(1,5),(1,1)]:
        n=len(Car.says)
        Car.menu(incoming); advance(380)
        Car.menu(6); advance(350)
        Car.menu(interrupt); advance(850)
        check("overlapping call/camera: still suspended",props["live"]==3 and len(Car.says)==n and not Decoder.use)
        Car.menu(6)
        check("single resume after overlap",until(lambda: props["live"]==2,5000) and len(Car.says)==n+1)
        advance(500)


def menu():
    connected()
    w32(Car.QUEUE + 8, 4, 0, 0); soon_done.append((now + 40, lambda: w32(Car.QUEUE + 8, 8, 0, 2))); soon_done.append((now + 90, lambda: w32(Car.QUEUE + 8, 0, 0, 0)))
    live(); advance(1000)
    for name, first, wait in (("the reversing camera", 0, 5000), ("a call", 1, 3000), ("a message over the picture", 5, 2000)):
        n = len(Car.says); Car.menu(first); advance(wait)
        check(name + ": left alone", len(Car.says) == n and Car.get(0xC2ADC) == first, Car.says)
        check(name + ": no picture or decoder", now_is("live","pictureHeight") == (3,0) and not Decoder.use, props)
        started = drawn["n"]
        Car.touch(1, *[(300 + i*10, 350) for i in range(10)]); advance(500); press(3, 1); advance(200)
        check(name + ": no drawing, no touch dispatch", not Car.fingers and drawn["n"] == started)
        Car.menu(6); given = len(Decoder.given); advance(4000)
        check("stale input discarded", not Car.fingers)
        check("and after it the picture comes back", Car.says[n:] == [3] and len(Decoder.given) > given + 60 and Decoder.given[-1] in Car.sent[-3:], (Car.says[n:], len(Decoder.given) - given))
    Car.car_takes(0); advance(1500)
    check("the phone gives the screen back: the page is there again", props["live"] == 0 and Car.says[-1] == 3 and Decoder.freed == 4, (props, Car.says))
    advance(5000); check("and it stays", props["live"] == 0 and not Car.stream)
    live(); Car.menu(3); place(2); advance(1500)
    check("the unit's own CarPlay view comes: nothing is said against it", Car.says[-1] == 3 and Car.get(0xC2ADC) == 3 and Car.stream, Car.says)
    check("the menu was never asked to switch", not Car.asked_menu)


def jam():
    Car.plays = False
    connected(); live(); advance(30000)
    check("a player that does not read does not hold up the picture", len(Decoder.given) > 850 and Decoder.given == Car.sent[:len(Decoder.given)] and Car.lost < 3, (len(Decoder.given), len(Car.sent), Car.lost))
    check("one uninterrupted native session despite stalled reader",
          Decoder.opens==1 and not Decoder.freed and Car.says==[3] and drawn["n"]>850
          and Car.size==(748,856) and not Car.lost, (Car.says,Car.lost,drawn["n"]))


def silent():
    Car.answers = False
    connected(); press(2, 1)
    check("DiPO.exe does not answer", until(lambda: props["live"] == -2, 8000), props)
    check("the screen's owner is as before, and the queue is free", Car.get(Car.SCREEN + 0x1C) == 0 and u32(Car.QUEUE + 16) == 0)
    advance(5000); check("it is not tried again by itself", the_log().count("asking the phone") == 1)


def nothing():
    Car.phone_sends = False
    connected(); press(2, 1)
    check("the phone sends nothing: three tries, then it is said", until(lambda: props["live"] == -3, 60000) and Car.says == [3, 6] * 3, (props, Car.says))
    check("no decoder was asked for", Decoder.comp == 0)


def gone():
    connected(); live(); Car.lives = False; running.remove("DiPO.exe"); advance(3000)
    check("DiPO.exe ends", now_is("car", "live") == (0, 0) and Decoder.freed == 1, props)
    Car.lives = True; running.insert(2, "DiPO.exe"); Car.stop(); Car.begin(); Car.connect()
    check("and is found again", until(lambda: props["car"] == 2 and props["size"] == 0, 5000), props)


def stale():
    connected(); Car.mem[0xD03BC] = 0; Car.menu(3); advance(2000)
    check("the unit's own CarPlay view has the picture", Car.stream and Car.asked_menu)
    n = len(Car.says); press(2, 1)
    check("the menu never said that it is gone: the picture is asked for anew, as it has no beginning", until(lambda: props["live"] == 2, 40000) and Car.says[n:] == [3, 6, 3], (props, Car.says))


def back():
    start(); Car.put(Car.CLIENT + 0x160, *Car.OURS); Car.connect(); advance(700); place(4); advance(500)
    check("the app ended meanwhile, and the iPhone has the full size", now_is("car", "size") == (2, 2), props)
    live()
    check("the menu does not switch to the unit's own CarPlay", len(Car.asked_phone) == 1 and not Car.asked_menu)


def busy():
    connected(); Car.slow = 9000; press(2, 1)
    check("DiPO.exe has something else to do for nine seconds", until(lambda: props["live"] == -2, 8000), props)
    advance(9000); Car.menu(2); advance(3000)
    check("late as it is, it does not ask the phone any more, and the unit's own CarPlay does not come up", not Car.asked_phone and not Car.asked_menu and Car.get(Car.SCREEN + 0x1C) == 0, (Car.asked_phone, Car.says))
    Car.busy = now + 9000; press(2, 1)
    check("nor when it does not even take the call", until(lambda: props["live"] == -2, 8000), props)
    advance(9000); Car.menu(6); advance(3000); check("again nothing comes up", not Car.asked_phone and not Car.asked_menu)
    live()


def leave():
    connected(); live()
    timers.clear(); threads.append(gui); gui.wake, gui.then = now, lambda: 0; advance(3000)
    check("the page is ended: the next iPhone gets the car's own size", picture_size() == Car.UNIT and told() == Car.UNIT[:4], (picture_size(), told()))
    check("and the program does end", "exit 0" in the_log() and gui not in threads)
    check("no mark is left", not os.path.exists(real(HOME + "data\\full-try")))


def own():
    connected(); Car.mem[0xD03BC] = 0; Car.menu(3); advance(3000)
    check("the unit's own CarPlay view asks for the large picture: its player gets none of it", Car.stream and len(Car.sent) > 50 and Car.played == 0 and Car.player == "waits", (len(Car.sent), Car.played, Car.player))


def faster():
    connected(); signal = Car.signal

    def first():
        Car.signal = signal
        if Car.player == "waits": Car.player = "reads"; soon_done.append((now + .5, Car.play))
        else: signal()
    Car.signal = first; live(); advance(5000)
    check("the unit's player is faster once and fails: the picture stays all the same", Car.player == "failed" and drawn["n"] > 100 and Car.lost == 0, (Car.player, drawn, Car.lost))


def tap(x=300, y=400, told=True):
    Car.touches.clear(); Car.touch(1, (x, y), (x, y)); advance(3)
    if told: press(3, 1)
    advance(700); return Car.touches == [(1, x - 10, y - 56), (0, x - 10, y - 56)]


def clock():
    global now
    connected(); live(); got = []
    for wait in (1, 30000, 34000, 40000, 66000, 100, 20000, 131000): now += wait; advance(300); got.append(tap())      # skipped, not run through
    check("taps arrive at any time, though the unit's touch times begin anew every 65.5 seconds", all(got), got)
    place(3); advance(1500); place(4)
    check("ignore tap before first full frame", not tap())
    check("full frame restored after home", drawn["at"] == place_of(10,56,748,856))
    check("and after the home screen", tap())
    Car.unplug(); advance(1500); Car.connect(); advance(1500); press(2, 1); until(lambda: props["live"] == 2, 5000); check("and after the iPhone was unplugged", tap())


def swipes():
    connected(); live(); advance(500); named = lambda: len(Car.fingers)
    way = [(600 - 10 * i, 500) for i in range(40)]; Car.touch(1, *way); advance(1000)
    check("a swipe that the page is not told of arrives whole, and once", Car.touches == [(int(i < 39), x - 10, y - 56) for i, (x, y) in enumerate(way)] and named() == 1, Car.touches)
    check("a tap that the page is not told of does not: it may be the unit's own", not tap(told=False) and named() == 1, Car.touches)
    Car.touch(1, *[(700, 20 + 10 * i) for i in range(40)]); advance(1000)
    check("nor a swipe that comes in from outside the picture", named() == 1, Car.touches)
    advance(5000); press(3, 1); advance(1000)
    check("and those are not passed on later", named() == 1, Car.touches)
    check("then a tap as ever", tap())


def broken():
    connected(); live(); advance(2000); Car.stop(); n = len(Car.sent); advance(300)
    check("a short loss is debounced", props["live"] == 2 and Decoder.opens == 1)
    advance(500)
    check("the stream ends by itself: the page says that it asks again", props["live"] == 1 and props["pictureHeight"] == 0, props)
    check("and the picture is back soon, with touches", until(lambda: props["live"] == 2, 4000) and len(Car.sent) > n and tap(), props)
    Car.phone_sends = False; Car.stop(); advance(3000); Car.unplug(); advance(2000); Car.phone_sends = True; Car.connect()
    check("the iPhone's connection ends too: once it is back, so is the picture, without a tap", until(lambda: props["live"] == 2, 8000), props)


def early():
    start(lambda: Car.put(0xD0390, 2))
    check("no change for a connecting phone without consent", not Car.written and picture_size() == Car.UNIT)
    place(4); press(1, 1); advance(100); Car.connect(); advance(1200)
    check("opt-in before connection", Car.size == (748,856) and now_is("car","size") == (2,2))
    live()


def again():
    def prior():
        Car.put(Car.CLIENT + 0x160, *Car.OURS); Car.connect(); Car.unplug()
        Car.put(Car.CLIENT + 0x160, *Car.UNIT)
    start(prior); advance(1000)
    check("mixed restart state stays unmodified", not Car.written and picture_size() == Car.UNIT)


def quit_app():
    timers.clear(); threads.append(gui); gui.wake, gui.then = now, lambda: 0
    check("GUI exited", until(lambda: gui not in threads, 11000))


def partial():
    connected(False)
    check("second write failed and first was rolled back", Car.failed and told() == Car.UNIT[:4] and Car.get(Car.TOLD + 16) == 60 and props["car"] == -1, props)
    quit_app()
    check("unchanged after exit", told() == Car.UNIT[:4])


def dirty():
    connected(False)
    check("persistent rollback failure is reported", Car.failed and props["car"] == -3, props)
    quit_app()
    check("logged unverified state", "exit with unverified" in the_log())


def closebusy():
    connected(); Car.slow = 9000; press(2, 1); advance(150)
    check("request pending", Car.busy > now)
    quit_app()
    check("busy exit restores sizes and owner", picture_size() == Car.UNIT and told() == Car.UNIT[:4] and Car.get(Car.SCREEN + 0x1C) == 0)
    advance(9500); check("no late request", not Car.asked_phone)


def cancel():
    start(); place(4); press(1,1); press(2,1); advance(500)
    check("opted in while disconnected", picture_size() == Car.OURS)
    press(2,0); advance(500); Car.connect(); advance(1000)
    check("cancel restores original size", Car.size == (748,480) and not Car.says)


def paused_start():
    start(lambda: Car.menu(0)); place(4); press(1,1); press(2,1); advance(500)
    check("no writes with camera up", not Car.written and not Car.says and props["live"] == 3, props)


    Car.menu(6); advance(450)
    check("no resize during release debounce", not Car.written and not Car.says)
    Car.menu(0); advance(400)
    check("second camera interrupts pending resize", not Car.written and not Car.says)


def cold():
    start(); place(4); Car.connect(); advance(1200)
    check("no changes just by restoring a background session", not Car.written and not Car.says and not Decoder.comp and props["size"] == 0)

def icon_ready():
    def full_layout():
        global layout
        layout=(10,56,748,856,10,56,4)
    start(full_layout, resume=False)
    check("initial full launch waits without a second layout request",
          now_is("size","sessionWanted","car","pictureHeight")== (2,1,1,0) and not Car.says and not fullscreen_requests)
    Car.connect()
    check("first native frame without button commands", until(lambda:props.get("pictureHeight")==856,4000)
          and Car.says==[3] and Car.size==(748,856) and tap(757,911))

def icon_ignored():
    start(resume=False); advance(4000)
    check("unanswered launch is not repeated",len(fullscreen_requests)==1 and not Car.written and not Car.says)
    place(4);advance(700)
    check("late grant cannot start a timed-out opening",not props["sessionWanted"] and not Car.written)

def icon_reopen():
    start();place(2);advance(500);place(3);advance(300)
    check("opening the collapsed tile requests one full layout",len(fullscreen_requests)==1 and not Car.written)
    place(4);advance(500)
    check("granted tile waits for the phone",props["sessionWanted"] and now_is("car","size")== (1,2))
    Car.connect()
    check("new phone connects without any button command",until(lambda:props["pictureHeight"]==856,4000) and Car.says==[3])


def camera_loop():
    connected(); live()
    for i in range(8):
        Car.menu(0); advance(300)
        check("reverse suspends", props["live"] == 3 and not Decoder.use and not Car.stream, props)
        n = drawn["n"]; requests = len(Car.says)
        Car.menu(6); advance(300); Car.menu(0); advance(450)
        check("no early re-entry", len(Car.says) == requests and drawn["n"] == n)
        Car.menu(6)
        check("new frames after reverse", until(lambda: props["live"] == 2 and drawn["n"] > n, 5000), props)
        advance(200)
    check("no leaked decoder cycles", Decoder.freed == 8 and len(Car.says) == 9)
    check("touch after reverse", tap())


def camera_during_request():
    connected(); press(2,1); advance(100); Car.menu(0); advance(1300)
    check("camera wins while waiting for first frame", Car.get(0xC2ADC) == 0 and props["live"] == 3 and not Decoder.comp and not drawn.get("n"), props)
    quit_app()
    check("no screen request during shutdown", Car.get(0xC2ADC) == 0 and Car.says == [3])


def other():
    start(); place(4); advance(300); Car.connect(); press(1, 1); press(2, 1); advance(3000)
    check("another DiPO.exe is not touched", now_is("car", "size", "live") == (-2, 0, 0) and not Car.written and not Car.says, (props, Car.written))


def closed():
    start(); place(4); press(1, 1); press(2, 1); advance(3000)
    check("no way in", props["car"] == -1 and not Car.written, props)


def refused():
    start(); place(4); press(1, 1); advance(600)
    check("nothing can be written: said, and nothing more is tried", now_is("car", "size") == (-1, 0), props)
    Car.connect(); advance(700); press(2, 1); advance(3000); check("not by Show CarPlay either", not Car.says and props["live"] == 0)


print("----", STORY)
if STORY in STRESS + FAULTS:
    import random
    exec(compile(open(os.path.join(ROOT, "tests", "stress_cases.py")).read(), "stress_cases.py", "exec"))
    if STORY in STRESS: mix()
    else: globals()[STORY]()
else:
    globals()[STORY]()
check("no direct audio resource calls",not audio_calls,audio_calls)
broken = [hex(a) for a, n in sizes.items() if bytes(uc.mem_read(a + n, 16)) != b"\xA5" * 16]
check("no write behind a block of memory", not broken, broken)
errors = [x for x in the_log().splitlines() if "ERROR" in x or " there is no " in x]
if VERBOSE: print(the_log())
check("no errors in the log but those expected", STORY in ("partial", "dirty", "broken", "silent", "busy", "nothing", "gone", "stale", "other", "closed", "refused") or not errors or STORY in ("out_of_memory", "release_failed", "short_output", "missing_thread", "idle_timeout"), errors[:5])
sys.exit(1 if fails else 0)
