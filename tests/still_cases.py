"""Executed by check_handback.py with the original ARM simulation initialized."""
expected={}
def expect(key,x): expected[key]=bool(x)
def frame():
    return now_is('car','live','sessionWanted','pictureHeight','sourceWidth','sourceHeight')==(2,2,1,856,748,856)
def save(k):
    snapshot={p:props.get(p) for p in ('car','live','layoutState','pictureHeight','sessionWanted','sourceWidth','sourceHeight','videoLocked')}
    snapshot.update(at=round(now,2), sent=len(Car.sent),given=len(Decoder.given),draws=drawn.get('n',0),
                    streams=Car.stream, starts=Car.says.count(3),opens=Decoder.opens)
    result[k]=snapshot
def expected_tap(key,told=True,accepted=True):
    good=tap(757,911,told)
    result[key]=list(Car.touches)
    expect(key,good if accepted else not Car.touches)
def first_view():
    global layout
    layout=(10,56,748,856,10,56,4)
start(first_view,resume=False)
Car.connect()
if case in ('no_first_frame','wait_for_idr'):
    if case=='no_first_frame': still=True
    assert until(lambda: Car.stream,3500)
    advance(6900 if case=='no_first_frame' else 700)
    save('no_frame')
    expect('never_show_before_decoding',not props.get('pictureHeight') and not drawn.get('n'))
    expected_tap('blocked_before_decoding',accepted=False)
    expect('still_requesting',Car.says==[3] and not fullscreen_requests and not props.get('pictureHeight'))
    still=False
    permit_key=True
    expect('fresh_start',until(frame,5200))
    permit_key=False
    advance(250)
    expected_tap('accepted_after_frame')
else:
    assert until(frame,4000)
    advance(350)
    assert Car.size==(748,856) and Car.says==[3]
    if case=='tile_idle':
        place(3)
        advance(350)
        assert frame() and props['layoutState']==3
    still=case!='moving'
    advance(240) # drain the previous output, stay in the original session
    assert frame()
    save('before_idle')
    event_start=len(observations)
    interval={'moving':6800, 'five_seconds':5000, 'six_seconds':6100, 'fifteen_seconds':15000,'one_minute':66000}.get(case,7800)
    result['pause_ms']=interval
    advance(interval)
    save('after_idle')
    if still:
        expect('fixture_is_quiet',len(Car.sent)==result['before_idle']['sent'] and len(Decoder.given)==result['before_idle']['given'])
        expect('no_extra_redraws',drawn['n']==result['before_idle']['draws'])
    else:
        expect('fixture_is_playing',drawn['n']>result['before_idle']['draws']+100)
    expect('still_frame_active',frame())
    expect('no_blank_or_stale_transition',not any((p=='live' and v!=2) or (p=='pictureHeight' and v!=856) for _,p,v in observations[event_start:]))
    expect('no_restarts',Car.says==[3] and Decoder.opens==1 and not fullscreen_requests and Car.stream and not Decoder.freed)
    if case in ('moving','five_seconds','six_seconds','fifteen_seconds','one_minute','direct_bgra','upload','page_turn'):
        if case=='fifteen_seconds':
            # An externally scheduled Qt repaint must still have the retained image.
            for _ in range(3):
                emit('afterRendering()'); emit('frameSwapped()'); advance(50)
            expect('repaint_without_a_packet',drawn['n']==result['after_idle']['draws']+3 and frame()
                   and len(Car.sent)==result['after_idle']['sent'])
            save('repaint')
        expected_tap('first_press')
        if case=='page_turn':
            expect('exactly_one_frame_from_tap',len(page_frames)==1 and len(Car.sent)==result['after_idle']['sent']+1 and drawn['n']>result['after_idle']['draws'] and frame())
            save('after_page_turn')
        else:
            expect('tap_without_new_image_keeps_page',frame())
    elif case=='unowned_press':
        expected_tap('no_qml_event',told=False,accepted=False)
        expected_tap('authorized_press')
    elif case=='tile_idle':
        expected_tap('tile_touch_blocked',accepted=False)
        expect('tile_remains_home',props['layoutState']==3 and not fullscreen_requests and Car.says==[3])
    elif case=='tile_back':
        place(3);advance(200)
        expected_tap('tile_touch_blocked',accepted=False)
        place(4);advance(80)
        expected_tap('no_old_fullscreen_frame',accepted=False)
    elif case in ('camera','call'):
        Car.menu(0 if case=='camera' else 1);advance(420)
        save('priority')
        expect('yield_to_system',props['live']==3 and not props['pictureHeight'] and not Decoder.use and not fullscreen_requests)
        expected_tap('priority_blocks_input',accepted=False)
        still=False
        Car.menu(6)
    elif case=='unplug':
        Car.unplug();advance(650)
        save('unplugged')
        expect('detached',not props.get('pictureHeight') and not Decoder.use and not Car.phone())
        expected_tap('detached_input',accepted=False)
        still=False
        Car.connect()
    elif case=='stream_ended':
        Car.stop();advance(220)
        expected_tap('stream_off_input',accepted=False)
        expect('stream_off_detected',until(lambda: props.get('pictureHeight')==0 and Car.says.count(3)>=2,6000))
        save('stopped')
    still=False
    baseline=result['after_idle']['draws']
    expect('new_frame',until(lambda:frame() and drawn['n']>baseline,7000))
    if case!='tile_idle':
        expected_tap('new_fullscreen_touch')
    else:expected_tap('no_tile_touch',accepted=False)
    if case not in ('camera','call','unplug','stream_ended'):
        expect('one_session',Car.says==[3] and Decoder.opens==1 and not fullscreen_requests)
    else:
        expect('one_recovery',Car.says.count(3)==2)
save('final')
result.update(observations=list(observations),stale=any(k=='live' and v==-5 for _,k,v in observations),
              checks=expected, failed=[k for k,v in expected.items() if not v],
              starts=Car.says.count(3),requests=list(Car.says),opens=Decoder.opens,
              copies=Decoder.row_copies,uploads=Decoder.uploads)
place(2);advance(1800)
timers.clear()
threads.append(gui)
gui.wake,gui.then=now,lambda:0
assert until(lambda:gui not in threads,11000)
assert Decoder.received==Decoder.released and Decoder.opens==Decoder.freed
assert not Decoder.repeated and not Decoder.stale_draws and not audio_calls
if STORY!='show': assert not Decoder.row_copies and not Decoder.uploads
else: assert Decoder.uploads
assert all(bytes(uc.mem_read(a+n,16))==b"\xA5"*16 for a,n in sizes.items())
result.update(closed=True)
