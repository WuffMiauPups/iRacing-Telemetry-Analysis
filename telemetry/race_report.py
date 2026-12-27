"""A drive in a few sentences: the corners that cost the most time, and what the fastest pass did differently there.

A corner is where at least half of the laps are off full throttle, whether they brake or only lift.
What it costs is the median of all laps against the fastest pass, so that single laps in traffic
or with a mistake do not count. Straights are told apart: the time lost there is often only the
slipstream the fastest lap had.
"""
from collections import namedtuple
from statistics import median

import numpy as np

from telemetry.mini_sectors import lap_time_curve
from telemetry.variance_analysis import BRAKE_ZONE_THRESHOLD_PCT, FULL_THROTTLE_PCT, THROTTLE_RELEASE_PCT

MIN_LAPS = 3    # with fewer there is no usual lap
LIMIT = 1.07    # laps slower than this share of the fastest do not count
CORNERS = 3     # as many are told
MOMENT = .5     # s; a shorter lift is no corner, a shorter time at full throttle no straight
AFTER = 100     # m a corner is timed past its end: a pass that spoils the exit pays for it there
SAME = 5        # m, a car's length: closer places are the same
SAME_SPEED = 1  # km/h, in a slow corner more is worth a tenth

Lap = namedtuple("Lap", "time places clock ticks length")
# Metres of the lap: at least half of the laps are off full throttle from core to core_end, a quarter from first to last.
Place = namedtuple("Place", "first core core_end last")
# Where a lap lifted, braked and was back on full throttle, and its lowest speed in km/h. In metres from the line,
# 0 when that began before it, None for what the lap did not do between the corners next to this one.
Pass = namedtuple("Pass", "lift brake speed power")
# start and end as shares of the lap, loss in seconds per lap, lap the one with the fastest pass. gained tells how many
# seconds that was ahead of the usual one on the way in and on the way out, spread how many metres half of the braking
# points are from the usual one at most.
Corner = namedtuple("Corner", "start end loss lap fastest usual gained spread")
Report = namedtuple("Report", "laps typical spread corners straights")


def measure(ticks, seconds):
    """One lap for report(), as arrays. None when its clock did not run from line to line."""
    places, elapsed = lap_time_curve(ticks, seconds)
    rows = np.array([[x for x, _ in ticks],
                     *([values.get(name) for _, values in ticks] for name in ("Speed_kmh", "Throttle", "Brake"))], float)
    rows = rows[:, np.isfinite(rows).all(axis=0)]
    if None in (seconds, places) or places[0] > 0 or places[-1] < 1 or rows.shape[1] < 10:
        return None
    x, speed = rows[0], rows[1] / 3.6
    way = np.sum((speed[1:] + speed[:-1]) / 2 * np.diff(np.interp(x, places, elapsed)))
    return Lap(seconds, places, elapsed, rows, way / (x[-1] - x[0]))


def stretches(mask, elapsed):
    """[first, behind the last] of each run of True; those less than a moment apart are one."""
    found = []
    for a, b in np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2).tolist():
        if found and elapsed[a] - elapsed[found[-1][1]] < MOMENT:
            found[-1][1] = b
        else:
            found.append([a, b])
    return found


def lifts(gas, brake, elapsed):
    """The stretches of a lap off full throttle.

    Like a switch it takes more to get back on full throttle than to stay there, so that a foot
    that wavers a little makes no second lift.
    """
    state = np.where((brake > BRAKE_ZONE_THRESHOLD_PCT) | (gas < THROTTLE_RELEASE_PCT), 1,
                     np.where(gas >= FULL_THROTTLE_PCT, 0, -1))
    known = np.maximum.accumulate(np.where(state >= 0, np.arange(len(state)), 0))
    return stretches(state[known] == 1, elapsed)


def share_of(runs, metres):
    """For each metre the share of laps that are in one of their stretches there."""
    count = np.zeros(metres)
    for lap in runs:
        for a, b in lap:
            count[a:b] += 1
    return count / len(runs)


def find_corners(lifted, elapsed):
    """The Place of each corner. lifted has the lifts() of every lap, elapsed the clock of a usual one."""
    share, end = share_of(lifted, len(elapsed)), len(elapsed) - 1
    cores = [(a, min(b, end)) for a, b in stretches(share >= .5, elapsed)]
    cores = [(a, b) for a, b in cores if elapsed[b] - elapsed[a] >= MOMENT]
    if any(b - a > end / 2 for a, b in cores):
        return []  # hardly ever on full throttle: there are no corners that could be told apart
    # Neighbours without a straight between them part where the most laps are at full throttle.
    parts = [0, *(b + int(share[b:a].argmin()) for (_, b), (a, _) in zip(cores, cores[1:])), end]
    flat = share <= .25
    found = []
    for (a, b), left, right in zip(cores, parts, parts[1:]):
        before, behind = np.flatnonzero(flat[left:a]), np.flatnonzero(flat[b:right])
        found.append(Place(left + int(before[-1]) if len(before) else left, a, b,
                           b + int(behind[0]) if len(behind) else right))
    return found


def meeting(runs, a, b):
    """Those of the stretches that reach into [a, b]."""
    return [run for run in runs if run[0] < b and run[1] > a]


def drive_through(lifted, braked, speed, place, zone, before, behind):
    """One lap's Pass of a corner between two others. zone is where most laps brake for it."""
    slowest = speed[place.first:place.last + 1].min()
    runs = meeting(lifted, place.core, place.core_end)
    if not runs:
        return Pass(None, None, slowest, None)
    brakes = meeting(braked, *zone) if zone else []
    power = runs[-1][1]
    return Pass(max(runs[0][0], before.core_end), brakes[0][0] if brakes else None, slowest,
                power if power < behind.core else None)


def usual(values):
    """The median of what the laps did, None when most of them did not."""
    done = [v for v in values if v is not None]
    return median(done) if 2 * len(done) >= len(values) else None


def report(laps):
    """The Report on {lap: what measure() gave for it}, None with fewer than three laps at speed."""
    laps = {number: lap for number, lap in laps.items() if lap is not None}
    fastest = min((lap.time for lap in laps.values()), default=0)
    laps = {number: lap for number, lap in laps.items() if lap.time <= LIMIT * fastest}
    if len(laps) < MIN_LAPS:
        return None
    # From here on a lap is a row of metres.
    metres = np.linspace(0, 1, round(median(lap.length for lap in laps.values())) + 1)
    end = len(metres) - 1
    elapsed = np.array([np.interp(metres, lap.places, lap.clock) for lap in laps.values()])
    speed, gas, brake = (np.array([np.interp(metres, lap.ticks[0], lap.ticks[i]) for lap in laps.values()])
                         for i in (1, 2, 3))
    lifted = [lifts(*lap) for lap in zip(gas, brake, elapsed)]
    braked = [stretches(*lap) for lap in zip(brake > BRAKE_ZONE_THRESHOLD_PCT, elapsed)]
    usual_clock, usual_speed, usual_brake = (np.median(values, axis=0) for values in (elapsed, speed, brake))
    found = find_corners(lifted, usual_clock)
    zones = stretches(share_of(braked, len(metres)) >= .5, usual_clock)

    def took(first, last):
        return elapsed[:, last] - elapsed[:, first]

    corners, straights, done = [], np.zeros(len(laps)), 0
    found = [Place(0, 0, 0, 0), *found, Place(end, end, end, end)]
    for before, place, behind in zip(found, found[1:], found[2:]):
        last = min(place.last + AFTER, behind.first)
        time = took(place.first, last)
        best = int(time.argmin())
        # Where most laps brake twice for a corner, the harder time counts.
        zone = max(meeting(zones, place.core, place.core_end), key=lambda run: usual_brake[slice(*run)].sum(), default=None)
        passes = [drive_through(*lap, place, zone, before, behind) for lap in zip(lifted, braked, speed)]
        normal = Pass(*map(usual, zip(*passes[:best], *passes[best + 1:])))
        slowest = place.first + int(usual_speed[place.first:last + 1].argmin())
        gained = [float(np.median(np.delete(way, best)) - way[best])
                  for way in (took(place.first, slowest), took(slowest, last))]
        points = [p.brake for p in passes if p.brake]
        corners.append(Corner(metres[place.first], metres[last], float(np.median(time) - time[best]), list(laps)[best],
                              passes[best], normal, gained,
                              median(abs(p - median(points)) for p in points) if normal.brake else None))
        way = took(done, place.first)
        straights += way - way.min()
        done = last
    way = took(done, end)
    straights += way - way.min()
    times = [lap.time for lap in laps.values()]
    typical = median(times)
    return Report(len(laps), typical, median(abs(time - typical) for time in times), corners, float(np.median(straights)))


def costly(result):
    """The corners to tell, the one that costs the most first."""
    lossy = [corner for corner in result.corners if corner.loss >= .005]
    return sorted(lossy, key=lambda corner: -corner.loss)[:CORNERS]


# ------------------------------------------------------------------ in words

def comma(value, spec):
    return format(value, spec).replace(".", ",")


def listed(words):
    """a, b und c"""
    return " und ".join(filter(None, (", ".join(words[:-1]), *words[-1:])))


def corner_name(corner, zones):
    """The name of a corner. zones holds the middle of each braking zone the chart numbers, as shares of the lap."""
    numbers = [n for n, middle in enumerate(zones, 1) if corner.start <= middle <= corner.end]
    if not numbers:
        return f"Kurve bei {(corner.start + corner.end) * 50:.0f} %"
    return "Bremszone " + (f"{numbers[0]} bis {numbers[-1]}" if len(numbers) > 2 else listed([*map(str, numbers)]))


def corner_words(corner, name):
    """What was different in the fastest pass; name is that of its lap."""
    fastest, normal = corner.fastest, corner.usual
    other, same, better = [], [], []  # better: whether one of the differences makes a pass faster

    def compare(what, done, metres, good):
        if abs(metres) < SAME:
            same.append(what)
        else:
            other.append(f"{abs(metres):.0f} m {'später' if metres > 0 else 'früher'} {done}")
            better.append(metres * good > 0)

    if fastest.lift is None:
        other.append("ohne vom Gas zu gehen")
        better.append(True)
    elif fastest.brake is None and normal.brake is None:
        if fastest.lift and normal.lift:
            compare("Lupfen", "gelupft", fastest.lift - normal.lift, 1)
    elif fastest.brake is None:
        other.append("nur gelupft statt gebremst")
        better.append(True)
    elif normal.brake is None:
        other.append("gebremst statt nur gelupft")
    elif fastest.brake and normal.brake:
        compare("Bremspunkt", "gebremst", fastest.brake - normal.brake, 1)
    if abs(fastest.speed - normal.speed) < SAME_SPEED:
        same.append("Mindesttempo")
    else:
        other.append(f"Mindesttempo {fastest.speed:.0f} statt {normal.speed:.0f} km/h")
        better.append(fastest.speed > normal.speed)
    if None not in (fastest.power, normal.power):
        compare("Vollgas", "wieder Vollgas", fastest.power - normal.power, -1)

    line = f"In {name} warst du hier am schnellsten"
    if not any(better):  # none of these explains it, but it shows where in the corner to look
        way_in, way_out = corner.gained
        line += (", vor allem am Eingang" if way_in >= 2 * way_out else
                 ", vor allem am Ausgang" if way_out >= 2 * way_in else ", am Eingang wie am Ausgang")
    return line + (": " + listed(other) if other else "") + "." + (f" {listed(same)} wie sonst." if same else "")


def steady_words(result, zones):
    """One sentence on how alike the laps were."""
    from telemetry.theme import clock  # needs matplotlib, see telemetry.drive
    line = (f"Die Hälfte deiner Runden lag höchstens {comma(result.spread, '.2f')} s neben der typischen "
            f"{clock(result.typical)}")
    braked = [corner for corner in result.corners if corner.spread is not None]
    if not braked:
        return line + "."
    corner = max(braked, key=lambda corner: corner.spread)
    return f"{line}, dein Bremspunkt schwankt am meisten in {corner_name(corner, zones)}, um ± {corner.spread:.0f} m."


def straight_words(result):
    return (f"Dort verlierst du zusammen {comma(result.straights, '.2f')} s je Runde, oft nur, "
            "weil die schnellste Runde Windschatten hatte.")
