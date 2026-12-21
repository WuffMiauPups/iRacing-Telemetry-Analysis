"""Race display regression tests, no SDK or real user files required."""
import json
from types import SimpleNamespace
import time

import pytest

from engineer.strategy import driver
from tests.test_field_ledger import sample


def engine(monkeypatch):
    spec = dict(track='monza full',car='Ferrari 296 GT3',entry=.89,points={
                'B':dict(share=.07), 'C':dict(share=.14)})
    monkeypatch.setattr(driver,'reference',lambda:spec)
    obj = driver.Driver(spec['track'],spec['car'],{0:'26',1:'15'})
    obj.build = lambda added:[dict(lap=11,top_b=['15'],top_c=['15'])]
    return obj


def row(tick,share,lap=11,pit=False,flags=48):
    data = sample(tick)
    data['CarIdxLapDistPct'][0] = share
    data['CarIdxClassPosition'] = [8,7]
    data.update(LapDistPct=share,Lap=lap,OnPitRoad=pit,IsOnTrack=True,SessionTimeRemain=150,
                PitSvFuel=38.,PitSvFlags=flags,FuelLevel=10.)
    return data


def test_status_change_suppresses_stale_prediction(monkeypatch):
    model = engine(monkeypatch)
    assert model.feed(row(30,.86))['plans']
    assert not model.feed(row(31,.87,flags=0))['plans']
    assert not model.feed(row(32,.88,flags=63))['plans']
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
