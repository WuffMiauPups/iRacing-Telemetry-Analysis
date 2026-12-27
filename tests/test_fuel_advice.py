"""The fuel plan on its way to the display: reader, recorder, strategy, worker.

The recordings are the made-up race of test_fuel_replay and variants of it,
published into the stand-in for the sim's memory.
"""
import runpy
from types import SimpleNamespace

import numpy as np
import pytest

import config
from engineer.replay.fuel import replay
from engineer.strategy import live as live_module
from engineer.strategy.advice import FIELDS, NO_LAP, NO_RACE, NO_WHOLE_LAP, NOT_FALLING, Advisor
from engineer.strategy.fuel import STOP_COST, TYRE_TIME, plan
from engineer.strategy.pitlane import find
from engineer.strategy.live import FINISHED, LIMIT, NO_DATA, REFUELLED, STALE, WAITING
from gui.worker import TelemetryWorker
from telemetry.channel_archive import ChannelArchive
from telemetry.recorder import SessionRecorder
from telemetry.session_meta import write_session_meta
from telemetry.tick_source import BufferRing
from telemetry.track_map import TrackMapper
from tests.fake_sim import CHANNELS, FakeSim, drive
from tests.test_fuel_live import LAYOUT, ticks
from tests.test_fuel_replay import CROSSINGS, HZ, over_laps, past_the_line, pit_stop, recording
from tests.test_recording import Connection

SETTINGS = ((30.0, 0.0, None), (30.0, 13.2, True), (30.0, 16.0, True), (None, 1.5, True), (30.0, 16.0, False))


def fed(data, kind=lambda number: 'Race', upto=None, layout=LAYOUT):
    advisor = Advisor(kind, HZ)
    for n, tick in ticks(data, layout):
        if upto is not None and n > upto:
            break
        advisor.take(tick._replace(time=n / HZ))
    return advisor


def shown(advice):
    return {key: value for key, value in advice.items() if value is not None}


def test_the_recorder_hands_every_tick_to_the_strategy(tmp_path):
    """The whole way of the app: memory, reader, recorder, strategy."""
    data = recording()
    _, rows = replay(data, session=0, hz=HZ)
    lines = {row['index']: row for row in rows}
    layout = {**CHANNELS, **LAYOUT}
    sim = FakeSim(layout)
    ring = BufferRing(sim.memory)
    conn = Connection()
    folder = tmp_path / '2026-01-01_10-00_Ring_Race'
    folder.mkdir()
    write_session_meta(folder, conn, 'Ring', 'Ring', 'Race')
    recorder = SessionRecorder(folder, TrackMapper())
    advisor = Advisor(lambda number: 'Race', HZ)
    recorder.listeners.append(advisor.take)
    compared = 0
    for n in range(len(data['SessionTick'])):
        values = {**drive(n + 1), 'IsOnTrack': True, **{name: data[name][n] for name in data}}
        sim.publish(n + 1, sim.pack(values))
        conn.pending += [tick._replace(time=n / HZ) for tick in ring.read_new()]
        recorder.process(conn)
        row = lines.get(n)
        if row is None or row['laps_left'] is None:
            continue
        for capacity, reserve, refuel in SETTINGS:
            advice = advisor.advice(n / HZ, capacity, reserve, refuel)
            assert [advice[key] for key in ('note', 'lap', 'fuel', 'per_lap', 'laps_left')] == [
                None, row['lap'], row['fuel'], row['per_lap'], row['laps_left']]
            assert advice['plan'] == plan(row['fuel'], row['per_lap'], row['laps_left'], capacity, reserve, refuel)
            assert advice['extra'] == plan(row['fuel'], row['per_lap'], row['laps_left'] + 1, capacity, reserve, refuel)
            compared += 1
    recorder.close()
    assert compared == 7 * len(SETTINGS)
    assert list(ChannelArchive.find(folder)['SessionTick']) == list(data['SessionTick'])


def test_a_failing_listener_does_not_stop_the_recording(tmp_path, capsys):
    data = recording()
    sim = FakeSim({**CHANNELS, **LAYOUT})
    ring = BufferRing(sim.memory)
    conn = Connection()
    folder = tmp_path / '2026-01-01_10-00_Ring_Race'
    folder.mkdir()
    write_session_meta(folder, conn, 'Ring', 'Ring', 'Race')
    recorder = SessionRecorder(folder, TrackMapper())
    taken = []

    def broken(tick):
        raise RuntimeError('Strategie kaputt')

    recorder.listeners += [broken, lambda tick: taken.append(tick.number)]
    for n in range(600):
        values = {**drive(n + 1), 'IsOnTrack': True, **{name: data[name][n] for name in data}}
        sim.publish(n + 1, sim.pack(values))
        conn.pending += [tick._replace(time=n / HZ) for tick in ring.read_new()]
        if n % 6 == 5:
            recorder.process(conn)
    recorder.close()
    assert taken == list(range(1, 601))
    assert list(ChannelArchive.find(folder)['SessionTick']) == list(data['SessionTick'][:600])
    assert recorder.archive.error is None
    assert [message for message in recorder._reported if 'kaputt' in message] == [
        'test_a_failing_listener_does_not_stop_the_recording.<locals>.broken: RuntimeError: Strategie kaputt']
    assert capsys.readouterr().out.count('Strategie kaputt') == 1


def test_the_stop_laps_are_race_laps():
    # After lap 1: 28 l, 2 l a lap, 7 laps to go. A 30 l tank and 16 l reserve:
    # 12 l to use, so 6 laps at most; one stop, a lap from now at the earliest.
    # 14 l are needed and 2 l are missing: 2 l to fill up.
    advice = fed(recording(), upto=300).advice(30.0, 30.0, 16.0, True)
    assert (advice['lap'], advice['laps_left']) == (1, 7)
    assert (advice['plan']['stops'], advice['plan']['earliest'], advice['plan']['latest']) == (1, 1, 6)
    assert (advice['stop_from'], advice['stop_to']) == (2, 7)
    assert advice['plan']['add'] == pytest.approx(2.0, abs=1e-4)
    # No stop, no stop laps.
    advice = fed(recording(), upto=300).advice(30.0, 30.0, 0.0, True)
    assert (advice['plan']['stops'], advice['stop_from'], advice['stop_to']) == (0, None, None)
    advice = fed(recording(), upto=300).advice(30.0, 30.0, 16.0, None)
    assert (advice['plan']['note'], advice['stop_from'], advice['stop_to']) == ('Reglement ungeklärt', None, None)


def test_no_plan_without_a_forecast():
    assert set(FIELDS) == set(Advisor(None).advice(0.0))
    assert shown(Advisor(lambda number: 'Race', HZ).advice(0.0)) == {'note': NO_DATA}
    without = {name: kind for name, kind in LAYOUT.items() if name != 'SessionTimeRemain'}
    assert shown(fed(recording(), upto=300, layout=without).advice(30.0)) == {'note': NO_DATA}
    assert shown(fed(recording(), kind=lambda number: 'Practice').advice(179.9)) == {'note': NO_RACE}
    assert shown(fed(recording(), upto=40).advice(4.0)) == {'note': WAITING}
    assert shown(fed(recording()).advice(179.9)) == {'note': FINISHED}
    # At the start there is a tank, but nothing driven to go by.
    assert shown(fed(recording(), upto=60).advice(6.0)) == {'note': NO_LAP, 'lap': 0, 'fuel': 30.0}
    data = recording()
    data['FuelLevel'][:] = 30
    assert shown(fed(data, upto=900).advice(90.0)) == {'note': NOT_FALLING, 'lap': 4, 'fuel': 30.0}
    # A start from the pit lane: lap 1 is none to go by, lap 2 is.
    data = recording()
    data['OnPitRoad'][:100] = True
    assert shown(fed(data, upto=300).advice(30.0)) == {
        'note': NO_WHOLE_LAP, 'lap': 1, 'fuel': pytest.approx(28.0, abs=1e-4)}
    assert fed(data, upto=500).advice(50.0)['plan'] is not None
    # Old data: nothing but the note, whatever was there before.
    advisor = fed(recording(), upto=300)
    assert advisor.advice(30.0 + LIMIT)['plan'] is not None
    assert shown(advisor.advice(30.0 + LIMIT + .05)) == {'note': STALE}


def test_the_forecast_starts_afresh_with_the_race_session():
    data = recording()
    data['SessionNum'][240:] = 1
    kinds = {0: 'Practice', 1: 'Race'}
    _, rows = replay(data, session=1, hz=HZ)
    assert [row['index'] for row in rows] == CROSSINGS[1:-1]
    for row in rows[1:]:
        advice = fed(data, kinds.get, upto=row['index']).advice(row['index'] / HZ)
        assert [advice[key] for key in ('lap', 'fuel', 'per_lap', 'laps_left')] == [
            row['lap'], row['fuel'], row['per_lap'], row['laps_left']]
    assert shown(fed(data, kinds.get, upto=200).advice(20.0)) == {'note': NO_RACE}

    # The type of the session may be known late: the forecast starts when it is.
    known = []
    advisor = Advisor(lambda number: 'Race' if len(known) > 200 else None, HZ)
    for n, tick in ticks(recording()):
        known.append(n)
        advisor.take(tick._replace(time=n / HZ))
        if n == 100:
            assert shown(advisor.advice(10.0)) == {'note': NO_DATA}
    # Known from tick 200 on: the line at 50 was missed, the one at 250 is the start.
    assert advisor.live.points[0]['fuel'] == pytest.approx(28.0, abs=1e-4)


def test_the_age_limit_is_the_apps_limit_for_a_lost_sim(monkeypatch):
    assert LIMIT == config.TICK_STAGNATION_S
    monkeypatch.setattr(config, 'TICK_STAGNATION_S', 5.0)
    assert runpy.run_path(live_module.__file__)['LIMIT'] == 5.0


def test_the_worker_hands_on_the_finished_plan(monkeypatch, capsys):
    worker = TelemetryWorker()
    worker.conn = SimpleNamespace(session_info={'Sessions': [{'SessionType': 'Practice'}, {'SessionType': 'Race'}]},
                                  driver_info={'DriverCarFuelMaxLtr': 100.0, 'DriverCarMaxFuelPct': .5}, weekend_info=None)
    assert [worker._session_kind(number) for number in (0, 1, 2, -1)] == ['Practice', 'Race', None, None]
    calls = []
    worker.advisor = SimpleNamespace(advice=lambda *args: calls.append(args) or {'note': 'x'})
    monkeypatch.setattr('gui.worker.time.time', lambda: 1234.5)
    assert worker.fuel_settings == (0.0, None)
    assert worker._fuel_plan() == {'note': 'x'} and calls == [(1234.5, 50.0, 0.0, None, None, None)]
    worker.fuel_settings = (2.5, True)
    worker.conn.driver_info = None
    worker._fuel_plan()
    assert calls[-1] == (1234.5, None, 2.5, True, None, None)
    worker.conn.session_info = None
    assert worker._session_kind(0) is None

    # A strategy that fails leaves the display empty and says so once.
    def broken(*args):
        raise ZeroDivisionError('kaputt')

    worker.advisor = SimpleNamespace(advice=broken)
    assert worker._fuel_plan() is None and worker._fuel_plan() is None
    assert capsys.readouterr().out.count('kaputt') == 1


def test_the_strategy_gets_the_ticks_of_a_driver_off_the_track_too(tmp_path):
    data = recording()
    sim = FakeSim({**CHANNELS, **LAYOUT})
    ring = BufferRing(sim.memory)
    conn = Connection()
    folder = tmp_path / '2026-01-01_10-00_Ring_Race'
    folder.mkdir()
    write_session_meta(folder, conn, 'Ring', 'Ring', 'Race')
    recorder = SessionRecorder(folder, TrackMapper())
    taken = []
    recorder.listeners.append(lambda tick: taken.append(tick.number))
    for n in range(100):
        # Ticks 20 to 59 are driven off the track (the car is in the garage).
        on_track = not 20 <= n < 60
        values = {**drive(n + 1), **{name: data[name][n] for name in data}, 'IsOnTrack': on_track}
        sim.publish(n + 1, sim.pack(values))
        conn.pending += [tick._replace(time=n / HZ) for tick in ring.read_new()]
        recorder.process(conn)
    recorder.close()
    # All 100 ticks, numbered from 1, off the track or not; 60 of them were on it.
    assert taken == list(range(1, 101))
    assert len(ChannelArchive.find(folder)['SessionTick']) == 60


def test_the_kind_of_a_session_the_sim_has_not_described():
    worker = TelemetryWorker()
    worker.conn = SimpleNamespace(session_info={'Sessions': [{}, {'SessionType': 'Race'}]})
    assert [worker._session_kind(number) for number in (0, 1)] == [None, 'Race']
    worker.conn.session_info = {}
    assert worker._session_kind(0) is None


def test_the_snapshot_carries_the_fuel_plan():
    worker = TelemetryWorker()
    worker.conn = SimpleNamespace(connected=True, get=lambda name: None, driver_info={}, session_info={}, weekend_info={})
    worker.advisor = SimpleNamespace(advice=lambda *args: {'note': 'x'})
    assert worker._build_snapshot(False, None)['fuel_plan'] == {'note': 'x'}

    def broken(*args):
        raise ZeroDivisionError('kaputt')

    # A failing plan leaves the key in place, empty; the rest of the snapshot is there.
    worker.advisor = SimpleNamespace(advice=broken)
    snapshot = worker._build_snapshot(False, None)
    assert 'fuel_plan' in snapshot and snapshot['fuel_plan'] is None and snapshot['connected'] is True


def test_the_worker_puts_the_strategy_on_the_recorder(monkeypatch):
    worker = TelemetryWorker()
    worker.conn = SimpleNamespace(session_info={'Sessions': [{'SessionType': 'Practice'}, {'SessionType': 'Race'}]})
    worker.recorder = SimpleNamespace(listeners=[])
    monkeypatch.setattr(config, 'SAMPLE_HZ', 50)
    worker._watch_fuel()
    assert worker.recorder.listeners == [worker.advisor.take]
    # The strategy counts time at the sim's rate and asks the worker for the type of a session.
    assert worker.advisor.hz == 50
    assert [worker.advisor.kind(number) for number in (0, 1, 2)] == ['Practice', 'Race', None]


def test_the_advice_says_why_it_names_no_stops():
    # After lap 5 of the made-up race: 20 l, 2 l a lap, 3 laps to go. With 13.2 l of reserve
    # the fuel is enough, with 16 l it is not: the rule on filling up is named either way.
    advisor = fed(recording(), upto=1100)
    for reserve in (13.2, 16.0):
        rules = [advisor.advice(110.0, 30.0, reserve, refuel)['rule'] for refuel in (True, False, None)]
        assert rules == [None, 'Betankung verboten', 'Reglement ungeklärt']
    # Without a plan there is nothing to say about stops.
    assert advisor.advice(120.0, 30.0, 16.0, None)['rule'] is None


def test_a_shortened_first_lap_is_not_taken_for_a_tank_that_rose():
    # Green at 140 past the line with 29.1 l; lap 1 ends at 250 with 28 l and is no whole lap.
    assert NO_WHOLE_LAP == 'Prognose ab der ersten ganzen Runde'
    assert shown(fed(past_the_line(), upto=200).advice(20.0)) == {
        'note': NO_WHOLE_LAP, 'lap': 0, 'fuel': pytest.approx(29.1, abs=1e-4)}
    assert shown(fed(past_the_line(), upto=300).advice(30.0)) == {
        'note': NO_WHOLE_LAP, 'lap': 1, 'fuel': pytest.approx(28.0, abs=1e-4)}
    # Lap 2: 26 l, 2 l a lap, 6 to go.
    advice = fed(past_the_line(), upto=500).advice(50.0, 30.0, 0.0, True)
    assert (advice['note'], advice['lap'], advice['laps_left']) == (None, 2, 6)
    assert advice['plan']['rest'] == pytest.approx(14.0, abs=1e-4)
    # Filled up in lap 4: no plan up to the next line, then one from laps 2 and 3. 31 l, 75 s, 4 to go.
    data = past_the_line()
    data['FuelLevel'][700:] += 9
    assert shown(fed(data, upto=800).advice(80.0)) == {'note': REFUELLED}
    advice = fed(data, upto=900).advice(90.0, 30.0, 0.0, True)
    assert (advice['note'], advice['lap'], advice['laps_left']) == (None, 4, 4)
    assert advice['plan']['rest'] == pytest.approx(23.0, abs=1e-4)


def test_the_plan_takes_the_time_of_the_stop_off_the_race():
    # After lap 1: 6 l, 2 l and 20 s a lap, 135 s on the clock, 7 laps to go. A stop costs 15 s and
    # one for each litre. Seven laps: 120 + 15 + 8 s are too many. Six: 100 + 15 + 6 s fit. 6 l are
    # missing at the finish, 8 l with a lap more.
    advisor = fed(recording(tank=8.0), upto=300)
    advice = advisor.advice(30.0, 30.0, 0.0, True, (15.0, 1.0))
    assert (advice['laps_left'], advice['stop_time']) == (6, pytest.approx(21.0, abs=1e-3))
    assert (advice['plan']['stops'], advice['stop_from'], advice['stop_to']) == (1, 2, 4)
    assert [advice[key]['rest'] for key in ('plan', 'extra')] == [pytest.approx(-6.0, abs=1e-4), pytest.approx(-8.0, abs=1e-4)]
    # The forecast itself stays that of the driven laps.
    assert advisor.live.row['laps_left'] == 7
    # Without a cost, or without a stop to make, the laps are those of the forecast.
    enough = fed(recording(), upto=300)
    for source, args in ((advisor, (True,)), (advisor, (True, None)), (advisor, (None, (15.0, 1.0))),
                         (enough, (True, (15.0, 1.0)))):
        advice = source.advice(30.0, 30.0, 0.0, *args)
        assert (advice['laps_left'], advice['stop_time']) == (7, None)


def test_the_time_of_a_stop_takes_no_lap_off_a_race_over_laps():
    # After lap 1: 6 l, 2 l and 20 s a lap. Seven laps are to go, however long a stop takes.
    advice = fed(over_laps(recording(tank=8.0)), upto=300).advice(30.0, 30.0, 0.0, True, (500.0, 1.0))
    assert (advice['laps_left'], advice['plan']['stops']) == (7, 1)
    # Six laps by their number, seven by the 135 s on the clock. A stop of 21 s leaves it at six: 100 + 21 s.
    # One of 46 s does not, and five take 80 + 44 s: the clock ends the race after all.
    data = {**over_laps(recording(tank=8.0), 7), 'SessionTimeRemain': recording()['SessionTimeRemain']}
    for still, laps, seconds in ((15.0, 6, 21.0), (40.0, 5, 44.0)):
        advice = fed(data, upto=300).advice(30.0, 30.0, 0.0, True, (still, 1.0))
        assert (advice['laps_left'], advice['stop_time']) == (laps, pytest.approx(seconds, abs=1e-3))


TICKED = {**LAYOUT, 'PitSvFlags': ('I', 1)}


def ticked(flags):
    return {**recording(tank=8.0), 'PitSvFlags': np.asarray(flags) * np.ones(len(recording()['SessionTick']), int)}


@pytest.mark.parametrize('flags, tyre_time, laps, seconds, tyres', [
    # The race above. With 10 s for the tyres six laps still fit, 100 + 15 + 6 + 10 s; with 20 s they
    # do not, and five take 80 + 15 + 4 + 20 s.
    (0x3F, 10.0, 6, 31.0, True), (0x3F, 20.0, 5, 39.0, True),
    (0x0F, 20.0, 5, 39.0, True), (0x7F, 20.0, 5, 39.0, True),  # the other bits say nothing about tyres
    (0x30, 20.0, 6, 21.0, False), (0x00, 20.0, 6, 21.0, False), (0x30, None, 6, 21.0, False),
    # Some of the tyres, or a car whose time is not known.
    (0x3E, 20.0, 6, 21.0, None), (0x33, 20.0, 6, 21.0, None), (0x38, 20.0, 6, 21.0, None),
    (0x3F, None, 6, 21.0, None)])
def test_the_tyres_chosen_in_the_sim_are_in_the_time_of_the_stop(flags, tyre_time, laps, seconds, tyres):
    advice = fed(ticked(flags), upto=300, layout=TICKED).advice(30.0, 30.0, 0.0, True, (15.0, 1.0), tyre_time)
    assert (advice['laps_left'], advice['tyres']) == (laps, tyres)
    assert advice['stop_time'] == pytest.approx(seconds, abs=1e-3)
    assert advice['plan']['rest'] == pytest.approx(6 - 2 * laps, abs=1e-4)


def test_a_new_choice_counts_at_once_and_without_the_channel_nothing_is_known():
    # Chosen between two lines, 50 ticks after the one the forecast is from.
    flags = np.where(np.arange(len(recording()['SessionTick'])) < 300, 0x30, 0x3F)
    for upto, laps, tyres in ((299, 6, False), (300, 5, True)):
        advice = fed(ticked(flags), upto=upto, layout=TICKED).advice(30.0, 30.0, 0.0, True, (15.0, 1.0), 20.0)
        assert (advice['lap'], advice['laps_left'], advice['tyres']) == (1, laps, tyres)
    advice = fed(recording(tank=8.0), upto=300).advice(30.0, 30.0, 0.0, True, (15.0, 1.0), 20.0)
    assert (advice['laps_left'], advice['tyres']) == (6, None)


def test_the_worker_looks_up_the_cost_of_a_stop():
    calls = []
    worker = TelemetryWorker()
    worker.advisor = SimpleNamespace(advice=lambda *args: calls.append(args[-2:]))
    drivers = [{'CarIdx': 3, 'CarScreenName': 'BMW M4 GT3 EVO'}, {'CarIdx': 7, 'CarScreenName': 'Ferrari 296 GT3'}]
    for track, own in (('monza full', 7), ('monza full', 3), ('imola', 7), (None, 7), ('monza full', None)):
        worker.conn = SimpleNamespace(driver_info={'DriverCarIdx': own, 'Drivers': drivers},
                                      weekend_info={'TrackName': track} if track else None)
        worker._fuel_plan()
    tyres = TYRE_TIME['Ferrari 296 GT3']  # known by car, on any track
    assert calls == [(STOP_COST['Ferrari 296 GT3', 'monza full'], tyres), (None, None), (None, tyres), (None, tyres), (None, None)]


def test_a_stop_costs_what_the_pit_lane_says_where_it_was_not_measured_with_this_car():
    calls = []
    worker = TelemetryWorker()
    worker.advisor = SimpleNamespace(advice=lambda *args: calls.append(args[-2:]))
    for car, track in (('Ferrari 296 GT3', 'monza full'), ('Ferrari 296 GT3', 'suzuka grandprix'), ('BMW M4 GT3 EVO', 'monza full')):
        worker.conn = SimpleNamespace(driver_info={'DriverCarIdx': 7, 'Drivers': [{'CarIdx': 7, 'CarScreenName': car}]},
                                      weekend_info={'TrackName': track})
        worker._lane = find(worker.conn.weekend_info)
        worker._fuel_plan()
    worker._lane = False  # an oval
    worker.conn.weekend_info['TrackName'] = 'langley'
    worker._fuel_plan()
    assert calls == [(STOP_COST['Ferrari 296 GT3', 'monza full'], TYRE_TIME['Ferrari 296 GT3']),
                     (pytest.approx((19.4 + 1.42, 2.595)), TYRE_TIME['Ferrari 296 GT3']), (pytest.approx((20.3 + 1.42, 2.595)), None),
                     (None, None)]
    # Both agree where there are both.
    assert STOP_COST['Ferrari 296 GT3', 'monza full'] == pytest.approx((20.3 + 1.42, 2.595), abs=.3)


# A tick with nothing in it, the reader lets none through; and one that says nothing but that
# the driver is on the track.
EMPTY = [FakeSim(LAYOUT).pack({'IsOnTrack': on_track}) for on_track in (False, True)]


@pytest.mark.parametrize('empty', [(20,), (49,), (249,), (700,), (849, 850), range(900, 960), (1040,), (1120,)])
def test_an_empty_tick_changes_nothing(empty):
    # An empty tick is not another session.
    data = pit_stop()  # pit road from 1000 to 1150
    data['SessionNum'][:] = 2
    kinds = {0: 'Practice', 2: 'Race'}
    plain, disturbed = Advisor(kinds.get, HZ), Advisor(kinds.get, HZ)
    for n, tick in ticks(data):
        for row in EMPTY if n in empty else ():
            disturbed.take(tick._replace(time=n / HZ, data=row))
        for advisor in (plain, disturbed):
            advisor.take(tick._replace(time=n / HZ))
        assert disturbed.advice(n / HZ, 30.0, 0.0, True) == plain.advice(n / HZ, 30.0, 0.0, True), n
    assert plain.live.points[1:]


def test_empty_ticks_are_no_sign_of_life():
    advisor = fed(recording(), upto=300)
    for n, tick in ticks(recording()):
        if n > 300:
            for row in EMPTY:
                advisor.take(tick._replace(time=n / HZ, data=row))
    assert shown(advisor.advice(30.0 + LIMIT + .05)) == {'note': STALE}
