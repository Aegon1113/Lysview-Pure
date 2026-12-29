"""Scenarios executed in the isolated ARM fixture by check_priority.py."""
audit_events = []


def note(stage):
    item = {k: props.get(k) for k in ('live', 'layoutState', 'sessionWanted',
                                      'videoLocked', 'sourceWidth', 'sourceHeight',
                                      'pictureHeight', 'car')}
    item.update(stage=stage, t=round(now), sent=len(Car.sent), drawn=drawn.get('n', 0),
                starts=Car.says.count(3), opened=Decoder.opens, closed=Decoder.freed,
                requests=len(fullscreen_requests))
    audit_events.append(item)
    return item


def restored():
    return (props['live'] == 2 and props['pictureHeight'] == 856 and props['layoutState'] == 4
            and props['sourceWidth'] == 748 and props['sourceHeight'] == 856
            and len(Car.sent) > last['sent'] and drawn['n'] > last['drawn'])


def loan(code, ms):
    Car.menu(code)
    advance(ms)
    h = note('status_' + str(code))
    check('no input or drawing over priority', not Decoder.use and not h['pictureHeight'] and not Car.fingers)
    check('no extra projection or window activation', h['starts'] == 1 and not h['requests'])


connected()
live()
advance(2700)  # The initial launch retry must not explain resumption.
note('active')
if case == 'call_in_tile_replug':
    place(3)
    advance(350)
loan(2 if case == 'full_media' else 0 if case.startswith('camera') else 1, 700)
if case in ('call_camera', 'call_reverse_call'):
    loan(0, 400)
if case in ('camera_call', 'camera_call_tile', 'camera_call_media', 'call_reverse_call'):
    loan(1, 480)
if case.endswith('popup'):
    loan(5, 480)
if case.endswith('media') and case != 'full_media':
    loan(2, 1500)
if case in ('call_tile', 'camera_call_tile'):
    place(3)
    advance(350)
if case in ('call_detach', 'call_replug', 'call_in_tile_replug'):
    Car.unplug()
    advance(1000)
    if case != 'call_detach':
        Car.connect()
        advance(1800)
if case == 'call_cancel':
    press(2, 0)
    advance(800)
if case in ('call_return_call', 'call_return_camera'):
    Car.menu(6)
    advance(570)
    loan(1 if case == 'call_return_call' else 0, 300)
advance(3000)
last = note('end_priority')
check('no start before handback', not Decoder.use and not last['pictureHeight']
      and not last['requests'] and last['starts'] == 1)
if test_mode != 'normal':
    check('fault only after clean release', Decoder.opens == Decoder.freed == 1 and not fault_times)
Car.menu(6)
advance(640)
check('no early restart', Car.says.count(3) == 1 and not fullscreen_requests)
if case == 'call_release_tile':
    place(3)
    advance(600)
if case == 'call_in_tile_replug':
    got = until(lambda: len(fullscreen_requests) == 1, 3000)
    note('replug_grant')
    if got:
        place(4)
if test_mode in ('abort', 'double'):
    check('first open failed', until(lambda: len(fault_times) == 1, 5000))
    note('first_failure')
    if test_mode == 'abort':
        press(2, 0)
    advance(10000)
    expected = 'abort' if test_mode == 'abort' else 'stop'
    count = 1 if test_mode == 'abort' else 2
    check('no retry loop or retry after cancel',
          len(fault_times) == count and Car.says.count(3) == 1 + count)
    check('stopped with no old input', not props['sessionWanted'] and not Decoder.use
          and not props['pictureHeight'] and not tap(757, 911))
    if test_mode == 'double':
        check('decoder error reported after two failures', props['live'] == -4)
    outcome = expected if not fails else 'unexpected'
elif case in ('call_detach', 'call_cancel', 'call_tile', 'camera_call_tile', 'call_release_tile'):
    expected = 'yield'
    advance(4600)
    ok = not Decoder.use and not props['pictureHeight'] and Car.says.count(3) == 1
    outcome = expected if ok else 'unexpected'
    check('no undesired projection', ok)
else:
    expected = 'resume'
    ok = until(restored, 10500)
    if ok:
        advance(300)
        ok = restored() and tap(757, 911) and restored()
    outcome = expected if ok else 'missing'
    check('fresh frame + corner touch', ok)
    check('one return plus one retry only on error',
          len(fault_times) == int(test_mode == 'fault') and Car.says.count(3) == 2 + len(fault_times))
check('one grant only when replugged from a tile', len(fullscreen_requests) == int(case == 'call_in_tile_replug'))
check('direct path with no texture upload', Decoder.imports > 0 and not Decoder.row_copies and not Decoder.uploads)
end = note('end')
if Car.phone():
    Car.unplug()
advance(1800)
place(2)
advance(1400)
timers.clear()
threads.append(gui)
gui.wake, gui.then = now, lambda: 0
closed = until(lambda: gui not in threads, 11000)
note('closed')
drained = (closed and Decoder.received == Decoder.released and Decoder.opens == Decoder.freed
           and not Decoder.repeated and not Decoder.stale_draws)
check('drained', drained)
check('no direct audio or focus', not audio_calls and not focus_requests)
result = dict(events=audit_events, outcome=outcome, expected=expected, starts=end['starts'],
              requests=end['requests'], drained=drained, faults=len(fault_times))
