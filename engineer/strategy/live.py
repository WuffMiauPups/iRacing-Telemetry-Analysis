"""The fuel forecast of the replay, made while the race is driven.

Fed one sample at a time, it finds the start, the line crossings and the
finish of the race by the rules engineer.replay.race applies to a whole
recording, and makes its forecast with the function the replay uses.
"""

import config
from engineer.replay.fuel import UNLIMITED, forecast
from engineer.replay.race import CHECKERED, GATHERING, NEEDED, RACING, green_past_line, left_line

CHANNELS = NEEDED + ('SessionTimeRemain', 'SessionLapsTotal', 'IsOnTrack')
LIMIT = config.TICK_STAGNATION_S  # seconds without a tick after which the app takes the sim for gone

NO_DATA = 'keine Daten'
STALE = 'Daten veraltet'
WAITING = 'Rennen nicht gestartet'
FINISHED = 'Ziel erreicht'
REFUELLED = 'getankt, neue Prognose an der nächsten Linie'
RISEN = .05  # litres above the lowest level since the last line that only filling up explains
FIXED = 'Rennen über eine feste Rundenzahl werden noch nicht ausgewertet'


def sample(tick):
    """What the forecast needs out of one tick of the reader; None if a channel is missing."""
    if any(name not in tick.layout for name in CHANNELS):
        return None
    return {name: tick.layout.value(tick.data, name) for name in CHANNELS}


class LiveFuel:
    """One forecast per line crossing of the race held in `session`."""

    def __init__(self, session, hz=60):
        self.session, self.hz = session, hz
        self.count = 0       # samples taken
        self.first = None    # tick of the first of them
        self.seen = None     # when the last sample was taken
        self.restart()

    def restart(self):
        self.before = None   # whether the sample before was in the session, where on the lap, and its state
        self.points = []     # the start and the crossings since
        self.row = None
        self.note = WAITING
        self.left = False    # whether the car was away from the line since the last point
        self.pit = False     # whether it was on pit road since then
        self.low = None      # the lowest level of the tank since then
        self.filled = False  # whether the tank has risen since then

    def feed(self, values, at):
        """Take the sample seen at `at` seconds.

        Returns the forecast if the sample is the start of the race or a line
        crossing before its finish, else None. A sample without the driver on
        track is not taken, nor is None; but that the race is to be started again
        is seen from outside the car too.
        """
        if values is None:
            return None
        inside, position, state = values['SessionNum'] == self.session, values['LapDistPct'], values['SessionState']
        if inside and state in GATHERING and self.note != WAITING:
            self.restart()
        if not values['IsOnTrack']:
            return None
        index, self.count, self.seen = self.count, self.count + 1, at
        fuel = float(values['FuelLevel'])
        self.pit = self.pit or bool(values['OnPitRoad'])
        self.low = fuel if self.low is None else min(self.low, fuel)
        self.filled = self.filled or fuel > self.low + RISEN
        if self.first is None:
            self.first = values['SessionTick']
        before, self.before = self.before, (inside, position, state)
        left, self.left = self.left, self.left or before is not None and bool(left_line(before[1], position))
        both = before is not None and inside and before[0]
        crossed = both and before[1] > .9 and position < .1
        beyond = both and not crossed and not self.points and green_past_line(before[2], state, position)
        if not (crossed or beyond) or self.note in (FINISHED, FIXED):
            return None
        if not self.points:
            if state != RACING:
                return None
            if values['SessionLapsTotal'] < UNLIMITED:
                self.note = FIXED
                return None
        elif not left:
            return None
        elif values['SessionFlags'] & CHECKERED:
            self.row, self.note = None, FINISHED
            return None
        self.points.append({'index': index, 'time': float(values['SessionTick'] - self.first) / self.hz,
                            'fuel': fuel})
        if beyond:
            self.points[0]['behind'] = float(position)
        if self.pit and self.points[1:]:
            self.points[-1]['pit'] = True
        self.left, self.pit, self.low, self.filled = False, False, fuel, False
        self.row, self.note = forecast(self.points, float(values['SessionTimeRemain'])), None
        return self.row

    def latest(self, now, limit=LIMIT):
        """The forecast of the last line crossing and a note.

        There is no forecast before the start, after the finish, from filling
        up to the next line, and once the last sample taken is more than
        `limit` seconds old; the note says which.
        """
        if self.seen is None:
            return None, NO_DATA
        if now - self.seen > limit:
            return None, STALE
        if self.row and self.filled:
            return None, REFUELLED
        return self.row, self.note
