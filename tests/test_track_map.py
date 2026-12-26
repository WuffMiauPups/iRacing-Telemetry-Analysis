"""The track map, driven on a made-up circuit and by the tool from a recording.

The circuit is not symmetric, so a mirrored or turned map does not pass."""
import json
import math
from pathlib import Path

import numpy as np
import pytest

import config
from telemetry import track_db, track_map
from telemetry.recorder import SessionRecorder
from telemetry.tick_source import BufferRing
from telemetry.track_map import TrackMapper, close_lap
from tests.fake_sim import CHANNELS, FakeSim
from tests.test_recording import Connection

HZ, SPEED = 60, 50.0
ANGLE = np.linspace(0, 2 * np.pi, 4001)
RADIUS = 300 + 60 * np.cos(2 * ANGLE) + 40 * np.sin(3 * ANGLE)
EAST, NORTH = RADIUS * np.sin(ANGLE), RADIUS * np.cos(ANGLE)
WAY = np.r_[0, np.cumsum(np.hypot(np.diff(EAST), np.diff(NORTH)))]
LENGTH = WAY[-1]
SIZE = max(np.ptp(EAST), np.ptp(NORTH))


def place(laps, aside=0.0):
    """Metres east and north where that much of the lap is driven, aside of the line towards the infield."""
    pct = np.asarray(laps) % 1
    x, z = np.interp(pct, WAY / LENGTH, EAST), np.interp(pct, WAY / LENGTH, NORTH)
    inwards = 1 - np.asarray(aside) / np.hypot(x, z)
    return x * inwards, z * inwards


def drive(begin, end, speed=SPEED, aside=lambda laps: laps * 0.0):
    """One row (pct, east, north, in the pit lane) per tick between two places counted in laps."""
    laps = np.arange(begin, end, math.copysign(speed / HZ / LENGTH, end - begin))
    return np.c_[laps % 1, *place(laps, aside(laps)), laps * 0]


def ticks(rows):
    """Channels of the sim for a driven way. In corners the car points up to 8 degrees further in."""
    way = np.gradient(rows[:, 1]) * HZ, np.gradient(rows[:, 2]) * HZ
    speed = np.hypot(*way)
    course = np.unwrap(np.arctan2(*way))
    yaw = course + np.clip(np.gradient(course) * 5, -.14, .14)
    for i, (pct, _, _, pit) in enumerate(rows):
        east, north = way[0][i], way[1][i]
        yield {'SessionTime': 100 + i / HZ, 'SessionTick': i + 1, 'IsOnTrack': True, 'OnPitRoad': bool(pit),
               'CarIdxLapDistPct': [pct, .5, .5, .5], 'Speed': speed[i], 'YawNorth': yaw[i],
               # Forwards and to the left as the driver sees it
               'VelocityX': east * math.sin(yaw[i]) + north * math.cos(yaw[i]),
               'VelocityY': north * math.sin(yaw[i]) - east * math.cos(yaw[i])}


def record(rows, folder, lost=()):
    """Through reader and recorder as in the app. Returns the mapper and the laps driven until the map was done."""
    sim = FakeSim({**CHANNELS, 'VelocityX': ('f', 1), 'VelocityY': ('f', 1)})
    ring, conn = BufferRing(sim.memory), Connection()
    mapper = TrackMapper()
    recorder = SessionRecorder(folder, mapper)
    done = None
    for n, values in enumerate(ticks(rows), 1):
        if n not in lost:
            sim.publish(n, sim.pack(values))
            conn.pending += [tick._replace(time=n / HZ) for tick in ring.read_new()]
        if n % 6 == 0:
            recorder.process(conn)
            if done is None and mapper.try_finish_mapping():
                done = n * SPEED / HZ / LENGTH
    recorder.close()
    assert not recorder._reported
    return mapper, done


def error(points, aside=0.0):
    """Largest distance of the map from the circuit, as a share of its size, and the mean one."""
    pct, x, y = np.array(points).T
    drawn = np.c_[x, -y]
    real = np.c_[place(pct, aside)]
    drawn, real = drawn - drawn.mean(axis=0), real - real.mean(axis=0)
    scale = (drawn * real).sum() / (drawn ** 2).sum()
    assert scale > 0  # else it is turned round
    off = np.hypot(*(drawn * scale - real).T) / SIZE
    return off.max(), off.mean()


def largest_step(points):
    """Between two neighbouring points of the closed line, in parts of the mean step."""
    _, x, y = np.array(list(points) + [points[0]]).T
    step = np.hypot(np.diff(x), np.diff(y))
    return step.max() / step.mean()


def test_the_app_maps_the_first_lap_out_of_the_pits(tmp_path):
    # The pit lane and the road out of it run 30 m beside the track until 15 % of the lap.
    rows = drive(.04, 1.4, aside=lambda laps: 30 * np.clip((.15 - laps) / .03, 0, 1))
    rows[:, 3] = np.arange(len(rows)) * SPEED / HZ / LENGTH < .04
    mapper, done = record(rows, tmp_path)
    assert done < 1.15
    worst, mean = error(mapper._normalized_points)
    assert worst < .01 and mean < .005
    pcts = [p[0] for p in mapper._normalized_points]
    assert np.allclose(np.diff(pcts + [pcts[0] + 1]), 1 / len(pcts))
    assert largest_step(mapper._normalized_points) < 1.2
    # Cars sit on the line: a quarter of a lap on, and past the line again.
    _, x, y = np.array(mapper._normalized_points).T
    for pct in (.25, .9999, 1.0001):
        at = mapper.get_position(pct)
        assert np.hypot(x - at[0], y - at[1]).min() < 1e-9


def broken_lap(kind):
    """Half a lap, something that spoils it, and one and a half more. Returns rows and lost ticks."""
    first, second = drive(.1, .6), drive(.6, 2.1)
    if kind == 'pit lane':
        beside = drive(.6, .7, aside=lambda laps: 30 * np.sin((laps - .6) * 10 * np.pi))
        beside[:, 3] = 1
        return np.vstack([first, beside, drive(.7, 2.2)]), ()
    if kind == 'spin':
        # 40 m off the track in one second, there it stands for a second, and back
        out = np.r_[np.linspace(0, 40, HZ), np.full(HZ, 40), np.linspace(40, 0, HZ)]
        x, z = place(np.full(len(out), .6), out)
        return np.vstack([first, np.c_[out * 0 + .6, x, z, out * 0], second]), ()
    if kind == 'short cut':
        # Straight across the infield. Half way the other side of the track is the nearer one.
        (x0, z0), (x1, z1) = place(.6), place(.8)
        part = np.linspace(0, 1, int(math.hypot(x1 - x0, z1 - z0) / SPEED * HZ))
        across = np.c_[np.where(part < .5, .6, .8), x0 + part * (x1 - x0), z0 + part * (z1 - z0), part * 0]
        return np.vstack([first, across, drive(.8, 2.3)]), ()
    if kind == 'moved back':
        return np.vstack([first, drive(.3, 1.8)]), ()
    if kind == 'wrong way':
        return np.vstack([first, drive(.6, .5, aside=lambda laps: laps * 0 + 5), drive(.5, 2.0)]), ()
    return np.vstack([first, second]), range(len(first), len(first) + 60)


@pytest.mark.parametrize('kind', ['pit lane', 'spin', 'short cut', 'moved back', 'wrong way', 'lost ticks'])
def test_a_spoilt_lap_is_begun_again(kind, tmp_path):
    rows, lost = broken_lap(kind)
    mapper, done = record(rows, tmp_path, lost)
    # Not the lap with the fault, but the next one that is whole.
    fault = len(rows) * SPEED / HZ / LENGTH - 1.5
    assert fault + 1 <= done < fault + 1.1
    worst, mean = error(mapper._normalized_points)
    assert worst < .01 and mean < .005


def test_a_few_lost_ticks_do_not_spoil_the_lap(tmp_path):
    # A sixth of a second, 8 m of the way and there to the north-west.
    mapper, done = record(drive(.1, 1.3), tmp_path, lost=range(1200, 1210))
    assert done < 1.05
    worst, mean = error(mapper._normalized_points)
    assert worst < .01 and mean < .005


def test_a_repeated_time_does_not_spoil_the_lap():
    # The sim's clock repeats a value now and then and is two ticks on in the next.
    mapper = TrackMapper()
    for i in range(1500):
        t = i - (i % 100 == 50)
        mapper.record_tick(i / 1400 % 1, 50.0, 2 * math.pi * i / 1400, now=t / HZ)
    assert mapper.try_finish_mapping()


def test_the_error_at_the_end_of_the_lap_is_spread_over_it():
    # A lap that begins at 0.3 and ends farther out: a spiral, 100 m to 110 m from the centre.
    laps = np.linspace(.3, 1.3, 2001)
    radius = 100 + 10 * (laps - .3)
    points, off = close_lap(laps, radius * np.sin(2 * np.pi * laps), 2 * radius * np.cos(2 * np.pi * laps))
    assert off == pytest.approx(10 * np.hypot(np.sin(.6 * np.pi), 2 * np.cos(.6 * np.pi)) / 421, rel=.01)
    # Points are 1 m apart. The error would be a jump over eleven of them.
    assert points[0][0] == 0 and largest_step(points) < 1.5
    # Twice as high as wide: fills the height, centred, north is up and east to the right.
    _, x, y = np.array(points).T
    assert (y.min(), y.max()) == pytest.approx((0, 1)) and (x.min(), x.max()) == pytest.approx((.25, .75), abs=.01)
    assert points[0][2] == pytest.approx(0, abs=.01) and points[len(points) // 4][1] == pytest.approx(.75, abs=.01)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(track_db, 'DB_DIR', str(tmp_path))
    return tmp_path / 'ring_-_kurz.json'


def layout(first=0.0, last=1.0, n=1000, size=1.0):
    pct = [p for p in np.arange(n) / n if first <= p < last]
    return [(p, .5 + size / 2 * math.sin(2 * math.pi * p), .5 - size / 2 * math.cos(2 * math.pi * p)) for p in pct]


def driven():
    mapper = TrackMapper()
    for i in range(1500):
        mapper.record_tick(i / 1400 % 1, 50.0, 2 * math.pi * i / 1400, now=i / HZ)
    assert mapper.try_finish_mapping()
    return mapper


@pytest.mark.parametrize('part', [(.0, .92), (.09, 1.0)])
def test_a_layout_without_part_of_the_lap_is_mapped_again(db, part):
    track_db.save_track('Ring - Kurz', layout(*part), sector_splits=[.3, .7, 1.0])
    mapper = TrackMapper()
    assert not mapper.load_from_db('Ring - Kurz') and not mapper.mapping_complete
    mapper = driven()
    mapper.save_to_db('Ring - Kurz')
    fresh = TrackMapper()
    assert fresh.load_from_db('Ring - Kurz') and fresh.mapping_complete
    assert np.allclose(fresh.get_track_outline(), mapper.get_track_outline(), atol=1e-5)
    assert track_db.load_sector_splits('Ring - Kurz') == [.3, .7, 1.0]


def test_a_whole_layout_is_kept(db):
    mapper = driven()
    # It got there while the app was still mapping.
    track_db.save_track('Ring - Kurz', layout(size=.5))
    before = db.read_bytes()
    mapper.save_to_db('Ring - Kurz')
    assert db.read_bytes() == before
    fresh = TrackMapper()
    assert fresh.load_from_db('Ring - Kurz')
    fresh.record_tick(.5, 50.0, 0.0, now=1.0)
    assert len(fresh.get_track_outline()) == 1000 and not fresh.track_points


def recording(rows, off=slice(0)):
    """Channels of a disk recording, off the track in the rows of `off`. At 50 degrees north a degree is 111.229 km
    of latitude or 71.696 km of longitude."""
    pct, east, north, pit = rows.T
    surface = np.where(pit > 0, 1, 3)
    surface[off] = 0
    return ({'TrackDisplayName': 'Ring', 'TrackConfigName': 'Kurz'},
            {'LapDistPct': pct.astype('f4'), 'OnPitRoad': pit > 0, 'PlayerTrackSurface': surface,
             'Lat': 50 + north / 111229, 'Lon': 7 + east / 71696})


def test_the_tool_takes_the_fastest_clean_lap_of_a_recording(db, monkeypatch, capsys):
    # A slow lap on another line that ends right where it began, a fast one and one
    # still faster, 40 m off the track at 2.9. These end 2 m farther in.
    slow = drive(.1, 1.4, speed=30)
    slow[:200, 3] = 1
    aside = lambda laps: 5 + 2 * laps + 35 * np.exp(-((laps - 2.9) / .02) ** 2)
    rows = np.vstack([slow, drive(1.4, 2.45, aside=aside), drive(2.45, 3.6, speed=60, aside=aside)])
    off = np.flatnonzero(np.hypot(*(rows[:, 1:3] - np.c_[place(rows[:, 0])]).T) > 13)
    monkeypatch.setattr(track_map, 'read_ibt', lambda path: recording(rows, off))
    track_db.save_track('Ring - Kurz', layout(), sector_splits=[.4, 1.0])
    assert track_map.main(['fahrt.ibt']) == 0
    assert str(db) in capsys.readouterr().out
    # The app looks for the name it gets from the sim.
    key = track_db.get_track_key({'TrackDisplayName': 'Ring', 'TrackConfigName': 'Kurz'})
    assert error(track_db.load_track(key), aside=9.7)[0] * SIZE < 1
    assert track_db.load_sector_splits(key) == [.4, 1.0]


def test_the_tool_takes_a_lap_that_ends_where_it_began(db, monkeypatch):
    # The car moves to a line 8 m further in, lap by lap equally fast, and stays there.
    rows = drive(.1, 2.8, aside=lambda laps: np.interp(laps, [.1, 1.5], [0, 8]))
    monkeypatch.setattr(track_map, 'read_ibt', lambda path: recording(rows))
    assert track_map.main(['fahrt.ibt']) == 0
    assert error(track_db.load_track('Ring - Kurz'), aside=8)[0] * SIZE < .1


def test_the_tool_makes_do_with_a_lap_that_leaves_the_track(db, monkeypatch, capsys):
    rows = drive(.1, 1.9)
    monkeypatch.setattr(track_map, 'read_ibt', lambda path: recording(rows, np.arange(500, len(rows), 500)))
    assert track_map.main(['fahrt.ibt']) == 0
    assert error(track_db.load_track('Ring - Kurz'))[0] < .001
    # Not in place of a whole layout, though.
    track_db.save_track('Ring - Kurz', layout())
    before = db.read_bytes()
    assert track_map.main(['fahrt.ibt']) == 1 and db.read_bytes() == before
    assert 'Ausritt' in capsys.readouterr().out


def test_the_tool_takes_no_lap_through_the_pit_lane(db, monkeypatch):
    # Even if the sim were to call the pit lane a part of the track.
    meta, channels = recording(drive(.1, 1.9))
    channels['OnPitRoad'][500::500] = True
    monkeypatch.setattr(track_map, 'read_ibt', lambda path: (meta, channels))
    track_db.save_track('Ring - Kurz', layout())
    before = db.read_bytes()
    assert track_map.main(['fahrt.ibt']) == 1 and db.read_bytes() == before


@pytest.mark.parametrize('fault', ['pit lane', 'moved back', 'wrong way'])
def test_the_tool_leaves_the_map_without_a_full_lap(fault, db, monkeypatch, capsys):
    rows = drive(.1, 1.0), drive(1.0, 1.9)
    if fault == 'pit lane':
        rows[0][-1, 3] = 1
    elif fault == 'moved back':
        rows = rows[0], drive(.8, 1.7)
    else:
        rows = rows[0], drive(1.0, .95), drive(.95, 1.85)
    monkeypatch.setattr(track_map, 'read_ibt', lambda path: recording(np.vstack(rows)))
    track_db.save_track('Ring - Kurz', layout(0, .92))
    before = db.read_bytes()
    assert track_map.main(['fahrt.ibt']) == 1
    assert 'Keine volle Runde' in capsys.readouterr().out
    assert db.read_bytes() == before


def test_every_stored_layout_is_whole_and_found_by_the_app():
    files = sorted(Path(track_db.DB_DIR).glob('*.json'))
    assert len(files) >= 11
    for file in files:
        data = json.loads(file.read_text(encoding='utf-8'))
        assert track_db._sanitize_filename(data['track_name']) + '.json' == file.name
        points = track_db.load_track(data['track_name'])
        assert points, file.name
        _, x, y = np.array(points).T
        assert min(x.min(), y.min()) >= 0 and max(x.max(), y.max()) <= 1
        assert max(np.ptp(x), np.ptp(y)) == pytest.approx(1, abs=1e-4)
        assert largest_step(points) < 2, file.name
