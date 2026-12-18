"""Start, laps and finish of a race.

The recording here is made up, not cut from a real race: ten seconds at
60 Hz with every event placed by hand at a known sample. All expected values
follow from that table, not from the code.

    sample   0   recording begins in a practice session, car on pit road
            20   leaves pit road
            30   crosses the line in practice (session state "racing")
            40   drives into the pit lane in practice, out again at 50
            60   race session begins, cars parade
            80   crosses the line during the parade
            90   race is under way
           100   crosses the line: the start
           220   lap 1
           340   lap 2
           400   session state changes to "chequered"
           430   chequered flag is shown to the driver
           460   lap 3: the finish
           520   session state changes to "cool down"
           540   enters pit road
           560   crosses the line in the pit lane
           599   last sample

Fuel falls from 50 l by 0.01 l per sample.
"""
import numpy as np
import pytest

from engineer.replay import race as module
from engineer.replay.race import clock, main, race, report

SAMPLES = 600
CROSSINGS = [30, 80, 100, 220, 340, 460, 560]
OTHER_FLAG = 0x10000000


def recording(samples=SAMPLES, state_change=400):
    i = np.arange(SAMPLES)
    position = np.zeros(SAMPLES)
    edges = [0, *CROSSINGS, SAMPLES]
    for a, b in zip(edges, edges[1:]):
        position[a:b] = (i[a:b] - a) / (b - a) * .999
    state = np.select([i < 60, i < 90, i < state_change, i < 520], [4, 3, 4, 5], 6)
    data = {
        'SessionTick': 1000 + i,
        'SessionNum': np.where(i < 60, 0, 1),
        'SessionState': state,
        'SessionFlags': np.where(i >= 430, OTHER_FLAG | 1, OTHER_FLAG).astype('u4'),
        'LapDistPct': position.astype('f4'),
        'FuelLevel': (50 - i / 100).astype('f4'),
        'OnPitRoad': (i < 20) | ((i >= 40) & (i < 50)) | (i >= 540),
    }
    return {name: values[:samples] for name, values in data.items()}


def at(point):
    return point and (point['index'], pytest.approx(point['time']), pytest.approx(point['fuel'], abs=1e-4))


def test_start_laps_and_finish_of_a_complete_race():
    result = race(recording(), session=1)
    # Seconds are samples / 60, fuel is 50 - sample / 100.
    assert at(result['begin']) == (0, 0.0, 50.0)
    assert at(result['start']) == (100, 100 / 60, 49.0)
    assert [lap['index'] for lap in result['laps']] == [220, 340, 460]
    assert at(result['finish']) == (460, 460 / 60, 45.4)
    assert at(result['pit_entry']) == (540, 9.0, 44.6)
    assert at(result['end']) == (599, 599 / 60, 44.01)
    # Not the change of state (400), not the flag alone (430), not the last
    # line crossing in the pit lane (560), not the end of the recording.
    assert result['finish']['index'] not in (400, 430, 560, 599)
    assert result['laps'][-1] == result['finish']


def test_crossing_after_the_change_of_state_but_before_the_flag_is_a_lap():
    # The state changes at 330, before the crossing at 340; the flag is shown
    # at 430 as before. The development plan counts the first crossing under
    # the flag, so 340 stays an ordinary lap. No real recording with such a
    # crossing has been looked at yet.
    result = race(recording(state_change=330), session=1)
    assert [lap['index'] for lap in result['laps']] == [220, 340, 460]
    assert result['finish']['index'] == 460


def test_time_counts_ticks_and_survives_a_lost_one():
    data = recording()
    # One tick lost before sample 300: every later sample is 1/60 s further on.
    data['SessionTick'] = data['SessionTick'] + (np.arange(SAMPLES) >= 300)
    result = race(data, session=1)
    assert result['laps'][0]['time'] == pytest.approx(220 / 60)
    assert result['finish']['time'] == pytest.approx(461 / 60)


def test_finish_is_unknown_until_the_line_is_crossed_under_the_flag():
    # Cut at sample 450: the state changed at 400 and the flag is out since
    # 430, but the car has not reached the line.
    result = race(recording(450), session=1)
    assert result['finish'] is None and result['pit_entry'] is None
    assert [lap['index'] for lap in result['laps']] == [220, 340]
    assert at(result['end']) == (449, 449 / 60, 45.51)
    # What was known by then does not change when the rest is added.
    complete = race(recording(), session=1)
    assert result['start'] == complete['start']
    assert result['laps'] == complete['laps'][:2]


def test_only_the_named_session_counts():
    # In the practice session the crossing at 30 is the only one.
    practice = race(recording(), session=0)
    assert practice['start']['index'] == 30
    assert practice['laps'] == [] and practice['finish'] is None
    nothing = race(recording(), session=5)
    assert nothing['start'] is None and nothing['laps'] == [] and nothing['finish'] is None


def test_missing_channels_are_named():
    data = recording()
    del data['SessionFlags'], data['FuelLevel']
    with pytest.raises(ValueError, match='es fehlt SessionFlags, FuelLevel'):
        race(data, session=1)


def test_clock_rounds_to_hundredths():
    assert clock(0) == '00:00,00'
    assert clock(231.5333) == '03:51,53'
    assert clock(59.999) == '01:00,00'
    assert clock(2216.25) == '36:56,25'


def test_command_prints_the_points_and_the_laps(monkeypatch, capsys):
    meta = {'sessions': ['Practice', 'Race'], 'hz': 60}
    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, recording()))
    assert main(['race.ibt']) == 0
    printed = capsys.readouterr().out
    # 460 / 60 = 7.67 s, 540 / 60 = 9 s.
    assert 'Eigene Zieldurchfahrt unter Zielflagge' + ' ' * 8 + '  00:07,67    45.400 l' in printed
    assert 'Einfahrt in die Boxengasse nach dem Ziel' + ' ' * 6 + '  00:09,00    44.600 l' in printed
    assert 'Rennrunden: 3' in printed
    # Lap 1 from sample 100 to 220: 2 s, 49.0 - 47.8 = 1.2 l.
    assert '    1   00:03,67        2.00    47.800      1.200' in printed

    monkeypatch.setattr(module, 'read_ibt', lambda path: (meta, recording(450)))
    assert main(['race.ibt']) == 0
    printed = capsys.readouterr().out
    assert 'Rennrunden: unbekannt (bisher 2 Überfahrten nach dem Start)' in printed
    assert 'Eigene Zieldurchfahrt unter Zielflagge' + ' ' * 8 + ' unbekannt   unbekannt' in printed

    monkeypatch.setattr(module, 'read_ibt', lambda path: ({'sessions': ['Practice'], 'hz': 60}, recording()))
    assert main(['race.ibt']) == 1
    assert 'kein Rennen' in capsys.readouterr().out
    assert main([]) == 2
    assert report(race(recording(), session=5)).count('unbekannt') == 7
