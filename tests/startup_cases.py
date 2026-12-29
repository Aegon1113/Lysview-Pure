"""Executed within a single original ARM harness by check_startup.py."""
expected={}
def expect(name,value):
    expected[name]=bool(value)
def active_timers():
    return [t[0] for t in timers.values() if t[1]!=NEVER and t[0] in (5,10)]
def first_view():
    global layout
    layout=(14,120,748,856,14,120,4) if case=='early_shift' else (10,56,748,856,10,56,4)
    if case=='early_tile':layout=(8,320,748,576,8,499,3)
def got_geometry():
    return now_is('safeX','safeY','safeWidth','safeHeight','freeY','layoutState')==(*layout[:4],layout[5],layout[6])
def shown():
    return now_is('live','sessionWanted','sourceWidth','sourceHeight','pictureHeight')==(2,1,748,856,856)

if case.startswith(('early_','reject_')) or case=='startup':
    start(before=first_view,resume=case=='early_tile')
    if case=='early_will':
        expect('no_early_request',not Car.says and not props.get('pictureHeight'))
        emit('notifyDidSetWidgetState()')
    # Long enough to cover the end of the normal six-second layout watch.
    advance(7600)
    result['at_start']={k:props.get(k) for k in ('safeX','safeY','safeWidth','safeHeight','freeY','layoutState','car','live')}
    expect('initial_geometry',got_geometry())
    expect('timer_retried',len(rejections)==reject_first)
    expect('one_control_timer',len(active_timers())==1)
    if case=='early_tile':
        expect('restored_tile_quiet',not props.get('sessionWanted') and not fullscreen_requests)
        press(4,1)
        advance(200)
        expect('one_manual_request',len(fullscreen_requests)==1)
        place(4)
        advance(900)
    expect('ready',now_is('sessionWanted','size','car')==(1,2,1))
    Car.connect()
    advance(3500)
    expect('native_frame',shown())
    expect('one_start',Car.says.count(3)==1)
    expect('one_live_timer',len(active_timers())==1)
    if shown() and got_geometry():
        Car.touches.clear()
        Car.touch(1,(layout[0]+747,layout[1]+855),(layout[0]+747,layout[1]+855))
        advance(3);press(3,1);advance(430)
    expect('bottom_right',Car.touches==[(1,747,855),(0,747,855)])
else:
    connected(); live(); place(3); advance(500)
    assert shown() and got_geometry() and not fullscreen_requests and Car.says==[3]
    if case.startswith('hold'):press(5,1)
    else:emit('fullScreenAsked()')
    advance(60)
    expect('one_initial_request',len(fullscreen_requests)==1)
    if case in ('hold_tap','tap_tap'):emit('fullScreenAsked()')
    if case=='hold_hold':press(5,1)
    if case in ('hold_timeout','tap_timeout'):
        advance(3300);emit('fullScreenAsked()')
    if case in ('hold_denied','tap_denied'):
        place(3);advance(300);emit('fullScreenAsked()')
    if case=='hold_cancel':press(2,0);advance(500)
    if case=='hold_unplug':Car.unplug();advance(700)
    expect('request_count',len(fullscreen_requests)==(2 if case.endswith(('timeout','denied')) else 1))
    result['before_did']=list(Car.says)
    expect('no_premature_restart',Car.says.count(3)==1)
    place(4);advance(3000)
    resume=case not in ('hold_cancel','hold_unplug')
    restart=case in ('hold','hold_tap','hold_hold')
    expect('restart_count',Car.says.count(3)==1+int(restart))
    if resume:
        expect('native_frame',shown() and got_geometry())
        expect('bottom_right',tap(757,911))
    else:expect('cancel_or_detach',not Decoder.use and not props.get('pictureHeight'))
result.update(checks=expected,failed=[k for k,v in expected.items() if not v],
              requests=len(fullscreen_requests),starts=Car.says.count(3),rejected_at=rejections,
              active=active_timers(),opens=Decoder.opens)
place(2);advance(1800)
timers.clear()
threads.append(gui)
gui.wake,gui.then=now,lambda:0
assert until(lambda:gui not in threads,11000)
assert Decoder.received==Decoder.released and Decoder.opens==Decoder.freed
assert not Decoder.repeated and not Decoder.stale_draws
assert not Decoder.row_copies and not Decoder.uploads
assert all(bytes(uc.mem_read(a+n,16))==b'\xA5'*16 for a,n in sizes.items())
result.update(closed=True)
