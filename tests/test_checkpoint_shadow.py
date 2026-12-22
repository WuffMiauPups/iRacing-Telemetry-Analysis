import json
from types import SimpleNamespace
import numpy as np
import pytest

from engineer.replay.checkpoints import remaining_laps, leader_at, compare_neighbors, passages
from engineer.replay.ledger import evaluate
from engineer.strategy.shadow import Shadow
from tests.test_field_ledger import sample


def test_leader_finishes_before_next_own_crossing():
    assert remaining_laps(539, 107.33, 106.54, 18.4) == 6
    assert remaining_laps(0, 100, 100, 0) == 1
    assert remaining_laps(100, 100, 100, 0) == 1
    assert remaining_laps(100.01, 100, 100, 0) == 2
    assert remaining_laps(100, 0, 100, 0) is None
    assert remaining_laps(100, 102, 100, 101) is None


def test_leader_uses_only_visible_past():
    data = dict(CarIdxPosition=np.ones((4,1)), SessionTick=np.arange(4),
                CarIdxLapDistPct=np.array([[.99],[-.00001],[.01],[-1.]]),
                CarIdxLastLapTime=np.full((4,1),100.), CarIdxOnPitRoad=np.zeros((4,1)))
    assert leader_at(data,2) == (100,1/60)
    assert leader_at(data,3) is None
    data['SessionTick'][0] = -1
    assert leader_at(data,2) is None


def test_wrong_car_not_scored_as_gap():
    seen = compare_neighbors([(1,2), (3,1)], [(97,2),(102,3)], 100)
    assert seen['front']['matched'] is False
    assert seen['front']['error'] is None
    assert seen['back']['error'] == -1


def test_do_not_interpolate_over_loss():
    data = dict(CarIdxLapDistPct=np.array([[.04],[.06]]), SessionTick=np.array([20,22]),
                CarIdxLapCompleted=np.ones((2,1)),CarIdxOnPitRoad=np.zeros((2,1)),
                CarIdxTrackSurface=np.full((2,1),3))
    assert passages(data,.05,0)==[]
    data['SessionTick'][0]=21
    assert passages(data,.05,0)[0][1] == pytest.approx(21.5/60)


class Layout(dict):
    def value(self,data,name):
        return data[name]


def test_shadow_versus_replay(tmp_path):
    rows = [sample(t) for t in range(901)]
    shadow = Shadow(tmp_path/'shadow', hz=10, capacity=950, clock=lambda: 120.)
    for row in rows:
        shadow.take(SimpleNamespace(time=100.,layout=Layout(row),data=row))
    assert shadow.close() is None
    assert shadow.count == 901 and not shadow.drops
    expected, observed = [], []
    evaluate(rows,expected.append,observed.append,hz=10)
    read = lambda k: list(map(json.loads,(shadow.directory/k).read_text(encoding='utf8').splitlines()))
    actual = read('forecast.jsonl')
    assert all(r.pop('stale') and r.pop('processing_delay')==20 for r in actual)
    assert actual==expected
    assert observed==read('outcome.jsonl')


def test_stop_scoring_does_not_add_delay_twice_or_use_late_forecast():
    from engineer.replay.checkpoints import check
    x = [.8,.84,.86,.92,.99,.01,.05,.07,.09,.11,.14]
    pit = [0,0,0,1,1,1,1,0,0,0,0]
    data = dict(SessionTick=np.arange(len(x)), SessionState=np.full(len(x),4),
                PlayerCarIdx=np.zeros(len(x)), CarIdxClass=np.ones((len(x),1)),
                CarIdxLapDistPct=np.array(x)[:,None], CarIdxOnPitRoad=np.array(pit,bool)[:,None],
                CarIdxLapCompleted=np.array([0]*5+[1]*6)[:,None],
                CarIdxTrackSurface=np.full((len(x),1),3))
    def case(tick):
        forecast=dict(place=1.1, loss=32, seconds=.85/6, all={'rank':[1,1]}, road=[None,None])
        return dict(session=2,tick=tick,service={'entry':.85,'points':{'B':{'share':.1}}},
                    options={'B':[[forecast]*3]})
    row, = check(data,[case(0),case(2)],2,stops=True)
    assert row['issued']==0
    assert row['arrival_error']==pytest.approx(0)
    assert row['measured_passage']==pytest.approx(.7/6)
    data['CarIdxOnPitRoad'][:]=False
    assert check(data,[case(0)],2,stops=True)==[]

