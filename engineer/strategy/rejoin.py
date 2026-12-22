"""Where a car comes back onto the road after a stop, and between whom.

Everything is told for one place of the lap. The stopping car gets there when
it would have without the stop, at its last clean time through each sector,
plus the loss. The others drive on as Traffic.ahead has them: who passed the
place earlier is ahead, by the time since then, who passes it later is behind.
By rank only the passing on the same lap counts, on the road every one.

A car that is not driving, or lacks a clean time for a sector on its way, has
no forecast. It is named, takes no part in the gaps on the road, and widens
the rank to a range while it may or may not be ahead. Stops that the others
have yet to make are not foreseen.
"""

import numpy as np

from engineer.strategy.traffic import DRIVING, SECTORS, STATES, UNSEEN

CLEAR = 2.0      # seconds to both neighbours that make a free gap
LIMIT = 30.0     # seconds of delay up to which one is looked for ...
STEP = .5        # ... and the steps between
NO_SECTORS, NOT_SEEN, NOT_COUNTED = ('kein sauberer Sektor auf dem Weg', 'letzte Durchfahrt nicht gesehen',
                                     'Runden noch nicht gezählt')


def through(sectors, start, stop):
    """Seconds from one progress to a later one at these sector times. None
    if one of them is missing."""
    at, stop, seconds = start * SECTORS, stop * SECTORS, 0.
    while at < stop:
        sector = int(np.floor(at))
        end = min(sector + 1, stop)
        seconds += (end - at) * sectors[sector % SECTORS]
        at = end
    return None if np.isnan(seconds) else float(seconds)


def passing(traffic, car, place):
    """Seconds from now at which the car passes a progress, negative if it
    has. None if a sector ahead has no clean time or the passing was not seen."""
    here = traffic.progress[car]
    if place > here:
        return through(traffic.sectors[car], here, place)
    mark, passed = int(np.floor(place * SECTORS)), traffic.passed[car]
    if mark not in passed:
        return None
    start, end, at = mark / SECTORS, (mark + 1) / SECTORS, passed.get(mark + 1)
    if at is None:
        if int(np.floor(here * SECTORS)) != mark:
            return None
        end, at = here, traffic.seen[car]
    part = (place - start) / (end - start) if end > start else 0
    return float(passed[mark] + part * (at - passed[mark]) - traffic.now)


def next_at(traffic, car, share):
    """The progress at which the car next reaches this share of a lap."""
    return float(np.floor(traffic.progress[car] - share) + 1 + share)


def on_the_road(when, laps, first, last):
    """When a car passes the place, lap by lap: from the last time before
    `first` to the first time after `last`, and what is missing of that.
    `when` tells it for a lap, `laps` is the last one on which it already has."""
    times = [when(laps)]
    while times[-1] is None or times[-1] <= last:
        laps += 1
        times.append(when(laps))
        if times[-1] is None:
            return [t for t in times if t is not None], NO_SECTORS
    if times[0] is None:
        return times[1:], NOT_SEEN if times[1] > first else None
    return times, None


def neighbours(passings, moment):
    """The last to pass before that moment and the first after it, each as
    (car, seconds) or None."""
    before = [(moment - t, car) for car, t in passings if t <= moment]
    after = [(t - moment, car) for car, t in passings if t > moment]
    return tuple(min(side)[::-1] if side else None for side in (before, after))


def free_gap(passings, moment, clear=CLEAR, limit=LIMIT, step=STEP):
    """The smallest delay after which nobody passes within `clear` seconds
    before or after the car. None if there is none up to the limit."""
    for delay in step * np.arange(int(limit / step + 1e-9) + 1):
        if all(near is None or near[1] >= clear for near in neighbours(passings, moment + delay)):
            return float(delay)
    return None


def comeback(traffic, car, place, loss, clear=CLEAR, limit=LIMIT, step=STEP, when=passing):
    """The return of a car that loses `loss` seconds from now on until it
    reaches `place`, a progress ahead of it. None without a forecast for the
    car itself. `when` tells the passings of the others.

    The rank is (best, worst) by progress, not the official one.
    """
    if traffic.state[car] == UNSEEN or np.isnan(traffic.progress[car]):
        return None
    undisturbed = passing(traffic, car, place)
    if undisturbed is None:
        return None
    moment = undisturbed + loss
    fastest = np.fmin.reduce(traffic.sectors)
    ahead, unclear, unknown, by_rank, road = [], [], {}, [], []
    for other in map(int, np.flatnonzero(np.isfinite(traffic.seen))):
        if other == car:
            continue
        here, driving = traffic.progress[other], traffic.state[other] == DRIVING
        passed = here >= place
        time = when(traffic, other, place) if passed or driving and here < place else None
        if time is not None:
            by_rank.append((other, time))
        if passed or time is not None and time <= moment:
            ahead.append(other)
        elif time is None:
            # Out of the question if even the fastest sectors of all cars do not bring it there.
            least = None if np.isnan(here) else through(fastest, here, place)
            if least is None or least <= moment + traffic.age[other]:
                unclear.append(other)
        if not driving or np.isnan(here):
            unknown[other] = NOT_COUNTED if driving else STATES[traffic.state[other]]
            continue
        times, missing = on_the_road(lambda lap: when(traffic, other, place + lap),
                                     int(np.floor(here - place)), moment, moment + limit)
        road += [(other, t) for t in times]
        if missing:
            unknown[other] = missing

    def ranking(members):
        best = 1 + sum(o in members for o in ahead)
        return {'rank': (best, best + sum(o in members for o in unclear)),
                'gaps': neighbours([p for p in by_rank if p[0] in members], moment)}

    everyone = set(range(len(traffic.classes)))
    return {'car': car, 'place': place, 'loss': loss, 'seconds': moment, 'road': neighbours(road, moment),
            'free': free_gap(road, moment, clear, limit, step), 'clear': clear, 'limit': limit, 'all': ranking(everyone),
            'class': ranking(set(np.flatnonzero(traffic.classes == traffic.classes[car]).tolist())),
            'unknown': unknown, 'unclear': unclear}


def rejoin(traffic, car, share, loss, uncertainty=0., **search):
    """The return at this share of a lap for the loss less its uncertainty,
    as expected and with the uncertainty on top. No loss is below 0."""
    if not (0 <= loss < np.inf and 0 <= uncertainty < np.inf):
        raise ValueError('Verlust und Unsicherheit müssen Zahlen ab 0 sein')
    place = next_at(traffic, car, share)
    return [comeback(traffic, car, place, value, **search)
            for value in (max(loss - uncertainty, 0.), loss, loss + uncertainty)]


def describe(found):
    """One return as German text."""
    if found is None:
        return 'Keine Vorhersage: Position oder saubere Sektoren des stoppenden Autos fehlen.'

    def near(gaps):
        return ', '.join(f'{side} ' + (f'Auto {gap[0]} {gap[1]:.1f} s' if gap else 'niemand bekannt')
                         for side, gap in zip(('vorn', 'hinten'), gaps))

    def rank(part):
        best, worst = part['rank']
        return f'Platz {best}' + (f' bis {worst}' if worst > best else '')
    lines = [f"Verlust {found['loss']:.1f} s: in {found['seconds']:.1f} s bei Fortschritt {found['place']:.3f}",
             f"  {rank(found['all'])} nach Fortschritt: {near(found['all']['gaps'])}",
             f"  Klasse: {rank(found['class'])}: {near(found['class']['gaps'])}",
             f"  Auf der Strecke: {near(found['road'])}",
             f"  Freie Lücke ({found['clear']:g} s nach vorn und hinten): " +
             (f"nach {found['free']:g} s mehr" if found['free'] is not None
              else f"keine bis {found['limit']:g} s mehr")]
    if found['unknown']:
        lines.append('  Ohne Vorhersage, fehlen auf der Strecke: ' +
                     ', '.join(f'Auto {car} ({why})' for car, why in found['unknown'].items()))
    if found['unclear']:
        lines.append('  Platz deshalb offen um: ' + ', '.join(f'Auto {car}' for car in found['unclear']))
    return '\n'.join(lines + ['  Angenommen: die anderen fahren durch. Ihre Stopps sind nicht vorhergesehen.'])
