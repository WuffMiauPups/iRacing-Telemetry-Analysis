"""Streaming sector histories and frozen forecasts. No GUI or archive dependencies."""
import copy
from collections import defaultdict, deque
from statistics import median

import numpy as np

from engineer.strategy.traffic import Traffic, DRIVING, PIT, UNSEEN, SECTORS, JUMP
from engineer.strategy.rejoin import comeback, next_at
from engineer.strategy.relative import BlindTraffic
from engineer.strategy.pitloss import YELLOW
from engineer.replay.race import RACING

METHODS = ('last', 'median', 'weighted', 'phase', 'hybrid')
HORIZONS = (10, 30, 60)
VERSION = 'LS-01.2'


def weighted(values):
    recent = list(values)[-3:]
    return sum(i * v for i, v in enumerate(recent, 1)) / sum(range(1, len(recent) + 1))


class Profile:
    """Track a single car. Commit only complete warm laps to stable history."""

    def __init__(self):
        self.history = defaultdict(lambda: deque(maxlen=5))
        self.buffer = {}
        self.phase = 'start'
        self.stint = 0
        self.streak = 0
        self.ratio = deque(maxlen=3)
        self.previous = None
        self.gaps = deque(maxlen=32)
        self.line = deque(maxlen=11)
        self.dirty = True
        self.traffic = False

    def cross(self, mark, seconds, clean):
        sector = (mark - 1) % SECTORS
        if clean and seconds > 0:
            past = self.history.get(sector)
            if self.phase == 'stable':
                self.buffer[sector] = seconds
            elif self.phase == 'warm' and past:
                centre = median(past)
                mad = median(abs(v-centre) for v in past)
                self.ratio.append(seconds / centre)
                ok = len(past) >= 3 and mad > 0 and abs(seconds-centre) <= 2*mad
                self.streak = self.streak + 1 if ok else 0
                if self.streak >= 3:
                    self.phase = 'stable'
            else:
                self.streak = 0
        else:
            self.streak = 0
        if mark % SECTORS == 0:
            if self.phase == 'stable':
                for key, value in self.buffer.items():
                    self.history[key].append(value)
            self.buffer.clear()
            if self.phase in ('start', 'out'):
                self.phase = 'warm'
            elif self.phase == 'warm' and not self.history:
                # Bootstrap after the first full lap. No proof of warm tyres.
                self.phase = 'stable'

    def profiles(self):
        matrix = np.full((3, SECTORS), np.nan)
        factor = median(self.ratio) if self.ratio and self.phase in ('warm', 'out') else 1.
        for k, values in self.history.items():
            centre = median(values)
            matrix[:, k] = centre, weighted(values), centre * factor
        return matrix

    def gap(self, tick, hz, value, crossed):
        if value is None:
            self.gaps.clear()
            self.line.clear()
            return None
        laps, seconds = value
        if self.gaps and self.gaps[-1][1] != laps:
            self.gaps.clear()
            self.line.clear()
        if crossed:
            self.line.append(seconds)
        if not self.gaps or tick-self.gaps[-1][0] >= hz:
            self.gaps.append((tick, laps, seconds))
        changes = {}
        for dt in (5, 15, 30):
            old = next((v for t, _, v in reversed(self.gaps) if t <= tick-dt*hz and tick-t <= (dt+1)*hz), None)
            if old is not None:
                changes[str(dt)+'s'] = seconds-old
        for n in (1, 3, 5, 10):
            if crossed and len(self.line) > n:
                changes[str(n)+'L'] = seconds-self.line[-n-1]
        return dict(laps=laps, seconds=seconds, change=changes)


class Field:
    """Feed ticks in observation order. Records contain only detached values."""

    def __init__(self, hz=60, every=5):
        self.hz, self.every = hz, every
        self.session = self.traffic = None
        self.epoch = 0

    def feed(self, row):
        tick, session = int(row['SessionTick']), int(row['SessionNum'])
        size = len(row['CarIdxClass'])
        t = self.traffic
        interrupted = (session == self.session and t is not None and
                       size == len(t.state) and 1 < tick-t.tick <= self.hz//2)
        old = t
        if (session != self.session or t is None or tick < t.tick or
                size != len(t.state) or tick > t.tick+1):
            self.epoch += 1
            self.session = session
            t = self.traffic = Traffic(self.hz)
            if interrupted:
                # Carry only historical measurements across a short tick loss.
                # Never interpolate a passage, gap or label across it.
                for p in self.cars:
                    p.previous = None
                    p.dirty = True
                    p.streak = 0
                    p.gaps.clear()
                    p.line.clear()
            else:
                self.blind = BlindTraffic()
                self.cars = [Profile() for _ in range(size)]
            self.due = tick
            self.last_line = None
        elif tick == t.tick:
            return []
        t.feed(row)
        self.blind.update(t, row)
        if interrupted:
            t.sectors[:] = old.sectors
        racing = int(row['SessionState']) == RACING
        due = racing and tick >= self.due
        if due:
            self.due = tick+self.every*self.hz
        yellow = bool(int(row.get('SessionFlags', 0)) & YELLOW)
        active = np.flatnonzero((t.state != UNSEEN) & np.isfinite(t.progress))
        own = t.own
        own_lap = int(np.floor(t.progress[own])) if own in active and t.state[own] == DRIVING else None
        line = own_lap is not None and self.last_line is not None and own_lap == self.last_line+1
        self.last_line = own_lap
        result = []
        sample = tick % self.hz == 0 or due or line
        # A close car in front is a traffic proxy, not proof of a fight.
        # Compare on-road neighbours even when they are on different laps.
        if sample:
            road = sorted((t.progress[i] % 1, int(i)) for i in active
                          if t.state[i] == DRIVING and row['CarIdxLapCompleted'][i] >= 0)
            for p in self.cars:
                p.traffic = False
            if len(road) > 1:
                for (_, i), (_, j) in zip(road, road[1:]+road[:1]):
                    gap = t.gap(i, j)
                    self.cars[i].traffic = gap is not None and 0 <= gap[1] < 1.
        for idx, p in enumerate(self.cars):
            if t.state[idx] == UNSEEN or not np.isfinite(t.progress[idx]) or row['CarIdxLapCompleted'][idx] < 0:
                if p.previous is not None:
                    p.previous = None
                    p.buffer.clear()
                    p.dirty = True
                    p.streak = 0
                    p.gap(tick, self.hz, None, False)
                continue
            at = float(t.progress[idx])
            mark = int(np.floor(at*SECTORS))
            if t.state[idx] == PIT:
                p.buffer.clear()
                p.phase = 'pit'
                p.ratio.clear()
                p.streak = 0
            elif p.phase == 'pit' and t.state[idx] == DRIVING:
                p.stint += 1
                p.phase = 'out'
            bad = not racing or yellow or p.traffic or t.state[idx] != DRIVING or row['CarIdxTrackSurface'][idx] != 3
            if p.previous is not None:
                prev = int(np.floor(p.previous*SECTORS))
                if abs(at-p.previous) >= JUMP or mark < prev:
                    p.buffer.clear()
                    p.dirty = True
                    p.streak = 0
                    p.gap(tick, self.hz, None, False)
                elif mark > prev:
                    stamps = t.passed[idx]
                    for k in range(prev+1, mark+1):
                        dt = stamps.get(k, 0.)-stamps.get(k-1, float('inf'))
                        p.cross(k, dt, not (bad or p.dirty))
                    p.dirty = False
            p.previous = at
            p.dirty |= bad
            if not sample or idx == own:
                continue
            gap = None
            if own_lap is not None and t.state[idx] == DRIVING:
                gap = t.gap(own, idx)
            change = p.gap(tick, self.hz, gap, line)
            if not due or t.state[idx] != DRIVING:
                continue
            view = copy.copy(t)
            view.sectors = t.sectors.copy()
            profiles = [t.sectors[idx], *p.profiles()]
            # Explicitly compare a fallback, keeping the strict variants separate.
            profiles.append(np.where(np.isfinite(profiles[-1]), profiles[-1], profiles[0]))
            for h in HORIZONS:
                estimates = {}
                for name, profile in zip(METHODS, profiles):
                    view.sectors[idx] = profile
                    estimates[name] = view.ahead(idx, h)
                result.append(dict(version=VERSION, session=session, epoch=self.epoch,
                                   tick=tick, hz=self.hz, car=idx, car_class=int(t.classes[idx]),
                                   stint=p.stint, phase=p.phase, yellow=yellow, start=at,
                                   gap=change, horizon=h, predictions=estimates, traffic=p.traffic,
                                   age=float(t.age[idx]), sectors_known=len(p.history),
                                   inputs_tick=tick, last_lap=None if np.isnan(t.lap[idx]) else float(t.lap[idx])))
        return result

    def options(self, entry, exit_point, loss, uncertainty=0.):
        """Conditional scenarios, next reachable entry and up to two laps later."""
        if not (0 <= entry < 1 and 0 <= exit_point < 1 and entry != exit_point and
                0 <= uncertainty < np.inf and 0 <= loss < np.inf):
            raise ValueError('invalid pit geometry or loss')
        t = self.traffic
        if t is None or not 0 <= t.own < len(t.state) or t.state[t.own] != DRIVING or not np.isfinite(t.progress[t.own]):
            return []
        first = next_at(t, t.own, entry) + (exit_point-entry) % 1
        def variants(place):
            if uncertainty == 0:
                central = self.blind.guard(t, comeback(t, t.own, place, loss))
                return [copy.deepcopy(central), central, copy.deepcopy(central)]
            return [self.blind.guard(t, comeback(t, t.own, place, cost))
                    for cost in (max(0., loss-uncertainty), loss, loss+uncertainty)]
        return [variants(first+n) for n in range(3)]

