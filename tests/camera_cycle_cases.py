"""Loaded into the application simulator by check_camera_cycles.py."""
snapshots = []


def record(stage):
    snapshot = dict(stage=stage, t=round(now, 2), asks=len(fullscreen_requests),
                    requests=Car.says[:], opens=Decoder.opens, decoded=Decoder.made,
                    draws=drawn.get('n', 0), touch=Car.touches[:])
    for key in ('live', 'pictureHeight', 'layoutState', 'sessionWanted', 'videoLocked'):
        snapshot[key] = props.get(key)
    snapshots.append(snapshot)
    return snapshot


def closed(stage):
    check(stage, not Decoder.use and not props['pictureHeight'] and not Car.fingers and not Car.touches)
    return record(stage)


def reverse_again():
    previous = len(fullscreen_requests)
    Car.menu(0)
    advance(200)
    if case != 'granted_direct':
        place(2 if case == 'granted_hide' else 3)
    advance(800)
    if case == 'granted_cancel_during':
        press(2, 0)
    if case == 'granted_unplug':
        Car.unplug()
        advance(270)
    check('camera takes priority', len(fullscreen_requests) == previous)
    latest = closed('second_camera')
    if case != 'granted_held':
        Car.menu(6)
    if case == 'granted_hide':
        advance(1300)
        check('no request while hidden', len(fullscreen_requests) == previous)
        place(3)
    return latest


def fresh():
    return (now_is('layoutState', 'safeWidth', 'safeHeight', 'car', 'live', 'sourceWidth',
                   'sourceHeight', 'pictureHeight', 'videoLocked') == (4, 748, 856, 2, 2, 748, 856, 856, 0)
            and Decoder.made > last['decoded'] and drawn.get('n', 0) > last['draws']
            and drawn.get('at') == place_of(10, 56, 748, 856) and Car.stream and Car.phone())


connected()
live()
advance(400)
record('full')
Car.menu(0)
advance(220)
if not case.startswith('keeping_'):
    place(3)
advance(640)
last = closed('camera')
check('no layout acquisition during initial camera', not fullscreen_requests)
Car.menu(6)
asks = 0
if case.startswith('later_'):
    assert until(lambda: props['live'] == 0, 1500)
    record('released')
    if case in ('later_call', 'later_media'):
        Car.menu(1 if case == 'later_call' else 2)
        advance(550)
        Car.menu(6)
        advance(550)
    elif case == 'later_invalid':
        layout = (10, 56, 748, 480, 10, 56, 4)
        emit('notifyWillSetWidgetState()')
        advance(100)
        emit('notifyDidSetWidgetState()')
        advance(300)
    elif case == 'later_cancel':
        press(2, 0)
        advance(150)
    else:
        place(2)
        advance(7000 if case == 'later_expiry' else 1050)
    place(4)
elif case.startswith('ready_'):
    assert until(lambda: props['live'] == 0, 1500)
    record('released')
    if case != 'ready_pair':
        Car.car_takes(1 if case == 'ready_loan' else 2)
        advance(120)
    if case == 'ready_cancel':
        press(2, 0)
    if case == 'ready_unplug':
        Car.unplug()
        advance(270)
    if case == 'ready_call':
        Car.menu(1)
        advance(540)
        Car.menu(6)
    elif case == 'ready_no_camera':
        Car.car_takes(0)
    elif case != 'ready_held':
        last = reverse_again()
    if resume:
        asks = 1
        if until(lambda: len(fullscreen_requests) == asks, 3300):
            place(4)
else:
    if case.startswith('keeping_'):
        assert until(lambda: props['live'] != 3, 1500)
        advance(120)
    else:
        asks = 1
        assert until(lambda: len(fullscreen_requests) == 1, 3500)
        closed('request')
    if case.startswith('paired_'):
        if case == 'paired_media':
            pass  # The tile keeps the same layout while the OEM switches pages.
        elif case.startswith('paired_480'):
            layout = (10, 56, 748, 480, 10, 56, 4)
            emit('notifyWillSetWidgetState()')
            advance(100)
            emit('notifyDidSetWidgetState()')
        elif case.startswith('paired_single'):
            layout = (10, 56, 748, 856, 10, 56, 4)
            emit('notifyDidSetWidgetState()')
        else:
            place(2)
        advance(130)
        closed('intermediate')
        check('one pending grant only', Car.says == [3] and len(fullscreen_requests) == 1)
        if case == 'paired_late':
            advance(3100)
        if case == 'paired_cancel':
            press(2, 0)
            advance(150)
        if case in ('paired_call', 'paired_media', 'paired_hidden_media'):
            Car.menu(1 if case == 'paired_call' else 2)
            advance(500)
            Car.menu(6)
            advance(1100)
        if case == 'paired_hidden_invalid':
            layout = (10, 56, 748, 480, 10, 56, 4)
            emit('notifyWillSetWidgetState()')
            advance(100)
            emit('notifyDidSetWidgetState()')
        elif not case.endswith('_only'):
            place(4)
    else:
        if case.startswith('granted_'):
            if case == 'granted_slow':
                advance(2760)
            place(4)
            delay = case.split('_')[-1]
            advance(int(delay) if delay.isnumeric() else 130)
            if delay != '800':
                check('first grant has not yet drawn', not props['pictureHeight'])
        if case in ('waiting_loan', 'granted_owner', 'keeping_owner'):
            Car.car_takes(2)
            advance(120)
        if case == 'waiting_will':
            emit('notifyWillSetWidgetState()')
            advance(50)
        if case == 'waiting_late':
            advance(3300)
        if case in ('granted_cancel', 'waiting_cancel', 'keeping_cancel'):
            press(2, 0)
            advance(120)
        if case in ('granted_call', 'waiting_call', 'keeping_call'):
            Car.menu(1)
            advance(200)
        record('before_second')
        last = reverse_again()
        if case != 'granted_direct' and (resume or case in ('granted_no_grant', 'granted_late', 'granted_cancel_pending')):
            asks += 1
            if until(lambda: len(fullscreen_requests) == asks, 3300):
                closed('second_request')
                if case == 'granted_late':
                    advance(3300)
                if case == 'granted_cancel_pending':
                    press(2, 0)
                    advance(120)
                if case != 'granted_no_grant':
                    place(4)
                if case == 'granted_third':
                    advance(120)
                    last = reverse_again()
                    asks += 1
                    if until(lambda: len(fullscreen_requests) == asks, 3300):
                        place(4)
record('waiting')
ok = until(fresh, 8500)
if ok:
    advance(230)
    check('native touch after presentation', fresh() and tap(757, 911) and fresh())
    check('latest frame', bool(Decoder.given) and Decoder.given[-1] in Car.sent[-3:])
else:
    closed('no_frame')
    check('no unconfirmed restart', Car.says.count(3) == last['requests'].count(3))
check('expected recovery' if resume else 'expected yield', ok == resume)
check('one request per eligible release', len(fullscreen_requests) == asks)
check('native direct rendering', Decoder.imports and not Decoder.row_copies and not Decoder.uploads)
record('end')
if Car.phone():
    Car.unplug()
advance(1800)
place(2)
advance(1400)
timers.clear()
threads.append(gui)
gui.wake, gui.then = now, lambda: 0
exited = until(lambda: gui not in threads, 11000)
record('exit')
check('exit and resources', exited and Decoder.received == Decoder.released and
      Decoder.opens == Decoder.freed and not Decoder.repeated and not Decoder.stale_draws)
check('no direct audio or focus', not audio_calls and not focus_requests)
