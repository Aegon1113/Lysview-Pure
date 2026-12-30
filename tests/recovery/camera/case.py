def record(stage):
    observations.append(dict(time=round(now,2),stage=stage,draws=drawn.get('n',0),decoded=Decoder.made,opens=Decoder.opens,
              layout=props.get('layoutState'),asks=len(fullscreen_requests),cmds=Car.says[:],active=props['sessionWanted'],
              live=props.get('live'),stream=Car.stream,height=props.get('pictureHeight'),touches=Car.touches[:]))
def native_view():
    return now_is('car','layoutState','sessionWanted','live','pictureHeight','sourceWidth','sourceHeight')==(2,4,1,2,856,748,856) and drawn.get('at')==place_of(10,56,748,856)
if kind.startswith('flight_'):
    original_said=Car.said
    def observe_said(v):
        stamps.append(("deliver",now,v))
        original_said(v)
    Car.said=observe_said
connected();live();advance(400)
assert native_view() and Car.says==[3] and not fullscreen_requests
record('original')
tapped=False
if kind.startswith('flight_'):
    Car.menu(0);advance(220);place(3);advance(640)
    assert not Decoder.use and not props['pictureHeight'] and not fullscreen_requests
    record('camera')
    Car.menu(6)
    assert until(lambda:len(fullscreen_requests)==1,3500)
    place(4);record('grant');begin=now
    advance(delay);record('before selection')
    if kind=='flight_media':
        stamps.append(('select',now,Car.get(0xC2ADC)))
        selected=len(stamps)
        Car.menu(2)
    advance(500);record('action plus 500')
    advance(4600);record('action plus 5100')
    tapped=tap(757,911)
    if kind=='flight_media':
        # Queue consumption can occur later than submission. Inspect
        # ordered signal events, including same-tick menu selection.
        assert not any(e[0]=='submit' for e in stamps[selected:])
        assert any(e[0]=='deliver' and e[2]==2 for e in stamps[selected:])
        assert not tapped and not Car.touches and not Car.fingers
        assert not Decoder.use and not props['pictureHeight']
        assert drawn.get('n',0)==observations[1]['draws']
        status='yielded'
    else:
        assert kind=='flight_control' and native_view() and tapped
        assert Car.says==[3,3] and len(fullscreen_requests)==1
        status='resumed'
elif kind in ('late_tile','early_static','ordinary_regrant','early_static_control'):
    if kind=='late_tile':
        Car.menu(0);advance(1100)
        assert not Decoder.use and not props['pictureHeight']
        record('camera')
        Car.menu(6);advance(delay);record('before late shrink')
        place(3);record('tile')
    else:
        paused=kind.startswith('early_static');advance(1200)
        assert native_view()
        place(4);advance(delay);record('after full layout')
        if kind=='early_static_control':
            record('before camera');paused=False;Car.menu(0);advance(60);place(3)
        else:
            place(3);advance(60);record('before camera')
            paused=False;Car.menu(0)
        advance(1250);record('camera')
        assert not Decoder.use and not props['pictureHeight']
        Car.menu(6)
    if until(lambda:len(fullscreen_requests)==1,4500):
        record('request')
        place(4)
    if until(native_view,6000):
        advance(300);tapped=tap(757,911)
    status='resumed' if tapped and native_view() else 'remained in tile' if props['layoutState']==3 else 'no picture'
else:
    Car.menu(0);advance(220);place(3);advance(640)
    assert not Decoder.use and not props['pictureHeight'] and not fullscreen_requests
    record('camera')
    if kind=='media_normal':
        Car.menu(6)
    else:
        Car.car_takes(0);advance(20);Car.menu(3)
    assert until(lambda:len(fullscreen_requests)==1,3500)
    place(4);record('grant')
    advance(delay);record('before action')
    n=Car.says.count(3)
    if kind in ('media','media_normal','media_then_tile'):Car.menu(2)
    if kind=='media_then_tile':
        advance(200);record('before media tile');place(3)
    if kind=='cancel':press(2,0)
    if kind=='call':Car.menu(1)
    advance(200 if kind=='media_then_tile' else 500);record('action plus 500')
    advance(4600);record('action plus 5100')
    if native_view():
        tapped=tap(757,911)
    status='projection request then tile' if kind=='media_then_tile' and Car.says.count(3)>n else 'retook after action' if Car.says.count(3)>n and tapped else 'remained on screen' if tapped else 'yielded'
record('observed')
# Check the complete transition, not just visibility at the end.
events={o['stage']:o for o in observations}
end=events['observed']
assert not events['camera']['height'] and not events['camera']['asks']
if kind.startswith('flight_'):
    assert end['asks']==1 and end['layout']==4
elif 'before action' in events:
    assert status=='yielded' and end['asks']==1 and not end['height']
    assert end['cmds'].count(3)==events['before action']['cmds'].count(3)
    if kind in ('media','media_normal','call'):
        assert end['live']==3 and not tap(757,911) and not Car.touches
    if kind=='media_then_tile':
        assert not events['before media tile']['height'] and end['layout']==3
elif kind=='late_tile' and delay>=1300:
    # New content is already available at the transition. Retain the
    # live preview instead of forcing the user's tile back to fullscreen.
    assert status=='remained in tile' and end['height']==856 and end['live']==2
    assert not end['asks'] and end['draws']>events['tile']['draws']
else:
    assert status=='resumed' and end['asks']==1 and end['height']==856 and tapped
    assert end['draws']>events['camera']['draws'] and end['decoded']>events['camera']['decoded']
    assert events['request']['layout']==3 and not events['request']['height']
assert Decoder.imports>0 and not Decoder.uploads and not Decoder.row_copies
if Car.phone():Car.unplug()
advance(1800)
place(2);advance(1800)
timers.clear()
threads.append(gui)
gui.wake,gui.then=now,lambda:0
assert until(lambda:gui not in threads,11000)
assert Decoder.received==Decoder.released and Decoder.opens==Decoder.freed
assert not Decoder.repeated and not Decoder.stale_draws and not audio_calls and not focus_requests and not fails
