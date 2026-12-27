"""When the others have to stop, and how likely nobody is near where the own car comes back.

Everybody gets about as far on the same share of the tank, so the own use tells by which lap all have to
come in. A car whose fuel lasts to the finish has no need to. The others mostly come in one lap before the
last one they can reach: SHARE is measured on 409 official races over 40 minutes on half a tank, with
`python -m engineer.replay.field_stops`. How much further than the own car they get is learned during the
race from who has come in and who has not.

A car that stops on the same lap as the own one stays about as far away as it was. One that drives on is where
the own car comes back if it is one stop behind now. Both are told here, each with its chance.

Where nobody has measured what the way through the pits costs, the stops of the others show it during the race.
"""
from collections import defaultdict
import copy
from math import erf, exp, floor, isfinite, log, sqrt
from statistics import median

import numpy as np

from engineer.strategy.pitlane import back_at, gate_of, lap_of
from engineer.strategy.rejoin import CLEAR, next_at, passing, through
from engineer.strategy.traffic import DRIVING, PIT, STANDING, UNSEEN

SHARE = (.97, .67, .21, .10, .07, .06, .05, .04, .03)  # of the cars still out: so many laps before the last possible one
REST = .02                                # of the cars that need no stop: damage, penalties
FURTHER = (.3, .5, .2)                    # chance that the field gets none, one or two laps further than the own use says
SPREAD = (-2.5, -1.4, 0., 1.8, 7.1)       # seconds a stop took against the median one, a fifth of the stops each
GATE = .9824                              # share of the lap at which pit road begins at Monza, where SPREAD was measured
SLOWER, GIVE = 1.5, 1.                    # seconds the others take longer in the pits than the own car, give or take
WAY, WORK = 1.5, 4.                       # and by which one of them differs from the rest: on the way through, and standing
SOME = 3                                  # stops it takes to tell a usual service from repairs
STILL = .0002                             # a car that moves less than this many laps between two states stands
BLINK = 15.                               # seconds out of sight over which a car is taken to have driven on
GONE = 120.                               # and after which it has left the race, if nobody else is hidden, or is parked
MEMORY = 300.                             # seconds for which a car that came back on the road shows that not all are sent
OWN_ERROR, ERROR = .7, .006               # seconds: of the own return, and of another car per second ahead


def complete(traffic):
    """The same cars, with the sectors a car has no clean time for yet filled by the usual one of its class."""
    t = copy.copy(traffic)
    t.sectors = traffic.sectors.copy()
    for cls in set(traffic.classes.tolist()):
        cars = traffic.classes == cls
        times = t.sectors[cars]
        for sector in np.flatnonzero(np.isnan(times).any(axis=0) & np.isfinite(times).any(axis=0)):
            times[np.isnan(times[:, sector]), sector] = np.nanmedian(times[:, sector])
        t.sectors[cars] = times
    return t


def rate(lap, stopped, reach, laps):
    """The chance that a car still out comes in at the end of this lap. It stopped last at the end of lap
    `stopped`, 0 is the start, can drive `reach` laps on a tank, and its race has `laps`."""
    last = stopped + reach
    return REST if last >= laps else SHARE[min(max(last - lap, 0), len(SHARE) - 1)]


def learned(seen, doubt, each):
    """What to add to an expectation that may be wrong by `doubt` seconds after the others have shown by how much they
    were off it, one of them by `each` seconds from the rest; and by how many seconds it may be wrong then."""
    if not doubt or not seen:
        return 0., doubt
    trust = doubt**2 / (doubt**2 + GIVE**2 + each**2 / len(seen))
    return median(seen) * trust, doubt * sqrt(1 - trust)


def plain(off, doubt):
    """The seconds by which stops were off the expectation, without those for new tyres and repairs, which take much longer."""
    return [seconds for seconds in off if abs(seconds) < 10 + doubt]


def near(delta, error):
    """The chance that a car expected so many seconds away is closer than CLEAR."""
    return .5 * (erf((CLEAR - delta) / error / sqrt(2)) - erf((-CLEAR - delta) / error / sqrt(2)))


def arrivals(traffic, car, share, until):
    """When a car drives past this share of a lap if it does not stop, in seconds from now: the last time and
    those to come, one of them after `until`. None as long as it has no clean time for every sector."""
    lap = float(traffic.sectors[car].sum())
    if not (lap > 0 and isfinite(traffic.progress[car])):
        return None
    place, late = next_at(traffic, car, share), float(traffic.age[car])
    first = through(traffic.sectors[car], float(traffic.progress[car]), place) - late
    before = passing(traffic, car, place - 1)
    times = [first - lap if before is None else before, first]
    while times[-1] <= until:
        times.append(times[-1] + lap)
    return times


def paces(traffic):
    """Seconds a lap for every car on the way with a time for each sector."""
    found = {car: float(traffic.sectors[car].sum()) for car in range(len(traffic.state)) if isfinite(traffic.progress[car])}
    return {car: lap for car, lap in found.items() if lap > 0}


def finish(traffic, clock, pause=0., limit=None, usual=None):
    """The lap with which the race ends, for every car whose pace is known. The first car ends it with the lap
    it is on when the clock runs out, `pause` seconds of it spent on a stop, or with the last of the `limit` laps
    left to it. `usual` are seconds a lap where they are better known than from the last one. Empty without a
    running clock and a limit."""
    pace = {car: (usual or {}).get(car, lap) for car, lap in paces(traffic).items()}
    cars = [car for car in pace if traffic.state[car] != UNSEEN]
    if clock is None and limit is None or not cars:
        return {}
    first = max(cars, key=lambda car: traffic.progress[car])
    at = float(traffic.progress[first])
    laps = [floor(at) + limit] if limit is not None else []
    if clock is not None:
        laps.append(floor(at + max(0., clock - pause) / pace[first]) + 1)
    end = (min(laps) - at) * pace[first]
    # Whoever passes the first car before the end is the first then: nobody drives more laps than that.
    return {car: min(floor(float(traffic.progress[car]) + end / lap - .001) + 1, min(laps)) for car, lap in pace.items()}


class Passages:
    """When the cars were at certain shares of the lap, taken from one state to the next. Traffic forgets that with
    every lost tick, and in a race some are lost."""

    def __init__(self, shares):
        self.shares = shares
        self.before = None              # the time and the progress of all cars in the last state
        self.times = defaultdict(dict)  # (car, share): {lap: seconds}, for the last three laps

    def feed(self, traffic):
        t = traffic
        place = np.where(t.state != UNSEEN, t.progress, np.nan)
        if self.before is not None and 0 < t.now - self.before[0] <= 2:
            then, old = self.before
            for car in np.flatnonzero((place > old) & (place - old < .05)):
                for share in self.shares:
                    lap = floor(place[car] - share)
                    if lap > floor(old[car] - share):
                        times = self.times[int(car), share]
                        times[lap] = float(then + (lap + share - old[car]) / (place[car] - old[car]) * (t.now - then))
                        if len(times) > 3:
                            del times[min(times)]
        self.before = t.now, place

    def after(self, car, gate, lap, share):
        """When a car was at the share of the lap behind the pits for the first time after this lap, None if nobody saw it."""
        return self.times[car, share].get(round(back_at(gate, lap, share) - share))

    def prior(self, car, gate, lap, share):
        """The same for the last time before it came to the pits on this lap."""
        return self.times[car, share].get(round(gate_of(gate, lap) - (gate - share) % 1 - share))


class Stops:
    """What is known about the stops of the others. Fed with every state of the race that is looked at, twice a second."""

    def __init__(self, enter, shares, gate=GATE, doubt=(0., 0.)):
        self.away = {}       # car: when it was last in sight ...
        self.drove = {}      # ... when it was last driving ...
        self.lost = {}       # ... and when it was last out of sight
        self.returned = None  # when a car last came back on the road that had been out of sight for longer
        self.begun = self.fed = None  # the time of the first state and of the last one
        self.base(enter, shares, gate, doubt)

    def base(self, enter, shares, gate, doubt):
        """What a stop costs is measured from the share `enter` before the `gate`, where pit road begins, to the first of
        the `shares` behind it. `doubt` are the seconds by which the cost of the way through and the time the car stands
        may be wrong."""
        self.enter, self.share, self.gate, self.doubt = enter, shares[0], gate, doubt
        self.passages = Passages((enter, *shares))
        self.costs = {}      # (car, lap of the stop): seconds it cost there against driving on ...
        self.stood = defaultdict(float)  # ... and how many of them it stood
        self.whole = set()   # the stops that were in sight all the time

    def feed(self, traffic, visits):
        """`visits` are the entries of every car as (lap, tick)."""
        t = traffic
        if self.passages.before is not None and 0 < t.now - self.passages.before[0] <= 2:
            then, old = self.passages.before
            for car in np.flatnonzero((t.state == PIT) & (np.abs(t.progress - old) < STILL)).tolist():
                self.stood[car, lap_of(self.gate, float(t.progress[car]))] += t.now - then
        self.passages.feed(t)
        self.begun = t.now if self.begun is None else self.begun
        watched, self.fed = self.fed is not None and t.now - self.fed < BLINK, t.now
        for car in range(len(t.state)):
            if t.state[car] == UNSEEN:
                self.lost[car] = t.now
                continue
            if (watched and t.state[car] == DRIVING and t.now - self.away.get(car, t.now) > BLINK
                    and .1 < t.progress[car] % 1 < .95):
                self.returned = t.now
            self.away[car] = t.now
            if t.state[car] == DRIVING:
                self.drove[car] = t.now
        for car, entries in visits.items():
            lap = entries[-1][0]
            out = self.passages.after(car, self.gate, lap, self.share)
            if out is None or (car, lap) in self.costs or car == t.own:
                continue
            into, usual = self.passages.prior(car, self.gate, lap, self.enter), self.usual(t, car, lap)
            if None not in (into, usual):
                self.costs[car, lap] = out - into - usual
                if self.lost.get(car, 0) < into:
                    self.whole.add((car, lap))

    def usual(self, traffic, car, lap):
        """Seconds a car takes past the pits: the faster of its last two laps, or else by its clean sectors, which are too
        coarse where it brakes."""
        ways = [(self.passages.prior(car, self.gate, n, self.enter), self.passages.after(car, self.gate, n, self.share)) for n in (lap - 1, lap - 2)]
        start = gate_of(self.gate, lap) - (self.gate - self.enter) % 1
        return min((out - into for into, out in ways if None not in (into, out)),
                   default=through(traffic.sectors[car], start, back_at(self.gate, lap, self.share)))

    def hidden(self, traffic, blind):
        """The cars in the race of which nobody can tell where they are. One with a place that was never in sight
        is among them for good."""
        t = traffic
        partly = self.returned is not None and t.now - self.returned < MEMORY
        found = blind.ranked - blind.last.keys()
        for car, (stamp, _, _, road) in blind.last.items():
            age = t.now - stamp
            if t.state[car] == UNSEEN and (partly and age > BLINK or road and BLINK < age <= GONE or partly and not road):
                found.add(car)
        return found - {t.own}

    def gone(self, traffic, blind):
        """The cars that have left the race."""
        t = traffic
        return {car for car, (stamp, _, _, road) in blind.last.items() if t.state[car] == UNSEEN
                and not (road and t.now - stamp <= BLINK)} - self.hidden(t, blind) - {t.own}

    def further(self, events, own, reach, laps):
        """The chance for each entry of FURTHER after what the others have done at pit entry so far."""
        found, last = [log(share) for share in FURTHER], {}
        for event in events:
            car = event['car']
            if car != own and car in laps:
                for k in range(len(found)):
                    chance = rate(event['lap'], last.get(car, 0), reach + k, laps[car])
                    found[k] += log(chance if event['entry'] else 1 - chance)
            if event['entry']:
                last[car] = event['lap']
        top = max(found)
        weights = [exp(value - top) for value in found]
        return [weight / sum(weights) for weight in weights]

    def shift(self, expected):
        """How much more than expected a stop costs the others, from those seen in this race. Three seen ones weigh
        as much as the expectation."""
        seen = plain([cost - expected for cost in self.costs.values()], sum(self.doubt))
        return median(seen) * len(seen) / (len(seen) + 3) if seen else 0.

    def lean(self, way, expected):
        """The seconds to add to the loss of the own car, and by how many it may still be wrong. `way` is what driving
        through costs it, `expected` what a stop costs the others. Those that were in sight all the time show the way and
        the service one by one, the rest only both together."""
        road, crew = self.doubt
        more = plain([self.costs[key] - self.stood[key] - way - SLOWER for key in self.whole], road)
        if not more:
            both = sqrt(road**2 + crew**2)
            seen = plain([cost - expected for cost in self.costs.values()], both)
            return learned(seen if len(seen) >= SOME else [], both, WORK)
        longer = plain([self.stood[key] - (expected - way - SLOWER) for key in self.whole], crew)
        (add, road), (stand, crew) = learned(more, road, WAY), learned(longer if len(longer) >= SOME else [], crew, WORK)
        return add + stand, sqrt(road**2 + crew**2)

    def outlook(self, traffic, blind, visits, events, points, reach, laps, expected, doubt=0.):
        """How likely nobody is within CLEAR seconds of the own car at any of the points.

        A point is (share of the lap, seconds until the own car is there after its stop). `reach` are the laps the
        own car can drive on a full tank, `laps` the lap with which the race ends for every car, `expected` is what a
        stop costs the others up to each point, `doubt` how many seconds the own one may be off. That counts against
        those who drive on: a car that stops too loses the same. Returned are the chance, every car that may be near as
        (chance, car, whether it comes in too, seconds: behind above 0), the cars nobody can tell anything about,
        and those that still have to stop.
        """
        t, whole, gate = traffic, floor(reach), self.gate
        out, hidden = self.gone(t, blind), self.hidden(t, blind)
        rivals = {car: lap for car, lap in laps.items() if t.classes[car] == t.classes[t.own]}
        weights = self.further(events, t.own, whole, rivals)
        shift = self.shift(expected[0])
        free, close, due = 1., [], set()
        for car in sorted((set(blind.last) | {car for car in range(len(t.state)) if t.state[car] != UNSEEN}) - out - hidden - {t.own}):
            still = t.now - self.drove.get(car, self.begun) if t.state[car] in (PIT, STANDING) else 0.
            if t.classes[car] < 0 or still > GONE:
                continue
            until = max(moment for _, moment in points) + CLEAR
            gates = arrivals(t, car, gate, until)
            if gates is None or car not in laps:
                hidden.add(car)
                continue
            entries = visits.get(car) or []
            stopped = entries[-1][0] if entries else 0
            inside = still if t.state[car] == PIT else None
            if inside is None and car in rivals and sum(w for k, w in enumerate(weights) if stopped + whole + k < laps[car]) > .5:
                due.add(car)
            best = (0., car, False, None)
            for (share, moment), usual in zip(points, expected):
                error = sqrt(OWN_ERROR**2 + (.3 + ERROR * moment)**2)
                times = arrivals(t, car, share, until)
                costs = [usual + shift + extra for extra in SPREAD]

                def closest(when):
                    return min((at - moment for at in when), key=abs)
                branches = []
                if inside is not None:
                    # It is at the gate again after what is left of its stop: never earlier than now.
                    rest = through(t.sectors[car], gate, gate + (share - gate) % 1) - inside
                    lap = float(t.sectors[car].sum())
                    branches = [(.2, True, closest([max(rest + cost, 1.) + n * lap for n in range(3)])) for cost in costs]
                else:
                    left, lap = 1., lap_of(gate, next_at(t, car, gate))
                    for number, entry in enumerate(at for at in gates[1:] if at < moment + CLEAR):
                        # When a car of another class has to come in nobody knows: on any lap alike.
                        chance = (sum(w * rate(lap + number, stopped, whole + k, laps[car]) for k, w in enumerate(weights))
                                  if car in rivals else 1 / max(whole, 2))
                        for cost in costs:
                            branches.append((left * chance / len(costs), True, closest([at + cost if at > entry else at for at in times])))
                        left *= 1 - chance
                    branches.append((left, False, closest(times)))
                wide = sqrt(error**2 + doubt**2)
                total = sum(w * near(delta, error if stops else wide) for w, stops, delta in branches)
                if total > best[0]:
                    top = max(branches, key=lambda b: b[0] * near(b[2], error if b[1] else wide))
                    best = (total, car, top[1], top[2])
            free *= 1 - best[0]
            if best[0] > .05:
                close.append(best)
        return dict(chance=free, close=sorted(close, reverse=True), hidden=sorted(hidden), due=sorted(due), weights=weights)
