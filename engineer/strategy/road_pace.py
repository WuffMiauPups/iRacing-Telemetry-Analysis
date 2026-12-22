"""Online lap timing and traffic-conditioned baselines for the player."""
from collections import defaultdict, deque
from statistics import median

from engineer.strategy.pitloss import YELLOW


def environment(samples):
    timed = [x for x in samples if x is not None]
    if not samples or len(timed) < .8*len(samples):
        return 'unknown'
    close = sum(x < 1 for x in timed)/len(timed)
    return 'traffic' if close >= .6 else 'separated' if close <= .1 else 'mixed'


class Pace:
    """Issue a forecast for the next lap using only information at the line."""

    def __init__(self, hz=60):
        self.hz = hz
        self.last = self.line = None
        self.history = defaultdict(lambda: deque(maxlen=5))
        self.opening = False
        self.issued = {}
        self.samples = []
        self.pit = self.yellow = self.out = self.warm = self.invalid = False

    def observe(self, snapshot):
        front = snapshot['ahead']
        self.samples.append(front[0]['seconds'] if front else None)

    def update(self, row):
        own = int(row['PlayerCarIdx'])
        if not 0 <= own < len(row['CarIdxLapDistPct']):
            self.last = None
            self.invalid = True
            return
        tick = int(row['SessionTick'])
        x = float(row['CarIdxLapDistPct'][own])
        pit = bool(row['CarIdxOnPitRoad'][own])
        yellow = bool(int(row['SessionFlags']) & YELLOW)
        previous, self.last = self.last, (tick,x)
        if previous is not None:
            dt = tick-previous[0]
            prev = previous[1]
            dx = (x-prev+.5)%1-.5
            if dt > self.hz//2 or abs(dx) > .05 or not -.001 <= x <= 1:
                self.invalid = True
            if .9 < prev <= 1 and -.001 <= x < .1 and 0 < dx < .05:
                if dt != 1:
                    self.line = None
                    self.invalid = True
                else:
                    at = (tick-x/dx)/self.hz
                    result = self._cross(at,tick,pit,yellow)
                    self.opening = self.line is None and int(row['CarIdxLapCompleted'][own]) == 0
                    self.line = at
                    self.samples.clear()
                    self.warm, self.out = self.out, pit
                    self.pit, self.yellow, self.invalid = pit, yellow, False
                    return result
        self.pit |= pit
        self.yellow |= yellow

    def _cross(self, at, tick, pit, yellow):
        group = environment(self.samples)
        elapsed = at-self.line if self.line is not None else None
        if self.invalid or elapsed is None:
            phase = 'start_or_gap'
        elif self.opening:
            phase = 'opening'
        elif self.out:
            phase = 'out'
        elif self.pit or pit:
            phase = 'in'
        elif self.yellow or yellow:
            phase = 'yellow'
        elif self.warm:
            phase = 'warm'
        else:
            phase = 'normal'
            self.history['all'].append(elapsed)
            if group in ('traffic','separated'):
                self.history[group].append(elapsed)
        condition = environment(self.samples[-20:])
        prev = self.issued
        self.issued = {}
        base = self.history['all']
        if len(base) >= 2 and not pit and not self.out and not yellow:
            specific = self.history[condition]
            self.issued = dict(last=base[-1], median=median(base),
                               conditional=median(specific) if len(specific)>=2 else median(base),
                               specialized=len(specific)>=2, condition=condition)
        return dict(tick=tick, elapsed=elapsed, phase=phase, group=group, previous=prev,
                    issued=self.issued, timed=sum(x is not None for x in self.samples),
                    samples=len(self.samples))
