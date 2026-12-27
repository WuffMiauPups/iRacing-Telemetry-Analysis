"""Where pit road is and what a stop costs: the directory, what is learned from the cars, and laps counted from pit road."""
import json

import pytest

from engineer.replay import pit_lanes as tool
from engineer.strategy import pitlane
from engineer.strategy.pitlane import back_at, find, gate_of, lap_of
from tests.test_fuel_live import ticks

UNKNOWN = dict(TrackID=9999, TrackName='somewhere', TrackDisplayName='Somewhere', TrackConfigName='', TrackLength='4.00 km',
               TrackPitSpeedLimit='72.00 kph', TrackType='road course')


@pytest.mark.parametrize('gate, came, laps, share, back', [
    (.98, 4.98, 5, .07, 5.07),      # right before the line: the lap that ends now
    (.92, 4.92, 5, .99, 4.99),      # and out again before it
    (.02, 5.02, 5, .10, 5.10),      # right behind it: the lap that has just ended
    (.0, 5.0, 5, .07, 5.07)])
def test_a_stop_belongs_to_the_lap_that_ends_at_the_pits(gate, came, laps, share, back):
    assert lap_of(gate, came) == laps and gate_of(gate, laps) == pytest.approx(came)
    # A few metres off do not make it another lap.
    assert lap_of(gate, came - .01) == lap_of(gate, came + .01) == laps
    assert back_at(gate, laps, share) == pytest.approx(back)


def test_the_directory_knows_the_tracks_of_the_season():
    monza = find(dict(TrackName='monza full'))
    assert monza.cost() == (18.4, 20.3, 0.) and not monza.missing and monza.way == pytest.approx(432, abs=2)
    for number in (596, 250, 341, 523, 403):  # Road America, Nürburgring, Silverstone, Spa, Red Bull Ring
        lane = find(dict(UNKNOWN, TrackID=number))
        near, far, doubt = lane.cost()
        assert 10 < near < far < 30 and doubt <= 1.5
    known = json.loads(pitlane.KNOWN.read_text(encoding='utf8'))
    assert all(int(number) == entry['id'] for number, entry in known.items())
    assert not any('Oval' in ' '.join(entry['name']) or 'Speedway' in entry['name'] for entry in known.values())


def test_no_stops_are_planned_on_an_oval_or_without_the_length_of_the_lap():
    for kind in ('short oval', 'medium oval', 'super speedway', 'dirt oval'):
        assert find(dict(UNKNOWN, TrackType=kind)) is None
    assert find(dict(UNKNOWN, TrackType='road course')) and find(dict(UNKNOWN, TrackType=None))
    assert find(dict(TrackName='somewhere')) is None


def test_a_track_in_another_year_begins_with_the_pit_road_of_the_one_before():
    lane = find(dict(TrackID=596, TrackName='roadamerica 2026 full', TrackDisplayName='Road America', TrackConfigName='Full Course',
                     TrackLength='6.4 km', TrackPitSpeedLimit='72.42 kph', TrackType='road course'))
    assert lane.missing == {'enter', 'leave'}  # only until a car shows it
    assert (lane.enter, lane.leave) == (pytest.approx(.96, abs=.001), pytest.approx(.0514, abs=.001))
    # What a stop costs there is taken over, too.
    newer = find(dict(TrackID=9999, TrackName='spa 2030 up', TrackDisplayName='Circuit de Spa-Francorchamps', TrackConfigName='Grand Prix',
                      TrackLength='6.93 km', TrackPitSpeedLimit='72.00 kph', TrackType='road course'))
    assert newer.cost() == (13.9, 15.6, 2.) and newer.missing == {'enter', 'leave'}
    assert newer.enter == pytest.approx(.98774, abs=.0001)


def test_a_track_has_the_name_the_session_gives_it(tmp_path):
    # The directory knows it by its number, under the name it had when it was made.
    store = tmp_path / 'learned.json'
    lane = find(dict(UNKNOWN, TrackID=341, TrackName='silverstone 2030 gp'), store=store)
    assert lane.track == 'silverstone 2030 gp' and lane.cost()[2] <= 1.5 and lane.missing == {'enter'}
    lane.learn(enter=.95)
    assert not find(dict(UNKNOWN, TrackID=341, TrackName='silverstone 2030 gp'), store=store).missing
    # Without a number the name has to do, also for what was learned.
    assert find(dict(TrackName=lane.known['name'][0] and 'silverstone 2019 gp'), store=store).enter == .95


def test_the_own_stall_says_on_which_side_of_the_line_pit_road_is():
    # Nobody has been seen on it yet.
    behind, before = find(UNKNOWN, .04), find(UNKNOWN, .95)
    assert behind.enter > .9 and 0 < behind.leave < .2
    assert before.enter < .95 < before.leave
    assert behind.cost()[2] == pitlane.STRANGE


def drive(lane, *cars, start=0):
    """Feed the ticks: every car is a list of (share of the lap, whether on pit road)."""
    found = []
    for tick, places in enumerate(zip(*cars), start):
        row = dict(SessionTick=tick, CarIdxLapDistPct=[share for share, _ in places], CarIdxOnPitRoad=[pit for _, pit in places])
        if lane.feed(row):
            found.append(tick)
    return found


def lap(enter=.95, leave=.05, begin=.91, end=.09, step=.0002, stand=0):
    """A car through the pits at 48 m/s, tick by tick. In the middle it stands for some ticks."""
    places = [((begin + n * step) % 1) for n in range(round(((end - begin) % 1) / step) + 1)]
    out = [(share, (share - enter) % 1 < (leave - enter) % 1) for share in places]
    half = next(n for n, (share, _) in enumerate(out) if (share + .5) % 1 >= .5 and n > len(out) // 2 - 5)
    return out[:half] + [out[half]] * stand + out[half:]


def test_the_first_car_through_the_pits_shows_where_they_are(tmp_path):
    store = tmp_path / 'learned.json'
    lane = find(UNKNOWN, store=store)
    guess = lane.cost()
    assert drive(lane, lap()) and not lane.missing
    assert lane.enter == pytest.approx(.95, abs=.0003) and lane.leave == pytest.approx(.05, abs=.0003)
    near, far, doubt = lane.cost()
    assert far == pytest.approx(400 / 20) and near < far and doubt < guess[2]  # 400 m at 72 km/h
    # The next session on this track knows it from the start, another track does not.
    assert not find(UNKNOWN, store=store).missing and find(dict(UNKNOWN, TrackID=9998), store=store).missing
    assert find(UNKNOWN, store=store).enter == pytest.approx(lane.enter, abs=1e-5)


def test_what_was_measured_counts_more_than_what_was_learned(tmp_path):
    store = tmp_path / 'learned.json'
    store.write_text(json.dumps({'239': dict(enter=.5, leave=.6)}))
    assert find(dict(TrackID=239, TrackName='monza full'), store=store).enter == .98245
    store.write_text('{')  # cut off while it was written
    assert find(dict(TrackID=239, TrackName='monza full'), store=store).enter == .98245


def test_only_a_car_that_drives_over_the_end_shows_it():
    towed = [(.5, False)] * 200 + [(.97, True)] * 300                # put into its stall ...
    started = [(.02, True)] * 200 + [(.02 + n * .0002, n < 150) for n in range(400)]
    far = [(.3 + n * .0002, n >= 200) for n in range(500)]           # a car on a road called pit road far away
    lane = find(UNKNOWN)
    assert not drive(lane, flicker(.5), towed) and lane.missing == {'enter', 'leave'}
    # The one that starts in the pits shows the way out, but not the way in.
    assert drive(lane, started, start=1000) and lane.missing == {'enter'} and lane.leave == pytest.approx(.05, abs=.0003)
    assert not drive(lane, far, start=2000) and lane.missing == {'enter'}  # 3 km before the way out
    assert drive(lane, lap(), start=3000) and not lane.missing


def flicker(share, ticks=2, size=500):
    """A car that is said to be on pit road for some ticks out on the track."""
    return [(share + n * .0002, 200 <= n < 200 + ticks) for n in range(size)]


@pytest.mark.parametrize('ticks', [1, 2, 60, 179])
def test_a_flicker_out_on_the_track_is_not_the_way_in(tmp_path, ticks):
    # The way out is known, and from there it would be 800 m of pit road.
    store = tmp_path / 'learned.json'
    store.write_text(json.dumps({'9999': dict(leave=.05)}))
    lane = find(UNKNOWN, store=store)
    assert lane.missing == {'enter'} and lane.fits(.85, lane.leave)
    assert not drive(lane, flicker(.81, ticks)) and lane.missing == {'enter'}
    assert json.loads(store.read_text()) == {'9999': dict(leave=.05)}
    assert drive(lane, lap(), start=1000) and lane.enter == pytest.approx(.95, abs=.0003)


def test_a_flicker_does_not_become_the_way_in_when_the_car_drives_out_later():
    # It is towed into its stall in between.
    lane = find(UNKNOWN)
    car = flicker(.6) + [(.97, True)] * 300 + [((.97 + n * .0002) % 1, n < 400) for n in range(700)]
    assert drive(lane, car) and lane.missing == {'enter'} and lane.leave == pytest.approx(.05, abs=.0003)


def test_a_flicker_on_pit_road_hides_the_way_in_only():
    lane, car = find(UNKNOWN), lap()
    at = next(n for n, (share, pit) in enumerate(car) if pit) + 200
    car[at] = car[at][0], False
    assert drive(lane, car) and lane.missing == {'enter'} and lane.leave == pytest.approx(.05, abs=.0003)


def test_a_lost_tick_at_the_end_of_pit_road_shows_nothing():
    lane, ticks = find(UNKNOWN), lap()
    at = [n for n in range(1, len(ticks)) if ticks[n][1] != ticks[n - 1][1]]
    for tick, (share, pit) in enumerate(ticks):
        if tick not in at:  # the very ticks on which it changes
            assert not lane.feed(dict(SessionTick=tick, CarIdxLapDistPct=[share], CarIdxOnPitRoad=[pit]))
    assert lane.missing == {'enter', 'leave'}


def test_it_looks_at_the_ticks_of_the_reader_until_nothing_is_missing():
    layout = dict(SessionTick=('i', 1), CarIdxLapDistPct=('f', 2), CarIdxOnPitRoad=('?', 2))
    places = lap()
    data = dict(SessionTick=range(1, len(places) + 1), CarIdxLapDistPct=[(-1., share) for share, _ in places],
                CarIdxOnPitRoad=[(False, pit) for _, pit in places])
    lane = find(UNKNOWN)
    for _, tick in ticks(data, layout):
        lane.take(tick)
    assert not lane.missing and lane.leave == pytest.approx(.05, abs=.0003)
    before = lane.before
    lane.take(tick._replace(data=b''))  # not even read any more
    assert lane.before is before


def track(number, name=None, length=4000.):
    name = name or f'track{number} full'
    return dict(id=number, track=name, name=[name, ''], length=length, limit=72.)


def test_the_middle_of_shares_on_both_sides_of_the_line():
    assert tool.middle([.99, .01, .02]) == pytest.approx(.01) and tool.middle([.01, .99, .98]) == pytest.approx(.99)


def test_the_directory_is_made_from_the_own_stops_first():
    gt3, other = ('ferrari296gt3', 18., 20.), ('formula', 10., 12.)
    recordings = [(track(1), [.95], [.05], [gt3] * 5), (track(2), [.95], [.05], [gt3] * 2), (track(3), [], [.05], [other] * 3),
                  (track(4), [], [], [])]
    out = tool.directory(recordings, [], {})
    assert out['1'] == dict(track(1), enter=.95, leave=.05, loss=[18., 20.], stops=5, doubt=0.)
    assert 'loss' not in out['2']  # two stops say nothing
    assert out['3'] == dict(track(3), leave=.05, loss=[10., 12.], stops=3, doubt=2.)
    assert out['4'] == track(4)


def test_official_races_say_what_a_stop_costs_where_the_own_ones_are_missing(monkeypatch):
    monkeypatch.setattr(tool, 'official', lambda races: {2: (25., 300), 5: (30., 200)})
    recordings = [(track(2), [.95], [.05], [('formula', 10., 12.)] * 9)]
    out = tool.directory(recordings, [], {5: ['Elsewhere', 'Long']})
    assert (out['2']['loss'], out['2']['stops'], out['2']['doubt']) == ([23.3, 25.], 300, 1.5)
    assert out['5'] == dict(id=5, name=['Elsewhere', 'Long'], loss=[28.3, 30.], stops=200, doubt=1.5)


def test_a_recording_under_the_name_of_the_track_before_is_left_out():
    right, wrong = (track(1), [], [.0500], []), (track(1), [.98], [.0560], [('ferrari296gt3', 1., 2.)] * 5)  # 24 m further on
    out = tool.directory([right, wrong, right, right], [], {})
    assert out['1'] == dict(track(1), leave=.05)


def test_another_layout_with_the_same_way_out_has_the_same_way_in():
    known, short = (track(1, 'park long', 5000.), [.98], [.04], []), (track(2, 'park short', 2500.), [], [.08], [])
    assert tool.directory([known, short], [], {})['2']['enter'] == pytest.approx(.96)
    elsewhere = track(2, 'other short', 2500.), [], [.08], []
    assert 'enter' not in tool.directory([known, elsewhere], [], {})['2']
