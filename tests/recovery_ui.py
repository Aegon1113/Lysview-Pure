"""Extra recovery scenarios for the offline ARM fixture and disconnect/cases.py."""

UI_CASES = [
    "ui_card_grant", "ui_card_denied", "ui_card_expired", "ui_card_unplug", "ui_card_poll",
    "ui_card_cancel", "ui_card_camera", "ui_first_will", "ui_repeat_will",
    "ui_changed_will", "ui_will_camera", "ui_will_resume", "ui_stale_collapse",
]


def ui_recovered(before):
    ok, ms = test_return(before)
    result["ui_ms"] = ms
    check("new native frame and bottom-right contact", ok, props)


def ui_preview(k):
    global layout
    connected(); live(); advance(300); place(3); advance(450)
    s = mark("preview")
    assert s["pictureHeight"] == 856 and s["live"] == 2
    assert drawn["at"] == place_of(8,499,748,397)
    n = len(fullscreen_requests)
    press(5,1); press(5,1); advance(70)
    a = mark("asked")
    check("one full request and no early restart",
          len(fullscreen_requests) == n+1 and a["requests"] == s["requests"]
          and a["opens"] == s["opens"] and not Car.fingers, a)
    if k == "ui_card_grant":
        place(4)
        check("explicit reconnection opens a new decoder", until(lambda:Decoder.opens > s["opens"], 6000))
        ui_recovered(mark("new_decoder"))
        end = mark("confirmed")
        check("one restart only", end["requests"] == s["requests"]+1 and
              end["opens"] == s["opens"]+1 and end["freed"] == s["freed"]+1, end)
    elif k in ("ui_card_denied","ui_card_expired"):
        if k == "ui_card_denied": place(3); advance(150)
        else: advance(3300)
        place(4); advance(650)
        end = mark("late_full")
        check("no pending restart on an unrelated grant", full_after(s) and
              end["requests"] == s["requests"] and end["opens"] == s["opens"], end)
    elif k == "ui_card_poll":
        layout = (10,56,748,856,10,56,4)
        advance(900)
        polled = mark("polled_full")
        check("a polled rectangle is not a reconnect grant", polled["layoutState"] == 4 and
              polled["requests"] == s["requests"] and polled["opens"] == s["opens"], polled)
        emit("notifyDidSetWidgetState()"); advance(950)
        end = mark("unpaired_did")
        check("an unpaired notification cannot restart the stream", end["requests"] == s["requests"] and
              end["opens"] == s["opens"], end)
    elif k == "ui_card_cancel":
        press(2,0); advance(700); place(4); advance(1900)
        end = mark("cancel")
        check("cancel wins over an outstanding long press", not end["sessionWanted"] and
              not end["pictureHeight"] and not Decoder.use and end["requests"] == s["requests"], end)
    elif k == "ui_card_unplug":
        cut(); advance(800); Car.connect(); advance(950)
        waiting = mark("new_phone")
        check("tile cannot start playback", waiting["requests"] == s["requests"] and
              not waiting["pictureHeight"] and not Decoder.use, waiting)
        place(4); ui_recovered(waiting); end = mark("normal_resume")
        check("no extra restart on a new phone", end["opens"] == s["opens"]+1 and
              end["requests"] == s["requests"]+1, end)
    elif k == "ui_card_camera":
        Car.menu(0); advance(240); place(4); advance(1550)
        h = mark("camera")
        check("priority stops pending reconnect", h["live"] == 3 and not h["pictureHeight"] and
              not h["decoder"] and h["requests"] == s["requests"], h)
        Car.menu(6); ui_recovered(h); end = mark("normal_resume")
        check("no extra restart after takeover", end["opens"] == s["opens"]+1 and
              end["requests"] == s["requests"]+1, end)


def ui_missing_notification(k):
    global layout
    if k == "ui_first_will":
        start(); emit("notifyWillSetWidgetState()"); advance(4800)
        press(4,1); advance(300)
        h = mark("no_previous_grant")
        check("no synthesized first grant", h["live"] == 3 and not h["sessionWanted"] and
              not fullscreen_requests and not Car.written, h)
        emit("notifyDidSetWidgetState()"); advance(320)
        check("real first notice still honored", props["live"] == 0 and props["layoutState"] == 3)
        return
    connected(); live(); advance(310)
    old = layout
    emit("notifyWillSetWidgetState()"); advance(45)
    if k == "ui_repeat_will": emit("notifyWillSetWidgetState()")
    if k == "ui_changed_will": layout = (11,60,748,856,11,60,4)
    if k == "ui_will_camera": Car.menu(0); advance(230)
    cut(); advance(800); Car.connect(); advance(900)
    s = mark("during_transition")
    check("never accepts an early grant", s["live"] == 3 and not s["pictureHeight"] and
          s["opens"] == 1 and s["requests"] == 1, s)
    if k in ("ui_repeat_will", "ui_changed_will", "ui_will_camera"):
        advance(5800); press(5,1); press(3,1); advance(250)
        h = mark("held")
        check("no drawing, contacts or new requests without stable authorization",
              h["live"] == 3 and not h["pictureHeight"] and h["draws"] == s["draws"] and
              h["requests"] == s["requests"] and not Car.fingers, h)
        if k == "ui_will_camera":
            Car.menu(6)
        else:
            layout = old
            emit("notifyDidSetWidgetState()")
    ui_recovered(s)
    a = mark("resumed")
    if k in ("ui_will_resume","ui_will_camera"):
        check("verified old layout recovers without a fabricated Did", a["opens"] == 2 and
              a["requests"] == 2 and not fullscreen_requests, a)
        emit("notifyDidSetWidgetState()"); advance(700)
        b = mark("late_did")
        check("late confirmation does not duplicate the session", b["opens"] == a["opens"] and
              b["requests"] == a["requests"] and full_after(a), b)


def ui_stale_collapse():
    connected(); live(); advance(400)
    pending_frames = [x for x in soon_done if x[1].__qualname__ == 'Car.phone_takes.<locals>.picture']
    assert len(pending_frames) == 1
    soon_done.remove(pending_frames[0])
    advance(12000)
    s = mark("stale")
    check("unchanged active stream stays visible and interactive",
          s["pictureHeight"] == 856 and s["live"] == 2 and s["sessionWanted"] and
          Car.says == [3] and tap(757,911), s)
    place(2); advance(1400)
    h = mark("collapsed")
    check("collapse cancels a quiet projection", not h["sessionWanted"] and not h["pictureHeight"] and
          not h["decoder"] and h["outstanding"] == 0, h)
    place(4); advance(2000)
    a = mark("reopened")
    check("reopening does not revive the cancelled stream", a["requests"] == s["requests"] and
          not a["sessionWanted"] and not a["pictureHeight"] and not a["decoder"], a)


def scenario(k):
    assert k in UI_CASES
    if k == "ui_stale_collapse": ui_stale_collapse()
    elif k.startswith("ui_card_"): ui_preview(k)
    else: ui_missing_notification(k)
