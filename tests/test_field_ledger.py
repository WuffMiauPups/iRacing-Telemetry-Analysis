"""Streaming audit regression tests, no simulator or GUI required."""
import copy
from collections import Counter

import pytest

from engineer.replay.ledger import evaluate
from engineer.strategy.field import Field, Profile, METHODS
from engineer.strategy.traffic import SECTORS


def sample(t, session=1, invisible=False, pit=False, offset=.05):
    pos = (t / 200, t / 200 + offset)
    return dict(SessionTime=t / 10, SessionTick=t, SessionNum=session,
                SessionState=4, SessionFlags=0, PlayerCarIdx=0, CarIdxClass=[1, 2],
                CarIdxLapCompleted=[int(v) for v in pos],
                CarIdxLapDistPct=[pos[0] % 1, -1 if invisible else pos[1] % 1],
                CarIdxOnPitRoad=[False, pit], CarIdxTrackSurface=[3, -1 if invisible else 3])


def replay(rows):
    a, b = [], []
    evaluate(rows, a.append, b.append, hz=10)
    assert Counter((r['id'], r['method']) for r in b) == Counter(
        (r['id'], m) for r in a for m in METHODS)
    return a, b


def test_cut_and_changed_future_keep_forecasts():
    rows = [sample(t) for t in range(901)]
    prefix, censored = replay(rows[:701])
    all_records, actual = replay(rows)
    changed, other = replay(rows[:701]+[sample(t, pit=True) for t in range(701, 901)])
    assert prefix == all_records[:len(prefix)] == changed[:len(prefix)]
    assert any(o['reason']=='archive_end' for o in censored)
    assert any(o['reason']=='Boxengasse' for o in other)
    assert prefix[-3]['predictions']['last'] == pytest.approx(4.05)
    assert prefix[-3]['gap']['seconds'] == pytest.approx(1)
    assert prefix[-3]['car_class'] == 2
    assert all(v is not None for v in prefix[-3]['predictions'].values())
    errors = [o['error'] for o in actual if o['reason'] is None]
    assert errors and max(map(abs, errors)) < 1e-8


@pytest.mark.parametrize('kind', ['tick', 'session', 'reset', 'invisible'])
def test_observation_cannot_bridge_missing_data(kind):
    rows = [sample(t) for t in range(401)]
    rows.append({'tick': sample(402), 'session': sample(401, 2),
                 'reset': sample(1), 'invisible': sample(401, invisible=True)}[kind])
    _, out = replay(rows)
    reason = 'nicht sichtbar' if kind=='invisible' else 'session_or_tick_gap'
    assert any(o['reason']==reason for o in out)


def test_lapped_and_duplicate():
    f = Field(hz=10)
    for i in range(451):
        rows = f.feed(sample(i, offset=1.05))
    frozen = copy.deepcopy(rows)
    assert rows[0]['gap']['laps']==1
    assert f.feed(sample(450)) == []
    f.feed(sample(451, pit=True))
    f.feed(sample(452))
    assert f.cars[1].phase == 'out'
    assert rows == frozen


def test_warm_and_partial_inlap_are_separate():
    p = Profile()
    p.phase = 'stable'
    for lap, dt in enumerate((2.1, 2., 1.9)):
        for k in range(1, SECTORS+1):
            p.cross(lap*SECTORS+k, dt, True)
    p.phase = 'out'
    p.cross(4*SECTORS, 12, True)
    p.cross(201, 5, True)
    assert p.phase == 'warm'
    assert p.profiles()[0,0] == 2
    assert p.profiles()[2,0] == 5
    for k in range(202,205):
        p.cross(k, 2, True)
    assert p.phase == 'stable'
    assert p.profiles()[2,0] == 2


def test_next_reachable_entry_and_class():
    f = Field(hz=10)
    for i in range(701):
        f.feed(sample(i))
    scenarios = f.options(.4,.1,10,2)
    assert [r[1]['place'] for r in scenarios]==pytest.approx([5.1,6.1,7.1])
    assert [r['seconds'] for r in scenarios[0]]==pytest.approx([40,42,44])
    assert scenarios[0][1]['class']['rank']==(1,1)
    assert scenarios[0][1]['road'][0] is not None
    with pytest.raises(ValueError):
        f.options(.4,.4,10)

def test_prior_stop_both_points_and_wrong_layout():
    from engineer.replay.pit_reference import scenarios
    import json
    f = Field(hz=10)
    for i in range(701):
        f.feed(sample(i))
    ref = dict(track='layout', car='gt3', entry=.9, standing=10,
               points={'B': dict(share=.1, loss=20), 'C': dict(share=.2, loss=22)})
    result = scenarios(f, ref, 'layout', 'gt3')
    assert result['B'][0][1]['seconds'] == pytest.approx(32)
    assert result['C'][0][1]['seconds'] == pytest.approx(36)
    json.dumps(result, allow_nan=False)
    with pytest.raises(ValueError):
        scenarios(f, ref, 'other', 'gt3')


def test_tick_loss_retains_old_profiles_but_no_interpolation():
    f = Field(hz=10)
    for i in range(701):
        f.feed(sample(i))
    records = f.feed(sample(703))
    assert records[0]['gap'] is None
    assert records[0]['predictions']['last'] is not None
    assert not f.traffic.passed[1]


def test_fallback_is_distinct_from_stable_history():
    f = Field(hz=10)
    for i in range(301):
        records = f.feed(sample(i))
    forecasts = records[0]['predictions']
    assert forecasts['median'] is None
    assert forecasts['last'] == forecasts['hybrid'] and forecasts['last'] is not None

def test_archive_writes_every_method_and_does_not_overwrite(tmp_path, monkeypatch):
    from engineer.replay import ledger
    import json
    rows = [sample(t) for t in range(901)]
    data = {k: [r[k] for r in rows] for k in rows[0]}
    monkeypatch.setattr(ledger.ChannelArchive, 'find', lambda path: data)
    source = tmp_path / 'recording'
    source.mkdir()
    (source/'session_meta.json').write_text(json.dumps(dict(session=dict(TrackName='layout'), car_name='gt3')))
    ref = dict(track='layout', car='gt3', entry=.9, standing=10,
               points={'B': dict(share=.1, loss=20), 'C': dict(share=.2, loss=22)})
    out = tmp_path / 'results'
    with pytest.raises(ValueError):
        ledger.replay(source, source/'derived')
    summary = ledger.replay(source, out, ref)
    assert not ledger.summarize(out, 2)
    assert all(r['session']==1 for r in summary)
    assert (out/'scenarios.jsonl').stat().st_size > 0
    assert {(r['method'], r['horizon']) for r in summary if r['phase']=='all'} == {
        (m,h) for m in METHODS for h in (10,30,60)}
    with pytest.raises(FileExistsError):
        ledger.replay(source, out)
    with (out/'outcome.jsonl').open('a') as f:
        f.write((out/'outcome.jsonl').read_text(encoding='utf8').splitlines()[0]+'\n')
    with pytest.raises(ValueError, match='duplicate'):
        ledger.summarize(out)

