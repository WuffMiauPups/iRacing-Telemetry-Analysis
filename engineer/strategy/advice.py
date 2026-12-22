"""What the live display shows about fuel: the forecast of the last line
crossing of a race and the plan made from it."""

from engineer.replay.race import GATHERING
from engineer.strategy.fuel import laps_with_stops, plan, rule
from engineer.strategy.leader import Leader
from engineer.strategy.live import NO_DATA, LiveFuel, sample

NO_RACE = 'kein Rennen'
NO_LAP = 'Prognose ab der ersten Runde'
NO_WHOLE_LAP = 'Prognose ab der ersten ganzen Runde'
NOT_FALLING = 'keine Prognose: der Tank sinkt nicht'
FIELDS = ('note', 'lap', 'fuel', 'per_lap', 'laps_left', 'plan', 'extra', 'rule', 'stop_from', 'stop_to', 'stop_time', 'tyres',
          'leader')
ALL_TYRES = 0xF  # irsdk_PitSvFlags: the four tyres to be changed at the next stop


class Advisor:
    def __init__(self, kind, hz=60):
        """`kind` gives the type of a session by its number: 'Race' for a
        race, None while it is not known."""
        self.kind, self.hz = kind, hz
        self.session = self.live = None
        self.leader = self.end = None  # `end`: laps and seconds from the last line to the leader's finish
        self.service = None  # what is chosen in the sim for the next stop

    def take(self, tick):
        """Every tick of the reader goes through here, on track or not.

        The forecast starts afresh with every session and runs in a race only.
        """
        values = sample(tick)
        if values is None or not values['SessionTick']:  # now and then an empty tick arrives
            return
        if 'PitSvFlags' in tick.layout:
            self.service = tick.layout.value(tick.data, 'PitSvFlags')
        number = values['SessionNum']
        if number != self.session:
            kind = self.kind(number)
            if kind is None:
                return
            self.session = number
            self.live = LiveFuel(number, self.hz) if kind == 'Race' else None
            self.leader = Leader(self.hz)
        if self.live:
            if values['SessionState'] in GATHERING:  # nothing driven before the start counts
                self.leader = Leader(self.hz)
            self.leader.feed(tick)
            row = self.live.feed(values, tick.time)
            if row:  # on pit road the own finish comes later by what is left of the stop
                limits = row['remaining'], values['SessionLapsRemainEx']
                self.end = None if values['OnPitRoad'] else self.leader.finish(*limits)

    def advice(self, now, capacity=None, reserve=0.0, refuel=None, cost=None, tyre_time=None):
        """The state at the last line crossing with its plan, as it is and
        with one lap more.

        `now` is on the clock the ticks were stamped with. Without a forecast
        there is no plan, and `note` says why. `rule` says why a plan is not
        to be read for stops. The stop laps are race laps:
        the first stop comes at the end of lap `stop_from` at the earliest and
        of lap `stop_to` at the latest. `cost` is what a stop costs with this
        car on this track; `stop_time` are the seconds taken off the race for
        the stops, None where the laps to go are those without a stop.
        `tyre_time` is what four new tyres take with this car. `tyres` says
        whether that is in `stop_time`: True with all four chosen in the sim,
        False with none, None where it is missing.
        `leader` is True where the leader is expected over the line for the
        last time after the own car and on a later lap, which makes a lap more.
        On the same lap it would have been overtaken by then. Where a
        stop is to come or may be, that is left out: when the leader stops is not
        known. It is left out at a line crossed on pit road too: how long the own
        stop still takes is not known. If the fuel
        lasts for all laps but that one, the plan names a stop for it: a driver
        who leaves the stop out has that lap to do.
        """
        out = dict.fromkeys(FIELDS)
        if self.live is None:
            out['note'] = NO_DATA if self.session is None else NO_RACE
            return out
        row, out['note'] = self.live.latest(now)
        if row is None:
            return out
        out.update(lap=row['lap'], fuel=row['fuel'])
        if row['laps_left'] is None:
            last = self.live.points[-1]
            out['note'] = (NOT_FALLING if row['used'] is not None and not last.get('pit') else
                           NO_WHOLE_LAP if last.get('pit') or 'behind' in self.live.points[0] else NO_LAP)
            return out
        settings = capacity, reserve, refuel
        chosen = None if self.service is None else self.service & ALL_TYRES
        tyres = False if chosen == 0 else True if chosen == ALL_TYRES and tyre_time else None
        laps, seconds = laps_with_stops(row['fuel'], row['per_lap'], row['laps_left'], row['remaining'], row['pace'],
                                        cost, *settings, tyres=tyre_time if tyres else 0.0)
        first = plan(row['fuel'], row['per_lap'], laps, *settings)
        stopping = first['state'] != 'reicht' and refuel is not False
        longer = (self.end is not None and not stopping
                  and laps < self.end[0] and laps * row['pace'] < self.end[1])
        if longer:
            laps += 1
            first = plan(row['fuel'], row['per_lap'], laps, *settings)
        out.update(per_lap=row['per_lap'], laps_left=laps, plan=first, rule=rule(refuel), stop_time=seconds,
                   tyres=tyres, leader=longer,
                   extra=plan(row['fuel'], row['per_lap'], laps + 1, *settings))
        if first['stops']:
            out.update(stop_from=row['lap'] + first['earliest'], stop_to=row['lap'] + first['latest'])
        return out
