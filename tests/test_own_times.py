"""The driver's own times and the readable names, worked out by hand from made-up iRacing files."""
import json
import os
import struct
import time

import numpy as np
import pytest

from telemetry import own_times
from telemetry.garage import connect, scan
from telemetry.names import Names, short

HZ = 60
INFO = """---
WeekendInfo:
 TrackName: algarve gp
 TrackID: {track}
 TrackDisplayName: Autodromo Internacional do Algarve
 TrackConfigName: Grand Prix
 SubSessionID: {event}
SessionInfo:
 Sessions:
 - SessionNum: 0
   SessionType: {kind}
DriverInfo:
 DriverCarIdx: 3
 Drivers:
 - CarIdx: 1
   CarPath: other
   CarID: 5
   CarScreenName: Other
 - CarIdx: 3
   CarPath: sfl
   CarID: {car}
   CarScreenName: Super Formula Lights 324
"""


def lap(seconds, incident=False, scored=True):
    return seconds, incident, scored


def recording(folder, date, kind, laps, event, car=163, track=525, wet=0, first=2, warm=30,
              drive=lambda place: (50., 0., 1.)):
    """A file laid out as iRacing does, all channels as doubles. The sim's own time of a lap comes a
    second after the line and is two thousandths longer than the clock says. `first` is the number
    of the first lap, `drive` gives speed, brake and throttle at a place of the lap."""
    rows, official, incidents = [], 0.0, 0
    for number, (seconds, incident, scored) in enumerate([lap(.5), *laps, lap(20)]):
        before_line, last = number == 0, number == len(laps) + 1
        for i in range(30 if before_line else 300 if last else round(seconds * HZ)):
            place = .985 + i * .0005 if before_line else (i + .5) / round(seconds * HZ)
            shown = official if before_line or i >= HZ else before
            rows.append((len(rows) / HZ, place, first - 1 + number, shown, incidents, *drive(place), 0., 0., 0., wet, wet,
                         warm))
            incidents += incident and i == 100
        before, official = official, seconds + .002 if scored else -1
    names = ('SessionTime', 'LapDistPct', 'Lap', 'LapLastLapTime', 'PlayerCarMyIncidentCount', 'Speed', 'Brake',
             'Throttle', 'SteeringWheelAngle', 'OnPitRoad', 'SessionNum', 'TrackWetness', 'WeatherDeclaredWet',
             'TrackTempCrew')
    body = np.array(rows, '<f8').tobytes()
    info = INFO.format(kind=kind, event=event, car=car, track=track).encode()
    text = 144 + 144 * len(names)
    head = bytearray(text + len(info))
    struct.pack_into('<10i', head, 0, 2, 1, HZ, 0, len(info), text, len(names), 144, 1, 8 * len(names))
    struct.pack_into('<2i', head, 48, 0, len(head))
    struct.pack_into('<i', head, 140, len(rows))
    for i, name in enumerate(names):
        struct.pack_into('<4i32s64s32s', head, 144 + 144 * i, 5, 8 * i, 1, 0, name.encode(), b'', b'')
    head[text:] = info
    path = folder / 'telemetry' / f'sfl_algarve gp {date}.ibt'
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(bytes(head) + body)
    os.utime(path, (time.time() - 60,) * 2)  # not being written any more
    return path


@pytest.fixture
def catalogue(tmp_path):
    opened = []

    def read():
        scan(tmp_path / 'catalogue.sqlite3', tmp_path, tmp_path / 'logs')
        opened.append(connect(tmp_path / 'catalogue.sqlite3'))
        return opened[-1]
    yield read
    for db in opened:
        db.close()


def test_the_numbers_of_the_own_car_and_the_layout(tmp_path):
    path = recording(tmp_path, '2026-12-22 10-00-00', 'Race', [lap(20)], event=1)
    assert own_times.numbers(path) == (163, 525)


def test_best_lap_usual_qualifying_and_usual_race_pace(tmp_path, catalogue):
    drive = lambda *a, **k: recording(tmp_path, *a, **k)
    drive('2026-12-20 10-00-00', 'Lone Qualify', [lap(20.5), lap(20.0), lap(19.0, incident=True)], event=1)
    drive('2026-12-21 10-00-00', 'Lone Qualify', [lap(20.2)], event=2)
    # The first lap of a race begins with the start.
    drive('2026-12-21 11-00-00', 'Race', [lap(20.0), lap(21.0), lap(20.4), lap(20.3), lap(20.1, scored=False)], event=8, first=1)
    # Out of the car and back in: two files, one race.
    drive('2026-12-22 10-00-00', 'Race', [lap(20.6), lap(20.7)], event=3)
    drive('2026-12-22 10-30-00', 'Race', [lap(20.8)], event=3)
    drive('2026-12-23 10-00-00', 'Practice', [lap(19.8)], event=4)
    drive('2026-12-24 10-00-00', 'Race', [lap(20.5)] * 3, event=5, wet=3)
    drive('2026-12-25 10-00-00', 'Race', [lap(21.5)] * 3, event=6)  # more than 107 % of the best
    drive('2026-12-25 12-00-00', 'Race', [lap(20.1)] * 2, event=7)  # too short for a pace, a best lap it has
    found = own_times.sessions(catalogue())
    assert list(found) == [(163, 525)]
    times = own_times.times(found[163, 525])
    # Times of the sim. Qualifying 20.0 and 20.2, best laps 20.3, 20.6 and 20.1, medians 20.4 and 20.7.
    assert times['quali'] == dict(zeit=pytest.approx(20.102), n=2)
    assert times['beste'] == dict(zeit=pytest.approx(20.302), n=3)
    assert times['pace'] == dict(zeit=pytest.approx(20.552), n=2)
    assert times['rekord'] == dict(zeit=pytest.approx(19.802), n=18, date='2026-12-23', kind='other')
    assert own_times.times([]) is None


def test_a_time_for_every_day(tmp_path, catalogue):
    drive = lambda *a, **k: recording(tmp_path, *a, **k)
    drive('2026-12-01 10-00-00', 'Practice', [lap(21.0), lap(20.8), lap(21.4)], event=1, warm=40)
    # Two short races count together, the training of that day only for the qualifying it did not have.
    drive('2026-12-02 10-00-00', 'Practice', [lap(19.0)] * 3, event=2)
    drive('2026-12-02 11-00-00', 'Race', [lap(20.6), lap(20.2)], event=3, warm=20)
    drive('2026-12-02 12-00-00', 'Race', [lap(20.5)], event=4, warm=26)
    # One lap is a whole qualifying, but two are not much of a race.
    drive('2026-12-03 10-00-00', 'Lone Qualify', [lap(20.0)], event=5)
    drive('2026-12-03 11-00-00', 'Race', [lap(20.1)] * 2, event=6)
    drive('2026-12-04 10-00-00', 'Race', [lap(22.0)] * 4, event=7, wet=3)
    own, = own_times.sessions(catalogue()).values()

    def days(kind):
        return [(d['date'][8:], d['kind'], d['n'], round(d['zeit'], 3), d['warm']) for d in own_times.days(own, kind)]
    assert days('quali') == [('01', 'other', 3, 20.802, 40), ('02', 'other', 3, 19.002, 30), ('03', 'quali', 1, 20.002, 30)]
    assert days('beste') == [('01', 'other', 3, 20.802, 40), ('02', 'race', 3, 20.202, 22)]
    assert days('pace') == [('01', 'other', 3, 21.002, 40), ('02', 'race', 3, 20.502, 22)]


def test_a_catalogue_from_before_the_heat_was_kept(tmp_path, catalogue, monkeypatch):
    recording(tmp_path, '2026-12-22 10-00-00', 'Race', [lap(20)] * 3, event=1, warm=35)
    db = catalogue()
    with db:
        db.execute('DELETE FROM own_heat')
    (old,), = own_times.sessions(db).values()
    assert old['warm'] == [] and [d['warm'] for d in own_times.days([old], 'pace')] == [None]
    (new,), = own_times.sessions(catalogue()).values()
    assert new['warm'] == [35, 35, 35] and new['laps'] == old['laps']
    # The app from before has to get along with it as well. It takes four values per lap.
    assert [len(values) for laps, in db.execute('SELECT laps FROM own_laps') for values in json.loads(laps)] == [4, 4, 4]
    monkeypatch.setattr(own_times, 'read_ibt', lambda path: 1 / 0)
    catalogue()  # once is enough


def test_each_car_and_layout_for_itself(tmp_path, catalogue):
    for number, (car, track) in enumerate([(163, 525), (99, 525), (163, 14)], 1):
        recording(tmp_path, f'2026-12-2{number} 10-00-00', 'Race', [lap(20 + number)], event=1, car=car, track=track)
    found = own_times.sessions(catalogue())
    assert {key: session['laps'] for key, (session,) in found.items()} == {
        (163, 525): [(21.002, 1)], (99, 525): [(22.002, 1)], (163, 14): [(23.002, 1)]}


def test_a_recording_is_read_once_and_forgotten_with_its_file(tmp_path, catalogue, monkeypatch):
    path = recording(tmp_path, '2026-12-22 10-00-00', 'Race', [lap(20)], event=1)
    db = catalogue()
    assert own_times.tracks(db) == {525: 'algarve gp'}
    monkeypatch.setattr(own_times, 'read_ibt', lambda path: 1 / 0)
    assert len(own_times.sessions(catalogue())) == 1
    path.unlink()
    assert own_times.sessions(catalogue()) == {} and own_times.tracks(db) == {}
    assert db.execute('SELECT * FROM own_heat').fetchall() == []


def test_names_come_from_the_recordings(tmp_path, catalogue):
    recording(tmp_path, '2026-12-22 10-00-00', 'Race', [lap(20)], event=1)
    names = Names(catalogue())
    assert names.track('algarve gp') == ('Algarve', 'Grand Prix')
    assert names.full('algarve gp') == 'Autodromo Internacional do Algarve - Grand Prix'
    assert names.car('sfl') == 'Super Formula Lights 324'
    # What no recording names is shown the way it is filed.
    assert names.car('ferrari296gt3') == 'ferrari296gt3'
    assert names.track('okayama full') == ('Okayama Full', '')
    assert Names().track('Autodromo_Nazionale_Monza_-_GP') == ('Monza', 'GP')


@pytest.mark.parametrize('track, name', [
    ('Circuit de Spa-Francorchamps', 'Spa-Francorchamps'), ('Suzuka International Racing Course', 'Suzuka'),
    ('Autódromo José Carlos Pace', 'Autódromo José Carlos Pace'), ('Motorsport Arena Oschersleben', 'Oschersleben'),
    ('Okayama International Circuit', 'Okayama'), ('Red Bull Ring', 'Red Bull Ring'), ('', '')])
def test_tracks_are_called_what_people_call_them(track, name):
    assert short(track) == name
