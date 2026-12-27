"""What the race engineer says, in made-up races: every car drives the same lap over and over and stops where it is told to."""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from engineer.strategy import calls as module
from engineer.strategy.calls import Engineer
from engineer.strategy.driver import Driver
from engineer.strategy.pitlane import gate_of, lap_of
from engineer.strategy.stops import GATE
from engineer.strategy.traffic import DRIVING, PIT, SECTORS, UNSEEN

LAP, LOSS, USE, TANK = 100., 30., 4., 20.6  # seconds a lap and a stop, litres a lap and in the tank: five laps
REF = dict(track='monza full', car='Ferrari 296 GT3', entry=.9, rate=2.5, litres=20., standing=8., tyres=False,
           points={'B': dict(share=.07, loss=LOSS), 'C': dict(share=.15, loss=LOSS)})


class Race:
    """Car 0 is the own one. `cars` are (seconds behind the first place, laps at whose end it stops)."""

    def __init__(self, cars, stops=(5,), length=900., fuel=TANK, added=20., hidden=(), tank=TANK, delays=None, timed=0., line=0.):
        self.cars = [(cars[0], tuple(stops)), *cars[1:]] if not isinstance(cars[0], tuple) else list(cars)
        self.length, self.level, self.added, self.hidden, self.tank = length, fuel, added, set(hidden), tank
        self.delays, self.timed = delays or {}, timed  # sector times are there from `timed` on
        self.line, self.gate = line, (GATE + line) % 1  # the line is so many laps further back than at Monza

    def place(self, car, now):
        """Progress, whether it is on pit road, and its entries up to now. A stop takes LOSS seconds, all of it in the pits."""
        behind, stops = self.cars[car]
        at, entries, pit = (now - behind) / LAP + self.line, [], False
        for lap in stops:
            gate = gate_of(self.gate, lap)
            if at < gate:
                break
            entries.append((lap, ((gate - self.line) * LAP + behind + LOSS * len(entries)) * 60))
            lost = min((at - gate) * LAP, LOSS + self.delays.get(car, 0.))
            pit = lost < LOSS + self.delays.get(car, 0.)
            at -= lost / LAP
        return at, pit, entries

    def frames(self, start=30., step=.5):
        size, own = len(self.cars), 0
        events, seen = [], [0] * size
        for now in np.arange(start, self.length + 2 * LAP, step):
            found = [self.place(car, now) for car in range(size)]
            place = np.array([f[0] for f in found])
            state = np.array([UNSEEN if car in self.hidden else PIT if f[1] else DRIVING for car, f in enumerate(found)])
            for car in range(1, size):
                gates = lap_of(self.gate, np.floor(place[car] - self.gate) + self.gate)
                while seen[car] < gates and car not in self.hidden:
                    seen[car] += 1
                    events.append(dict(car=car, lap=seen[car], entry=any(lap == seen[car] for lap, _ in found[car][2])))
            t = SimpleNamespace(now=float(now), hz=60, own=own, classes=np.ones(size, int), state=state,
                                progress=np.where(state == UNSEEN, np.nan, place), sectors=np.full((size, SECTORS), LAP / SECTORS if now >= self.timed else np.nan),
                                age=np.where(state == UNSEEN, np.inf, 0.), passed=[{} for _ in range(size)])
            fuel, since = self.level, self.line
            for lap, _ in found[own][2]:
                if not found[own][1] or lap != found[own][2][-1][0]:
                    fuel, since = min(self.tank, fuel - USE * (lap + self.line - since) + self.added), lap + self.line
            yield now, t, found, events, fuel - USE * (place[own] - since)

    def run(self, change=None, start=30.):
        """Everything he says and notes, as (seconds, call)."""
        move = lambda share: (share + self.line) % 1
        ref = dict(REF, enter=self.gate, entry=move(REF['entry']), points={
            name: dict(point, share=move(point['share'])) for name, point in REF['points'].items()})
        engineer, out = Engineer(ref, lambda car: str(car + 10)), []
        for now, t, found, events, level in self.frames(start):
            at, pit, _ = found[0]
            blind = SimpleNamespace(ranked=set(range(len(self.cars))),
                                    last={car: (now, f[0], 1, not f[1]) for car, f in enumerate(found) if car not in self.hidden})
            d = SimpleNamespace(field=SimpleNamespace(traffic=t, blind=blind), clock=self.length - now, limit=None, tank=self.tank,
                                entries=SimpleNamespace(visits={car: f[2] for car, f in enumerate(found) if car and f[2]}, events=events),
                                last=(0, at % 1, level), since=(self.line, self.level), added=self.added, tyres=None, used=lambda: USE,
                                fits=lambda added, laps: added)
            near = sorted(((found[car][0] - at) * LAP, car) for car in range(1, len(found)) if t.state[car] == DRIVING)
            rel = dict(ahead=[dict(car=car, seconds=gap) for gap, car in near if gap >= 0],
                       behind=[dict(car=car, seconds=-gap) for gap, car in reversed(near) if gap < 0])
            over = now > self.length
            frame = dict(status='finish' if over else 'pit' if pit else 'running', share=at % 1, lap=int(at) + 1, yellow=False)
            frame.update(change(now) if change else {})
            out += [(now, call) for call in engineer.feed(d, dict(OnPitRoad=pit), frame, rel)]
        json.dumps([call for _, call in out], allow_nan=False)  # goes into the log and to the display
        return out


def spoken(out):
    return [(call['lap'], call['kind'], call['text']) for _, call in out if call.get('text')]


def of(out, kind):
    return [call for _, call in out if call['kind'] == kind]


def test_he_calls_the_car_in_on_the_last_lap_with_fuel():
    out = Race([0., (40., (5,)), (-60., (5,))], length=800.).run()
    assert [(lap, kind) for lap, kind, _ in spoken(out)] == [(4, 'next'), (5, 'box')]
    assert spoken(out)[0][2] == 'Nächste Runde Box.'
    assert spoken(out)[1][2].startswith('Box, Box. Letzte Runde mit Sprit.')
    # He speaks on the straight before the last corner.
    assert all(call['lap'] - 1 + .73 <= at / LAP < call['lap'] - 1 + .74 for at, call in out if call.get('text'))


@pytest.mark.parametrize('line', [.01, .05, .3, -.08])
@pytest.mark.parametrize('cars', [
    [0., (50., (5,))], [0., (1., (3,))], [0., (-.6, (4,)), (50., (5,))], [0., (2., (3,)), (50., (5,))],
    [0., *((gap, (5,)) for gap in (-6., -4.5, -3.2, 3.2, 4.5, 6.))]])
def test_he_says_the_same_wherever_the_line_is(line, cars):
    # Pit road can lie before the line, behind it or on both sides. The race ends so that all have the same laps, and
    # no car is seen exactly on a mark, where rounding decides.
    def told(line):
        return [(round(at), *map(call.get, ('kind', 'text', 'lap', 'said', 'was', 'right', 'last')))
                for at, call in Race(cars, length=850. - max(0., line) * LAP, line=line).run(start=30.1)]
    assert told(line) == told(0.) and any(kind == 'box' for _, kind, *_ in told(line))


def test_he_speaks_once_for_every_pit_entry_also_if_the_way_there_seems_to_get_longer(monkeypatch):
    # The times of the sectors ahead change when others are taken for them.
    cars = [0., (40., (5,)), (-60., (5,))]
    calm, real = spoken(Race(cars, length=800.).run()), Engineer.togo
    monkeypatch.setattr(Engineer, 'togo', lambda self, t, share: real(self, t, share) + (3. if t.now % 4 < 2 else 0.))
    assert spoken(Race(cars, length=800.).run()) == calm and [kind for _, kind, _ in calm] == ['next', 'box']


@pytest.mark.parametrize('start, told', [(465., True), (485., True), (489.9, True), (490.1, False), (497., False)])
def test_he_speaks_as_long_as_the_forecast_can_still_be_made(start, told):
    # The app was started that late. From 490 s on a stop on this lap would already cost time.
    out = Race([0., (50., (5,))]).run(start=start)
    assert [(lap, kind) for lap, kind, _ in spoken(out)] == ([(5, 'box')] if told else [])
    assert all(at == start or at < 474. for at, call in out if call.get('text') and start > 473.)


def test_he_speaks_in_time_where_a_stop_costs_time_long_before_pit_road(monkeypatch):
    monkeypatch.setitem(REF, 'entry', .68)  # 30 seconds before
    out = Race([0., (50., (5,))]).run()
    assert [(lap, kind) for lap, kind, _ in spoken(out)] == [(4, 'next'), (5, 'box')]
    assert all(at % LAP == pytest.approx(.68 * LAP - module.REACT, abs=.5) for at, call in out if call.get('text'))


def test_he_says_nothing_about_the_pits_where_the_fuel_lasts():
    out = Race([0., (10., ()), (.8, ())], stops=(), length=450., fuel=30., tank=30.).run()
    assert spoken(out) == [] and of(out, 'forecast') == [] and of(out, 'check') == []
    assert [call['lap'] for call in of(out, 'quiet')] == [3]  # for the page only


def test_he_asks_to_save_once_where_it_just_about_lasts():
    out = Race([0., (10., ())], stops=(), length=450., fuel=19.8).run()
    assert [(lap, kind) for lap, kind, _ in spoken(out)] == [(3, 'fuel')]


def test_the_menu_without_fuel_is_told_in_time():
    texts = [text for _, _, text in spoken(Race([0., (40., (5,))], added=0.).run())][:2]
    assert texts == ['Nächste Runde Box. Stell den Sprit im Boxenmenü ein.',
                     'Box, Box. Letzte Runde mit Sprit. Im Boxenmenü fehlt der Sprit.']


def test_a_free_return_is_told_with_the_stops_still_to_come():
    # The other one is half a lap behind and has the same fuel: it comes in, too, but far away.
    out = Race([0., (50., (5,))]).run()
    assert spoken(out)[1][2] == 'Box, Box. Letzte Runde mit Sprit. Du kommst frei raus. Eins muss noch stoppen.'
    last = of(out, 'check')[-1]
    assert (last['lap'], last['said'], last['was'], last['stopped'], last['right']) == (5, 'free', 'free', True, True)


def test_a_car_that_drives_on_is_told_as_near():
    # It has made its stop and stays out: right there where the own car comes back.
    out = Race([0., (1., (3,))]).run()
    assert of(out, 'box')[0]['text'] == 'Box, Box. Letzte Runde mit Sprit. Es wird eng, Auto 11 kommt von hinten.'
    last = of(out, 'check')[-1]
    assert (last['said'], last['was'], last['right']) == ('tight', 'tight', True)
    assert last['near'] == ['11', 1.0]


def test_a_field_that_comes_in_together_is_no_free_return():
    # Nobody is where the own car would come back now, but they all stop on the same lap.
    field = [(gap, (5,)) for gap in (-6., -4.5, -3.2, 3.2, 4.5, 6.)]
    out = Race([0., *field]).run()
    call = next(call for call in of(out, 'box'))
    assert call['said'] != 'free' and call['chance'] < module.LIKELY
    assert call['text'].endswith('viele kommen mit rein.')


def test_no_free_return_is_promised_with_a_car_out_of_sight():
    out = Race([0., (50., (5,)), (20., ()), (25., ())], hidden=(2, 3)).run()
    assert of(out, 'box')[0]['text'] == 'Box, Box. Letzte Runde mit Sprit. Lücke unklar, 2 Autos sehe ich nicht.'
    assert {call['hidden'] for call in of(out, 'forecast')} == {2}
    # Nor is it known afterwards whether nobody was there.
    assert {(call['said'], call['was'], call['right']) for call in of(out, 'check')} == {(None, None, None)}
    out = Race([0., (50., (5,)), (20., ())], hidden=(2,)).run()
    assert of(out, 'box')[0]['text'].endswith(' Lücke unklar, ein Auto sehe ich nicht.')


def test_a_car_that_holds_him_up_is_named_once_and_judged_after_the_stops():
    out = Race([0., (-.6, (4,)), (50., (5,))]).run()
    hold = of(out, 'hold')
    assert [(call['lap'], call['car']) for call in hold] == [(3, '11')]
    assert hold[0]['text'] == 'Auto 11 hält dich auf. Bleib draußen und stopp nach ihm. Dein Sprit reicht bis Runde 5.'
    ahead = of(out, 'ahead')
    assert [call['text'] for call in ahead] == ['Auto 11 ist in der Box. Bleib draußen, jetzt freie Fahrt.']
    assert [(call['car'], call['ahead']) for call in of(out, 'duel')] == [('11', False)]


def test_the_first_lap_without_any_sector_times_does_no_harm():
    out = Race([0., (1.5, (3,)), (50., (5,))], timed=130.).run()
    assert [(lap, kind) for lap, kind, _ in spoken(out)] == [(3, 'behind'), (4, 'next'), (5, 'box')]


def test_the_stop_of_a_car_behind_is_told_too():
    out = Race([0., (2., (3,)), (50., (5,))]).run()
    assert [call['text'] for call in of(out, 'behind')] == ['Auto 11 hinter dir ist in der Box. Bleib draußen.']


@pytest.mark.parametrize('status', ['caution', 'black', 'repair', 'waiting', 'over'])
def test_he_is_silent_where_the_display_has_no_plan(status):
    assert spoken(Race([0., (50., (5,))]).run(lambda now: dict(status=status))) == []


def test_under_a_local_yellow_he_keeps_the_lap_but_not_the_forecast():
    out = Race([0., (50., (5,))]).run(lambda now: dict(yellow=True))
    assert [text for _, _, text in spoken(out)] == ['Nächste Runde Box.', 'Box, Box. Letzte Runde mit Sprit.']
    assert of(out, 'check') == []


def test_he_repeats_the_call_until_the_car_comes_in():
    out = Race([0., (50., (5,))], stops=(6,), fuel=TANK).run()
    assert [lap for lap, kind, _ in spoken(out) if kind == 'box'] == [5, 6]


def test_the_display_goes_on_if_he_fails(monkeypatch, capsys):
    from tests.test_strategy_driver import engine, row
    model = engine(monkeypatch)
    assert model.feed(row(30, .5))['status'] == 'running'

    def fail(*args):
        raise RuntimeError('broken')
    monkeypatch.setattr(model.engineer, 'feed', fail)
    frames = [model.feed(row(tick, .5 + tick / 1e4)) for tick in (60, 90)]
    assert [frame['status'] for frame in frames] == ['running', 'running'] and not any('calls' in frame for frame in frames)
    assert capsys.readouterr().out.count('RuntimeError: broken') == 1


def test_the_litres_a_lap_are_known_before_three_laps_are_measured():
    d = SimpleNamespace(use=None, since=(0., 20.), last=(0, .4, 19.), field=SimpleNamespace(
        traffic=SimpleNamespace(own=0, progress=np.array([.4]))))
    assert Driver.used(d) == 0.  # too early
    d.field.traffic.progress[0], d.last = 1.5, (0, .5, 14.)
    assert Driver.used(d) == pytest.approx(4.)
    d.use = 3.9
    assert Driver.used(d) == 3.9
