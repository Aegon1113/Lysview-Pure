"""Transient camera and HMI events in test_unit.py's simulated process."""
snapshots=[]
def mark(stage):
    p={k:props.get(k) for k in ('safeX','safeY','safeWidth','safeHeight','freeY','layoutState','car','live','sessionWanted','videoLocked','sourceWidth','sourceHeight','pictureHeight')}
    p.update(t=round(now,2),stage=stage, asks=len(fullscreen_requests),starts=Car.says.count(3),commands=list(Car.says),
            opens=Decoder.opens,freed=Decoder.freed,decoded=Decoder.made,draws=drawn.get('n',0),
            viewport=drawn.get('at'),active=bool(Decoder.use),outstanding=Decoder.received-Decoder.released,
            sent=len(Car.sent),fingers=len(Car.fingers))
    snapshots.append(p)
    return p
def layout_event(l,will=True,did=True,delay=100):
    global layout
    layout=l
    if will:emit('notifyWillSetWidgetState()')
    advance(delay)
    if did:emit('notifyDidSetWidgetState()')
def check_closed():
    check('no early video or projection',not Decoder.use and not props['pictureHeight'] and Car.says.count(3)==1)
    check('no forwarded input',not Car.fingers and not Car.touches)
    check('no new drawing or decoder before grant',
          drawn.get('n', 0) == camera_snapshot['draws'] and Decoder.opens == camera_snapshot['opens'])
def fresh():
    return (now_is('layoutState','safeWidth','safeHeight','car','live','sourceWidth','sourceHeight','pictureHeight','videoLocked')==(4,748,856,2,2,748,856,856,0)
            and Decoder.made > camera_snapshot['decoded'] and drawn.get('n', 0) > camera_snapshot['draws']
            and len(Car.sent) > camera_snapshot['sent'] and drawn.get('at') == place_of(10,56,748,856)
            and Car.stream and Car.phone())
connected();live();advance(400)
assert props['pictureHeight']==856
mark('full')
if case=='quiet_then_reverse':
    pending_pictures=[x for x in soon_done if x[1].__qualname__=='Car.phone_takes.<locals>.picture']
    assert len(pending_pictures)==1
    soon_done.remove(pending_pictures[0])
    advance(7500)
    mark('quiet')
if case in ('previous_tile','previous_hidden'):
    place(3 if case=='previous_tile' else 2);advance(1200)
elif case.startswith('early_direct') or case in ('early_tile','early_hidden','early_hidden_stays','early_tile_cancel','early_hidden_poll'):
    place(3 if case in ('early_tile','early_tile_cancel') else 2)
    if case=='early_tile_cancel':press(2,0)
    advance(60)
elif case=='early_will':
    emit('notifyWillSetWidgetState()');advance(420)
elif case in ('preloan','ext_loan'):
    Car.car_takes(2);advance(140)
mark('before_camera')
if case!='ext_loan':Car.menu(0)
advance(220)
if case=='early_will':
    layout=(8,320,748,576,8,499,3);emit('notifyDidSetWidgetState()')
elif not case.startswith('early_direct') and case not in ('hold_full','early_tile','early_hidden','previous_tile','previous_hidden','early_hidden_stays','early_tile_cancel','early_hidden_poll'):
    place(2 if case in ('hidden','hidden_slow') else 3)
advance(640)
if case in ('near_full','flash_full'):place(4);advance(130)
if case=='flash_full':place(3);advance(290)
if case=='long_camera':advance(14000)
camera_snapshot = mark('camera')
Car.touch(4,(520,770),(520,770));advance(3);press(3,1);advance(120)
check_closed()
check('no acquisition over camera',not fullscreen_requests)
if case=='unplug':Car.unplug();advance(300)
if case=='cancel':press(2,0);advance(180)
if case=='call':Car.menu(1);advance(750)
if case=='factory':Car.car_takes(0);advance(20)
if case=='ext_loan':Car.car_takes(0)
elif case!='camera_stays':Car.menu(3 if case in ('factory','factory_menu','factory_priority') else 2 if case=='media' else 6)
if case=='factory_menu':advance(500);Car.menu(6)
if case=='early_hidden_poll':
    advance(1100)
    layout_event((8,320,748,576,8,499,3),False,False)
if case=='after_release_cancel':
    assert until(lambda:props['live']==0,1500)
    press(2,0);advance(200)
if case=='flash_after':advance(200);place(4);advance(140);place(3)
if case.startswith('early_direct'):
    if case=='early_direct_cancel':press(2,0)
    advance(7800 if case=='early_direct_expired' else 350 if case=='early_direct_fast' else 1530)
    check('hidden no automatic projection',not fullscreen_requests and not Decoder.use)
    layout_event((10,56,748,856,10,56,4),case!='early_direct_unpaired')
if case in ('hidden','hidden_slow','early_hidden'):
    advance(4200 if case=='hidden_slow' else 1450)
    check('hidden no request',not fullscreen_requests)
    place(3)
released=mark('released')
want_request=not case.startswith('early_direct') and case not in ('near_full','hold_full','cancel','unplug','call','previous_tile','previous_hidden','media','camera_stays','ext_loan','factory_priority','early_hidden_stays','early_tile_cancel','early_hidden_poll','after_release_cancel')
if want_request:
    got=until(lambda:len(fullscreen_requests)==1,3500)
    mark('request' if got else 'no_request')
    if got:
        check_closed()
        if case=='after_request_reverse':
            Car.menu(0);advance(1300);mark('second_camera')
            check_closed();check('second camera priority',len(fullscreen_requests)==1)
            Car.menu(6);got=until(lambda:len(fullscreen_requests)==2,3500)
        if case in ('grant_tile','grant_tile_only','grant_tile_late'):place(3);advance(160)
        if case=='grant_tile_late':advance(2850)
        if case=='grant_resize':layout_event((8,320,748,576,8,460,3));advance(180)
        if case=='grant_orphan':emit('notifyDidSetWidgetState()');advance(100)
        if case in ('grant_repeat','double_will_only'):emit('notifyWillSetWidgetState()');advance(100)
        if case=='grant_wait':advance(2350)
        if case=='late':advance(3200)
        if case=='cancel_wait':press(2,0);advance(140)
        if case=='call_wait':Car.menu(1);advance(600)
        mark('before_grant')
        check_closed()
        if got:
            if case=='grant_call_during':
                emit('notifyWillSetWidgetState()');advance(50);Car.menu(1);advance(250)
                layout_event((10,56,748,856,10,56,4),False,True)
            elif case=='double_will_only':layout_event((10,56,748,856,10,56,4),True,False)
            elif case=='grant_moving':layout_event((10,56,748,856,10,56,4),True,True,900)
            elif case in ('poll','single'):layout_event((10,56,748,856,10,56,4),False,case=='single')
            elif case=='invalid':layout_event((10,56,748,480,10,56,4))
            elif case not in ('no_grant','grant_tile_only'):place(4)
        if case in ('call_wait','grant_call_during'):advance(500);Car.menu(6)
if expected:
    ok=until(fresh,9000)
    mark('fresh' if ok else 'missing')
    if ok:
        advance(260)
        check('no stale pre-grant touch',not Car.fingers and not Car.touches)
        ok = fresh() and tap(757,911) and fresh()
        check('latest phone frame',bool(Decoder.given) and Decoder.given[-1] in Car.sent[-3:])
    check('restore native frame and corner input',ok)
    outcome='恢复' if ok else '未恢复'
    check('single request per eligible handback',len(fullscreen_requests)==(2 if case=='after_request_reverse' else int(want_request)))
else:
    advance(1400)
    Car.touch(5,(520,770),(520,770));advance(3);press(3,1);advance(3900)
    mark('guard')
    check_closed()
    check('no unintended grant',len(fullscreen_requests)==int(want_request))
    outcome='让屏' if not fails else '异常'
check('zero-copy path',Decoder.imports>0 and not Decoder.row_copies and not Decoder.uploads)
end=mark('end')
if Car.phone():Car.unplug()
advance(1800)
place(2);advance(1400)
timers.clear()
threads.append(gui)
gui.wake,gui.then=now,lambda:0
closed=until(lambda:gui not in threads,11000)
last=mark('closed')
drained=closed and Decoder.received==Decoder.released and Decoder.opens==Decoder.freed and not Decoder.repeated and not Decoder.stale_draws
check('exit and resources',drained)
check('no direct audio or focus', not audio_calls and not focus_requests)
result=dict(events=snapshots,outcome=outcome,requests=end['asks'],starts=end['starts'],drained=drained,tap=list(Car.touches))
