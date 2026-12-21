"""On-road neighbours, independent of rank. Only observed passages are timed."""
from bisect import bisect_left
from collections import defaultdict
from statistics import median
import json
from math import isfinite

import numpy as np

from engineer.replay.race import RACING, CHECKERED
from engineer.strategy.rejoin import through
from engineer.strategy.road_pace import Pace
from engineer.strategy.traffic import DRIVING, UNSEEN, STATES


class Trail:
    """Monotone, continuously observed piece of track, indexed by tick."""

    def __init__(self, hz):
        self.hz = hz
        self.x = []
        self.moved = None

    def add(self, tick, share):
        if self.x:
            delta = (share - self.x[-1] + .5) % 1 - .5
            if not 0 <= delta < .04:
                self.x.clear()
        if not self.x:
            self.moved = tick
            value = share
        else:
            if delta > 0:
                self.moved = tick
            value = self.x[-1] + delta
        self.x.append(value)
        if len(self.x) > self.hz * 65:
            del self.x[:self.hz * 5]

    def seconds(self, distance):
        target = self.x[-1] - distance
        k = bisect_left(self.x, target)
        if not 0 < k < len(self.x):
            return None
        fraction = (target - self.x[k-1]) / (self.x[k] - self.x[k-1])
        seconds = (len(self.x) - k - fraction) / self.hz
        return seconds if 0 <= seconds <= 60 else None


class Relative:
    """Feed every tick. Car identities are SDK indices, never race numbers."""

    def __init__(self, hz=60):
        self.hz = hz
        self.tick = self.key = None
        self.trails = {}
        self.seen = {}
        self.last_close = None
        self.lost = 0

    def feed(self, row):
        tick = int(row['SessionTick'])
        own = int(row['PlayerCarIdx'])
        raw = row['CarIdxLapDistPct']
        phase = int(row['SessionState'])
        key = (int(row['SessionNum']), RACING if phase == 5 else phase, own, len(raw))
        if self.key != key or tick < self.tick:
            self.key = key
            self.tick = None
            self.seen.clear()
            self.lost = 0
            self.pace = Pace(self.hz)
            self.previous = None
            self.finished = False
        if tick == self.tick:
            return False
        if self.tick is None or tick != self.tick + 1:
            if self.tick is not None:
                self.lost += tick - self.tick - 1
            self.trails.clear()
            self.last_close = None
        self.tick = tick
        current = float(raw[own]) if 0 <= own < len(raw) else -1.
        if (phase == 5 and int(row.get('SessionFlags', 0)) & CHECKERED and
                self.previous is not None and .9 < self.previous <= 1 and -.001 <= current < .1):
            self.finished = True
        self.previous = current
        self.road = {}
        self.beside = {}  # neither on the track nor in the pits
        self.states = {}
        for i, cls in enumerate(row['CarIdxClass']):
            if cls < 0:
                continue
            share = float(raw[i])
            if not isfinite(share) or not -.001 <= share <= 1 or row['CarIdxTrackSurface'][i] < 0:
                continue
            self.seen[i] = tick
            if row['CarIdxOnPitRoad'][i] or row['CarIdxTrackSurface'][i] == 1:
                self.states[i] = 'pit'
            elif row['CarIdxTrackSurface'][i] != 3:
                self.states[i] = 'off_track'
                self.beside[i] = share % 1
            else:
                self.road[i] = share % 1
                if i not in self.trails:
                    self.trails[i] = Trail(self.hz)
                trail = self.trails[i]
                trail.add(tick, self.road[i])
                self.states[i] = 'stationary' if tick - trail.moved >= 2*self.hz else 'road'
        for car in self.trails.keys() - self.road.keys():
            del self.trails[car]
        if self.last_close and (own not in self.road or self.last_close[0] not in self.road):
            self.last_close = None
        return True

    def nearer(self, own, side, ahead):
        """The nearest car beside the track, if no neighbour on it is as near."""
        found = []
        for car, share in self.beside.items():
            delta = (share - self.road[own] + .5) % 1 - .5
            if (delta >= 0) == ahead:
                found.append((abs(delta), car))
        if found and (not side or min(found)[0] < side[0]['distance']):
            return min(found)[1]

    def snapshot(self):
        session, state, own, _ = self.key
        ages = {str(i): (self.tick - last)/self.hz for i, last in self.seen.items()
                if i != own and last < self.tick}
        ahead, behind = [], []
        if self.states.get(own) == 'road':
            for car, share in self.road.items():
                if car == own:
                    continue
                delta = (share - self.road[own] + .5) % 1 - .5
                leader = car if delta >= 0 else own
                seconds = None
                if self.states[car] == 'road':
                    seconds = self.trails[leader].seconds(abs(delta))
                side = ahead if delta >= 0 else behind
                side.append(dict(car=car, distance=abs(delta), seconds=seconds,
                                 state=self.states[car]))
        for side in (ahead, behind):
            side.sort(key=lambda c: c['distance'])
        beside = {'ahead': None, 'behind': None}
        if self.states.get(own) == 'road':
            beside = {name: self.nearer(own, side, ahead=name == 'ahead')
                      for name, side in (('ahead', ahead), ('behind', behind))}
        front = ahead[0] if ahead else None
        gap = front['seconds'] if front else None
        # The nearest untimed car must never be skipped for a more distant one.
        traffic = 'unknown'
        if gap is not None:
            traffic = 'close' if gap < 1 else 'separated_visible'
        if traffic == 'close':
            if (self.last_close is None or self.last_close[0] != front['car']
                    or self.tick - self.last_close[2] > self.hz):
                self.last_close = (front['car'], self.tick, self.tick)
            self.last_close = (front['car'], self.last_close[1], self.tick)
        else:
            self.last_close = None
        return dict(session=session, tick=self.tick, own=own, state=self.states.get(own, 'missing'),
                    ahead=ahead, behind=behind, missing_age_s=ages, lost_ticks=self.lost,
                    excluded={str(i): s for i, s in self.states.items() if s in ('pit', 'off_track')},
                    beside=beside, traffic=traffic, close_s=(self.tick-self.last_close[1])/self.hz if self.last_close else 0.)


def record_relative(rows, stream, hz=60, extra_ticks=(), observe=None, delay=None):
    """Pass through the original stream, logging two snapshots per second."""
    relative = Relative(hz)
    for row in rows:
        if relative.feed(row) and relative.key[1] == RACING:
            lap = relative.pace.update(row)
            if lap is not None:
                stream.write(json.dumps(dict(session=relative.key[0], tick=relative.tick, pace=lap),
                                        allow_nan=False) + '\n')
            if relative.finished:
                yield row
                continue
            if relative.tick % max(1, hz//2) == 0 or relative.tick in extra_ticks:
                result = relative.snapshot()
                if relative.tick % max(1, hz//2) == 0:
                    relative.pace.observe(result)
                if delay is not None:
                    result['delay_s'] = delay()
                stream.write(json.dumps(result, allow_nan=False, separators=(',', ':')) + '\n')
                if observe is not None:
                    observe(row, result)
        yield row


class BlindTraffic:
    """Conditional sensitivity only. No imputed position is a real observation."""

    def __init__(self):
        self.last = {}
        self.times = defaultdict(dict)
        self.ranked = set()

    def update(self, traffic, row):
        if 'CarIdxPosition' in row:
            self.ranked.update(np.flatnonzero((np.asarray(row['CarIdxPosition']) > 0)
                                               & (traffic.classes >= 0)).tolist())
        for i in np.flatnonzero(traffic.state != UNSEEN):
            road = (traffic.state[i] == DRIVING and row['CarIdxTrackSurface'][i] == 3
                    and row['CarIdxLapCompleted'][i] >= 0)
            if road and 'CarIdxLastLapTime' in row and int(row['SessionTick']) % max(1,traffic.hz//2) == 0:
                lap = int(row['CarIdxLapCompleted'][i])
                duration = float(row['CarIdxLastLapTime'][i])
                if lap >= 2 and .05 < traffic.progress[i] % 1 < .95 and 0 < duration < np.inf:
                    history = self.times[int(i)]
                    history[lap] = duration
                    if len(history) > 5:
                        del history[min(history)]
            self.last[int(i)] = (traffic.now, float(traffic.progress[i]), int(traffic.classes[i]), road)

    def guard(self, traffic, result):
        if result is None:
            return None
        own = traffic.own
        missing = dict(result['unknown'])
        for car in self.ranked - self.last.keys() - {own}:
            missing.setdefault(car, STATES[UNSEEN])
        candidates = []
        profile = traffic.sectors[own]
        lap = float(profile.sum())
        for car, (stamp, at, cls, road) in self.last.items():
            if car == own or traffic.state[car] != UNSEEN:
                continue
            missing.setdefault(car, STATES[UNSEEN])
            age = traffic.now - stamp
            if (not road or age > 30 or cls != traffic.classes[own]
                    or not 0 < lap < np.inf or not np.isfinite(at)):
                continue
            # At own sector pace, which passage would be nearest our return?
            eta = through(profile, at, at + (result['place'] - at) % 1)
            extra = max(0, round((result['seconds'] + age - eta)/lap))
            target = at + (result['place'] - at) % 1 + extra
            distance_time = eta + extra*lap
            delta = distance_time - age - result['seconds']
            # +/-3% is a stress case for pace, not a probability interval.
            spread = .03 * distance_time
            # Compare a pace correction separately. Discard gross outliers and
            # require two usable SDK lap times. Never turn this into clearance.
            recent = [v for v in self.times.get(car, {}).values() if .94*lap <= v <= 1.06*lap][-3:]
            adjusted = None
            if len(recent) >= 2:
                adjusted = distance_time * median(recent)/lap - age - result['seconds']
            candidates.append(dict(car=car, age_s=age, target_lap=int(target), delta_s=delta, stress_s=spread,
                                   pace_delta_s=adjusted, pace_laps=len(recent),
                                   possible_conflict=abs(delta) <= result['clear'] + spread,
                                   pace_conflict=adjusted is not None and abs(adjusted) <= result['clear'] + spread))
        return guard_rejoin(dict(result, unknown=missing,
                                 blind=sorted(candidates, key=lambda x: abs(x['delta_s']))))


def guard_rejoin(result):
    """Keep the geometry for auditing, withhold clearance for incomplete coverage."""
    if result is None:
        return None
    blocked = bool(result['unknown'])
    return dict(result, raw_free=result['free'], free=None if blocked else result['free'],
                coverage='incomplete' if blocked else 'observed')
