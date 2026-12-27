"""Where pit road is on a track, and what it costs to stop there.

engineer/data/pit_lanes.json holds what recordings and official races showed, under the number iRacing gives a track;
engineer.replay.pit_lanes made it. An end of pit road that is not in there is taken from the first car seen to drive
over it, and only assumed until then.

A stop belongs to the lap that ends right after the car came in, or that has just ended where pit road begins behind
the line. A place is a progress in laps, a share the part of a lap.
"""
import json
from pathlib import Path

import numpy as np

from telemetry.track_db import get_track_key

KNOWN = Path(__file__).resolve().parents[1] / 'data' / 'pit_lanes.json'
BEFORE = 500.               # metres before pit road from which on a stop costs time
NEAR, FAR = 100., 500.      # metres behind it at which the return is told, B and C
SHORT, LONG = 50., 2500.    # metres of pit road there are
INSIDE = 3.                 # seconds a car has to be on pit road, and off it, to show where that begins or ends
# Where nothing at all was measured: metres of pit road before and behind the line, of which the own stall is a part.
AHEAD, BEHIND, STALL = 80., 330., 150.
BETWEEN = 1.7               # seconds of what a stop costs that are lost between B and C
DOUBT, STRANGE = 3., 6.     # seconds by which the cost nobody measured may be wrong, the second where pit road is assumed, too
YEARS = 2.                  # and one that was measured on the track of another year


def lap_of(gate, place):
    """The lap a stop belongs to if the car comes in at this place."""
    return round(place - gate) + (gate >= .5)


def gate_of(gate, lap):
    """The place at which a car comes in that stops on this lap."""
    return lap - (gate >= .5) + gate


def back_at(gate, lap, share):
    """The place at which a car that stopped on this lap first gets to a share of the lap."""
    return gate_of(gate, lap) + (share - gate) % 1


class Lane:
    """Pit road of one track. `enter` and `leave` are the shares of the lap at which it begins and ends."""

    def __init__(self, known, assumed=None, stall=None, store=None):
        """`known` is an entry of the directory, `assumed` are ends taken from elsewhere, `stall` is the share at which
        the own car is serviced. What is learned goes into the file `store`."""
        self.known, self.length, self.store = known, known['length'], store
        self.track, self.title, self.key = (known.get(name) for name in ('track', 'title', 'key'))
        if stall is not None and stall > .5:  # pit road lies before the line, at least up to there
            ends = dict(enter=stall - STALL / self.length, leave=stall + STALL / self.length)
        else:
            ends = dict(enter=1 - AHEAD / self.length, leave=BEHIND / self.length)
        ends.update(assumed or {})
        self.enter, self.leave = (known.get(end, ends[end] % 1) for end in ('enter', 'leave'))
        self.missing = {'enter', 'leave'} - known.keys()
        self.before = self.since = None  # the last tick, and since when every car is on pit road or off it
        self.edges = {}  # car: where that changed just now, None where it did not drive
        self.came = {}   # car: where it drove onto pit road, as long as nobody knows where that ends

    @property
    def way(self):
        """Metres of pit road."""
        return (self.leave - self.enter) % 1 * self.length

    def cost(self):
        """Seconds a stop costs up to B and up to C without the time the car stands, and by how many that may be wrong.

        Where nobody measured it, up to C as many as it takes to drive through at the speed limit. That was right to a
        second on six of the nine tracks it could be compared on with GT3 cars, and off by four at the most: the way on
        the track would have taken about as long as slowing down, stopping and getting going do.
        """
        if 'loss' in self.known:
            return (*self.known['loss'], self.known['doubt'])
        far = self.way * 3.6 / (self.known.get('limit') or 60.)
        return far - BETWEEN, far, STRANGE if self.missing else DOUBT

    def feed(self, row):
        """Look for an end of pit road that is not known. Whether one was found."""
        if not self.missing:
            return False
        tick = int(row['SessionTick'])
        pit, share = np.array(row['CarIdxOnPitRoad'], dtype=bool), np.array(row['CarIdxLapDistPct'], dtype=float)
        before, self.before = self.before, (tick, pit, share)
        if before is None or len(before[1]) != len(pit) or tick < before[0]:
            self.since = np.full(len(pit), tick)
            self.edges.clear()
            self.came.clear()
            return False
        then, was, old = before
        step = (share - old + .5) % 1 - .5
        # Who is put into the stall or taken out of it does not drive over the end of pit road.
        driven = (tick == then + 1) & (share > -.5) & (old > -.5) & (step > 0) & (step * self.length < 3)
        for car in np.flatnonzero(pit != was).tolist():
            steady = tick - self.since[car] >= INSIDE * 60
            self.since[car], self.edges[car] = tick, float(share[car] % 1) if steady and driven[car] else None
        # What changes back right away was a flicker.
        settled = [car for car in self.edges if tick - self.since[car] >= INSIDE * 60]
        return any([self.show(car, self.edges.pop(car), pit[car]) for car in settled])

    def show(self, car, here, inside):
        """A car drove over an end of pit road here, None where that cannot be told. Whether it was a missing one."""
        ends = {}
        if inside:
            self.came[car] = here
            if here is not None and 'leave' not in self.missing and self.fits(here, self.leave):
                ends = dict(enter=here)
        else:
            came = self.came.pop(car, None) if 'enter' in self.missing else self.enter
            if here is not None and (came is None or self.fits(came, here)):
                ends = dict(leave=here) if came is None else dict(enter=came, leave=here)
        ends = {end: share for end, share in ends.items() if end in self.missing}
        if ends:
            self.learn(**ends)
        return bool(ends)

    def take(self, tick):
        """Feed a tick of the reader."""
        if self.missing:
            self.feed({name: tick.layout.value(tick.data, name) for name in ('SessionTick', 'CarIdxOnPitRoad', 'CarIdxLapDistPct')})

    def fits(self, enter, leave):
        return SHORT < (leave - enter) % 1 * self.length < LONG

    def learn(self, **ends):
        """Take these ends from now on and keep them for the next session."""
        for end, share in ends.items():
            setattr(self, end, share)
            self.missing.discard(end)
        if self.store and self.known.get('id'):
            try:
                seen = learned(self.store)
                seen.setdefault(str(self.known['id']), {}).update({end: round(share, 5) for end, share in ends.items()})
                Path(self.store).write_text(json.dumps(seen, indent=1), encoding='utf8')
            except OSError as exc:
                print(f'[pit lane] not kept: {exc}')


def learned(store):
    """What was learned before, by the number of the track."""
    if not store:
        return {}
    try:
        return json.loads(Path(store).read_text(encoding='utf8'))
    except (OSError, ValueError):
        return {}


def road_course(weekend):
    """Whether a track is one, by its WeekendInfo. The others are ovals and speedways of all sizes."""
    return 'road' in (weekend.get('TrackType') or 'road')


def find(weekend, stall=None, store=None):
    """The pit lane of the track a session is on, by its WeekendInfo. None on an oval, where stops are another matter,
    and where not even the length of the lap is known."""
    if not road_course(weekend):
        return None
    directory = json.loads(KNOWN.read_text(encoding='utf8'))
    number, track = weekend.get('TrackID'), weekend.get('TrackName')
    known = directory.get(str(number)) or next((e for e in directory.values() if e.get('track') == track), {})
    known = dict(known, id=known.get('id', number), track=track or known.get('track'), key=get_track_key(weekend),
                 title=weekend.get('TrackDisplayShortName') or weekend.get('TrackDisplayName') or known.get('track', track))
    for key, name, metres in (('length', 'TrackLength', 1000), ('limit', 'TrackPitSpeedLimit', 1)):
        try:
            known[key] = float(str(weekend[name]).split()[0]) * metres
        except (KeyError, ValueError, IndexError):
            pass
    if not known.get('length'):
        return None
    known = {**learned(store).get(str(known['id']), {}), **known}  # what was measured on many cars counts more
    # The same track in another year: a stop costs about the same, and pit road begins and ends about as far from the line
    # until a car shows it.
    called, assumed = [weekend.get('TrackDisplayName'), weekend.get('TrackConfigName') or ''], {}
    for other in directory.values():
        if other['name'] == called and other['id'] != known['id']:
            if 'loss' in other and 'loss' not in known:
                known.update(loss=other['loss'], doubt=max(other['doubt'], YEARS))
            assumed.update({end: (((other[end] + .5) % 1 - .5) * other['length'] / known['length']) % 1
                            for end in ('enter', 'leave') if end in other and end not in known})
    return Lane(known, assumed, stall, store)
