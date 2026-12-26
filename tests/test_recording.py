"""From the shared memory to the Data Center, without a running sim."""
import csv
import ctypes
import io
import threading
import time

import numpy as np
import pytest

import config
from telemetry import channels, data_logger
from telemetry.channel_archive import ChannelArchive
from telemetry.connection import IRacingConnection
from telemetry.engineering import lap_data, subsamples
from telemetry.garage import describe, stamp
from telemetry.lap_data import get_lap_times
from telemetry.lap_stats import lap_stats
from telemetry.recorder import SessionRecorder
from telemetry.recordings import metadata, read
from telemetry.session_meta import write_session_meta
from telemetry.tick_source import BufferRing, TickReader
from telemetry.track_map import TrackMapper
from tests.fake_sim import CHANNELS, FakeSim, drive


@pytest.fixture
def sim():
    return FakeSim(CHANNELS)


def numbers(ticks):
    return [t.number for t in ticks]


def test_every_tick_once_and_complete(sim):
    ring = BufferRing(sim.memory)
    sim.publish(10, sim.pack(drive(10)))
    tick, = ring.read_new()
    assert tick.layout.value(tick.data, 'SessionTick') == 10
    assert tick.layout.value(tick.data, 'CarIdxPosition') == [1, 2, 3, 4]
    assert ring.read_new() == []
    for n in (11, 12, 13):
        sim.publish(n, sim.pack(drive(n)))
    assert numbers(ring.read_new()) == [11, 12, 13]
    assert ring.lost == 0


def test_overrun_is_counted_and_counter_restart_recovers(sim):
    ring = BufferRing(sim.memory)
    for n in (10, 20, 21, 22):
        sim.publish(n, sim.pack(drive(n)))
        if n == 10:
            ring.read_new()
    assert numbers(ring.read_new()) == [20, 21, 22]
    assert ring.lost == 9
    for n in (1, 2, 3):
        sim.publish(n, sim.pack(drive(n)))
    assert numbers(ring.read_new()) == [3]


def test_buffer_being_overwritten_is_skipped(sim):
    ring = BufferRing(sim.memory)
    for n in (1, 2, 3):
        sim.publish(n, sim.pack(drive(n)))
        if n == 1:
            ring.read_new()
    sim.memory[48 + 16 * 2 + 8] = 5       # the sim has begun rewriting tick 2
    assert numbers(ring.read_new()) == [3]
    assert ring.lost == 1


@pytest.mark.parametrize('written', ['nothing', 'half', 'all', 'all by an older build'])
def test_the_newest_buffer_is_skipped_too_when_the_sim_overtakes_the_reader(sim, written):
    class Memory(bytearray):
        """Holds the reader up right before it copies a row."""
        def __getitem__(self, part):
            if isinstance(part, slice) and part.start >= sim.first_buffer and held_up:
                held_up.pop()()
            return super().__getitem__(part)

    def sim_goes_on():
        for n in (4, 5):
            sim.publish(n, sim.pack(drive(n)))
        row = sim.pack(drive(6))          # into the buffer of tick 3
        if written.startswith('all'):
            sim.publish(6, row)
            if written != 'all':
                sim.memory[48 + 8] = 0
        else:
            sim.begin(6, row[:sim.row_size // 2] if written == 'half' else b'')

    held_up = []
    sim.memory = Memory(sim.memory)
    ring = BufferRing(sim.memory)
    sim.publish(2, sim.pack(drive(2)))
    assert numbers(ring.read_new()) == [2]
    sim.publish(3, sim.pack(drive(3)))
    if written == 'all by an older build':
        sim.memory[48 + 8] = 0            # it leaves the counter of the begun ones at zero
    held_up.append(sim_goes_on)
    assert ring.read_new() == [] and not held_up
    if not written.startswith('all'):
        assert numbers(ring.read_new()) == [4, 5]
        sim.publish(6, sim.pack(drive(6)))
    tick = ring.read_new()[-1]
    assert tick.data == sim.pack(drive(6)) and tick.number == tick.layout.value(tick.data, 'SessionTick') == 6
    assert ring.lost == 1 and [gap['session_tick'] for gap in ring.gaps] == [4]


@pytest.mark.parametrize('begun', [0, 1, 2, 3, 4, 6])
def test_a_whole_newest_buffer_is_read(sim, begun):
    # Whatever the sim leaves in the counter: only a change since the table was read is a new write.
    ring = BufferRing(sim.memory)
    sim.publish(3, sim.pack(drive(3)))
    sim.memory[48 + 8] = begun
    assert numbers(ring.read_new()) == [3]


def test_an_empty_tick_is_lost_whatever_the_counters_say(sim):
    ring = BufferRing(sim.memory)
    for n in (10, 11, 12, 13, 14):
        sim.publish(n, bytes(sim.row_size) if n in (11, 13) else sim.pack(drive(n)))
        assert numbers(ring.read_new()) == ([] if n in (11, 13) else [n])
    assert ring.lost == 2 and [gap['tick'] for gap in ring.gaps] == [12, 14]
    assert all(gap['session_tick'] for gap in ring.gaps)


def test_reader_thread_keeps_up_with_a_busy_consumer(sim, monkeypatch):
    class Irsdk:
        is_initialized = is_connected = True
        _shared_mem = sim.memory
        startup = staticmethod(lambda: True)

        def shutdown(self):
            pass

    Irsdk.is_initialized = False
    monkeypatch.setattr('telemetry.tick_source.irsdk.IRSDK', Irsdk)
    sim.publish(1, sim.pack(drive(1)))
    reader = TickReader()
    reader.start()
    time.sleep(.1)
    Irsdk.is_initialized = True
    for n in range(2, 62):
        sim.publish(n, sim.pack(drive(n)))
        time.sleep(1 / 60)
    time.sleep(.1)
    reader.stop()
    got = numbers(reader.drain())
    assert got == sorted(set(got)) and got[-1] == 61
    assert reader.lost <= 3               # tolerate a stalled test machine


def test_reader_thread_comes_first(monkeypatch):
    seen, asked = [], threading.Event()

    class Irsdk:
        is_initialized = is_connected = False

        def startup(self):
            seen.append(ctypes.windll.kernel32.GetThreadPriority(ctypes.c_void_p(-2)))
            asked.set()

        def shutdown(self):
            pass

    monkeypatch.setattr('telemetry.tick_source.irsdk.IRSDK', Irsdk)
    reader = TickReader()
    reader.start()
    assert asked.wait(10)
    reader.stop()
    assert seen[0] == 2  # THREAD_PRIORITY_HIGHEST


class Connection(IRacingConnection):
    """Delivers prepared ticks and session data."""
    weekend_info = {'TrackID': 5, 'TrackName': 'ring', 'TrackDisplayName': 'Ring',
                    'WeekendOptions': {'IsFixedSetup': 1}}
    driver_info = {'DriverUserID': 4711, 'DriverCarIdx': 0, 'DriverCarRedLine': 8000.0,
                   'DriverSetupName': 'a.sto',
                   'Drivers': [{'UserName': 'PRIVATE', 'CarScreenName': 'Car'}]}
    split_time_info = {'Sectors': [{'SectorNum': 0, 'SectorStartPct': 0.0},
                                   {'SectorNum': 1, 'SectorStartPct': 0.4}]}
    car_setup = {'UpdateCount': 3, 'Chassis': {'Rear': {'Wing': 7, 'LastHotPressure': '1'}}}

    def __init__(self):
        super().__init__()
        self.pending = []

    def drain_ticks(self):
        ticks, self.pending = self.pending, []
        return ticks


@pytest.fixture
def session(sim, tmp_path, monkeypatch):
    """Three and a half laps of 20 s, recorded in 0.1 s batches."""
    monkeypatch.setattr(config, 'ARCHIVE_PART_TICKS', 1000)
    folder = tmp_path / '2026-01-01_10-00_Ring_Practice'
    conn = Connection()
    folder.mkdir()
    write_session_meta(folder, conn, 'Ring', 'Ring', 'Practice')
    recorder = SessionRecorder(folder, TrackMapper())
    ring = BufferRing(sim.memory)
    for n in range(1, 4201):
        sim.publish(n, sim.pack(drive(n)))
        conn.pending += [t._replace(time=n / 60) for t in ring.read_new()]
        if n % 6 == 0:
            recorder.process(conn, gap_ahead=1.5)
    recorder.close()
    assert recorder.archive.error is None and not recorder._reported
    return folder


def test_csv_has_every_tick_and_the_lap_times(session):
    with (session / 'telemetry_detailed.csv').open() as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 4200
    assert np.allclose(np.diff([float(r['SessionTime']) for r in rows]), 1 / 60)
    times = get_lap_times(session)
    assert (times[1], times[2]) == (20.001, 20.002)
    with (session / 'lap_summary.csv').open() as f:
        assert [r['LapTime'] for r in csv.DictReader(f)] == ['', '20.001', '20.002', '']


def recording(sim, folder, ticks):
    """A recorder that got so many ticks and is still open."""
    conn, ring = Connection(), BufferRing(sim.memory)
    recorder = SessionRecorder(str(folder), TrackMapper())
    for n in range(1, ticks + 1):
        sim.publish(n, sim.pack(drive(n)))
        conn.pending = ring.read_new()
        recorder.process(conn)
    return recorder


def recorded(folder):
    """The numbers of the ticks in the CSV."""
    with (folder / 'telemetry_detailed.csv').open() as f:
        return [round((float(row['SessionTime']) - 100) * 60) for row in csv.DictReader(f)]


def before_each_write(monkeypatch, step):
    """Let `step` run whenever the tick CSV is written to the disk."""
    class Disk(io.FileIO):
        def write(self, data):
            step()
            return super().write(data)

    def opened(path, mode, **how):
        if 'detailed' in path:
            return io.TextIOWrapper(io.BufferedWriter(Disk(path, mode)), **how)
        return open(path, mode, **how)
    monkeypatch.setattr(data_logger, 'open', opened, raising=False)


def test_the_recording_does_not_wait_for_a_busy_disk(sim, tmp_path, monkeypatch):
    all_recorded, waited = threading.Event(), []

    def busy():
        waited.append(all_recorded.wait(5))
        all_recorded.set()
        time.sleep(.02)
    before_each_write(monkeypatch, busy)
    recorder = recording(sim, tmp_path, 600)
    all_recorded.set()
    recorder.close()
    assert waited and all(waited)
    assert recorded(tmp_path) == list(range(1, 601))


def test_a_failing_disk_is_reported_once_and_does_not_end_the_file(sim, tmp_path, monkeypatch, capsys):
    calls = []

    def full_for_a_while():
        calls.append(1)
        if len(calls) in (2, 3, 5):
            raise OSError(28, 'No space left on device')
    before_each_write(monkeypatch, full_for_a_while)
    recording(sim, tmp_path, 600).close()
    rows = recorded(tmp_path)
    assert len(calls) > 5 and rows[-60:] == list(range(541, 601))
    assert rows == sorted(set(rows) & set(range(1, 601)))  # none is torn
    assert capsys.readouterr().out.count('No space left') == 1


def test_a_crash_costs_only_the_ticks_after_the_last_flush(sim, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'TICK_FLUSH_INTERVAL', 5)
    recorder = recording(sim, tmp_path, 33)
    until = time.time() + 5
    while (lines := (tmp_path / 'telemetry_detailed.csv').read_bytes().count(b'\n')) < 31 and time.time() < until:
        time.sleep(.01)
    recorder.close()
    assert lines == 31  # with the header


def test_archive_is_lossless_across_parts(session):
    archive = ChannelArchive.find(session)
    assert len(list((session / 'channels').glob('*.npz'))) == 5
    assert set(CHANNELS) | {'GapAhead_s', 'GapBehind_s'} == set(archive)
    assert list(archive['SessionTick']) == list(range(1, 4201))
    assert archive['CarIdxPosition'].shape == (4200, 4)
    assert archive['GapAhead_s'][0] == 1.5 and np.isnan(archive['GapBehind_s']).all()
    part = archive.window(990, 2010)
    assert list(part['SessionTick']) == list(range(991, 2011))
    assert part['SteeringWheelTorque_ST'].shape == (1020, 6)


def test_data_center_reads_the_archive(session):
    path = session / 'telemetry_detailed.csv'
    *_, best, clean, total, payload = describe(path, 'CSV')
    assert (clean, total) == (3, 3) and best == pytest.approx(20, abs=.005)
    meta, lap = payload['meta'], payload['laps'][0]
    assert meta['hz'] == 60 and meta['splits'] == [0.0, 0.4]
    assert meta['setup'] == {'Chassis / Rear / Wing': '7'}
    assert meta['session']['IsFixedSetup'] == '1'
    assert '4711' not in str(payload) and 'PRIVATE' not in str(payload)
    assert lap['official'] == pytest.approx([8, 12], abs=.01)
    assert 170 < lap['LF_press'] < 171
    data = lap_data(dict(path=str(path), stamp=stamp(path)), lap)
    assert len(data['Speed']) == lap['j'] - lap['i']


def test_old_csv_without_archive_keeps_its_rate(tmp_path):
    path = tmp_path / 'telemetry_detailed.csv'
    path.write_text('SessionTime,Speed_ms\n' + ''.join(f'{i / 10},5\n' for i in range(20)))
    assert read(path)[0]['hz'] == 10


def test_metadata_keeps_session_fields_but_no_person():
    meta = metadata(b'WeekendInfo:\n TrackID: 8\n TrackNumTurns: 19\n WeekendOptions:\n'
                    b'  IsFixedSetup: 1\n TelemetryOptions:\n  TelemetryDiskFile: "x"\n'
                    b'DriverInfo:\n DriverCarIdx: 0\n DriverUserID: 4711\n'
                    b' DriverCarRedLine: 8000.000\n Drivers:\n - CarIdx: 0\n   UserName: PRIVATE\n'
                    b'SplitTimeInfo:\n Sectors:\n - SectorNum: 0\n   SectorStartPct: 0.000000\n'
                    b' - SectorNum: 1\n   SectorStartPct: 0.313076\n')
    assert meta['session']['TrackNumTurns'] == '19'
    assert meta['session']['DriverCarRedLine'] == '8000.000'
    assert meta['IsFixedSetup'] == '1' and meta['splits'] == [0.0, .313076]
    assert '4711' not in str(meta) and 'PRIVATE' not in str(meta)


def test_subsamples_lead_up_to_their_tick():
    x, y = subsamples({'T': np.arange(12.).reshape(2, 6), 'LapDistPct': np.array([0., .6])}, 'T')
    assert list(y) == list(range(12))
    assert x[5] == 0 and x[-1] == 60 and np.allclose(np.diff(x[5:]), 10)


def test_lap_stats_slip_and_missing_channels():
    n = 100
    data = {'Throttle': np.zeros(n), 'Brake': np.ones(n), 'Speed': np.full(n, 40.),
            'Gear': np.r_[np.full(50, 4), 0, np.full(49, 3)],
            'LFspeed': np.full(n, 40.), 'RFspeed': np.full(n, 36.)}
    stats = lap_stats(data, slice(0, n), np.full(n, 1 / 60))
    assert stats['lock_front'] == pytest.approx(10)
    assert stats['shifts'] == 1
    assert stats['coast'] == 0
    assert 'lock_rear' not in stats and 'oil' not in stats


def test_catalogue_is_complete_and_grouped():
    known = channels.load()
    assert len(known) >= 334
    assert {'LFshockDefl', 'EnergyERSBattery', 'SteeringWheelTorque_ST'} <= known.keys()
    assert not [k for k in known if channels.group(k) == 'Sonstige']
    assert channels.group('Pitch') == 'Bewegung'
    assert channels.group('AirPressure') == 'Wetter'
    assert channels.group('CarIdxLap') == 'Alle Autos'
