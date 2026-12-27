import json
from types import SimpleNamespace
import numpy as np
import pytest

from engineer.strategy.monza_window import Entries, window, watch
from engineer.replay.monza_window import classify, scores
from tests.test_field_ledger import sample


def row(tick,x,pit=False,lap=10,session=1):
    r = sample(tick,session=session,pit=pit)
    r['CarIdxLapCompleted'][1] = lap
    r['CarIdxLapDistPct'][1] = x
    return r


def event_stream(pit=False):
    return [row(i,x,pit and i>=4) for i,x in
            enumerate([.749,.751,.976,.979,.983,.986,.989,.991])]


def test_gate_outcomes_frozen_before_entry_and_no_stop():
    predictions = []
    for pit in (True,False):
        entries = Entries()
        emitted = []
        source = event_stream(pit)
        assert list(watch(source,entries,emitted.append)) == source
        assert entries.outcomes[0]['label'] is pit
        assert entries.outcomes[0]['resolved'] > entries.outcomes[0]['tick']
        assert scores(entries)['censored']==0
        predictions.append(emitted[0])
        assert 'label' not in emitted[0]
    assert predictions[0]==predictions[1]


@pytest.mark.parametrize('move', [.005,.04,-.09])
def test_the_forecasts_are_the_same_wherever_the_line_is(move):
    # The same drive on a track whose line is so many laps further back.
    known = Entries()
    list(watch(event_stream(True),known,lambda e:None))
    entries = Entries(SimpleNamespace(enter=(.9824+move)%1,length=5750.8,missing=()))
    for r in event_stream(True):
        place = 10+r['CarIdxLapDistPct'][1]+move
        r['CarIdxLapCompleted'][1],r['CarIdxLapDistPct'][1] = divmod(place,1)
        entries.feed(r)
    assert entries.outcomes==known.outcomes and entries.outcomes[0]['label'] is True
    assert entries.visits==known.visits and entries.prior==known.prior


def test_only_entries_count_as_long_as_the_beginning_of_pit_road_is_assumed():
    lane = SimpleNamespace(enter=.9824,length=5750.8,missing={'enter'})
    for pit in (True,False):
        entries = Entries(lane)
        for r in event_stream(pit):
            entries.feed(r)
        assert [e['entry'] for e in entries.events]==([True] if pit else [])


def test_who_came_in_before_pit_road_was_found_is_counted_once_it_is():
    # It begins 186 m before the place that is assumed. Cars 1 and 2 come in there, car 3 is said to be in the pits
    # for a moment out on the track.
    lane = SimpleNamespace(enter=.9824,length=5750.8,missing={'enter'})
    entries = Entries(lane)
    def cars(tick):
        r = row(tick,.947+tick*.001)
        for name in r:
            if name.startswith('CarIdx'):
                r[name] = [*list(r[name])[:2],*[list(r[name])[1]]*2]
        r['CarIdxLapDistPct'][2:] = .945+tick*.001,.6+tick*.001
        r['CarIdxOnPitRoad'][1:] = tick>=4,tick>=6,tick==5
        return r
    for tick in range(10):
        entries.feed(cars(tick))
    assert not entries.events and not entries.visits
    lane.enter,lane.missing = .95,set()
    emitted = entries.feed(cars(10))
    assert dict(entries.visits)=={1:[(11,4)],2:[(11,6)]}
    assert [(e['car'],e['tick'],e['entry']) for e in emitted if e['kind']=='gate']==[(1,4,True),(2,6,True)]
    entries.feed(cars(11))
    assert len(entries.events)==2 and not entries.unsure


def test_visibility_gap_is_not_evidence_of_staying_out():
    for missing in ('pit','tick','car'):
        source = event_stream()
        if missing=='tick':
            del source[4]
        elif missing=='car':
            source[4]['CarIdxLapDistPct'][1] = -1
        else:
            source[4]['CarIdxTrackSurface'][1] = 1
        entries = Entries()
        list(watch(source,entries,lambda e:None))
        assert not entries.events
        assert entries.outcomes[0]['label'] is None
        assert scores(entries)['censored']==1


def test_reappearance_in_lane_not_an_entry_and_no_duplicate():
    entries = Entries()
    source = event_stream(True)+[row(8,-1.),row(9,.985,True),row(10,.02,True,11)]
    for r in source:
        entries.feed(r)
        assert entries.feed(r)==[]
    assert entries.visits[1]==[(11,4)]
    entries.feed(row(11,.7,session=2))
    assert not entries.visits and not entries.prior


def fixture():
    t = SimpleNamespace(own=0,sectors=np.full((2,50),2.),now=200.,tick=12000,hz=60,
                        classes=[1,1])
    b = SimpleNamespace(last={1:(200.,6.55,1,True)}, ranked={0,1,2}, times={})
    f = dict(place=11.1,seconds=55.,clear=2.,loss=35.,unknown={1:'missing'})
    return t,b,Entries(),f


def test_lapped_risk_is_not_silently_removed_and_no_clearance():
    result = window(*fixture(),.9)
    assert classify(1,result)=='risk'
    assert classify(2,result)=='unresolved'
    assert result['choices'][0]['stay']['target']==7
    assert result['choices'][0]['stay']['delta_s']==pytest.approx(0)
    assert result['clearance'] is None
    json.dumps(result,allow_nan=False)


def test_pit_branch_can_create_a_conflict():
    t,b,e,f=fixture()
    b.last[1]=(200.,6.9,1,True)
    result=window(t,b,e,f,.89)
    car=result['choices'][0]
    assert not car['stay']['conflict']
    assert car['stop']['conflict']
    assert result['risk']==[1]


def test_stale_car_and_unsupported_class_are_unresolved():
    t,b,e,f=fixture()
    b.last[1]=(160.,6.55,1,True)
    assert window(t,b,e,f,.9)['unresolved'][1]=='stale'
    b.last[1]=(200.,6.55,2,True)
    assert window(t,b,e,f,.9)['unresolved'][1]=='different_class'
    t.sectors[0,0]=np.nan
    assert window(t,b,e,f,.9) is None


def test_confirmed_entry_does_not_allow_stay_out():
    t,b,e,f=fixture()
    b.last[1]=(199.,6.99,1,False)
    e.visits[1].append((7,11940))
    car=window(t,b,e,f,.9)['choices'][0]
    assert car['stay'] is None
    assert car['stop']['target']==7


def test_unreasonable_spread_does_not_loop():
    with pytest.raises(ValueError):
        window(*fixture(),.9,pace_spread=1)


def test_decisions_are_not_counted_before_the_gate_and_reset_on_session():
    entries = Entries()
    source = event_stream(True)
    for r in source[:4]:
        entries.feed(r)
    assert entries.rates(1,2,11)['support']==0
    entries.feed(source[4])
    assert entries.rates(1,2,11)['prior_stop']
    assert entries.rates(2,2,11)['support']==1
    assert entries.rates(2,1,11)['support']==0
    entries.feed(row(10,.76,session=2))
    assert entries.rates(2,2,11)['support']==0


def test_observed_entry_removes_in_out_and_warm_laps():
    t,b,e,f=fixture()
    b.times[1]={2:99.,3:101.,4:105.,5:104.,6:105.}
    e.visits[1].append((4,1))
    car=window(t,b,e,f,.9)['choices'][0]
    assert car['pace_s']==100.
    assert car['personal']


def test_shortlist_is_separate_from_window():
    from engineer.strategy.monza_window import shortlist
    choices=[dict(car=i,stay={'delta_s':float(i)},stop={'delta_s':0. if i==4 else 20.},
                  entry_rate=.99 if i==4 else .01,in_lane=False) for i in range(1,5)]
    result=shortlist(choices)
    assert result['stay']==[1,2,3]
    assert result['weighted'][0]==4
    assert len(choices)==4


def test_duel_uses_same_lap_and_does_not_infer_service():
    from engineer.replay.monza_duels import comparison
    marks={1:{'A':{10:100},'B':{11:150,12:260},'C':{12:265}},
           2:{'A':{10:99,11:205},'B':{12:263},'C':{12:269}}}
    visits={1:[11],2:[12]}
    result=comparison(1,2,11,12,visits,marks)
    assert result['swing']==4 and result['other_sections']==-4
    assert result['later']==4
    visits[2].append(11)
    assert comparison(1,2,11,12,visits,marks) is None
    visits[2].pop()
    del marks[2]['A'][10]
    assert comparison(1,2,11,12,visits,marks) is None


def test_finish_does_not_credit_gap_or_pit():
    from engineer.replay.monza_duels import finish
    data=dict(CarIdxLapDistPct=np.array([[.999],[.001]]), SessionTick=np.array([60,61]),
              SessionState=np.array([5,5]), CarIdxLapCompleted=np.array([[10],[11]]),
              CarIdxOnPitRoad=np.zeros((2,1),bool), CarIdxPosition=np.array([[2],[2]]))
    assert finish(data,0)[1]==pytest.approx(60.5/60)
    data['SessionTick'][1]+=1
    assert finish(data,0) is None
    data['SessionTick'][1]-=1
    data['CarIdxOnPitRoad'][1,0]=True
    assert finish(data,0) is None
