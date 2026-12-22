"""When the car in the lead ends the race.

It is over for everyone at their first line crossing after the leader has
crossed the line with the clock run out or the last lap driven.
"""

import math

import numpy as np

CHANNELS = ('SessionTick', 'PlayerCarIdx', 'CarIdxPosition', 'CarIdxLapDistPct', 'CarIdxOnPitRoad',
            'CarIdxLapCompleted')


class Leader:
    """Fed every tick of a race, because the lead can change to any car."""

    def __init__(self, hz=60):
        self.hz = hz
        self.tick = None

    def feed(self, tick):
        if any(name not in tick.layout for name in CHANNELS):
            return
        number, self.own, position, share, road, self.completed = (
            tick.layout.value(tick.data, name) for name in CHANNELS)
        share, road = np.array(share), np.array(road, dtype=bool)
        if self.tick is None:
            self.crossed = np.zeros(len(share), dtype=int)  # tick of the last line crossing of each car
            self.whole = np.zeros(len(share), dtype=bool)   # in sight and off pit road ever since
            self.away = np.ones(len(share), dtype=bool)     # away from the line since then
            self.laps = [[] for _ in share]                 # seconds of its last three laps of that kind
        else:
            seen = share > -1  # right behind the line it can read a little below zero
            self.whole &= seen & ~road
            self.away |= (share > .1) & (share < .9)
            over = (self.share > .9) & seen & (share < .1) & self.away
            gap = number - self.tick
            if not 0 < gap <= 2:  # ticks are missing: who crossed the line in between did so unseen
                self.whole &= share > self.share - .5
                over[:] = False
            if not 0 < gap <= self.hz:  # after more than a second the place no longer tells
                self.whole[:] = False
            for car in np.flatnonzero(over):
                if self.whole[car]:
                    self.laps[car] = (self.laps[car] + [(number - self.crossed[car]) / self.hz])[-3:]
                self.crossed[car], self.whole[car], self.away[car] = number, not road[car], False
        self.tick, self.share, self.position = number, share, position

    def finish(self, remaining, limit):
        """The laps from now to the end of the lap on which the leader finishes,
        counted for the own car, and the seconds until then: until the first
        time the leader crosses the line with the clock run out, or with the
        last of the `limit` laps left to him driven. `remaining` are the seconds
        left on the clock.

        The pace is the fastest of the last three laps, as it is for the own
        car. None where the own car leads, and where the leader is not known,
        has not driven a whole lap or was out of sight or on pit road since
        its last crossing.
        """
        if self.tick is None or self.position.count(1) != 1:
            return None
        car = self.position.index(1)
        if car == self.own or not self.whole[car] or not self.laps[car]:
            return None
        pace, since = min(self.laps[car]), (self.tick - self.crossed[car]) / self.hz
        laps = min(math.floor((remaining + since) / pace) + 1, limit)
        return self.completed[car] + laps - self.completed[self.own], float(laps * pace - since)
