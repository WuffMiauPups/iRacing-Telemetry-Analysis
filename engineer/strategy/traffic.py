"""Where the other cars are, how fast they go and where they will be.

Fed one state of the sim at a time, so it only ever knows the past. The
progress of a car is its completed laps plus its share of the current one.
Time counts ticks, because the session clock repeats and skips values.
"""

import numpy as np

CHANNELS = ('SessionTime', 'SessionTick', 'PlayerCarIdx', 'CarIdxLapCompleted', 'CarIdxLapDistPct',
            'CarIdxOnPitRoad', 'CarIdxTrackSurface', 'CarIdxClass')
DRIVING, PIT, UNSEEN, STANDING = range(4)
STATES = ('fährt', 'Boxengasse', 'nicht sichtbar', 'steht')
IN_STALL = 1      # irsdk_TrkLoc

SECTORS = 50      # per lap
LINE = .05        # laps around the line in which lap count and position may disagree ...
SETTLE = 5.0      # ... for at most this many seconds
STILL = .0005     # a car that moves less than this many laps ...
STAND = 2.0       # ... in this many seconds stands
STEP = .5         # seconds between two states beyond which data are missing
JUMP = .1         # laps between two states no car can have driven


class Traffic:
    """The cars of one session. Arrays hold one value per car slot.

    `progress` is NaN until the sim counts laps for a car: before that a car
    on the grid ahead of the line reads like one a whole lap behind it. For a
    car out of sight it stays where the car was seen last, `age` seconds ago.
    """

    def __init__(self, hz=60):
        self.hz = hz
        self.tick = None

    def _begin(self, cars):
        self.time = self.now = -np.inf
        self.progress = np.full(cars, np.nan)
        self.state = np.full(cars, UNSEEN)
        self.seen = np.full(cars, -np.inf)     # when the car was last in sight
        self.sectors = np.full((cars, SECTORS), np.nan)  # the last clean time through each sector
        self.lap = np.full(cars, np.nan)       # seconds of the last whole lap, clean or not
        self.passed = [{} for _ in range(cars)]  # when the car passed the marks of the last two laps
        self._agreed = np.full(cars, -np.inf)  # when lap count and position last agreed
        self._place = np.full(cars, np.nan)    # where the car last moved ...
        self._moved = np.full(cars, -np.inf)   # ... and when
        self._mark = np.zeros(cars, dtype=int)
        self._clean = np.zeros(cars, dtype=bool)  # nothing but driving since the last mark
        self._timed = np.zeros(cars, dtype=bool)  # had a progress in the last state

    @property
    def age(self):
        """Seconds since each car was last in sight, infinite if it never was."""
        return self.now - self.seen

    def feed(self, values):
        """Take one state, {channel: value}. One that is not newer is not taken."""
        tick = int(values['SessionTick'])
        if self.tick is not None and tick <= self.tick:
            return
        share = np.asarray(values['CarIdxLapDistPct'], dtype=float)
        count = np.asarray(values['CarIdxLapCompleted']).astype(int)
        if self.tick is None:
            self._begin(len(share))
        self.tick, self.time, self.own = tick, float(values['SessionTime']), int(values['PlayerCarIdx'])
        self.classes = np.asarray(values['CarIdxClass']).astype(int)
        before, self.now = self.now, tick / self.hz

        # Out of the world is -1; on the line a hair below 0 occurs. The pace car has no class.
        seen = (share > -.5) & (self.classes >= 0)
        counted = seen & (count >= 0)
        place = self._positions(share, count, seen, counted)

        moved = seen & ~(np.abs((share - self._place + .5) % 1 - .5) <= STILL)
        self._place[moved], self._moved[moved] = share[moved], self.now
        self.seen[seen] = self.now
        pit = np.asarray(values['CarIdxOnPitRoad']).astype(bool) | (np.asarray(values['CarIdxTrackSurface']) == IN_STALL)
        self.state = np.select([~seen, pit, self.now - self._moved > STAND], [UNSEEN, PIT, STANDING], DRIVING)

        self._time_marks(place, counted, before)
        self.progress[counted] = place[counted]
        self._timed = counted

    def _positions(self, share, count, seen, counted):
        """Laps plus share, without the jump by a lap when the sim counts the
        lap a little before or after the position starts again from 0."""
        raw = count + share
        near = counted & ((share < LINE) | (share > 1 - LINE)) & (self.now - self._agreed <= SETTLE)
        # A first lap counted before the line is reached: the car was in sight without one until now.
        off = np.where(near & np.isnan(self.progress) & (share > .5), -1., 0.)
        known = near & ~np.isnan(self.progress)
        shift = np.round(self.progress[known] - raw[known])
        off[known] = np.where(np.abs(self.progress[known] - raw[known] - shift) < LINE, shift, 0.)
        agree = seen & (off == 0)
        self._agreed[agree] = self.now
        return raw + off

    def _time_marks(self, place, counted, before):
        """Note when cars passed the marks between sectors, and the time of a
        sector through which the car did nothing but drive in full sight."""
        driving = self.state == DRIVING
        self._clean &= driving
        follows = (counted & self._timed & (self.now - before <= STEP)
                   & (np.abs(place - self.progress) < JUMP))
        mark = np.floor(np.where(counted, place, 0) * SECTORS).astype(int)
        for car in np.flatnonzero(counted & ~follows):
            if mark[car] < self._mark[car]:  # put back: what it passed there counts no more
                self.passed[car] = {k: t for k, t in self.passed[car].items() if k < mark[car]}
            self._mark[car], self._clean[car] = mark[car], False
        for car in np.flatnonzero(follows & (mark > self._mark)):
            passed, start = self.passed[car], self.progress[car]
            for k in range(self._mark[car] + 1, mark[car] + 1):
                at = before + (k / SECTORS - start) / (place[car] - start) * (self.now - before)
                if self._clean[car]:
                    self.sectors[car, (k - 1) % SECTORS] = at - passed[k - 1]
                if k % SECTORS == 0 and k - SECTORS in passed:
                    self.lap[car] = at - passed[k - SECTORS]
                passed[k] = at
                passed.pop(k - 2 * SECTORS - 1, None)
                self._clean[car] = driving[car]
            self._mark[car] = mark[car]

    def pace(self, car):
        """Seconds per lap at the last clean time through each sector; NaN
        until the car has one for all of them."""
        return float(self.sectors[car].sum())

    def ahead(self, car, seconds):
        """The progress of a driving car that many seconds from now, if it
        goes through each sector as it last did undisturbed.

        None for a car that is not driving or whose progress is unknown, and
        if the way leads through a sector it has no clean time for.
        """
        if self.state[car] != DRIVING or np.isnan(self.progress[car]):
            return None
        at = float(self.progress[car]) * SECTORS
        sector = int(np.floor(at))
        while True:
            needs = self.sectors[car, sector % SECTORS]
            if np.isnan(needs):
                return None
            rest = (sector + 1 - at) * needs
            if rest >= seconds:
                return (at + seconds / needs) / SECTORS
            seconds -= rest
            sector += 1
            at = sector

    def gap(self, behind, ahead):
        """How far one car is behind another along the road, as (laps, seconds).

        The seconds are those since `ahead` passed the place where `behind` is
        now. The laps are whole ones it leads by on top, so -1 is a car on the
        road ahead that is about to be lapped. None if a car is out of sight
        or the passage was not seen.
        """
        place, front = self.progress[behind], self.progress[ahead]
        if self.state[behind] == UNSEEN or self.state[ahead] == UNSEEN or np.isnan(front - place):
            return None
        laps = int(np.floor(front - place))
        place += laps
        mark, passed = int(np.floor(place * SECTORS)), self.passed[ahead]
        if mark not in passed:
            return None
        end, at = (mark + 1) / SECTORS, passed.get(mark + 1)
        if at is None:
            if self._mark[ahead] != mark:
                return None
            end, at = front, self.now
        start = mark / SECTORS
        part = (place - start) / (end - start) if end > start else 0
        return laps, float(self.now - passed[mark] - part * (at - passed[mark]))
