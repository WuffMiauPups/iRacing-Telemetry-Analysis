"""The catalogue of all drives, checked on made-up recordings.

Disk recordings are laid out by write_ibt from tests/test_continuity.py and
then changed byte by byte where a channel needs other values than drive()
gives. Archives go through the live reader and recorder. Every expected value
is written out by hand; the comment next to it says how it was counted."""
import hashlib
import json
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import config
from engineer.data import catalogue
from engineer.data.catalogue import (archive_blocks, build, driven, entry, has_archive, main,
                                     summary, value_changes)
from telemetry.channel_archive import FOLDER, INDEX, ChannelArchive
from tests.fake_sim import FakeSim
from tests.test_continuity import write_archive, write_ibt

# Ticks 10..69: 60 rows, one second at 60 Hz.
TICKS = list(range(10, 70))

TEXT = b"""---
WeekendInfo:
 TrackName: testring
 TrackDisplayName: Test Ring
 TrackConfigName: Short
 TrackLength: 3.21 km
 TrackSkies: Partly Cloudy
 TrackSurfaceTemp: 30.50 C
 TrackAirTemp: 20.10 C
 TrackWindVel: 1.20 m/s
 TrackWindDir: 0.50 rad
 TrackRelativeHumidity: 55 %
 TrackPrecipitation: 0 %
 SubSessionID: 4711
 WeekendOptions:
  IsFixedSetup: 0
 TelemetryOptions:
  TelemetryDiskFile: ""
SessionInfo:
 Sessions:
 - SessionNum: 0
   SessionType: Practice
 - SessionNum: 1
   SessionType: Lone Qualify
 - SessionNum: 2
   SessionType: Race
DriverInfo:
 DriverCarIdx: 2
 DriverSetupName: base.sto
 DriverSetupIsModified: 1
 Drivers:
 - CarIdx: 0
   CarPath: pacecar
   CarScreenName: Pace Car
 - CarIdx: 2
   CarPath: testcar
   CarScreenName: Test Car GT3
CarSetup:
 UpdateCount: 3
 Chassis:
  Front:
   Camber: -3.0 deg
   ToeIn: -1.0 mm
 Tires:
  LeftFront:
   StartingPressure: 170 kPa
   LastHotPressure: 180 kPa
"""
# UpdateCount and LastHotPressure are readings, not settings: three remain.
SETTINGS = {'Chassis / Front / Camber': '-3.0 deg', 'Chassis / Front / ToeIn': '-1.0 mm',
            'Tires / LeftFront / StartingPressure': '170 kPa'}


def digest(text):
    """The 12-character hash as the brief defines it, written out here."""
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]


def patch(path, channels, row, name, value, element=0):
    """Overwrite one value of one row in a recording made by write_ibt."""
    sim = FakeSim(channels)
    code = channels[name][0]
    blob = bytearray(Path(path).read_bytes())
    at = (len(blob) - sim.row_size * len(TICKS) + row * sim.row_size
          + sim.offsets[name] + element * struct.calcsize('<' + code))
    struct.pack_into('<' + code, blob, at, value)
    Path(path).write_bytes(bytes(blob))


SESSIONS = {'SessionTime': ('d', 1), 'SessionTick': ('i', 1), 'SessionNum': ('i', 1),
            'Speed': ('f', 1), 'Gear': ('i', 1), 'CarIdxLapDistPct': ('f', 4)}


def two_sessions(path):
    """Rows 0..19 in session 0, rows 20..59 in session 1."""
    write_ibt(path, TICKS, channels=SESSIONS, info=TEXT)
    for row in range(20, 60):
        patch(path, SESSIONS, row, 'SessionNum', 1)


def csv_folder(folder):
    folder.mkdir()
    (folder / 'telemetry_detailed.csv').write_text(
        'SessionTime,Speed_ms,SessionNum,Lap,Gear\n'
        '10.0,40.0,0,1,3\n10.1,41.0,0,1,3\n10.2,42.0,0,1,3\n'
        '10.3,43.0,1,2,3\n10.4,44.0,1,2,3\n', encoding='utf-8')
    (folder / 'session_meta.json').write_text(json.dumps(
        {'car_name': 'Test Car GT3', 'track_name': 'Test Ring', 'session_type': 'Race'}),
        encoding='utf-8')


def test_disk_recording_with_two_driven_sessions(tmp_path):
    path = tmp_path / 'testcar_testring 2026-12-19 10-00-00.ibt'
    two_sessions(path)
    assert entry(path, tmp_path) == {
        'kind': 'ibt',
        'name': 'testcar_testring 2026-12-19 10-00-00.ibt',
        'date': '2026-12-19 10-00-00',          # last 19 characters of the stem
        'car': 'testcar',                       # CarIdx 2 = DriverCarIdx, not CarIdx 0
        'car_name': 'Test Car GT3',
        'track': 'testring', 'track_name': 'Test Ring', 'layout': 'Short',
        'track_length': '3.21 km',
        'event': digest('4711'),
        'listed': ['Practice', 'Lone Qualify', 'Race'],
        # 20 and 40 rows at 60 Hz: 0.333 s and 0.667 s; session 2 is never driven.
        'driven': [{'num': 0, 'type': 'Practice', 'rows': 20, 'seconds': 0.333},
                   {'num': 1, 'type': 'Lone Qualify', 'rows': 40, 'seconds': 0.667}],
        'hz': 60, 'rows': 60, 'seconds': 1.0,
        'setup': {'name': 'base.sto', 'fixed': False, 'modified': True, 'settings': 3,
                  'hash': digest(json.dumps(sorted(SETTINGS.items())))},
        'conditions': {'TrackSurfaceTemp': '30.50 C', 'TrackAirTemp': '20.10 C',
                       'TrackSkies': 'Partly Cloudy', 'TrackWindVel': '1.20 m/s',
                       'TrackWindDir': '0.50 rad', 'TrackRelativeHumidity': '55 %',
                       'TrackPrecipitation': '0 %'},
        # drive(): clock, tick and the own car's position move; speed 50 and
        # gear 4 stay; SessionNum changes at row 20.
        'channels': {'CarIdxLapDistPct': True, 'Gear': False, 'SessionNum': True,
                     'SessionTick': True, 'SessionTime': True, 'Speed': False},
        'error': '',
    }


def test_the_car_comes_from_the_driver_list_not_from_a_result(tmp_path):
    # The fastest lap of the session is listed with the same "- CarIdx:" line
    # as a driver and stands before the driver list. It is the driver's own.
    result = (b' Sessions:\n - SessionNum: 0\n   ResultsFastestLap:\n'
              b'   - CarIdx: 2\n     FastestLap: 3\n     FastestTime: 93.5\n')
    assert result.replace(b'\n', b'') not in TEXT.replace(b'\n', b'')
    text = TEXT.replace(b' Sessions:\n - SessionNum: 0\n', result)
    assert text != TEXT
    path = tmp_path / 'x.ibt'
    write_ibt(path, TICKS, info=text)
    found = entry(path, tmp_path)
    assert (found['car'], found['car_name']) == ('testcar', 'Test Car GT3')


@pytest.mark.parametrize('block_bytes', [catalogue.BLOCK_BYTES, 1])
def test_a_change_in_one_row_or_one_element_counts(tmp_path, monkeypatch, block_bytes):
    # With 1 byte per block every row is a block of its own.
    monkeypatch.setattr(catalogue, 'BLOCK_BYTES', block_bytes)
    channels ={'SessionTime': ('d', 1), 'OnPitRoad': ('?', 1), 'Speed': ('f', 1),
                'Throttle': ('f', 1), 'Gear': ('i', 1), 'CarIdxPosition': ('i', 4),
                'CarIdxLap': ('i', 4)}
    path = tmp_path / 'x.ibt'
    write_ibt(path, TICKS, channels=channels)
    patch(path, channels, 30, 'Speed', 51.0)               # 50 everywhere else
    patch(path, channels, 0, 'Throttle', 0.0)              # 1.0 from row 1 on
    patch(path, channels, 59, 'Gear', 5)                   # last row only
    patch(path, channels, 17, 'CarIdxPosition', 9, element=2)
    assert entry(path, tmp_path)['channels'] == {
        'SessionTime': True,
        'OnPitRoad': False,          # never set: zero in every row
        'Speed': True, 'Throttle': True, 'Gear': True, 'CarIdxPosition': True,
        'CarIdxLap': False,          # lap 0 for every car in the first 1.15 s
    }


def test_values_compare_with_nan_equal_to_nan():
    nan = np.nan
    assert value_changes([{'a': np.array([nan, nan]), 'b': np.array([1.0, 1.0])},
                          {'a': np.array([nan]), 'b': np.array([1.0, 2.0])},
                          {'c': np.array([[1, 2], [1, 3]])}]) == {
        'a': False, 'b': True, 'c': True}


PERSONS = b"""---
WeekendInfo:
 TrackName: testring
 SeriesID: 880011
 SeasonID: 880012
 SessionID: 880013
 SubSessionID: 880014
 LeagueID: 880015
 TelemetryOptions:
  TelemetryDiskFile: "telemetry/Testfahrer Eins/x.ibt"
DriverInfo:
 DriverCarIdx: 1
 DriverUserID: 880016
 DriverSetupName: base.sto
 Drivers:
 - CarIdx: 0
   UserName: Pace Fahrer Null
   UserID: 880018
 - CarIdx: 1
   UserName: Testfahrer Eins
   AbbrevName: Eins, T
   UserID: 880016
   TeamID: 880017
   TeamName: Team Beispielwagen
   ClubName: Testclub Nord
   CarPath: testcar
   CarScreenName: Test Car GT3
"""
PRIVATE = ('Testfahrer', 'Eins, T', 'Pace Fahrer', 'Team Beispielwagen', 'Testclub Nord',
           '880011', '880012', '880013', '880014', '880015', '880016', '880017', '880018')


def test_no_name_or_number_of_a_person_reaches_an_entry(tmp_path):
    path = tmp_path / 'x.ibt'
    write_ibt(path, TICKS, info=PERSONS)
    disk = entry(path, tmp_path)
    folder = tmp_path / '2026-12-19_10-05_Test_Ring_Practice'
    csv_folder(folder)
    (folder / 'session_meta.json').write_text(json.dumps({
        'car_name': 'Test Car GT3', 'session': {
            'UserName': 'Testfahrer Eins', 'DriverUserID': 880016, 'TeamName':
            'Team Beispielwagen', 'TeamID': 880017, 'LeagueID': 880015,
            'SeriesID': 880011, 'SubSessionID': 880014}}), encoding='utf-8')
    session = entry(folder, tmp_path)
    for found in (disk, session):
        assert found['error'] == '' and found['car_name'] == 'Test Car GT3'
        assert found['event'] == digest('880014') and len(found['event']) == 12
        text = json.dumps(found, ensure_ascii=False)
        assert [value for value in PRIVATE if value in text] == []


def test_the_folder_of_a_setup_does_not_enter_an_entry(tmp_path):
    # Shared setups lie in folders named after the person who made them.
    for n, name in enumerate((b'Testfahrer Eins\\race.sto', b'Testfahrer Eins/sub/race.sto', b'race.sto')):
        path = tmp_path / f'{n}.ibt'
        write_ibt(path, TICKS, info=PERSONS.replace(b'base.sto', name))
        found = entry(path, tmp_path)
        assert found['setup']['name'] == 'race.sto' and 'Testfahrer' not in json.dumps(found)


def test_event_is_none_without_a_real_subsession(tmp_path):
    for n, line in enumerate((b'', b' SubSessionID: \n', b' SubSessionID: 0\n',
                              b' SubSessionID: -1\n')):
        path = tmp_path / f'{n}.ibt'
        write_ibt(path, TICKS, info=b'---\nWeekendInfo:\n TrackName: testring\n' + line)
        assert entry(path, tmp_path)['event'] is None


def test_setup_hash_follows_the_settings(tmp_path):
    other_name = TEXT.replace(b'base.sto', b'other.sto')
    changed = TEXT.replace(b'Camber: -3.0 deg', b'Camber: -3.1 deg')
    without = TEXT.partition(b'CarSetup:')[0]
    setups = []
    for n, text in enumerate((TEXT, other_name, changed, without)):
        path = tmp_path / f'{n}.ibt'
        write_ibt(path, TICKS, info=text)
        setups.append(entry(path, tmp_path)['setup'])
    assert setups[0]['hash'] == digest(json.dumps(sorted(SETTINGS.items())))
    assert setups[1]['hash'] == setups[0]['hash']           # only the name differs
    assert setups[2]['hash'] != setups[0]['hash']
    assert setups[2]['settings'] == 3
    assert setups[3] == {'name': 'base.sto', 'fixed': False, 'modified': True,
                         'settings': 0, 'hash': None}


def unreadable(kind, name, date, error):
    return {'kind': kind, 'name': name, 'date': date, 'car': '', 'car_name': '',
            'track': '', 'track_name': '', 'layout': '', 'track_length': '',
            'event': None, 'listed': [], 'driven': [], 'hz': 0, 'rows': 0,
            'seconds': 0, 'setup': {'name': '', 'fixed': None, 'modified': None,
                                    'settings': 0, 'hash': None},
            'conditions': {}, 'channels': {}, 'error': error}


def test_unreadable_recordings_get_an_error_and_the_build_goes_on(tmp_path):
    disk, logs = tmp_path / 'disk', tmp_path / 'logs'
    disk.mkdir()
    logs.mkdir()
    write_ibt(disk / 'good 2026-12-19 10-00-00.ibt', TICKS)
    cut = disk / 'cut 2026-12-19 11-00-00.ibt'
    write_ibt(cut, TICKS)
    cut.write_bytes(cut.read_bytes()[:-10])
    broken = logs / '2026-12-19_12-00_Leer'
    broken.mkdir()
    (broken / 'telemetry_detailed.csv').write_text('SessionTime,Speed_ms\n', encoding='utf-8')
    csv_folder(logs / '2026-12-19_12-30_Test_Ring_Race')
    entries = build(disk, logs)
    assert [e['name'] for e in entries] == [
        '2026-12-19_12-00_Leer', '2026-12-19_12-30_Test_Ring_Race',
        'cut 2026-12-19 11-00-00.ibt', 'good 2026-12-19 10-00-00.ibt']
    assert entries[0] == unreadable('csv', '2026-12-19_12-00_Leer', '2026-12-19 12-00',
                                    'ValueError: Leere CSV')
    assert entries[2] == unreadable('ibt', 'cut 2026-12-19 11-00-00.ibt', '2026-12-19 11-00-00',
                                    'ValueError: Keine abgeschlossene Aufzeichnung oder Datei gekürzt')
    assert entries[1]['error'] == '' and entries[3]['error'] == ''
    assert entries[3]['rows'] == 60
    text = summary(entries)
    assert 'Fehler: 2' in text
    assert '  cut 2026-12-19 11-00-00.ibt: ValueError: Keine abgeschlossene' in text


def stock(tmp_path, monkeypatch):
    """Two disk recordings (one in a sub-folder) and three session folders,
    of which one holds no recording, plus files that are no recordings."""
    monkeypatch.setattr(config, 'ARCHIVE_PART_TICKS', 20)
    disk, logs = tmp_path / 'disk', tmp_path / 'logs'
    (disk / 'sub').mkdir(parents=True)
    (disk / 'empty').mkdir()
    two_sessions(disk / 'b_car 2026-12-19 11-00-00.ibt')
    write_ibt(disk / 'sub' / 'a_car 2026-12-19 12-00-00.ibt', TICKS)
    (disk / 'readme.txt').write_text('-', encoding='utf-8')
    logs.mkdir()
    csv_folder(logs / '2026-12-19_10-05_Test_Ring_Practice')
    archive = logs / '2026-12-19_10-10_Test_Ring_Race'
    archive.mkdir()
    write_archive(archive, TICKS)
    (logs / '2026-12-19_10-20_Ohne').mkdir()
    (logs / '2026-12-19_10-20_Ohne' / 'lap_summary.csv').write_text('-', encoding='utf-8')
    (logs / 'desktop.log').write_text('-', encoding='utf-8')
    (logs / 'garage.sqlite3').write_bytes(b'-')
    return disk, logs


def test_build_has_one_entry_per_recording_in_order(tmp_path, monkeypatch):
    disk, logs = stock(tmp_path, monkeypatch)
    # kind first (archive < csv < ibt), then name; "b_car" < "sub/".
    assert [(e['kind'], e['name']) for e in build(disk, logs)] == [
        ('archive', '2026-12-19_10-10_Test_Ring_Race'),
        ('csv', '2026-12-19_10-05_Test_Ring_Practice'),
        ('ibt', 'b_car 2026-12-19 11-00-00.ibt'),
        ('ibt', 'sub/a_car 2026-12-19 12-00-00.ibt')]
    assert [e['name'] for e in build(disk, None)] == [
        'b_car 2026-12-19 11-00-00.ibt', 'sub/a_car 2026-12-19 12-00-00.ibt']
    assert [e['kind'] for e in build(None, logs)] == ['archive', 'csv']
    assert build(None, None) == []


# drive() over ticks 10..69: the car is in lap 0 between 50.8 % and 55.8 %
# of the lap, so lap, lap times, pedals, steering and the other cars stay.
ARCHIVE_CHANGING = {'SessionTime', 'SessionTick', 'LapDistPct', 'YawNorth', 'FuelLevel',
                    'LFpressure', 'SteeringWheelTorque_ST', 'CarIdxLapDistPct',
                    'CarIdxEstTime'}
ARCHIVE_CHANNELS = (
    'SessionTime SessionTick SessionNum IsOnTrack OnPitRoad PlayerCarIdx Lap LapDistPct '
    'LapCurrentLapTime LapLastLapTime Speed Throttle Brake SteeringWheelAngle Gear YawNorth '
    'PlayerCarMyIncidentCount PlayerTrackSurface FuelLevel LFpressure SteeringWheelTorque_ST '
    'CarIdxLap CarIdxPosition CarIdxLapDistPct CarIdxLastLapTime CarIdxBestLapTime '
    'CarIdxEstTime GapAhead_s GapBehind_s').split()


def test_session_folders_with_archive_and_with_csv_only(tmp_path, monkeypatch):
    disk, logs = stock(tmp_path, monkeypatch)
    folder = logs / '2026-12-19_10-10_Test_Ring_Race'
    (folder / 'session_meta.json').write_text(json.dumps({
        'car_name': 'Test Car GT3', 'track_key': 'Test Ring - Short',
        'track_name': 'Test Ring - Short', 'track_config_name': 'Short',
        'session_type': 'Practice', 'setup': {'Chassis / Front / Camber': '-3.0 deg'},
        'session': {'TrackName': 'testring', 'TrackDisplayName': 'Test Ring',
                    'SubSessionID': 0, 'TrackSkies': 'Clear', 'TrackAirTemp': '21.00 C',
                    'IsFixedSetup': 1},
        'recording_context': {'TrackLength': '3.21 km', 'DriverSetupName': 'fixed.sto',
                              'DriverSetupIsModified': 0}}), encoding='utf-8')
    assert entry(folder, logs) == {
        'kind': 'archive', 'name': '2026-12-19_10-10_Test_Ring_Race',
        'date': '2026-12-19 10-10',                 # first 16 characters, "_" -> " "
        'car': '', 'car_name': 'Test Car GT3',      # the folder knows no CarPath
        # the sim's names from the session, not the app's track key
        'track': 'testring', 'track_name': 'Test Ring', 'layout': 'Short',
        'track_length': '3.21 km', 'event': None,   # SubSessionID 0
        'listed': ['Practice'],
        'driven': [{'num': 0, 'type': 'Practice', 'rows': 60, 'seconds': 1.0}],
        'hz': 60, 'rows': 60, 'seconds': 1.0,
        'setup': {'name': 'fixed.sto', 'fixed': True, 'modified': False, 'settings': 1,
                  'hash': digest(json.dumps([['Chassis / Front / Camber', '-3.0 deg']]))},
        'conditions': {'TrackSkies': 'Clear', 'TrackAirTemp': '21.00 C'},
        'channels': {name: name in ARCHIVE_CHANGING for name in sorted(ARCHIVE_CHANNELS)},
        'error': '',
    }
    assert entry(logs / '2026-12-19_10-05_Test_Ring_Practice', logs) == {
        'kind': 'csv', 'name': '2026-12-19_10-05_Test_Ring_Practice',
        'date': '2026-12-19 10-05',
        'car': '', 'car_name': 'Test Car GT3',
        'track': '',                                # no session: no TrackName
        'track_name': 'Test Ring',                  # track_name of session_meta.json
        'layout': '', 'track_length': '', 'event': None,
        'listed': ['Race'],
        # five rows 0.1 s apart: 10 Hz; session 1 is not listed.
        'driven': [{'num': 0, 'type': 'Race', 'rows': 3, 'seconds': 0.3},
                   {'num': 1, 'type': None, 'rows': 2, 'seconds': 0.2}],
        'hz': 10, 'rows': 5, 'seconds': 0.5,
        'setup': {'name': '', 'fixed': None, 'modified': None, 'settings': 0, 'hash': None},
        'conditions': {},
        'channels': {'Gear': False, 'Lap': True, 'SessionNum': True, 'SessionTime': True,
                     'Speed': True},
        'error': '',
    }


def test_driven_sessions_keep_the_order_they_first_appear_in():
    # Session 2 in rows 0, 1 and 5, session 0 in rows 2..4; 2 Hz: 1.5 s each.
    assert driven(np.array([2, 2, 0, 0, 0, 2]), ['Practice', 'Qualify', 'Race'], 2) == [
        {'num': 2, 'type': 'Race', 'rows': 3, 'seconds': 1.5},
        {'num': 0, 'type': 'Practice', 'rows': 3, 'seconds': 1.5}]


def test_overview_counts_a_recording_once_per_type_and_cuts_long_lists():
    def made(car, driven):
        return {**unreadable('ibt', car, '', ''), 'car': car, 'driven': driven,
                'seconds': 3600.0}
    unlisted = [{'num': 3, 'type': None, 'rows': 1, 'seconds': 1800.0},
                {'num': 4, 'type': None, 'rows': 1, 'seconds': 1800.0}]
    # 17 cars with one hour each; car00 drove two unlisted half-hour sessions.
    text = summary([made('car00', unlisted)] + [made(f'car{n:02}', []) for n in range(1, 17)])
    assert '  unbekannt: 1 Aufzeichnungen, 1.0 h' in text
    assert '  car14: 1 Aufzeichnungen, 1.0 h' in text
    assert 'car15' not in text and 'car16' not in text
    assert '  … und 2 weitere' in text


def listing(*folders):
    return sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns)
                  for folder in folders for p in folder.rglob('*'))


def test_command_writes_one_line_per_entry_and_refuses_source_folders(
        tmp_path, monkeypatch, capsys):
    disk, logs = stock(tmp_path, monkeypatch)
    before = listing(disk, logs)
    out = tmp_path / 'katalog.jsonl'
    assert main(['--ibt', str(disk), '--logs', str(logs), '--out', str(out)]) == 0
    lines = out.read_text(encoding='utf-8').splitlines()
    assert len(lines) == 4
    assert [json.loads(line) for line in lines] == build(disk, logs)
    printed = capsys.readouterr().out
    for refused in (disk / 'k.jsonl', logs / 'sub' / 'k.jsonl'):
        assert main(['--ibt', str(disk), '--logs', str(logs), '--out', str(refused)]) == 2
        assert not refused.exists()
    assert 'Quellordner' in capsys.readouterr().out
    assert listing(disk, logs) == before
    # Entries: two disk recordings, one archive, one CSV folder.
    assert 'Einträge: 4 (ibt 2, archive 1, csv 1)' in printed
    assert 'Fehler: 0' in printed
    # Cars: b_car testcar; the CSV folder names Test Car GT3; a_car (no
    # driver list) and the archive (no session_meta.json) name none.
    assert '  Test Car GT3: 1 Aufzeichnungen, 0.0 h' in printed
    assert '  testcar: 1 Aufzeichnungen, 0.0 h' in printed
    assert '  unbekannt: 2 Aufzeichnungen, 0.0 h' in printed
    # Session types: b_car Practice and Lone Qualify; a_car session 0 with no
    # list; the archive session 0 with no list; CSV Race and an unlisted 1.
    assert '  unbekannt: 3 Aufzeichnungen' in printed
    assert '  Practice: 1 Aufzeichnungen' in printed
    assert '  Race: 1 Aufzeichnungen' in printed
    assert 'Setups: 1 mit Namen, 0 fest' in printed
    assert 'Kanäle in 2 Platten-Aufzeichnungen (vorhanden / ändert sich):' in printed
    # b_car has six channels, a_car all of drive(): Speed constant in both,
    # SessionNum changes only in b_car, FuelLevel only in a_car.
    assert '  Speed: 2 / 0' in printed
    assert '  SessionNum: 2 / 1' in printed
    assert '  FuelLevel: 1 / 1' in printed
    assert '  OnPitRoad: 1 / 0' in printed
    assert '  LFwearL: 0 / 0' in printed


# --- Added after the first round of planted faults (run 17) ---------------------------------


@pytest.mark.parametrize('block_bytes', [catalogue.BLOCK_BYTES, 1])
def test_a_change_stays_with_the_channel_it_happened_in(tmp_path, monkeypatch, block_bytes):
    # Bytes of one row: Ping 0, Pong 1, padding 2-3, Alpha 4-7, Beta 8-11,
    # Cars 12-27 (four values of 4 bytes), More 28-43 (four values), Tail 44-47, End 48.
    monkeypatch.setattr(catalogue, 'BLOCK_BYTES', block_bytes)
    channels = {'Ping': ('?', 1), 'Pong': ('?', 1), 'Alpha': ('i', 1), 'Beta': ('i', 1),
                'Cars': ('i', 4), 'More': ('i', 4), 'Tail': ('i', 1), 'End': ('?', 1)}
    path = tmp_path / 'x.ibt'
    write_ibt(path, TICKS, channels=channels)
    patch(path, channels, 7, 'Pong', True)                  # byte 1, a neighbour of Ping
    patch(path, channels, 20, 'Alpha', 1 << 24)             # byte 7: only the top byte of Alpha
    patch(path, channels, 9, 'Cars', 7 << 24, element=3)    # byte 27: top byte of the last value
    patch(path, channels, 3, 'Tail', 1)                     # byte 44: only the bottom byte
    patch(path, channels, 50, 'End', True)                  # byte 48: the very last byte of a row
    found = entry(path, tmp_path)
    assert found['channels'] == {
        'Ping': False,      # its neighbour Pong changed, not Ping
        'Pong': True,
        'Alpha': True,
        'Beta': False,      # byte 7 belongs to Alpha, byte 8 would be the first of Beta
        'Cars': True,
        'More': False,      # byte 27 is the last of Cars, byte 44 the first of Tail
        'Tail': True,
        'End': True,
    }
    assert found['driven'] == []                            # no SessionNum channel


def test_a_change_in_the_second_row_alone_counts(tmp_path):
    channels = {'Speed': ('f', 1), 'Gear': ('i', 1)}
    path = tmp_path / 'x.ibt'
    write_ibt(path, TICKS, channels=channels)
    patch(path, channels, 1, 'Speed', 51.0)                 # 50 in rows 0 and 2..59
    assert entry(path, tmp_path)['channels'] == {'Gear': False, 'Speed': True}


def test_channels_are_listed_in_name_order(tmp_path):
    path = tmp_path / 'x.ibt'
    two_sessions(path)
    # The file lists SessionTime, SessionTick, SessionNum, Speed, Gear, CarIdxLapDistPct.
    assert list(entry(path, tmp_path)['channels']) == [
        'CarIdxLapDistPct', 'Gear', 'SessionNum', 'SessionTick', 'SessionTime', 'Speed']


def test_values_are_compared_across_blocks_with_nan_and_empty_blocks():
    nan = np.nan
    assert value_changes([
        {'a': np.array([5, 5]), 'e': np.array([])},
        {'a': np.array([6, 6]), 'e': np.array([3, 3])},     # differs from the first block only
        {'b': np.array([1, 2])},
        {'b': np.array([1, 1])},                            # equal again: the change stays
        {'c': np.array([1.0, nan])},                        # nan after a number
        {'d': np.array([nan, 1.0])},                        # number after nan
        {'f': np.array([4])},                               # a first block of one value
        {'f': np.array([4])},
        {'g': [1, 2]},                                      # a list, not an array
    ]) == {'a': True, 'e': False, 'b': True, 'c': True, 'd': True, 'f': False, 'g': True}


class Windows:
    """Records the windows archive_blocks asks for."""
    def __init__(self):
        self.asked = []

    def window(self, start, stop):
        self.asked.append((start, stop))
        return {}


def test_archive_blocks_cover_every_row_once(monkeypatch):
    monkeypatch.setattr(config, 'ARCHIVE_PART_TICKS', 20)
    for rows, expected in ((45, [(0, 20), (20, 40), (40, 45)]),
                           (41, [(0, 20), (20, 40), (40, 41)]),    # the last block is one row
                           (40, [(0, 20), (20, 40)]),
                           (0, [])):
        archive = Windows()
        assert list(archive_blocks(archive, rows)) == [{}] * len(expected)
        assert archive.asked == expected


def test_driven_sessions_with_numbers_outside_the_list_or_without_a_value():
    # 1 Hz. Numbers -1, 0 (twice), 2 and 5 with two listed types: only 0 has one.
    assert driven(np.array([-1, 0, 0, 2, 5]), ['Practice', 'Race'], 1) == [
        {'num': -1, 'type': None, 'rows': 1, 'seconds': 1.0},
        {'num': 0, 'type': 'Practice', 'rows': 2, 'seconds': 2.0},
        {'num': 2, 'type': None, 'rows': 1, 'seconds': 1.0},
        {'num': 5, 'type': None, 'rows': 1, 'seconds': 1.0}]
    # Two rows with the number 1 and two without a number (nan), in the order 1, nan, nan, 1.
    assert driven(np.array([1.0, np.nan, np.nan, 1.0]), ['A', 'B'], 1) == [
        {'num': 1, 'type': 'B', 'rows': 2, 'seconds': 2.0},
        {'num': None, 'type': None, 'rows': 2, 'seconds': 2.0}]


def test_a_recording_with_a_capital_extension_is_a_disk_recording(tmp_path):
    path = tmp_path / 'testcar_testring 2026-12-19 10-00-00.IBT'
    write_ibt(path, TICKS)
    found = entry(path, tmp_path)
    assert (found['kind'], found['error'], found['rows']) == ('ibt', '', 60)


def test_a_recording_that_cannot_be_opened_gets_its_error_too(tmp_path):
    # The file is not there at all: not a ValueError, and the name keeps its sub-folder.
    found = entry(tmp_path / 'sub' / 'gone 2026-12-19 10-00-00.ibt', tmp_path)
    assert found['error'].startswith('FileNotFoundError: ')
    assert 'gone' not in found['error'] and tmp_path.name not in found['error']    # no path
    assert found == unreadable('ibt', 'sub/gone 2026-12-19 10-00-00.ibt',
                               '2026-12-19 10-00-00', found['error'])


def test_an_operating_system_error_without_a_text_says_so(tmp_path, monkeypatch):
    def broken(path):
        raise OSError('C:/somebody/x.ibt')      # one argument: no strerror, the text is a path
    monkeypatch.setattr(catalogue, 'read', broken)
    assert entry(tmp_path / 'x.ibt', tmp_path)['error'] == 'OSError: ohne Text'


def test_a_csv_without_clock_and_session_number_and_without_session_file(tmp_path):
    folder = tmp_path / '2026-12-19_13-00_Ohne_Meta'
    folder.mkdir()
    (folder / 'telemetry_detailed.csv').write_text(
        'Speed_ms,Lap\n40.0,1\n41.0,1\n42.0,2\n', encoding='utf-8')
    assert entry(folder, tmp_path) == {
        'kind': 'csv', 'name': '2026-12-19_13-00_Ohne_Meta', 'date': '2026-12-19 13-00',
        'car': '', 'car_name': '',                  # the reader's placeholder is no car
        'track': '', 'track_name': '',              # the reader's track is the folder name
        'layout': '', 'track_length': '', 'event': None,
        'listed': [],                               # the reader's placeholder is no type
        'driven': [],
        # three rows; no clock, so the reader's 10 Hz stay: 0.3 s.
        'hz': 10, 'rows': 3, 'seconds': 0.3,
        'setup': {'name': '', 'fixed': None, 'modified': None, 'settings': 0, 'hash': None},
        'conditions': {},
        'channels': {'Lap': True, 'Speed': True},   # 40, 41, 42 and 1, 1, 2
        'error': '',
    }


def test_a_folder_has_an_archive_only_with_the_index_and_a_part(tmp_path):
    index_only, part_only, both, empty_folder = (
        tmp_path / n for n in ('index_only', 'part_only', 'both', 'empty'))
    for folder in (index_only, part_only, both, empty_folder):
        (folder / FOLDER).mkdir(parents=True)
    (index_only / FOLDER / INDEX).write_text('{}', encoding='utf-8')
    (part_only / FOLDER / 'part_0.npz').write_bytes(b'-')
    (both / FOLDER / INDEX).write_text('{}', encoding='utf-8')
    (both / FOLDER / 'part_0.npz').write_bytes(b'-')
    assert [has_archive(f) for f in (index_only, part_only, both, empty_folder,
                                     tmp_path / 'missing')] == [False, False, True, False, False]


def test_texts_of_a_session_folder_are_trimmed_and_the_recording_context_wins(
        tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ARCHIVE_PART_TICKS', 20)
    folder = tmp_path / '2026-12-19_14-00_Rules'
    folder.mkdir()
    write_archive(folder, TICKS)
    (folder / 'session_meta.json').write_text(json.dumps({
        'car_name': 'Test Car GT3', 'track_name': 'Other Name',
        'session': {'TrackDisplayName': '  Test Ring  ', 'TrackSkies': ' Clear ',
                    'TrackLength': '1 km'},
        'recording_context': {'TrackLength': '3.21 km'}}), encoding='utf-8')
    found = entry(folder, tmp_path)
    assert found['kind'] == 'archive' and found['error'] == ''
    assert found['track_name'] == 'Test Ring'               # the session's, without the blanks
    assert found['conditions'] == {'TrackSkies': 'Clear'}   # without the blanks
    assert found['track_length'] == '3.21 km'               # the context, not the session's 1 km


def test_the_setup_hash_does_not_depend_on_the_order_of_the_settings(tmp_path):
    head = TEXT.partition(b'CarSetup:')[0]
    reversed_setup = (b'CarSetup:\n Tires:\n  LeftFront:\n   StartingPressure: 170 kPa\n'
                      b' Chassis:\n  Front:\n   Camber: -3.0 deg\n   ToeIn: -1.0 mm\n')
    path = tmp_path / 'x.ibt'
    write_ibt(path, TICKS, info=head + reversed_setup)
    # Tires first in the file, but the same three settings as SETTINGS.
    assert entry(path, tmp_path)['setup']['hash'] == digest(json.dumps(sorted(SETTINGS.items())))


def test_a_car_line_in_the_middle_of_a_text_does_not_split_the_driver(tmp_path):
    text = TEXT.replace(b'   CarPath: testcar\n',
                        b'   TeamName: Foo - CarIdx: 9\n   CarPath: testcar\n')
    assert text != TEXT
    path = tmp_path / 'x.ibt'
    write_ibt(path, TICKS, info=text)
    found = entry(path, tmp_path)
    assert (found['car'], found['car_name']) == ('testcar', 'Test Car GT3')


def logged(name, kind='ibt', **fields):
    return {**unreadable(kind, name, '', ''), **fields}


def test_overview_is_exactly_the_sum_of_the_entries():
    shown = ['Speed', 'FuelLevel', 'OnPitRoad', 'LapDistPct', 'CarIdxLapDistPct',
             'CarIdxOnPitRoad', 'LFwearL', 'LFshockDefl', 'SessionTime', 'SessionNum',
             'SessionState', 'SessionTimeRemain']
    # a.ibt has all twelve, the 1st, 3rd, 5th ... change. b.ibt has the first six,
    # of which the 1st and the 4th change.
    first = {name: n % 2 == 0 for n, name in enumerate(shown)}
    second = {name: n in (0, 3) for n, name in enumerate(shown[:6])}
    a = logged('a.ibt', car='carB', car_name='Name B', track='ringX', track_name='Ring X',
               layout='Short', seconds=3600.0, channels=first,
               driven=[{'num': 0, 'type': 'Practice', 'rows': 1, 'seconds': 1800.0},
                       {'num': 1, 'type': 'Race', 'rows': 1, 'seconds': 1800.0}],
               setup={'name': 'one.sto', 'fixed': True, 'modified': None, 'settings': 0,
                      'hash': None})
    b = logged('b.ibt', car_name='Name A', track_name='Ring Y', seconds=5400.0, channels=second,
               driven=[{'num': 0, 'type': 'Practice', 'rows': 1, 'seconds': 5400.0}],
               setup={'name': '', 'fixed': False, 'modified': None, 'settings': 0, 'hash': None})
    c = logged('c', 'archive', layout='Long', seconds=2160.0, channels={'Speed': True},
               driven=[{'num': 7, 'type': None, 'rows': 1, 'seconds': 1080.0},
                       {'num': 8, 'type': None, 'rows': 1, 'seconds': 1080.0}],
               setup={'name': 'two.sto', 'fixed': None, 'modified': None, 'settings': 0,
                      'hash': None})
    d = logged('d', 'csv', car='carB', track='ringX', layout='Short', seconds=1800.0)
    # An unreadable recording is counted as an entry and an error, and nowhere else.
    bad = logged('bad.ibt', car='carZ', seconds=7200.0, error='ValueError: x',
                 channels={'Speed': True},
                 driven=[{'num': 0, 'type': 'Practice', 'rows': 1, 'seconds': 3600.0}],
                 setup={'name': 'bad.sto', 'fixed': True, 'modified': None, 'settings': 0,
                        'hash': None})
    # Inserted so that the order of the ties differs from the alphabetical one.
    assert summary([a, c, b, d, bad]).split('\n') == [
        'Einträge: 5 (ibt 3, archive 1, csv 1)',
        'Fehler: 1',
        '  bad.ibt: ValueError: x',
        'Nach Auto:',
        '  carB: 2 Aufzeichnungen, 1.5 h',                 # a 1 h + d 0.5 h
        '  Name A: 1 Aufzeichnungen, 1.5 h',                # b 5400 s; "N" before "u"
        '  unbekannt: 1 Aufzeichnungen, 0.6 h',             # c 2160 s
        'Nach Strecke und Layout:',
        '  ringX / Short: 2 Aufzeichnungen, 1.5 h',         # a and d
        '  Ring Y: 1 Aufzeichnungen, 1.5 h',                # b has no layout
        '  unbekannt / Long: 1 Aufzeichnungen, 0.6 h',      # c has neither track
        'Gefahrene Sitzungstypen (Aufzeichnungen mit dem Typ, Stunden darin):',
        '  Practice: 2 Aufzeichnungen, 2.0 h',              # a 0.5 h + b 1.5 h
        '  Race: 1 Aufzeichnungen, 0.5 h',
        '  unbekannt: 1 Aufzeichnungen, 0.6 h',             # c: two sessions, 2 x 0.3 h, one recording
        'Setups: 2 mit Namen, 1 fest',                      # one.sto, two.sto; a is fixed
        'Kanäle in 2 Platten-Aufzeichnungen (vorhanden / ändert sich):',
        '  Speed: 2 / 2',                # a: changes, b: changes
        '  FuelLevel: 2 / 0',
        '  OnPitRoad: 2 / 1',            # a only
        '  LapDistPct: 2 / 1',           # b only
        '  CarIdxLapDistPct: 2 / 1',     # a only
        '  CarIdxOnPitRoad: 2 / 0',
        '  LFwearL: 1 / 1',              # from here on only a has them
        '  LFshockDefl: 1 / 0',
        '  SessionTime: 1 / 1',
        '  SessionNum: 1 / 0',
        '  SessionState: 1 / 1',
        '  SessionTimeRemain: 1 / 0']


def test_overview_cuts_errors_at_five_and_lists_at_fifteen():
    def failed(count):
        return [unreadable('ibt', f'bad{n}.ibt', '', 'boom') for n in range(count)]

    def cars(count):
        return [logged(f'{n}.ibt', car=f'car{n:02}', seconds=3600.0) for n in range(count)]
    assert '…' not in summary(failed(5)) and 'bad4.ibt: boom' in summary(failed(5))
    seven = summary(failed(7))
    assert 'Fehler: 7' in seven and 'bad4.ibt: boom' in seven
    assert 'bad5.ibt' not in seven and '  … und 2 weitere' in seven
    assert 'car14' in summary(cars(15)) and '…' not in summary(cars(15))
    sixteen = summary(cars(16))
    assert 'car14' in sixteen and 'car15' not in sixteen and '  … und 1 weitere' in sixteen


def test_build_takes_only_what_lies_directly_in_the_folders(tmp_path):
    disk, logs = tmp_path / 'disk', tmp_path / 'logs'
    disk.mkdir()
    logs.mkdir()
    write_ibt(disk / 'B_car 2026-12-19 10-00-00.ibt', TICKS)
    write_ibt(disk / 'a_car 2026-12-19 11-00-00.ibt', TICKS)
    for name in ('old_ibt', 'a.ibt.bak', 'x.notibt'):
        (disk / name).write_text('-', encoding='utf-8')
    csv_folder(logs / 'Zeta')
    csv_folder(logs / 'alpha')
    (logs / 'outer').mkdir()
    csv_folder(logs / 'outer' / 'Inner')                    # one level too deep
    (logs / 'Dir').mkdir()
    (logs / 'Dir' / 'telemetry_detailed.csv').mkdir()       # a folder, not a recording
    # Plain order of the names: capital letters before small ones, per kind.
    assert [(e['kind'], e['name']) for e in build(disk, logs)] == [
        ('csv', 'Zeta'), ('csv', 'alpha'),
        ('ibt', 'B_car 2026-12-19 10-00-00.ibt'), ('ibt', 'a_car 2026-12-19 11-00-00.ibt')]


def test_command_takes_one_source_and_relative_paths(tmp_path, monkeypatch, capsys):
    disk, logs = stock(tmp_path, monkeypatch)
    monkeypatch.chdir(tmp_path)
    assert main(['--ibt', 'disk', '--out', 'only_disk.jsonl']) == 0
    assert len(Path('only_disk.jsonl').read_text(encoding='utf-8').splitlines()) == 2
    assert main(['--logs', 'logs', '--out', 'only_logs.jsonl']) == 0
    assert len(Path('only_logs.jsonl').read_text(encoding='utf-8').splitlines()) == 2
    capsys.readouterr()
    for refused in ('disk/k.jsonl', 'disk/sub/../k.jsonl', 'logs/../logs/k.jsonl'):
        assert main(['--ibt', 'disk', '--logs', 'logs', '--out', refused]) == 2
    assert main(['--ibt', 'disk', '--out', 'disk/k.jsonl']) == 2
    assert main(['--logs', 'logs', '--out', 'logs/k.jsonl']) == 2
    assert not (disk / 'k.jsonl').exists() and not (logs / 'k.jsonl').exists()
    assert capsys.readouterr().out.count('Quellordner') == 5


def test_command_names_the_refused_path_and_needs_an_output(tmp_path, monkeypatch, capsys):
    disk, logs = stock(tmp_path, monkeypatch)
    refused = disk / 'k.jsonl'
    assert main(['--ibt', str(disk), '--out', str(refused)]) == 2
    assert capsys.readouterr().out == (
        f'Ausgabe liegt in einem Quellordner, nichts geschrieben: {refused.resolve()}\n')
    with pytest.raises(SystemExit) as stop:
        main(['--ibt', str(disk)])
    assert stop.value.code == 2


def test_command_writes_utf8_with_plain_line_ends(tmp_path, monkeypatch):
    disk, logs = stock(tmp_path, monkeypatch)
    csv_folder(logs / '2026-12-19_10-30_Köln')
    out = tmp_path / 'katalog.jsonl'
    assert main(['--logs', str(logs), '--out', str(out)]) == 0
    raw = out.read_bytes()
    assert 'Köln'.encode('utf-8') in raw and b'\\u' not in raw
    assert b'\r' not in raw and raw.endswith(b'}\n')
    assert len(raw.decode('utf-8').splitlines()) == 3


def test_the_module_runs_as_a_command_and_reports_a_refusal_by_its_exit_code(
        tmp_path, monkeypatch):
    disk, logs = stock(tmp_path, monkeypatch)
    root = Path(catalogue.__file__).resolve().parents[2]

    def run(out):
        return subprocess.run([sys.executable, '-m', 'engineer.data.catalogue', '--ibt',
                               str(disk), '--logs', str(logs), '--out', str(out)],
                              cwd=root, capture_output=True)
    done = run(tmp_path / 'k.jsonl')
    assert done.returncode == 0
    assert len((tmp_path / 'k.jsonl').read_bytes().splitlines()) == 4
    refused = run(disk / 'k.jsonl')
    assert refused.returncode == 2 and not (disk / 'k.jsonl').exists()


def test_the_duration_is_rows_over_hz_to_the_millisecond(tmp_path):
    path = tmp_path / 'x.ibt'
    write_ibt(path, range(10, 60))
    # 50 rows at 60 Hz: 50 / 60 = 0.8333... s, rounded to 0.833.
    found = entry(path, tmp_path)
    assert (found['rows'], found['hz'], found['seconds']) == (50, 60, 0.833)


def test_an_archive_is_read_window_by_window(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ARCHIVE_PART_TICKS', 20)
    folder = tmp_path / '2026-12-19_14-30_Windows'
    folder.mkdir()
    write_archive(folder, TICKS)
    loaded = []
    original = ChannelArchive.__getitem__

    def spy(self, name):
        loaded.append(name)
        return original(self, name)
    monkeypatch.setattr(ChannelArchive, '__getitem__', spy)
    assert entry(folder, tmp_path)['error'] == ''
    # Only the clock (its length) and the session number are loaded whole;
    # the other channels come window by window.
    assert set(loaded) <= {'SessionTime', 'SessionNum'}


def test_the_word_driver_info_inside_a_line_does_not_start_the_driver_list(tmp_path):
    result = (b' Sessions:\n - SessionNum: 0\n   ResultsFastestLap:\n'
              b'   - CarIdx: 2\n     FastestLap: 3\n')
    text = TEXT.replace(b' Sessions:\n - SessionNum: 0\n', result).replace(
        b' TrackName: testring\n', b' TrackName: testring\n Note: see DriverInfo: below\n')
    assert text.count(b'DriverInfo:') == 2
    path = tmp_path / 'x.ibt'
    write_ibt(path, TICKS, info=text)
    found = entry(path, tmp_path)
    assert (found['car'], found['car_name']) == ('testcar', 'Test Car GT3')
