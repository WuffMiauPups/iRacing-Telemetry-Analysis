"""What the race engineer says during a race with a stop, and whether his forecast came true.

He calls the car in as late as the fuel allows. In 409 official races over 40 minutes on half a tank
(engineer.replay.field_stops) every lap earlier cost about a second against the cars around, also where nobody was
near afterwards. Of the drivers held up by another car 65 in 100 were ahead after both stops if they came in after
it, and 34 in 100 if they came in first.

A free return is only promised with all cars in sight. Without a stop to make he says nothing about the pits.
The forecast is made on every lap up to the stop, said or not, and compared with where the others really were.
"""
from collections import defaultdict, deque
from math import floor, isfinite

from engineer.strategy.pitlane import back_at, lap_of
from engineer.strategy.rejoin import CLEAR, next_at, passing, through
from engineer.strategy.stops import GATE, SLOWER, Stops, complete, finish, paces

LOG = 'engineer_calls.jsonl'  # what he said in a race, in the folder of its recording
LEAD, REACT = 25., 5.  # seconds before pit road at which he speaks about the stop, and before it costs time at the latest
FREE, LIKELY, TIGHT = .8, .65, .3  # chance from which on the return is free or likely to be, and up to which it is tight
RESERVE = .5          # litres to be left at pit entry
SURE = .5             # laps of fuel that have to be missing to the finish before a stop is taken for needed ...
SPARE = .3            # ... and that have to be left over there for no word on saving
SETTLED = 3           # lap from which on the use is known well enough to say that the fuel lasts
LATE = 15.            # seconds by which the race may end earlier than it looks
CLOSE = 1.            # seconds behind a car that count as held up ...
HELD = 2              # ... for so many laps
DUEL = 3.             # seconds within which the stop of another car is told
PAUSE = 6.            # seconds between two calls
AFTER = 3.            # seconds after the return at which it is known who was near
RACING = ('running', 'no_service', 'tyres')  # states of the display in which a stop can be made


class Engineer:
    """Fed by the driver display with every frame it makes, twice a second."""

    def __init__(self, ref, name):
        """`ref` is the stop the forecast is based on, `name` gives the number on a car."""
        self.name = name
        self.looked = None     # the last lap for which he has looked at a stop
        self.ahead = deque()   # (seconds, car the own one was held up by or None)
        self.lately = {}       # car: (when, seconds to it, above 0 ahead) of those close by
        self.paces = defaultdict(lambda: deque(maxlen=5))  # car: its seconds a lap on the last laps
        self.events = 0        # entries of the others looked at so far
        self.said = set()
        self.last = -PAUSE     # when he last spoke
        self.pit = False       # whether the own car is on pit road
        self.stopped = 0       # the lap at whose end it came in last
        self.duels = {}        # car he spoke about: on which lap
        self.error = None      # what stopped him, if anything did
        self.stops = None
        self.base(ref)

    def base(self, ref):
        """Take this stop for the forecast. It changes once a car has shown where pit road is on a track nobody knew."""
        self.ref, self.gate = ref, ref.get('enter', GATE)
        self.points = list(ref['points'].values())
        where = ref['entry'], [p['share'] for p in self.points], self.gate, ref.get('doubt', (0., 0.))
        if self.stops is None:
            self.stops = Stops(*where)
        else:  # who was in sight when does not change
            self.stops.base(*where)
        self.pending = None    # the forecast that is waiting for what really happens

    def togo(self, t, share):
        """Seconds to this share of the lap, None as long as the times on the way are not known."""
        here, place = float(t.progress[t.own]), next_at(t, t.own, share)
        found = through(t.sectors[t.own], here, place)
        return through(complete(t).sectors[t.own], here, place) if found is None else found

    def distance(self, d, t, early=0.):
        """The lap with which the race ends for every car. The first car may have a stop to come."""
        # The second best of five: a lap into the pits or out of them is slower and says nothing about the next.
        usual = {car: sorted(laps)[len(laps) // 4] for car, laps in self.paces.items()}
        laps, use = finish(t, d.clock, early, d.limit, usual), d.used()
        if not laps or not use:
            return laps
        first = max(laps, key=lambda car: t.progress[car])
        stopped = d.since[0] if first == t.own else (d.entries.visits.get(first) or [(0,)])[-1][0]
        if stopped + d.tank / use + 1 < laps[first]:
            return finish(t, d.clock, early + self.points[0]['loss'], d.limit, usual)
        return laps

    def fuel(self, d, t):
        """The last lap at whose end the car can come in, and the laps of fuel left over at the finish: if the
        race ends a little early, and as it looks."""
        use, level = d.used(), d.last[2]
        laps = [self.distance(d, t, early).get(t.own) for early in (LATE, 0.)]
        if not use or level is None or None in laps:
            return None, None, None
        place, here = next_at(t, t.own, self.gate), float(t.progress[t.own])
        more = floor((level - RESERVE) / use - (place - here))
        return lap_of(self.gate, place) + max(more, 0), *(level / use - (n - here) for n in laps)

    def held(self, t, rel):
        """The car that has held up the own one for the last laps, None if there is none."""
        lap = float(t.sectors[t.own].sum())
        front = next(iter(rel['ahead']), None)
        close = front and front['seconds'] is not None and front['seconds'] < CLOSE and self.duel(t, front['car'])
        car = front['car'] if close else None
        self.ahead.append((t.now, car))
        while t.now - self.ahead[0][0] > HELD * lap:
            self.ahead.popleft()
        if car is None or not t.now - self.ahead[0][0] > (HELD - .1) * lap:
            return None
        return car if sum(other == car for _, other in self.ahead) >= .8 * len(self.ahead) else None

    @staticmethod
    def duel(t, car):
        """Whether a car near on the road is on the same lap."""
        return t.classes[car] == t.classes[t.own] and abs(t.progress[car] - t.progress[t.own]) < .5

    def forecast(self, d, t, left):
        """The return after a stop at the end of this lap, None if the way there is not known."""
        ref, use, laps = self.ref, d.used(), self.distance(d, t)
        place = next_at(t, t.own, ref['entry'])
        level = d.last[2] - use * (place - float(t.progress[t.own]))
        litres = d.fits(d.added, 0) if d.added else max(0., min(RESERVE - left * use, d.tank - level))
        service = (litres - ref['litres']) / ref['rate'] + (d.tyres or 0.)
        ways = [passing(t, t.own, place + (p['share'] - ref['entry']) % 1) for p in self.points]
        if t.own not in laps or None in ways:
            return None
        expected = self.expected(d, laps)
        lean, doubt = self.correction(expected[0])
        loss = [p['loss'] + service + lean for p in self.points]
        found = self.stops.outlook(t, d.field.blind, d.entries.visits, d.entries.events,
                                   [(p['share'], way + cost) for p, way, cost in zip(self.points, ways, loss)], d.tank / use,
                                   laps, expected, doubt)
        chance = found['chance']
        return dict(found, lap=lap_of(self.gate, place + (self.gate - ref['entry']) % 1), loss=loss, stopped=False, said=(
            None if found['hidden'] else 'free' if chance >= FREE else 'likely' if chance >= LIKELY else
            'tight' if chance <= TIGHT else 'open'))

    def expected(self, d, laps):
        """What a stop costs the others up to each point. They started with a full tank and take on what is missing to
        the finish."""
        missing = max(0., min(d.tank, d.used() * laps[d.field.traffic.own] - d.tank))
        return [p['loss'] + (missing - self.ref['litres']) / self.ref['rate'] + SLOWER for p in self.points]

    def correction(self, expected):
        """The seconds by which a stop costs more here than the reference has it, as far as the others have shown it, and
        by how many that may be off. `expected` is what theirs cost up to the first point."""
        return self.stops.lean(self.points[0]['loss'] - self.ref['standing'], expected)

    def lean(self, d):
        """The correction for the display."""
        if not any(self.stops.doubt) or not self.stops.costs or not d.tank or not d.used():
            return 0.
        laps = self.distance(d, d.field.traffic)
        return self.correction(self.expected(d, laps)[0])[0] if d.field.traffic.own in laps else 0.

    def gap(self, found):
        """What he says about the return."""
        hidden, said, close = len(found['hidden']), found['said'], found['close']
        if hidden:
            return ' Lücke unklar, ' + ('ein Auto sehe ich nicht.' if hidden == 1 else f'{hidden} Autos sehe ich nicht.')
        if said in ('free', 'likely'):
            due = len(found['due'])
            return (' Du kommst frei raus.' if said == 'free' else ' Du kommst wahrscheinlich frei raus.') + (
                '' if not due else ' Eins muss noch stoppen.' if due == 1 else f' {due} müssen noch stoppen.')
        text = ' Es wird eng' if said == 'tight' else ' Kann eng werden'
        if not close:
            return text + '.'
        if sum(c for c, _, stops, _ in close if stops) > sum(c for c, _, stops, _ in close if not stops):
            return text + ', viele kommen mit rein.'
        _, car, _, seconds = close[0]
        return text + f', Auto {self.name(car)} ' + ('kommt von hinten.' if seconds > 0 else 'ist kurz vor dir.')

    def compare(self, d):
        """What became of the last forecast, once everybody near has passed the points. None before that."""
        t, p, seen = d.field.traffic, self.pending, self.stops.passages.times
        shares = [point['share'] for point in self.points]
        if p is None or not t.progress[t.own] >= back_at(self.gate, p['lap'], shares[-1]):
            return None
        mine = [self.stops.passages.after(t.own, self.gate, p['lap'], share) for share in shares]
        if None in mine:
            self.pending = None
            return None
        # A car that did not stop would have been there later by what the stop costs.
        due = [at + (0. if p['stopped'] else loss) for at, loss in zip(mine, p['loss'])]
        if t.now < due[-1] + AFTER:
            return None
        self.pending = None
        others = [car for car in range(len(t.state)) if car != t.own and t.classes[car] >= 0]
        near = min(((there - at, car) for car in others for share, at in zip(shares, due)
                    for there in seen[car, share].values()), key=lambda gap: abs(gap[0]), default=None)
        blind = p['hidden'] or self.stops.hidden(t, d.field.blind)
        was = 'tight' if near and abs(near[0]) < CLEAR else None if blind else 'free'
        right = None if was is None or p['said'] in (None, 'open') else (p['said'] == 'tight') == (was == 'tight')
        return dict(kind='check', lap=p['lap'], said=p['said'], was=was, chance=round(p['chance'], 2), stopped=p['stopped'],
                    near=[self.name(near[1]), round(near[0], 1)] if near else None, right=right)

    def settle(self, d):
        """Who is ahead now that both have stopped, for the cars he spoke about."""
        t, laps, out = d.field.traffic, self.paces.get(d.field.traffic.own), []
        for car, lap in list(self.duels.items()) if laps else ():
            his = (d.entries.visits.get(car) or [(0,)])[-1][0]
            back = back_at(self.gate, max(self.stopped, his), self.points[-1]['share'])
            if self.stopped >= lap and his >= lap - 1 and min(t.progress[t.own], t.progress[car]) > back:
                del self.duels[car]
                gap = float(t.progress[t.own] - t.progress[car])
                out.append(dict(kind='duel', lap=lap, car=self.name(car), ahead=gap > 0,
                                seconds=round(abs(gap) * laps[-1], 1)))
        return out

    def feed(self, d, row, frame, rel):
        """The calls of this frame, and what became of earlier forecasts."""
        t, out = d.field.traffic, []
        self.stops.feed(t, d.entries.visits)
        here = float(t.progress[t.own])
        pit, self.pit = self.pit, bool(row['OnPitRoad'])
        if self.pit and not pit:
            self.stopped = lap_of(self.gate, here) if isfinite(here) else 0  # it can also begin the race there
            if self.pending:
                self.pending['stopped'] = True
        done = self.compare(d)
        out += self.settle(d) + ([done] if done else [])
        entered = [e['car'] for e in d.entries.events[self.events:] if e['entry']]
        self.events = len(d.entries.events)
        if frame['status'] not in RACING or not isfinite(here) or not d.tank:
            self.ahead.clear()
            self.lately.clear()
            return out
        holding = self.held(t, rel)
        close = [(self.lately[car][1], car) for car in entered if car in self.lately and t.now - self.lately[car][0] < 5]
        for side, sign in (('ahead', 1), ('behind', -1)):
            for item in rel[side][:2]:
                if item['seconds'] is not None and item['seconds'] < DUEL and self.duel(t, item['car']):
                    self.lately[item['car']] = t.now, sign * item['seconds']
        # The lap at whose end he is. While the next pit entry is close he looks at a stop there, once.
        lap = lap_of(self.gate, floor(here - self.gate + .5) + self.gate)
        begin, gate = self.togo(t, self.ref['entry']), self.togo(t, self.gate)
        look = (None not in (begin, gate) and begin < gate and (gate <= LEAD or begin <= REACT)
                and lap_of(self.gate, next_at(t, t.own, self.gate)) == lap != self.looked)
        if not (close or look):
            return out

        def say(kind, text, **facts):
            self.last = t.now
            out.append(dict(kind=kind, lap=lap, text=text, **facts))
        view = complete(t)
        if look:
            self.looked = lap
            for car, seconds in paces(view).items():
                self.paces[car].append(seconds)
        last, left, likely = self.fuel(d, view)
        if left is None:
            return out
        if left > -SURE:
            if not look or lap < SETTLED:
                return out
            if likely < SPARE and 'fuel' not in self.said:
                self.said.add('fuel')
                say('fuel', 'Sprit reicht nur knapp bis ins Ziel. Spar ein bisschen.', left=round(likely, 2))
            elif likely >= SPARE and ('quiet', self.stopped) not in self.said:
                self.said.add(('quiet', self.stopped))  # for the page: why nothing more is to be heard about the pits
                out.append(dict(kind='quiet', lap=lap, left=round(likely, 2)))
            return out
        # The lap on which another car comes in is as good as over for the own one too.
        if close and last > lap and t.now - self.last >= PAUSE:
            seconds, car = max(close)
            self.duels[car] = lap
            if seconds > 0:
                after = [i['seconds'] for i in rel['ahead'] if i['car'] not in entered and i['seconds'] is not None]
                clear = min(after, default=DUEL) >= DUEL
                say('ahead', f'Auto {self.name(car)} ist in der Box. Bleib draußen' + (', jetzt freie Fahrt.' if clear else '.'),
                    car=self.name(car))
            else:
                say('behind', f'Auto {self.name(car)} hinter dir ist in der Box. Bleib draußen.', car=self.name(car))
        if not look:
            return out
        facts, found = dict(last=last), None
        if not frame['yellow'] and frame['status'] != 'tyres':
            found = self.pending = self.forecast(d, view, left)
        if found:
            facts.update(said=found['said'], chance=round(found['chance'], 2), hidden=len(found['hidden']), due=len(found['due']),
                         near=[[self.name(car), stops, round(seconds, 1), round(chance, 2)]
                               for chance, car, stops, seconds in found['close'][:3]])
        if lap >= last:
            say('box', 'Box, Box. Letzte Runde mit Sprit.' + (' Im Boxenmenü fehlt der Sprit.' if not d.added else
                                                               self.gap(found) if found else ''), **facts)
        elif lap == last - 1:
            say('next', 'Nächste Runde Box.' + ('' if d.added else ' Stell den Sprit im Boxenmenü ein.'), **facts)
        elif found and holding in found['due'] and holding not in self.said:
            self.said.add(holding)
            self.duels[holding] = lap
            say('hold', f'Auto {self.name(holding)} hält dich auf. Bleib draußen und stopp nach ihm. '
                f'Dein Sprit reicht bis Runde {last}.', car=self.name(holding), **facts)
        elif found:
            out.append(dict(kind='forecast', lap=lap, **facts))
        return out
