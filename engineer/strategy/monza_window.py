"""Who comes in and who drives on. All IDs are CarIdx, all time units seconds."""
from collections import defaultdict, deque
from statistics import median
from types import SimpleNamespace
import math

import numpy as np

from engineer.strategy.pitlane import gate_of, lap_of
from engineer.strategy.rejoin import through

MONZA = SimpleNamespace(enter=.9824, length=5750.8, missing=())
ISSUE = .2324           # laps before pit road at which the forecast is made
BEGIN, END = 25., 44.   # metres before and behind its beginning that have to be seen to say that a car drove on


class Entries:
    """One forecast per opponent lap, labelled only after observing the gate, which is where pit road begins."""

    def __init__(self, lane=MONZA):
        self.lane = lane
        self.previous = None
        self.key = None
        self.clear = set()
        self.pending = {}
        self.visits = defaultdict(list)
        self.outcomes = []
        self.prior = deque(maxlen=2000)
        self.published = set()
        self.decided = set()
        self.events = []
        self.tick = None
        self.estimates = {}
        self.unsure = {}  # car: where and when it came in, as long as it is only assumed where pit road begins

    def rates(self, car, cls, lap):
        # Shrink the recent field rate toward all earlier decisions of this
        # class. No prior event, clock, race length or competitor fuel assumed.
        key = (car,cls,lap)
        if key in self.estimates:
            return dict(self.estimates[key])
        stopped = bool(self.visits.get(car))
        all_count = hits = recent = recent_hits = 0
        for group, number, was_in, outcome in self.prior:
            if group != cls:
                continue
            all_count += 1
            hits += outcome
            if lap-2 <= number <= lap and was_in == stopped:
                recent += 1
                recent_hits += outcome
        base = (hits+1)/(all_count+10)
        self.estimates[key] = dict(base=base, recent=(recent_hits+5*base)/(recent+5),
                                   support=recent, prior_stop=stopped)
        return dict(self.estimates[key])

    def zone(self):
        """The shares of the lap between which it shows whether a car comes in."""
        lane = self.lane
        return (lane.enter-BEGIN/lane.length) % 1, (lane.enter+END/lane.length) % 1

    def close(self):
        for rec in self.pending.values():
            self.outcomes.append(dict(rec, label=None, resolved=None))
        self.pending.clear()

    def feed(self, row, progress=None):
        """`progress` are the laps of all cars where they are known better than from the counter, which can be a lap off
        right at the line."""
        tick = int(row['SessionTick'])
        own = int(row['PlayerCarIdx'])
        x = np.asarray(row['CarIdxLapDistPct'])
        key = (int(row['SessionNum']), own, len(x))
        if self.key != key or tick < self.tick:
            self.close()
            self.previous = None
            self.prior.clear()
            self.estimates.clear()
            self.visits.clear()
            self.clear.clear()
            self.decided.clear()
            self.published.clear()
            self.unsure.clear()
            self.tick = None
            self.key = key
        if self.tick == tick:
            return []
        consecutive = self.tick is not None and tick == self.tick+1
        self.tick = tick
        if int(row['SessionState']) != 4:
            self.close()
            self.previous = None
            self.clear.clear()
            return []
        pit = np.asarray(row['CarIdxOnPitRoad'],dtype=bool)
        n = np.asarray(row['CarIdxLapCompleted'])
        cls = np.asarray(row['CarIdxClass'])
        surface = np.asarray(row['CarIdxTrackSurface'])
        gate, length = self.lane.enter, self.lane.length
        place = np.array(n+x if progress is None else progress, dtype=float)
        visible = (x > -.5) & (x <= 1) & (n >= 0) & (cls >= 0) & (surface >= 0) & np.isfinite(place)
        if 0 <= own < len(x):
            visible[own] = False
        previous = self.previous
        self.previous = place, pit.copy(), visible
        if previous is None or not consecutive:
            self.clear.clear()
            return []
        before, inside, seen = previous
        with np.errstate(invalid='ignore'):
            continuous = visible & seen & (place >= before) & (place-before < .01)
            # Laps to the gate it is nearest to, negative before it.
            old, at = ((p-gate+.5) % 1-.5 for p in (before, place))
        road = continuous & ~inside & ~pit & (surface == 3)
        begin, end = -BEGIN/length, END/length
        self.clear = {i for i in self.clear if road[i]}
        self.clear.update(np.flatnonzero(road & (old < begin) & (at >= begin)).tolist())
        emitted = []
        # Issue before resolving any other car on this tick.
        for car in np.flatnonzero(road & (old < -ISSUE) & (at >= -ISSUE)).tolist():
            lap = lap_of(gate,place[car])
            index = car, lap
            if index in self.published:
                continue
            self.published.add(index)
            rec = dict(session=key[0], tick=tick, car=car, lap=lap,
                       **self.rates(car,int(cls[car]),lap))
            self.pending[index] = rec
            emitted.append(dict(rec, kind='forecast'))
        came = continuous & ~inside & pit
        entry = came & (at >= begin) & (at <= end)
        known = 'enter' not in self.lane.missing
        passed = road & (old < end) & (at >= end) & known
        found = [(car,float(place[car]),tick,bool(entry[car])) for car in np.flatnonzero(entry | passed).tolist()
                 if entry[car] or car in self.clear]
        if not known:
            self.unsure.update({car:(float(place[car]),tick) for car in np.flatnonzero(came).tolist()})
        elif self.unsure:  # by now a car has shown where pit road begins
            found = [(car,at,then,True) for car,(at,then) in self.unsure.items()
                     if begin <= (at-gate+.5) % 1-.5 <= end] + found
            self.unsure.clear()
        for car,at,then,positive in found:
            lap = lap_of(gate,at)
            index = car, lap
            if index in self.decided:
                continue
            self.decided.add(index)
            self.clear.discard(car)
            self.estimates.clear()
            self.prior.append((int(cls[car]),lap,bool(self.visits.get(car)),positive))
            if positive:
                self.visits[car].append((lap,then))
            event = dict(session=key[0], car=car, lap=lap, tick=then, entry=positive)
            self.events.append(event)
            emitted.append(dict(event,kind='gate'))
            if index in self.pending:
                self.outcomes.append(dict(self.pending.pop(index),label=positive,resolved=tick))
        return emitted


def watch(rows, entries, write):
    for row in rows:
        for record in entries.feed(row):
            write(record)
        yield row
    entries.close()


def window(traffic, blind, entries, option, entry, service_spread=6., pace_spread=.03):
    """Compare through-driving and one equal-service stop on a common clock.

    A road passage is possible on ANY lap, including a lapped car. Conditional
    bounds do not certify an empty track or modify the original clearance.
    """
    if not option:
        return None
    own = traffic.own
    profile = traffic.sectors[own]
    lap = float(profile.sum())
    if not 0 < lap < math.inf or not np.all(profile > 0):
        return None
    share = option['place'] % 1
    horizon = option['seconds']
    margin = option['clear']
    begin, end = entries.zone()
    unknown = {int(i) for i in option['unknown']} | blind.ranked | set(blind.last)
    unknown.discard(own)
    if not 0 <= pace_spread < 1 or not 0 <= service_spread < math.inf or not 0 <= horizon < math.inf:
        raise ValueError('invalid scenario limits')
    choices = []
    remaining = {}
    outside = []
    for car in sorted(unknown):
        if car not in blind.last:
            remaining[car] = 'never_seen'
            continue
        stamp, at, group, road = blind.last[car]
        age = traffic.now-stamp
        confirmed = entries.visits.get(car)
        pit_age = (traffic.tick-confirmed[-1][1])/traffic.hz if confirmed else None
        in_lane = (not road and pit_age is not None and 0 <= pit_age <= 60 and
                   stamp >= confirmed[-1][1]/traffic.hz and math.isfinite(at)
                   and (at-begin)%1 < (share-begin)%1)
        if (not road and not in_lane) or not math.isfinite(at) or age > 30 or group != traffic.classes[own]:
            remaining[car] = ('different_class' if group != traffic.classes[own] else
                              'stale' if age > 30 else 'not_driving')
            continue
        # Exclude an observed in-lap, out-lap and first full warm-up lap.
        times = [s for number,s in blind.times.get(car,{}).items()
                 if .94*lap <= s <= 1.06*lap and not any(
                     0 <= number-pit_lap <= 2 for pit_lap,_ in (confirmed or ()))][-3:]
        pace = median(times) if len(times)>=2 else lap
        if in_lane:
            age = pit_age
            at = gate_of(entries.lane.enter,confirmed[-1][0])
        first = at + (share-at)%1
        gate = at if in_lane or (at-entry)%1 <= (end-entry)%1 else at + (entry-at)%1
        duration = through(profile,at,first)*pace/lap
        best = {}
        # Smallest conflict distance per branch, including neighbouring laps.
        extra = 0
        while duration*(1-pace_spread) <= age+horizon+margin+lap:
            for stop in (False,True):
                if in_lane and not stop:
                    continue
                if stop and first+extra < gate:
                    continue
                delta = duration-age-horizon+(option['loss'] if stop else 0.)
                spread = duration*pace_spread+(service_spread if stop else 0.)
                edge = abs(delta)-spread
                if stop not in best or edge < best[stop]['edge_s']:
                    best[stop] = dict(delta_s=delta,edge_s=edge,half_s=spread,
                                      target=int(first+extra), conflict=edge<=margin)
            extra += 1
            duration += pace
        if not any(v['conflict'] for v in best.values()):
            outside.append(car)
        estimate = entries.rates(car,group,int(at)+1)
        choices.append(dict(car=car,entry_rate=estimate['recent'],support=estimate['support'],age_s=age,pace_s=pace,personal=len(times)>=2,
                            prior_entries=len(entries.visits.get(car,[])),in_lane=in_lane,
                            stay=best.get(False),stop=best.get(True)))
    return dict(choices=choices,unresolved=remaining,outside=outside,shortlist=shortlist(choices),
                risk=[c['car'] for c in choices if c['car'] not in outside],
                horizon_s=horizon,place=option['place'], clearance=None)


def shortlist(choices):
    """Attention order only, never a probability or permission to merge."""
    def proximity(branch):
        if not branch:
            return 0.
        return 1/(1+(branch['delta_s']/2)**2)
    ranks = []
    for c in choices:
        stay = proximity(c['stay'])
        stop = proximity(c['stop'])
        weight = 1. if c['in_lane'] else c['entry_rate']
        ranks.append((c['car'],stop if c['in_lane'] else stay,max(stay,stop),
                      (1-weight)*stay + weight*stop))
    return {key:[v[0] for v in sorted(ranks,key=lambda x:-x[j])[:3]]
            for j,key in enumerate(('stay','either','weighted'),1)}


def project(traffic, blind, entries, plans, entry):
    """Same decision time and opponent history for every stop alternative."""
    return {point:[window(traffic,blind,entries,variants[1],entry) for variants in branches]
            for point,branches in plans.items()}
