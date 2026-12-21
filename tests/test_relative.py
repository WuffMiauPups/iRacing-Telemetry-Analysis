from io import StringIO
import json
from types import SimpleNamespace

import numpy as np
import pytest

from engineer.strategy.relative import Relative, record_relative, guard_rejoin, BlindTraffic
from engineer.strategy.traffic import DRIVING, UNSEEN
from tests.test_field_ledger import sample


def run(rows):
    rel = Relative(10)
    for row in rows:
        rel.feed(row)
        result = rel.snapshot()
    return result


@pytest.mark.parametrize('offset,side', [(.0525,'ahead'),(-.0525,'behind')])
def test_interpolated_crossing_across_line_and_laps(offset,side):
    rows = [sample(t,offset=offset) for t in range(165,205)]
    for row in rows:
        row['CarIdxLapCompleted'][1] += 3
    gap, = run(rows)[side]
    assert gap['car'] == 1
    assert gap['seconds'] == pytest.approx(1.05)


def test_missing_pit_loss_and_reset():
    rows = [sample(t) for t in range(40)]
    assert run(rows + [sample(40,invisible=True)])['missing_age_s']['1'] == .1
    assert not run(rows + [sample(40,pit=True)])['ahead']
    for extra in [[sample(41)], [sample(40,session=3)], [sample(20)],
                  [sample(40,pit=True),sample(41)], [sample(40,invisible=True),sample(41)]]:
        assert run(rows+extra)['ahead'][0]['seconds'] is None
        assert run(rows+extra)['traffic'] == 'unknown'
    assert run(rows+[sample(43)])['lost_ticks'] == 3


def test_closer_unmeasured_car_is_not_skipped():
    rows = [sample(t) for t in range(40)]
    for r in rows:
        for name,value in [('CarIdxLapDistPct', -1.), ('CarIdxClass',1),
                           ('CarIdxTrackSurface',3), ('CarIdxOnPitRoad',False)]:
            r[name].append(value)
    rows[-1]['CarIdxLapDistPct'][2] = .21
    result = run(rows)
    assert [g['car'] for g in result['ahead']] == [2,1]
    assert result['ahead'][1]['seconds'] == pytest.approx(1)
    assert result['traffic'] == 'unknown'


def test_standing_and_missing_do_not_extend_close_time():
    rows = [sample(t,offset=.025) for t in range(41)]
    assert run(rows)['close_s'] > 1
    rows[-2] = sample(39,invisible=True)
    assert run(rows)['close_s'] == 0
    for r in rows:
        r['CarIdxLapDistPct'][1] = .22
        r['CarIdxTrackSurface'][1] = 3
    assert run(rows)['ahead'][0]['state']=='stationary'
    assert run(rows)['traffic']=='unknown'


def test_until_own_flagged_crossing_and_no_duplicates():
    rows = [sample(t) for t in range(180,216)]
    for row in rows[5:]:
        row.update(SessionState=5,SessionFlags=1)
    stream = StringIO()
    assert list(record_relative(rows+rows[-1:],stream,10)) == rows+rows[-1:]
    ticks = [json.loads(line)['tick'] for line in stream.getvalue().splitlines() if '"pace"' not in line]
    assert ticks == [180,185,190,195]


def test_guard_keeps_raw_and_never_promotes_a_missing_car():
    traffic = SimpleNamespace(own=0,state=np.array([DRIVING,DRIVING]),now=10.,
                              progress=np.array([1.7,1.5]),classes=np.array([1,1]),
                              sectors=np.full((2,50),2.))
    model = BlindTraffic()
    model.update(traffic, sample(1))
    original = dict(place=2.1, seconds=52., free=0., unknown={},clear=2.)
    assert guard_rejoin(original)['free']==0.
    traffic.now = 17.
    traffic.state[1] = UNSEEN
    result = model.guard(traffic, original)
    assert result['free'] is None and result['raw_free']==0
    assert result['blind'][0]['possible_conflict']
    assert result['blind'][0]['delta_s']==pytest.approx(1)
    assert original['unknown']=={}
    traffic.now = 41.
    assert not model.guard(traffic,original)['blind']
    assert model.guard(traffic,None) is None

def test_lap_pace_is_frozen_and_skips_box_and_warmup():
    from engineer.strategy.road_pace import Pace
    pace = Pace(10)
    observed = []
    for t in range(1,1601):
        row = sample(t,pit=False)
        row['CarIdxOnPitRoad'][0] = 780 <= t <= 820
        lap = pace.update(row)
        if lap:
            observed.append(lap)
        if t % 5 == 0:
            pace.observe({'ahead':[{'seconds':.4}]})
    assert [r['phase'] for r in observed] == ['start_or_gap','normal','normal','in','out','warm','normal','normal']
    assert observed[2]['issued']['conditional'] == pytest.approx(20)
    assert observed[2]['issued']['specialized']
    assert not observed[3]['issued']
    assert not observed[4]['issued']
    assert len(pace.history['all']) == 4


def test_pace_labels_require_coverage():
    from engineer.strategy.road_pace import environment
    assert environment([None]*9+[.1]) == 'unknown'
    assert environment([.5]*8+[None]*2) == 'traffic'
    assert environment([.5,1.2]) == 'mixed'
    assert environment([1.5]*5) == 'separated'


def test_first_green_crossing_with_no_completed_lap():
    from engineer.strategy.road_pace import Pace
    pace = Pace(10)
    results = []
    for t in range(190,601):
        row = sample(t)
        row['CarIdxLapCompleted'][0] -= 1
        lap = pace.update(row)
        if lap:
            results.append(lap['phase'])
    assert results == ['start_or_gap','opening','normal']
    assert len(pace.history['all']) == 1


def test_ranked_but_never_visible_blocks_clearance():
    from engineer.strategy.traffic import Traffic
    row = sample(10,invisible=True)
    row['CarIdxPosition'] = [1,2]
    traffic = Traffic()
    traffic.feed(row)
    model = BlindTraffic()
    model.update(traffic,row)
    found = model.guard(traffic, dict(free=0., unknown={}))
    assert found['free'] is None
    assert found['blind']==[]


def test_missing_pace_uses_only_previous_visible_laps_and_serializes():
    from engineer.strategy.traffic import Traffic
    traffic = Traffic(10)
    model = BlindTraffic()
    for tick in range(600):
        row = sample(tick, invisible=tick>=550)
        row['CarIdxClass'] = [1,1]
        row['CarIdxLastLapTime'] = [20.,21. if tick<550 else 22.]
        traffic.feed(row)
        model.update(traffic,row)
    traffic.sectors[0] = .4
    result = model.guard(traffic,dict(place=3.1,seconds=2,unknown={},free=0.,clear=2.))
    assert json.loads(json.dumps(result,allow_nan=False))['blind'][0]['pace_laps'] == 1
    assert result['blind'][0]['pace_delta_s'] is None


def test_shadow_anonymous_pace_correction_matches_new_lap_only():
    from engineer.strategy.traffic import Traffic
    traffic = Traffic(10)
    model = BlindTraffic()
    for tick in range(800):
        row = sample(tick, invisible=tick>=750)
        row['CarIdxClass'] = [1,1]
        row['CarIdxLastLapTime'] = [20.,21. if tick<750 else 22.]
        traffic.feed(row)
        model.update(traffic,row)
    traffic.sectors[0] = .4
    result = model.guard(traffic,dict(place=4.1,seconds=2,unknown={},free=0.,clear=2.))
    car = json.loads(json.dumps(result,allow_nan=False))['blind'][0]
    assert car['pace_laps']==2
    assert car['pace_delta_s']==pytest.approx((car['delta_s']+7)*1.05-7)
    assert result['free'] is None


def test_identical_return_scenarios_do_not_share_mutable_data(monkeypatch):
    from engineer.strategy import field
    model = field.Field(hz=10)
    for t in range(601):
        model.feed(sample(t))
    calls = []
    real = field.comeback
    def capture(*args):
        calls.append(args[2])
        return real(*args)
    monkeypatch.setattr(field, 'comeback', capture)
    options = model.options(.4,.1,10)
    assert len(calls) == 3
    for low,mid,high in options:
        assert low == mid == high
        low['unknown'][20] = 'test'
        assert 20 not in mid['unknown'] and 20 not in high['unknown']


@pytest.mark.parametrize('share, beside', [
    ({2: .01}, (2, None)),            # nearer than the car on the track .05 ahead, across the line
    ({2: .06}, (None, None)),         # further away than that car
    ({2: .01, 3: .02}, (2, None)), ({2: .02, 3: .01}, (3, None)),
    ({2: .95}, (None, 2)),            # nobody on the track behind
    ({2: .01, 3: .98}, (2, 3))])
def test_a_car_beside_the_track_is_named_only_when_nearest(share, beside):
    # The own car is at .995, car 1 on the track at .045.
    rows = [sample(t) for t in range(160,200)]
    for r in rows:
        for car in (2,3):
            r['CarIdxClass'].append(1)
            r['CarIdxLapCompleted'].append(0)
            r['CarIdxOnPitRoad'].append(False)
            r['CarIdxTrackSurface'].append(0)
            r['CarIdxLapDistPct'].append(share.get(car,-1.))
    result = run(rows)
    assert (result['beside']['ahead'], result['beside']['behind']) == beside
    assert [g['car'] for g in result['ahead']+result['behind']] == [1]
    # Back on the track it is a neighbour, and with the own car off the track there are no sides.
    rows.append(sample(200))
    assert run(rows)['beside'] == {'ahead': None, 'behind': None}
    rows[-2]['CarIdxTrackSurface'][0] = 0
    assert run(rows[:-1])['beside'] == {'ahead': None, 'behind': None}
