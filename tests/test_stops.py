"""Visits to the pit lane and which of them are pit stops of a race.

The recording here is made up, 60 samples a second on a lap of 1200 m. The car
drives 60 m/s, so one metre per sample, also in the pit lane, and begins 600 m
before the line. Every event is placed by hand:

    sample   0   recording begins, cars parade
           300   race is under way
           600   crosses the line: the start (600 m driven)
          1000   enters the pit lane
          1200   stands, for 180 samples = 3 s
          1210   service begins, for 160 samples = 2.667 s
          1220   the next 100 samples bring 0.04 l each = 4 l
          1380   drives on
          1600   first sample past the pit lane: 600 samples = 10 s inside
          1980   crosses the line (1800 m driven = 1980 - 180 samples)
          3000   chequered flag
          3180   crosses the line: the finish (3000 m driven)
          3399   last sample

All expected values follow from this table, not from the code."""
import json

import numpy as np
import pytest

from engineer.data import stops
from engineer.data.stops import main, refuelled, verdict, visits
from tests import test_continuity
from tests.test_continuity import write_ibt

SAMPLES = 3400
META = {'hz': 60, 'sessions': ['Practice', 'Race'], 'TrackLength': '1.20 km'}


def between(begin, stop):
    i = np.arange(SAMPLES)
    return (i >= begin) & (i < stop)


def recording(pit=((1000, 1600),), stand=((1200, 1380),), service=((1210, 1370),),
              fuel=((1220, 1320, .04),)):
    """fuel: (sample before the first rise, number one past the last, litres per sample)"""
    speed = np.full(SAMPLES, 60.)
    for part in stand:
        speed[between(*part)] = 0
    rise = np.zeros(SAMPLES)
    for begin, stop, litres in fuel:
        rise[begin + 1:stop + 1] += litres
    metres = 600 + np.r_[0, np.cumsum(speed / 60)[:-1]]
    i = np.arange(SAMPLES)
    data = {
        'SessionTick': 5000 + i,
        'SessionNum': np.ones(SAMPLES, dtype=int),
        'SessionState': np.where(i < 300, 3, 4),
        'SessionFlags': (i >= 3000).astype('u4'),
        'LapDistPct': metres / 1200 % 1,
        'Speed': speed,
        'FuelLevel': (10 + np.cumsum(rise)).astype('f4'),
        'OnPitRoad': np.any([between(*part) for part in pit], axis=0),
        'PitstopActive': np.any([between(*part) for part in service], axis=0)
        if service else np.zeros(SAMPLES, dtype=bool),
        'PlayerCarTowTime': np.zeros(SAMPLES),
        # Asked for all along and cleared by the crew at sample 1290.
        'dpTireChange': (i < 1290).astype(float),
        'PitRepairLeft': np.where(between(1000, 1300), 12.5, 0),
        'PitOptRepairLeft': np.where(between(1000, 1250), 7.5, 0),
    }
    return data


def cut(data, begin, stop):
    return {name: values[begin:stop] for name, values in data.items()}


def only(data, meta=META):
    visit, = visits(data, meta)
    return visit


def test_every_field_of_a_stop_with_refuelling():
    visit = only(recording())
    assert visit == {
        'begin': 1000, 'begin_time': 16.667,    # 1000 / 60
        'end': 1600, 'end_time': 26.667,        # 1600 / 60
        'entry': 'hineingefahren', 'exit': 'herausgefahren',
        'duration': 10.0,                       # 600 / 60
        'standing': 3.0,                        # 180 / 60
        'service': 2.667,                       # 160 / 60
        'fuelled': pytest.approx(4.0, abs=.002), 'jumped': 0.0,
        'session': 'Race', 'position': 'im Rennen', 'under_way': True,
        'tyres': ['LF', 'RF', 'LR', 'RR'],
        'repair': 12.5, 'optional_repair': 7.5,
    }
    assert verdict(visit) == 'Rennstopp'
    assert refuelled(visit)


def test_seconds_count_ticks_where_the_recording_has_lost_some():
    # 60 ticks are missing before sample 500 and another 30 before sample 1500.
    data = recording()
    i = np.arange(SAMPLES)
    data['SessionTick'] = 5000 + i + np.where(i >= 500, 60, 0) + np.where(i >= 1500, 30, 0)
    visit = only(data)
    assert visit['begin_time'] == 17.667        # (1000 + 60) / 60
    assert visit['end_time'] == 28.167          # (1600 + 90) / 60
    assert visit['duration'] == 10.5            # (600 + 30) / 60


def test_a_change_on_the_right_side_only():
    data = recording()
    del data['dpTireChange']
    on, off = np.ones(SAMPLES), np.zeros(SAMPLES)
    assert only(data | {'dpLTireChange': off, 'dpRTireChange': on})['tyres'] == ['RF', 'RR']


def test_a_stop_without_refuelling_is_a_race_stop_too():
    visit = only(recording(fuel=()))
    assert visit['fuelled'] == 0 and visit['jumped'] == 0
    assert verdict(visit) == 'Rennstopp' and not refuelled(visit)


@pytest.mark.parametrize('samples, expected', [(19, False), (21, True)])
def test_refuelling_counts_from_a_fifth_of_a_litre(samples, expected):
    # 19 x 0.01 l = 0.19 l, 21 x 0.01 l = 0.21 l.
    visit = only(recording(fuel=((1220, 1220 + samples, .01),)))
    assert visit['fuelled'] == pytest.approx(samples / 100, abs=.002)
    assert refuelled(visit) is expected


def test_a_jump_inside_a_stop_is_not_refuelling():
    # 4 l steadily, then 5 l within one sample, 1340 to 1341.
    visit = only(recording(fuel=((1220, 1320, .04), (1340, 1341, 5.))))
    assert visit['fuelled'] == pytest.approx(4.0, abs=.002)
    assert visit['jumped'] == pytest.approx(5.0, abs=.002)


def test_the_fastest_refuelling_and_the_smallest_jump_are_told_apart():
    # The two values the stock holds next to the gap: 0.179 and 0.924 l per tick.
    visit = only(recording(fuel=((1220, 1230, .179), (1340, 1341, .924))))
    assert visit['fuelled'] == pytest.approx(1.79, abs=.002)
    assert visit['jumped'] == pytest.approx(.924, abs=.002)


def test_fuel_that_changes_on_the_way_in_or_out_does_not_belong_to_the_visit():
    # Samples 999 to 1000 and 1599 to 1600 cross the ends of the pit lane.
    visit = only(recording(fuel=((999, 1000, .1), (1599, 1600, .1))))
    assert visit['fuelled'] == 0 and visit['jumped'] == 0


def test_time_counts_ticks_and_survives_a_lost_one():
    data = recording(fuel=((1220, 1320, .179),))
    i = np.arange(SAMPLES)
    # One tick lost before sample 1250: inside lane, stand, service and
    # refuelling, so each lasts one tick longer. The fuel of both ticks shows
    # up in one step, 0.358 l, and is still refuelling.
    data['SessionTick'] = data['SessionTick'] + (i >= 1250)
    data['FuelLevel'] = data['FuelLevel'] + np.where(i >= 1250, .179, 0).astype('f4')
    visit = only(data)
    assert visit['begin_time'] == 16.667
    assert visit['end_time'] == 26.683     # 1601 / 60
    assert visit['duration'] == 10.017     # 601 / 60
    assert visit['standing'] == 3.017      # 181 / 60
    assert visit['service'] == 2.683       # 161 / 60
    assert visit['fuelled'] == pytest.approx(101 * .179, abs=.002)
    assert visit['jumped'] == 0


def test_two_stops_in_a_race():
    # The second one: 300 samples in the lane, 120 standing, 60 with service,
    # 50 x 0.1 l. Both stands together move the finish to 3000 + 300 = 3300.
    data = recording(pit=((1000, 1600), (2400, 2700)), stand=((1200, 1380), (2500, 2620)),
                     service=((1210, 1370), (2510, 2570)),
                     fuel=((1220, 1320, .04), (2515, 2565, .1)))
    first, second = visits(data, META)
    assert (first['begin'], first['end'], first['standing']) == (1000, 1600, 3.0)
    assert (second['begin'], second['end']) == (2400, 2700)
    assert (second['duration'], second['standing'], second['service']) == (5.0, 2.0, 1.0)
    assert first['fuelled'] == pytest.approx(4.0, abs=.002)
    assert second['fuelled'] == pytest.approx(5.0, abs=.002)
    # The request was cleared in the first stop.
    assert second['tyres'] == [] and second['repair'] == 0
    assert verdict(first) == verdict(second) == 'Rennstopp'


def test_service_during_a_part_of_the_stand():
    # 30 samples of service, the last 10 of them already rolling.
    visit = only(recording(service=((1360, 1390),)))
    assert visit['standing'] == 3.0 and visit['service'] == .5
    assert verdict(visit) == 'Rennstopp'


def test_a_stand_counts_from_one_second_and_below_half_a_metre_per_second():
    sixty = only(recording(stand=((1200, 1260),), service=((1210, 1250),)))
    assert sixty['standing'] == 1.0 and verdict(sixty) == 'Rennstopp'
    data = recording()
    data['Speed'][1200:1380] = .6
    assert only(data)['standing'] == 0
    data['Speed'][1200:1380] = .4
    assert only(data)['standing'] == 3.0


@pytest.mark.parametrize('begin, position', [
    (599, 'vor dem Start'), (600, 'im Rennen'),
    (3179, 'im Rennen'), (3180, 'nach dem eigenen Ziel')])
def test_entry_on_the_lap_line(begin, position):
    # The line is crossed at 600 and 3180. That very sample is already past it.
    data = recording(pit=((begin, begin + 100),), service=())
    assert only(data)['position'] == position


REASONS = {
    'keine Rennsitzung': lambda: recording() | {'SessionNum': np.zeros(SAMPLES, dtype=int)},
    # Cut in the middle of the service.
    'hineingesetzt: Dateianfang': lambda: cut(recording(), 1250, SAMPLES),
    'hineingesetzt: Abschleppen': lambda: recording() | {
        'PlayerCarTowTime': np.where(between(1000, 1150), 30., 0)},
    'hineingesetzt: Positionssprung': lambda: shifted(1000),
    'nicht herausgefahren: Dateiende': lambda: cut(recording(), 0, 1500),
    'nicht herausgefahren: Sprung': lambda: shifted(1600),
    'Einfahrt vor dem Start': lambda: recording(
        pit=((100, 280),), stand=((120, 240),), service=((130, 230),)),
    # Race under way since 300, the first crossing follows after the visit.
    'Einfahrt vor der ersten gezählten Linienüberfahrt, Rennen lief schon': lambda: recording(
        pit=((320, 500),), stand=((340, 460),), service=((350, 450),)),
    'Einfahrt nach dem eigenen Ziel': lambda: recording(
        pit=((3200, 3390),), stand=((3220, 3340),), service=((3230, 3330),)),
    'Stand unter 1 s': lambda: recording(stand=((1200, 1259),), service=((1210, 1250),)),
    'kein Service': lambda: recording(service=()),
}


def shifted(sample):
    """The car is 5 m further on from this sample than it can have driven."""
    data = recording()
    data['LapDistPct'] = (data['LapDistPct'] + (np.arange(SAMPLES) >= sample) * 5 / 1200) % 1
    return data


@pytest.mark.parametrize('reason', REASONS)
def test_each_reason_why_a_visit_is_no_race_stop(reason):
    assert verdict(only(REASONS[reason]())) == reason


def test_a_recording_that_begins_in_the_middle_of_a_service():
    visit = only(cut(recording(), 1250, SAMPLES))
    # 1600 - 1250 = 350 samples in the lane, 1380 - 1250 standing,
    # 1370 - 1250 with service, 1320 - 1250 = 70 rises of 0.04 l.
    assert (visit['begin'], visit['begin_time'], visit['end']) == (0, 0.0, 350)
    assert (visit['duration'], visit['standing'], visit['service']) == (5.833, 2.167, 2.0)
    assert visit['fuelled'] == pytest.approx(2.8, abs=.002)
    assert visit['tyres'] is None    # some may have been cleared already


def test_a_recording_that_ends_in_the_pit_lane():
    visit = only(cut(recording(), 0, 1300))
    # The last sample is 1299; nothing is known of the time after it.
    assert (visit['end'], visit['exit']) == (1299, 'Dateiende')
    assert (visit['duration'], visit['standing'], visit['service']) == (4.983, 1.65, 1.483)
    assert visit['fuelled'] == pytest.approx(3.16, abs=.002)     # 1299 - 1220 = 79 rises


def test_a_drive_across_the_line_in_the_pit_lane_is_no_jump():
    # Out of the lane exactly where the position goes from .999 to 0.
    visit = only(recording(pit=((1000, 1980),)))
    assert visit['exit'] == 'herausgefahren'


def test_a_recording_without_the_optional_channels():
    data = recording()
    for name in ('PlayerCarTowTime', 'dpTireChange', 'PitRepairLeft', 'PitOptRepairLeft'):
        del data[name]
    visit = only(data)
    assert visit['tyres'] is visit['repair'] is visit['optional_repair'] is None
    assert verdict(visit) == 'Rennstopp'


def test_tyre_requests_per_wheel_and_per_side():
    data = recording()
    del data['dpTireChange']
    on, off = np.ones(SAMPLES), np.zeros(SAMPLES)
    wheels = {'dpLFTireChange': off, 'dpRFTireChange': on, 'dpLRTireChange': off, 'dpRRTireChange': on}
    assert only(data | wheels)['tyres'] == ['RF', 'RR']
    assert only(data | {'dpLTireChange': on, 'dpRTireChange': off})['tyres'] == ['LF', 'LR']
    # Asked for on entry, withdrawn before the service begins at 1210.
    withdrawn = {'dpLTireChange': off, 'dpRTireChange': between(0, 1100)}
    assert only(data | withdrawn)['tyres'] == []


def test_missing_channels_and_track_length_are_named():
    data = recording()
    with pytest.raises(ValueError, match='es fehlt die Streckenlänge'):
        visits(data, META | {'TrackLength': ''})
    del data['Speed'], data['PitstopActive']
    with pytest.raises(ValueError, match='es fehlt Speed, PitstopActive'):
        visits(data, META)


def test_a_drive_without_a_pit_lane_has_no_visits():
    assert visits(recording(pit=((0, 0),)), META) == []


CODES = {'SessionTick': 'i', 'SessionNum': 'i', 'SessionState': 'i', 'SessionFlags': 'I',
         'OnPitRoad': '?', 'PitstopActive': '?'}
TEXT = b"""---
WeekendInfo:
 TrackName: testring
 TrackLength: 1.20 km
SessionInfo:
 Sessions:
 - SessionNum: 0
   SessionType: Practice
 - SessionNum: 1
   SessionType: Race
"""


def stored(path, data, monkeypatch):
    """The made-up recording as a disk recording."""
    monkeypatch.setattr(test_continuity, 'drive',
                        lambda n: {name: values[n] for name, values in data.items()})
    write_ibt(path, range(len(data['Speed'])), info=TEXT,
              channels={name: (CODES.get(name, 'f'), 1) for name in data})


def test_command_line_over_a_folder(tmp_path, monkeypatch, capsys):
    folder = tmp_path / 'disk'
    (folder / 'deeper').mkdir(parents=True)
    stored(folder / 'a.ibt', recording(), monkeypatch)
    stored(folder / 'deeper' / 'b.ibt', recording(fuel=()), monkeypatch)
    stored(folder / 'c.ibt', recording(service=()), monkeypatch)
    (folder / 'broken.ibt').write_bytes(b'too short')
    out = tmp_path / 'visits.jsonl'
    assert main(['--ibt', str(folder), '--out', str(out)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed == [
        'Aufzeichnungen: 4 · nicht auswertbar: 1',
        '  broken.ibt: ValueError: IBT-Kopf unvollständig',
        'Aufenthalte in der Boxengasse: 3',
        'Rennstopps: 2 · mit Tanken: 1 · ohne Tanken: 1',
        'Kein Rennstopp, erster zutreffender Grund:',
        '  kein Service: 1',
        'Rennstopps einzeln:',
        '  a.ibt | Zeilen 1000–1600 | Einfahrt 00:16,67 | Boxengasse 10,00 s | Stand 3,00 s'
        ' | Service 2,67 s | getankt 4,00 l | Sprünge 0,00 l | Reifen LF RF LR RR'
        ' | Reparatur 12,5 s + wahlweise 7,5 s',
        '  deeper/b.ibt | Zeilen 1000–1600 | Einfahrt 00:16,67 | Boxengasse 10,00 s | Stand 3,00 s'
        ' | Service 2,67 s | getankt 0,00 l | Sprünge 0,00 l | Reifen LF RF LR RR'
        ' | Reparatur 12,5 s + wahlweise 7,5 s',
    ]
    written = [json.loads(line) for line in out.read_text(encoding='utf-8').splitlines()]
    assert [(v['recording'], v['verdict']) for v in written] == [
        ('a.ibt', 'Rennstopp'), ('c.ibt', 'kein Service'), ('deeper/b.ibt', 'Rennstopp')]
    assert written[0]['track'] == 'testring' and written[0]['begin'] == 1000


def test_command_line_over_a_single_file(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'a.ibt'
    stored(path, recording(), monkeypatch)
    assert main(['--ibt', str(path)]) == 0
    assert 'Rennstopps: 1 · mit Tanken: 1' in capsys.readouterr().out
    assert main(['--ibt', str(tmp_path / 'missing')]) == 1


def test_nothing_is_written_next_to_the_recordings(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'a.ibt'
    stored(path, recording(), monkeypatch)
    monkeypatch.setattr(stops, 'scan', lambda source: pytest.fail('must not get this far'))
    for source, out in ((tmp_path, 'x.jsonl'), (tmp_path, 'deeper/x.jsonl'), (path, 'x.jsonl')):
        assert main(['--ibt', str(source), '--out', str(tmp_path / out)]) == 2
    assert [p.name for p in tmp_path.iterdir()] == ['a.ibt']
    assert 'nichts geschrieben' in capsys.readouterr().out


def test_a_stop_in_the_first_lap_of_a_car_that_started_past_the_line():
    # The car is .3 of the lap further on than in the table: the line comes during
    # the parade, at 600 - 360 = 240, and the car stands .05 past it at green, 300.
    data = recording(pit=((320, 500),), stand=((340, 460),), service=((350, 450),),
                     fuel=((360, 440, .1),))
    data['LapDistPct'] = (data['LapDistPct'] + .3) % 1
    visit = only(data)
    assert (visit['position'], visit['under_way'], verdict(visit)) == ('im Rennen', True, 'Rennstopp')
    assert visit['fuelled'] == pytest.approx(8.0, abs=.002)     # 80 x 0.1 l
    # Without the change to green in the recording the first crossing is the start, after the visit.
    assert verdict(only(cut(data, 310, SAMPLES))) == 'Einfahrt vor der ersten gezählten Linienüberfahrt, Rennen lief schon'
    # In the lane when the race goes green: the visit began before the start.
    data = recording(pit=((290, 500),), stand=((340, 460),), service=((350, 450),))
    data['LapDistPct'] = (data['LapDistPct'] + .3) % 1
    assert verdict(only(data)) == 'Einfahrt vor dem Start'
