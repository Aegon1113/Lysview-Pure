"""Loaded into test_unit.py's ARM simulator. Every scenario has its own process."""
def mix():
    global scheduler
    seed = int(STORY.split("_")[1])
    rng = random.Random(seed)
    scheduler = random.Random(seed + 2400)
    cycles = int(os.environ.get("PURE_CYCLES", "250"))
    assert 1 <= cycles <= 1000
    connected(); live()
    baseline = len(threads)
    snapshots, recoveries, pauses = [], [], []
    for i in range(cycles):
        Decoder.delay = rng.choice([0, 15, 33, 55, 90])
        advance(rng.randint(4, 180))
        first = (seed + i) % 2
        n = len(Car.says)
        start_at = now
        Car.menu(first)
        assert until(lambda: props["live"] == 3, 150), (i, "not paused", props)
        pauses.append(now - start_at)
        frames = drawn["n"]
        advance(rng.randint(20, 130))
        Car.menu(6); advance(rng.randint(20, 730))
        Car.menu(1-first); advance(rng.randint(60, 240))
        assert props["live"] == 3 and len(Car.says) == n and drawn["n"] == frames, (i, "old frame or early resume")
        assert not Decoder.use and Decoder.received == Decoder.released, (i, "buffer leak")
        assert len(threads) == baseline and not held and not any(locks.values()), (i, "threads or locks")
        snapshots.append((sum(sizes.values()), len(files), len(sizes)))
        Car.menu(6); start_at = now
        assert until(lambda: props["live"] == 2 and drawn["n"] > frames, 5000), (i, "no video", props)
        recoveries.append(now - start_at)
        assert len(Car.says) == n + 1 and Decoder.opens == i + 2, (i, "unexpected restart")
    Car.menu(0); advance(400); quit_app()
    print("METRIC", STORY, "cycles", cycles, "interrupts", cycles*2, "opens", Decoder.opens,
          "frees", Decoder.freed, "buffers", Decoder.received, Decoder.released,
          "heap_pause_first_last_max", snapshots[0][0], snapshots[-1][0], max(s[0] for s in snapshots),
          "handles_first_last", snapshots[0][1], snapshots[-1][1], "threads", baseline,
          "max_pause_ms", max(pauses), "recovery_range_ms", min(recoveries), max(recoveries))
    check("all handles and OMX buffers released", Decoder.opens == Decoder.freed == cycles+1 and
          Decoder.received == Decoder.released and not Decoder.repeated)
    check("steady simulated allocations after warmup", len(set(snapshots[8:])) <= 1, snapshots[-3:])
    check("no unsolicited touch or player failure", not Car.fingers and Car.player == "none" and not Car.lost)

def old_session():
    connected(); live()
    info = (Decoder.comp, Decoder.cookie, Decoder.free_out[0])
    Car.menu(0); advance(300); Car.menu(1); advance(100); Car.menu(6)
    assert until(lambda: Decoder.opens == 2 and props["live"] == 2, 5000)
    check("simulator reused handle address", info[0] == Decoder.comp)
    return info

def late_output():
    comp, tag, out = old_session()
    pending.append((u32(Decoder.cb + 8), (comp, tag, out)))
    advance(200)
    check("late buffer not sent to next decoder", not Decoder.repeated, Decoder.repeated)
    Car.menu(0); advance(300)
    check("late callback did not prevent closing", Decoder.freed == 2)

def late_state():
    comp, tag, _ = old_session()
    pending.append((u32(Decoder.cb), (comp, tag, 0, 0, 1, 0)))
    advance(30); Car.menu(1); advance(300)
    check("late loaded event ignored during new session", Decoder.freed == 2)

def duplicate_output():
    connected(); live(); advance(200)
    check("duplicate callback discarded", Decoder.trouble and not Decoder.repeated, Decoder.repeated)
    Car.menu(0); advance(300)
    check("decoder released", Decoder.freed == 1)

def short_output():
    connected(); Decoder.suppress = True
    press(2, 1); advance(870)
    check("truncated NV12 output never drawn", Decoder.made > 0 and not drawn.get("n"), drawn.get("n"))
    Decoder.suppress = False
    check("complete output resumes", until(lambda: props["live"] == 2 and drawn.get("n"), 2000))

def partial_frame():
    connected(); Decoder.suppress = True
    press(2, 1); advance(850)
    check("no predicted frame before keyframe", len(Car.sent) > 1 and not Decoder.given, len(Decoder.given))
    Decoder.suppress = False
    check("new keyframe unblocks decoding", until(lambda: props["live"] == 2 and drawn.get("n"), 2000))

def slow_idle():
    connected(); live(); Decoder.stall = True
    Car.menu(0); advance(110); Car.menu(6); advance(1090)
    check("no reacquisition during idle drain", Decoder.use and len(Car.says) == 1 and props["live"] == 3, (props["live"], Car.says))
    Decoder.stall = False
    check("resumed once after drain", until(lambda: Decoder.opens == 2 and props["live"] == 2, 4000) and len(Car.says) == 2)

def out_of_memory():
    connected(); Decoder.fail_alloc = True; press(2, 1); advance(1300)
    check("allocation failure ends projection", Decoder.trouble and props["live"] == -4 and not Decoder.use, props)
    Car.menu(0); advance(200); Car.menu(6); advance(1300)
    press(1,1); press(2,1)
    check("manual retry possible after transient allocation failure", until(lambda: props["live"] == 2, 5000), props)
    Car.menu(0); advance(300)
    check("all buffers released after retry", Decoder.received == Decoder.released)

def release_failed():
    connected(); live()
    Car.menu(0); advance(300); Car.menu(6); advance(2400)
    check("single-handle provider rejects replacement without a retry loop", Decoder.trouble and Decoder.opens == 1 and
          Decoder.denied == 1 and Decoder.retained_count()==10 and Decoder.check_retained() and not Decoder.freed and props["live"] == -4 and props["videoLocked"] == 1,
          (Decoder.opens, Car.says, props))

def hold_copy():
    connected(); live(); Decoder.stall = True
    assert until(lambda: Decoder.trouble, 500)
    Car.menu(0); advance(100)
    frames = drawn["n"]
    check("no free under active copy", Decoder.use and not Decoder.released and props["live"] == 3)
    Car.menu(1); advance(550)
    check("drained without stale frame", not Decoder.use and Decoder.freed == 1 and drawn["n"] == frames)
    Car.menu(6)
    check("new session after held copy", until(lambda: props["live"] == 2 and drawn["n"] > frames, 5000))

def missing_thread():
    connected(); press(2, 1); advance(1600)
    check("no decoder without output worker", Decoder.trouble and not Decoder.use and props["live"] == -4, props)
    Car.menu(0); advance(300)
    check("camera still takes priority", props["live"] == 3)

def slow_render():
    connected(); live(); Decoder.stall = True
    assert until(lambda: Decoder.trouble, 500)
    Car.menu(0); advance(140); Car.menu(6)
    assert until(lambda: Decoder.opens == 2 and props["live"] == 2, 1600)
    advance(750)
    check("old render was dropped after a complete stop/start", Decoder.render not in threads and
          not Decoder.stale_draws and now - drawn["when"] < 100, Decoder.stale_draws)

def context_loss():
    connected(); live()
    Car.menu(0); advance(150)
    Decoder.gpu_valid = False
    Car.menu(1); advance(120); Car.menu(6); advance(1900)
    check("GL resources recreated before resumed draw", Decoder.gpu_valid and not Decoder.stale_draws and
          props["live"] == 2 and now - drawn["when"] < 100, Decoder.stale_draws)

def repeat_resume():
    connected(); live()
    for i in range(50):
        Car.menu(i % 2); advance(90)
        assert props["live"] == 3 and not Decoder.use
        Car.menu(6)
        assert until(lambda: props["live"] == 2, 3000)
        advance(1)
    Car.menu(0); advance(300)
    check("50 interruptions immediately after first frame", Decoder.opens == Decoder.freed == 51 and
          Decoder.received == Decoder.released and not Decoder.repeated and props["live"] == 3)

def idle_timeout():
    connected(); live(); Decoder.stall = True
    Car.menu(0); advance(130); Car.menu(6); advance(2200)
    check("never reclaim before late idle confirmation", props["live"] == 3 and
          Decoder.opens == 1 and not Decoder.released and len(Car.says) == 1, (props, Car.says))
    Decoder.stall = False
    check("a matching late confirmation drains before reopening", until(lambda: props["pictureHeight"]==856,4000)
          and Decoder.freed==1 and Decoder.opens==2 and not Decoder.repeated and not props["videoLocked"]
          and "late shutdown confirmation" in the_log())

def split_config():
    connected(); live()
    check("separate SPS and PPS both reach the first keyframe", Decoder.given[0] == b"".join(Car.sent[:3]),
          Decoder.given[0][:40])

def large_packet():
    connected(); live()
    peak = [a for a, size in sizes.items() if size == 196608]
    check("large IDR required oversized storage", len(peak) == 1 and len(Decoder.given[0]) > 180000)
    Car.menu(0); advance(200)
    check("oversized compressed packet released on stop", not set(peak).intersection(sizes) and not Decoder.use)
    Car.menu(6)
    check("next large frame recovers", until(lambda: props["live"] == 2, 5000))

def input_backlog():
    connected(); live()
    Decoder.ready = now + 1700
    advance(260)
    check("input queue filled", len(Decoder.inputs) == 4)
    Car.menu(1); advance(155); Car.menu(0); advance(110)
    check("cancel input wait and release on interruption", not Decoder.use and props["live"] == 3, Decoder.use)
    Decoder.ready = now
    Car.menu(6)
    check("backlog does not prevent restart", until(lambda: props["live"] == 2, 5000))
