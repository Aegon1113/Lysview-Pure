"""Executed within a single original ARM harness by check_layout.py."""
expected={}
def expect(name,value):
    expected[name]=bool(value)
def active_timers():
    return [t[0] for t in timers.values() if t[1]!=NEVER and t[0] in (5,10)]
def first_view():
    global layout
    layout=(10,56,748,856,10,56,4)
def got_geometry():
    return now_is('safeX','safeY','safeWidth','safeHeight','freeY','layoutState')==(*layout[:4],layout[5],layout[6])
def shown():
    return now_is('live','sessionWanted','sourceWidth','sourceHeight','pictureHeight')==(2,1,748,856,856)

if case.startswith(('reject','block','startup')):
    start(before=first_view,resume=False)
    if case=='block_all':
        expect('reported_unavailable',props.get('car')==-1 and not props.get('sessionWanted') and not Car.says)
        expect('no_live_timer',len(rejections)==4 and not any(t[1]!=NEVER for t in timers.values()))
        place(4)
        advance(1300)
        expect('control_recovered',len(active_timers())==1 and props.get('sessionWanted')==1)
    Car.connect()
    advance(9500)
    expect('native_frame',shown())
    if case.startswith('reject_3_then_did'):
        place(4)
        advance(3900)
        if case.endswith('replug'):
            Car.unplug();advance(1400);Car.connect();advance(3000)
        expect('native_after_did_and_replug',shown())
elif case=='late_open':
    start(resume=False)
    place(4);advance(2000)
    expect('no_expired_entry',not props.get('sessionWanted'))
    press(1,1);press(2,1);advance(900);Car.connect();advance(3100)
    expect('manual_recovery',shown())
else:
    connected();live();place(3);advance(550)
    assert shown()
    if case in ('control_touch','will_wait','did_only','expired_hold_poll'):
        if case=='expired_hold_poll':press(5,1)
        else:emit('fullScreenAsked()')
        if case=='will_wait':
            emit('notifyWillSetWidgetState()')
            first_view()
        elif case=='did_only':
            first_view()
            emit('notifyDidSetWidgetState()')
        elif case=='expired_hold_poll':
            first_view()
            advance(3200)
        advance(600)
        expect('no_native_picture_before_did',props.get('layoutState')!=4 or not props.get('pictureHeight'))
        tap(757,911,told=props.get('layoutState')==4 and props.get('pictureHeight')==856)
        expect('no_full_touch_before_did',not Car.touches)
    elif case in ('manual_poll','auto_poll'):
        Car.unplug();advance(550);Car.connect();advance(600)
        first_view()
        advance(650)
        if case=='manual_poll':
            expect('polled_full_rect', got_geometry())
            # Inject even a late button signal after the UI disabled the button.
            press(1,1);press(2,1)
        advance(1200)
        expect('no_start_before_did',Car.says.count(3)==1 and not props.get('sessionWanted'))
    elif case in ('late_replug' ,'late_replug_retry'):
        Car.unplug();advance(1200);Car.connect();advance(4200)
        if case=='late_replug_retry':
            emit('fullScreenAsked()');advance(100)
    elif case in ('hold_poll','short_poll'):
        if case=='hold_poll':press(5,1)
        else:emit('fullScreenAsked()')
        first_view();advance(600)
        expect('no_native_picture_before_did',not props.get('pictureHeight'))
        tap(757,911,told=props.get('pictureHeight')==856)
        expect('no_full_touch_before_did',not Car.touches)
    elif case=='late_hold':
        press(5,1);advance(3500)
    elif case=='disconnect_pending':
        press(5,1);advance(100)
        Car.unplug();advance(500);Car.connect();advance(900)
    else:raise ValueError(case)
    if case=='will_wait':emit('notifyDidSetWidgetState()')
    else:place(4)
    advance(3000)
    if case=='late_replug':
        expect('no_expired_entry',not props.get('sessionWanted'))
        press(1,1);press(2,1);advance(3000)
    expect('native_frame',shown())
    expect('full_touch_after_did',tap(757,911))

result.update(asked_at=fullscreen_requests,checks=expected,failed=[k for k,v in expected.items() if not v],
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
