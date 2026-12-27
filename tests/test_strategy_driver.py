"""Race display regression tests, no SDK or real user files required."""
import json
from types import SimpleNamespace
import time

import pytest

from engineer.strategy import driver
from engineer.strategy.pitlane import find
from tests.test_field_ledger import sample
from tests.test_pit_lanes import UNKNOWN, lap


def engine(monkeypatch):
    spec = dict(track='monza full',car='Ferrari 296 GT3',enter=.9824,entry=.89,doubt=(0.,0.),points={
                'B':dict(share=.07), 'C':dict(share=.14)})
    monkeypatch.setattr(driver,'reference',lambda lane,car:spec)
    obj = driver.Driver(spec['track'],spec['car'],{0:'26',1:'15'})
    obj.build = lambda added:[dict(lap=11,top_b=['15'],top_c=['15'])]
    return obj


def row(tick,share,lap=11,pit=False,flags=48):
    data = sample(tick)
    data['CarIdxLapDistPct'][0] = share
    data['CarIdxClassPosition'] = [8,7]
    data.update(LapDistPct=share,Lap=lap,OnPitRoad=pit,IsOnTrack=True,SessionTimeRemain=150,
                PitSvFuel=38.,PitSvFlags=flags,FuelLevel=10.,PitRepairLeft=0.,PitOptRepairLeft=0.)
    return data


def test_status_change_suppresses_stale_prediction(monkeypatch):
    model = engine(monkeypatch)
    assert model.feed(row(30,.86))['plans']
    assert not model.feed(row(31,.87,flags=0))['plans']
    assert not model.feed(row(32,.88,flags=61))['plans']
    assert not model.feed(row(33,.98,pit=True))['plans']
    assert not model.feed(dict(row(60,.2),SessionState=5))['plans']
    assert not model.feed(dict(row(90,.3),SessionState=6))['plans']


def test_post_stop_frames_cannot_see_future_crossings(monkeypatch):
    model = engine(monkeypatch)
    model.feed(row(30,.885))
    inside = model.feed(row(60,.98,pit=True))
    assert inside['review']['actual']=={}
    model.feed(row(61,.069,lap=12,flags=0))
    at_b = model.feed(row(62,.071,lap=12,flags=0))
    model.feed(row(63,.139,lap=12,flags=0))
    at_c = model.feed(row(64,.141,lap=12,flags=0))
    assert set(at_b['review']['actual'])=={'B'}
    assert set(at_c['review']['actual'])=={'B','C'}
    assert inside['review']['actual']=={}
    assert model.feed(row(1800,.5,lap=12,flags=0))['review'] is None


def test_limits_and_new_session(monkeypatch):
    obj = engine(monkeypatch)
    obj.feed(row(60,.2))
    obj.uses.extend([1.,2.,3.])
    current = obj.feed(dict(row(90,.2),SessionNum=2))
    assert current['use'] is None
    with pytest.raises(ValueError):
        driver.Driver('spa','Ferrari 296 GT3',{})
    stub = SimpleNamespace(latest=(time.time()-driver.LIMIT-1,current))
    assert driver.LiveDriver.current(stub)==driver.empty('stale')


def test_driver_thread_and_overshoot(monkeypatch):
    model = engine(monkeypatch)
    class Layout(dict):
        def value(self,data,key):
            return data[key]
    live = driver.LiveDriver(model,1)
    try:
        data = dict(row(30,.8),CarIdxPosition=[8,7],CarIdxLastLapTime=[108,108])
        live.take(SimpleNamespace(data=data,layout=Layout(data),time=time.time()))
        for _ in range(100):
            if live.latest:
                break
            time.sleep(.005)
        assert live.current()['own']=='26'
        json.dumps(live.current(),allow_nan=False)
    finally:
        live.close()
    assert not live.thread.is_alive()


def test_what_stops_the_display_is_named_once(monkeypatch,capsys):
    model = engine(monkeypatch)
    class Layout(dict):
        def value(self,data,key):
            return data[key]
    def fail(row):
        raise RuntimeError('broken')
    monkeypatch.setattr(model,'feed',fail)
    live = driver.LiveDriver(model,1)
    try:
        data = dict(row(30,.8),CarIdxPosition=[8,7],CarIdxLastLapTime=[108,108])
        for _ in range(3):
            live.take(SimpleNamespace(data=data,layout=Layout(data),time=time.time()))
        for _ in range(200):
            if live.error and live.queue.empty():
                break
            time.sleep(.005)
        assert live.current()['status']=='missing'
    finally:
        live.close()
    assert capsys.readouterr().out.count('RuntimeError: broken')==1


def test_what_the_engineer_says_goes_into_the_record_and_to_the_page(monkeypatch, tmp_path):
    model = engine(monkeypatch)
    said = [dict(kind='box',lap=11,text='Box, Box. Du kommst wahrscheinlich frei raus. Überhol nicht.')]
    monkeypatch.setattr('engineer.strategy.calls.Engineer.feed',lambda self,d,row,frame,rel: said if frame['tick']==60 else [])
    class Layout(dict):
        def value(self,data,key):
            return data[key]
    live = driver.LiveDriver(model,1)
    live.log = str(tmp_path/'calls.jsonl')
    try:
        now = time.time()
        for tick in (30,60,90):
            data = dict(row(tick,.8+tick/1e4),CarIdxPosition=[8,7],CarIdxLastLapTime=[108,108])
            live.take(SimpleNamespace(data=data,layout=Layout(data),time=now))
        for _ in range(200):
            if live.latest and live.latest[1].get('tick')==90:
                break
            time.sleep(.005)
        frame = live.current()
        # Said in a frame that is long gone, and still there.
        assert frame['tick']==90 and frame['calls']==(dict(said[0],at=now),) and frame['race']==live.race
        json.dumps(frame,allow_nan=False)
        lines = (tmp_path/'calls.jsonl').read_text(encoding='utf8').splitlines()
        assert [json.loads(line) for line in lines]==[dict(said[0],at=now)] and 'Überhol' in lines[0]
        live.log = str(tmp_path/'gone'/'calls.jsonl')  # cannot be written: the race goes on without the record
        live.note(dict(said[0],at=now))
        assert live.log is None and len(live.calls)==2
    finally:
        live.close()


YELLOW, WAVING, CAUTION, CAUTION_WAVING, REPAIR = 0x8, 0x100, 0x4000, 0x8000, 0x100000
BLACK, DISQUALIFY, FURLED = 0x10000, 0x20000, 0x80000


@pytest.mark.parametrize('change, status', [
    (dict(SessionFlags=CAUTION), 'caution'), (dict(SessionFlags=CAUTION_WAVING), 'caution'),
    (dict(SessionFlags=REPAIR), 'repair'), (dict(PitRepairLeft=12.), 'repair'),
    (dict(SessionFlags=REPAIR | CAUTION), 'repair')])
def test_no_plan_under_a_full_course_yellow_or_with_a_repair_to_make(monkeypatch, change, status):
    model = engine(monkeypatch)
    assert model.feed(row(30,.86))['plans']
    frame = model.feed(dict(row(31,.861), **change))
    assert (frame['status'], frame['plans'], frame['issued']) == (status, [], None)
    # The plan from before it is not held against the stop.
    model.feed(dict(row(32,.862), **change))
    assert model.feed(row(33,.98,pit=True))['review'] is None
    # Once it is over there is a plan again.
    assert model.feed(row(60,.3))['plans']


@pytest.mark.parametrize('flag', [YELLOW, WAVING])
def test_a_local_yellow_keeps_the_plan_and_says_so(monkeypatch, flag):
    model = engine(monkeypatch)
    assert model.feed(row(30,.6))['yellow'] is False
    frame = model.feed(dict(row(60,.61), SessionFlags=flag))
    assert (frame['status'], frame['yellow'], len(frame['plans'])) == ('running', True, 1)
    assert model.feed(row(90,.62))['yellow'] is False


def test_a_stop_under_a_full_course_yellow_is_not_compared(monkeypatch):
    for tick in (61, 91):  # it comes out while the car is in the pits, or after it has left them
        model = engine(monkeypatch)
        model.feed(row(30,.885))
        assert model.feed(row(60,.98,pit=True))['review']
        frames = [model.feed(dict(row(at,x,lap=lap,pit=at<90,flags=0), SessionFlags=CAUTION if at>=tick else 0), force=True)
                  for at,x,lap in ((61,.98,11),(90,.05,12),(91,.051,12))]
        assert [bool(f['review']) for f in frames] == [at<tick for at in (61,90,91)]
        # In the pits too the reason is given.
        assert frames[0]['status'] == ('caution' if tick == 61 else 'pit')
        assert (frames[-1]['status'], frames[-1]['plans']) == ('caution', [])
        # Nor does the comparison come back once it is over.
        assert model.feed(row(120,.06,lap=12,flags=0))['review'] is None


@pytest.mark.parametrize('change, status', [(dict(SessionFlags=CAUTION), 'caution'), (dict(SessionFlags=REPAIR), 'repair')])
def test_the_reason_stays_through_the_stop(monkeypatch, change, status):
    model = engine(monkeypatch)
    model.feed(row(30,.885))
    model.feed(dict(row(60,.9), **change))
    # It is over before the car is on pit road, too late for another forecast.
    model.feed(row(61,.91), force=True)
    for tick in (90, 120):
        frame = model.feed(row(tick,.98,pit=True))
        assert (frame['status'], frame['review'], frame['plans']) == (status, None, [])
    # It says nothing about the next stop.
    model.feed(row(150,.05,lap=12,flags=0))
    assert model.feed(row(3000,.98,lap=12,pit=True))['status'] == 'pit'


@pytest.mark.parametrize('change, status', [(dict(SessionFlags=CAUTION), 'caution'), (dict(SessionFlags=REPAIR), 'repair'),
                                            (dict(SessionFlags=BLACK), 'black')])
def test_the_reason_stays_on_pit_road_behind_the_line(monkeypatch, change, status):
    model = engine(monkeypatch)
    model.feed(dict(row(30,.9), **change))
    for tick, x, lap in ((60,.98,11), (90,.02,12), (120,.05,12)):
        assert model.feed(row(tick,x,lap=lap,pit=True))['status'] == status
    # Outside it is gone, also for the next stop.
    assert model.feed(row(150,.06,lap=12))['status'] == 'running'
    assert model.feed(row(3000,.98,lap=12,pit=True))['status'] == 'pit'


@pytest.mark.parametrize('flags, status', [
    (BLACK, 'black'), (DISQUALIFY, 'disqualified'), (BLACK | DISQUALIFY, 'disqualified'), (BLACK | FURLED, 'black'),
    (BLACK | REPAIR, 'black'), (BLACK | CAUTION, 'black'), (DISQUALIFY | REPAIR | CAUTION, 'disqualified')])
def test_no_plan_with_a_black_flag_or_a_disqualification(monkeypatch, flags, status):
    model = engine(monkeypatch)
    assert model.feed(row(30,.885))['plans']
    frame = model.feed(dict(row(31,.886), SessionFlags=flags))
    assert (frame['status'], frame['plans'], frame['issued']) == (status, [], None)
    # On pit road too, and the plan from before is not held against it.
    for tick, x, lap in ((60,.98,11), (90,.02,12)):
        frame = model.feed(dict(row(tick,x,lap=lap,pit=True), SessionFlags=flags))
        assert (frame['status'], frame['plans'], frame['review']) == (status, [], None)


def test_serving_a_penalty_is_no_stop(monkeypatch):
    # As recorded: black through the whole of pit road, out a second after it.
    model = engine(monkeypatch)
    model.feed(row(30,.885))
    for tick, x, lap, pit in ((60,.9,11,False), (90,.98,11,True), (120,.03,12,True), (150,.05,12,False)):
        frame = model.feed(dict(row(tick,x,lap=lap,pit=pit), SessionFlags=BLACK))
        assert (frame['status'], frame['plans'], frame['review']) == ('black', [], None)
    frame = model.feed(row(210,.06,lap=12))
    assert (frame['status'], len(frame['plans']), frame['review']) == ('running', 1, None)
    # The real stop after it is compared as ever.
    model.feed(row(3000,.885,lap=12))
    frame = model.feed(row(3030,.98,lap=12,pit=True))
    assert (frame['status'], frame['review']['plan']['lap']) == ('pit', 11)


def test_a_black_flag_during_the_stop_ends_the_comparison(monkeypatch):
    model = engine(monkeypatch)
    model.feed(row(30,.885))
    assert model.feed(row(60,.98,pit=True))['review']
    for tick, flags in ((90, BLACK), (120, 0)):  # it is served before the car has left
        frame = model.feed(dict(row(tick,.98,pit=True), SessionFlags=flags))
        assert (frame['status'], frame['review']) == ('black', None)
    frame = model.feed(row(150,.05,lap=12,flags=0))
    assert (frame['status'], frame['review']) == ('no_service', None)


@pytest.mark.parametrize('flags, status', [(0, 'finish'), (BLACK, 'black'), (DISQUALIFY, 'disqualified'),
                                           (REPAIR, 'finish'), (FURLED, 'finish')])
def test_a_penalty_is_still_named_under_the_checkered_flag(monkeypatch, flags, status):
    # As recorded: the leader is home, the own car still has to serve it.
    model = engine(monkeypatch)
    model.feed(row(30,.6))
    for tick, x, pit in ((60,.7,False), (90,.98,True)):
        frame = model.feed(dict(row(tick,x,pit=pit), SessionState=5, SessionFlags=flags))
        assert (frame['status'], frame['plans']) == (status, [])


def test_a_furled_flag_changes_nothing(monkeypatch):
    frames = []
    for flags in (0, FURLED):
        model = engine(monkeypatch)
        frames.append([model.feed(dict(row(tick,x,lap=lap,pit=pit), SessionFlags=flags), force=True) for tick, x, lap, pit in
                       ((30,.6,11,False), (60,.885,11,False), (90,.98,11,True), (120,.05,12,False), (150,.06,12,False))])
    assert frames[0] == frames[1]
    assert (frames[1][0]['status'], len(frames[1][0]['plans']), bool(frames[1][2]['review'])) == ('running', 1, True)


def test_no_comparison_with_a_repair_flag_while_the_car_is_not_on_the_track(monkeypatch):
    model = engine(monkeypatch)
    model.feed(row(30,.885))
    assert model.feed(row(60,.98,pit=True))['review']
    frame = model.feed(dict(row(90,.05,lap=12,flags=0), IsOnTrack=False, SessionFlags=REPAIR))
    assert (frame['status'], frame['review']) == ('waiting', None)


def test_a_repair_flag_in_the_pits_marks_the_comparison_and_ends_it_outside(monkeypatch):
    model = engine(monkeypatch)
    model.feed(row(30,.885))
    assert model.feed(dict(row(60,.98,pit=True), SessionFlags=REPAIR))['review']['repair'] is True
    assert model.feed(row(90,.05,lap=12,flags=0))['review']['repair'] is True
    frame = model.feed(dict(row(120,.06,lap=12,flags=0), SessionFlags=REPAIR))
    assert (frame['status'], frame['review']) == ('repair', None)


@pytest.mark.parametrize('when', [None, 30, 45, 60, 90])
def test_a_local_yellow_stays_with_the_comparison(monkeypatch, when):
    model = engine(monkeypatch)
    def feed(tick, *args, **more):
        return model.feed(dict(row(tick, *args, **more), SessionFlags=WAVING if tick == when else 0))
    feed(30,.885)
    feed(45,.9)  # past the point of the last forecast, not yet on pit road
    feed(60,.98,pit=True)
    feed(90,.05,lap=12,flags=0)
    assert feed(120,.06,lap=12,flags=0)['review']['yellow'] is (when is not None)
    # The next stop starts afresh.
    feed(3000,.885,lap=12)
    assert feed(3030,.98,lap=12,pit=True)['review']['yellow'] is False


@pytest.mark.parametrize('change, repair', [({}, False), (dict(PitRepairLeft=5.), True), (dict(PitOptRepairLeft=5.), True)])
def test_a_repair_in_the_pits_stays_with_the_comparison(monkeypatch, change, repair):
    model = engine(monkeypatch)
    model.feed(row(30,.885))
    assert model.feed(row(60,.98,pit=True))['review']['repair'] is False
    model.feed(dict(row(61,.98,pit=True), **change))
    assert model.feed(row(90,.98,pit=True))['review']['repair'] is repair
    assert model.feed(row(120,.05,lap=12,flags=0))['review']['repair'] is repair
    # The next stop starts afresh.
    model.feed(row(3000,.885,lap=12))
    assert model.feed(row(3030,.98,lap=12,pit=True))['review']['repair'] is False


@pytest.mark.parametrize('yellow, uses', [
    ((), [3, 4, 5]), ([(2, 500)], [2, 4, 5]), ([(4, 999)], [2, 3, 4]), ([(3, 0)], [2, 5])])
def test_a_lap_with_yellow_in_it_is_not_in_the_consumption(monkeypatch, yellow, uses):
    # Six laps of 100 s, a sample every tenth of a second, burning 1, 2, 3, 4, 5 and 6 l. The first
    # has no line before it, the last none after it. Yellow on the line itself is in both laps.
    model = engine(monkeypatch)
    model.reset()
    fuel = 50.
    for lap in range(6):
        for n in range(1000):
            data = dict(row(0,n/1000), FuelLevel=fuel, SessionFlags=WAVING if (lap,n) in yellow else 0)
            use = model.fuel(data, 6000*lap+6*n)
            fuel -= (lap+1)/1000
    assert list(model.uses) == pytest.approx(uses, abs=.01)
    assert use == (pytest.approx(sum(a*b for a,b in zip(uses,(1,2,3)))/6, abs=.01) if len(uses) == 3 else None)


@pytest.mark.parametrize('seconds, uses', [((40,41,39),3), ((500,510,505),3), ((100,151,101),2), ((100,149,101),3)])
def test_laps_of_any_length_are_in_the_consumption_but_not_a_slow_one(monkeypatch,seconds,uses):
    # A sample every tenth of a second, 3 l a lap. The first lap has no line before it, the last none after it.
    model,tick,fuel = engine(monkeypatch),0,60.
    model.reset()
    for length in (10,*seconds,10):
        for n in range(length*10):
            model.fuel(dict(row(0,n/length/10),FuelLevel=fuel),tick)
            tick += 6
            fuel -= 3/length/10
    assert list(model.uses)==pytest.approx([3.]*uses,abs=.01)


def test_a_car_that_shows_pit_road_changes_the_forecast():
    lane = find(UNKNOWN)
    model = driver.Driver('somewhere','Ferrari 296 GT3',{0:'26',1:'15'},lane=lane)
    before,frames = model.ref,[]
    for tick,(share,pit) in enumerate(lap(),1):
        data = row(tick,.5)
        data.update(CarIdxLapDistPct=[.5,share],CarIdxOnPitRoad=[False,pit],CarIdxLapCompleted=[10,10+(share<.5)])
        frames.append(model.feed(data))
    first,last = (frame['where'] for frame in (*filter(None,frames),)[::len([*filter(None,frames)])-1])
    assert first['title']==last['title']=='Somewhere' and first['about'] and last['about']
    assert model.ref is not before and model.engineer.ref is model.ref
    assert model.engineer.stops.gate==model.ref['enter']==pytest.approx(.95,abs=.0003)
    assert last['marks']=={'B':pytest.approx(.05+100/4000,abs=.0003),'C':pytest.approx(.05+500/4000,abs=.0003)}
    assert first['marks']!=last['marks']
    # The stop of the car that showed it counts, though it came in 120 m before the place that was assumed.
    came = next(tick for tick,(_,pit) in enumerate(lap(),1) if pit)
    assert dict(model.entries.visits)=={1:[(11,came)]}


def test_missing_counts_the_cars_that_never_showed_up(monkeypatch):
    model = engine(monkeypatch)
    def grid(tick, places, shares):
        data = row(tick,.3)
        for name,extra in [('CarIdxClass',[1,1,-1]),('CarIdxTrackSurface',[3,3,3]),('CarIdxOnPitRoad',[False]*3),
                           ('CarIdxLapCompleted',[10]*3),('CarIdxLapDistPct',shares)]:
            data[name] = list(data[name])[:2]+extra
        data['CarIdxPosition'] = places
        data['CarIdxClassPosition'] = places
        return data
    # Car 1 is on the track. Car 2 is in the classification, car 3 not, car 4 has no class.
    assert model.feed(grid(30,[1,2,3,0,5],[-1.,-1.,-1.]))['missing'] == 1
    # Car 3 shows up without a place, then leaves again.
    assert model.feed(grid(60,[1,2,3,0,5],[-1.,.5,-1.]))['missing'] == 1
    assert model.feed(grid(90,[1,2,3,0,5],[-1.,-1.,-1.]))['missing'] == 2
    assert model.feed(grid(120,[1,2,3,0,5],[.4,.5,-1.]))['missing'] == 0
    # The own car is no opponent, wherever it is.
    data = grid(150,[1,2,3,0,5],[.4,.5,-1.])
    data['CarIdxLapDistPct'][0] = -1.
    assert model.feed(data)['missing'] == 0


def test_a_car_beside_the_track_is_named(monkeypatch):
    model = engine(monkeypatch)
    model.feed(row(30,.3))
    data = row(60,.3)
    data['CarIdxTrackSurface'] = [3,0]
    data['CarIdxLapDistPct'][1] = .32
    frame = model.feed(data)
    assert (frame['front'], frame['beside_front'], frame['beside_back']) == (None, ['15','off'], None)
    data = row(90,.3)
    data['CarIdxTrackSurface'] = [3,0]
    data['CarIdxLapDistPct'][1] = .28
    frame = model.feed(data)
    assert (frame['beside_front'], frame['beside_back']) == (None, ['15','off'])
    # On the way into the pits or out of them, not yet on pit road.
    data = row(120,.3)
    data['CarIdxTrackSurface'] = [3,2]
    data['CarIdxLapDistPct'][1] = .32
    assert model.feed(data)['beside_front'] == ['15','pit']
