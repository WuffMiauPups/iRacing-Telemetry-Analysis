"""Plans A, B and C to the finish, compared by time.

    python -m engineer.strategy.plans <fuel> <per lap> <laps left> [--help for the rest]

The model. `laps_left` whole laps are driven, counted from now; a stop is made
at the end of one, as in plan(). A lap takes `lap_time` at full pace and uses
`per_lap` litres. Saving takes the same litres off every lap, up to `limit`,
and costs `price` seconds per lap for each litre. A stop costs `drive`, the
loss of driving through without standing, `base`, the time the car stands
without service, and the service: the longer one of litres / `rate` and
`tyre_time` where the crew does both at the same time, their sum where it does
one after the other. Which one it is depends on the car (`service`). Where it
is not known the time ranges from the one to the other, and a plan is faster
for sure only if it is with both. At each stop goes in what leaves the reserve
at the next one or at the finish. The stints after the first stop are as equal
as whole laps allow. Fuel weight, cold tyres and traffic are not in it.

A  Full pace with the fewest stops, also none. It stops as late as possible.
B  As many stops as A, with the smallest saving that does one of two things:
   the first stop can be made in at least one lap more than with A, and B uses
   that lap; or no refuelling lasts longer than the tyre change, at the stop
   laps of A, where both are known to go on at the same time. Where A finds no stop that keeps the reserve, its window is
   empty and B saves what makes a stop possible at all.
C  The smallest saving that takes a stop off, as saving() gives it.

A numeric input can be a Value with a half width. The time is a range: all
inputs at their good ends and all at their bad ends. More consumption or less
in the tank goes in at the last stop; whether the stop laps hold then is
`robust`, None where neither carries a half width. Tank size, reserve, `limit`
and the laps left are taken as exact: a lap more is a calculation of its own.
Two plans differ for sure when their ranges do not touch. The error of the lap time is part of both ranges although
it is the same for both plans, so the comparison errs towards changing nothing.

Where B aims at a stop lap, and C, save enough to work out with the highest
consumption and the least fuel the half widths allow, so they save more than
the expected values ask for. Their window holds the laps that work then. The
window of A and the aim at the tyre change go by the expected values.

A variant is left out when one that saves less is at least as fast for sure.
B with more laps to stop in stays: the model has no price for that choice.
"""

import argparse
import math
import sys
from collections import namedtuple
from dataclasses import dataclass, replace
from statistics import median

from engineer.strategy.fuel import EPS, plan, rule, saving

SAME = 1e-6      # seconds
TYRE_AGE = 30.0  # minutes; younger tyres are not compared
HIT = 2.0        # seconds a rule may be off the standing time of a stop
PARALLEL, SERIAL, UNKNOWN = 'gleichzeitig', 'nacheinander', 'unbekannt'
RULES = {PARALLEL: (PARALLEL,), SERIAL: (SERIAL,), UNKNOWN: (PARALLEL, SERIAL)}
Value = namedtuple('Value', 'value half', defaults=(0.0,))


def known(value):
    """A number or Value as Value, None where it is missing or no number."""
    if value is None:
        return None
    value = value if isinstance(value, Value) else Value(value)
    return value if all(map(math.isfinite, value)) else None


def end(value, side):
    """The middle of a Value, or its upper (1) or lower (-1) end."""
    return value.value + side * value.half


def together(rule, fuelling, tyres):
    """Seconds of service for refuelling and tyres by one of the two rules."""
    return max(fuelling, tyres) if rule == PARALLEL else fuelling + tyres


@dataclass(frozen=True)
class Race:
    fuel: object
    per_lap: object
    laps_left: int
    capacity: float = None
    reserve: float = 0.0
    refuel: bool = None       # as in plan(): None where the rules are not known
    limit: float = None       # litres per lap the driver can save
    lap_time: object = None
    drive: object = None
    rate: object = None       # litres per second
    tyre_time: object = 0.0   # at every stop; 0 for no change, None if not known
    price: object = None      # seconds per lap for each litre saved per lap
    service: str = UNKNOWN    # refuelling and tyres PARALLEL or SERIAL
    base: object = 0.0        # seconds the car stands without service

    def middle(self, name):
        value = known(getattr(self, name))
        return value and value.value


def _amounts(fuel, per_lap, race, laps):
    """(litres at each stop, litres at the finish, None) or (None, None, reason)."""
    slack = 2 * EPS * per_lap
    litres, tank, at = [], fuel, 0
    for lap, following in zip(laps, (*laps[1:], race.laps_left)):
        tank -= (lap - at) * per_lap
        needed = race.reserve + (following - lap) * per_lap
        if tank < race.reserve - slack:
            return None, None, 'Reserve reicht nicht bis zum Stopp'
        if needed > race.capacity + slack:
            return None, None, 'Stint zu lang für den Tank'
        litres.append(max(0.0, needed - tank))
        tank, at = max(tank, needed), lap
    tank -= (race.laps_left - at) * per_lap
    return (None, None, 'Reserve reicht nicht bis ins Ziel') if tank < race.reserve - slack else (tuple(litres), tank, None)


def _time(race, litres, saved, rule, side=0):
    """Seconds to the finish by one rule of service; None where an input it takes is missing."""
    lap_time, price = known(race.lap_time), known(race.price) if saved else Value(0.0)
    if lap_time is None or price is None:
        return None
    total = race.laps_left * (end(lap_time, side) + saved * end(price, side))
    if litres:
        drive, rate, tyres, base = map(known, (race.drive, race.rate, race.tyre_time, race.base))
        if None in (drive, rate, tyres, base) or end(rate, -1) <= 0:
            return None
        more = side * (race.laps_left * known(race.per_lap).half + known(race.fuel).half)
        for amount in (*litres[:-1], max(0.0, litres[-1] + more)):
            total += end(drive, side) + end(base, side) + together(rule, amount / end(rate, -side), end(tyres, side))
    return total


def evaluate(race, laps, saved=0.0):
    """The plan that stops at the end of `laps` and saves `saved` litres per
    lap, as (plan, None), or (None, why it cannot be driven)."""
    fuel, per_lap, laps = race.middle('fuel'), race.middle('per_lap'), tuple(laps)
    state = plan(fuel, per_lap, race.laps_left)
    if state['state'] in (None, 'leer'):
        return None, state['note']
    if saved and race.limit is None:
        return None, f'Sparpotenzial unbekannt, nötig {number(saved, 3)} l je Runde'
    if saved and (saved > race.limit + EPS * per_lap or saved >= per_lap):
        return None, f'über dem Sparpotenzial, nötig {number(saved, 3)} l je Runde'
    if laps and race.refuel is not True:
        return None, rule(race.refuel)
    if laps and race.capacity is None:
        return None, 'Tankvolumen fehlt'
    if any(b <= a for a, b in zip((0, *laps), (*laps, race.laps_left))):
        return None, 'Stopprunde nicht mehr möglich'
    litres, left, reason = _amounts(fuel, per_lap - saved, race, laps)
    if reason:
        return None, reason
    off = known(race.fuel).half, known(race.per_lap).half
    # (time, low, high) for each rule of service that may hold.
    cases = [tuple(_time(race, litres, saved, rule, side) for side in (0, -1, 1)) for rule in RULES[race.service]]
    if cases[0][0] is None:
        time = low = high = None
    else:
        time, low, high = sum(case[0] for case in cases) / len(cases), min(case[1] for case in cases), max(case[2] for case in cases)
    return dict(stops=len(laps), laps=laps, litres=litres, per_lap=per_lap - saved, saved=saved, left=left,
                robust=_amounts(fuel - off[0], per_lap - saved + off[1], race, laps)[2] is None if any(off) else None,
                window=None, time=time, low=low, high=high, cases=cases, gain=None, better=False, why=None), None


def _window(race, per_lap):
    result = plan(race.middle('fuel'), per_lap, race.laps_left, race.capacity, race.reserve, race.refuel)
    return result['stops'], (result['earliest'], result['latest']) if result['stops'] else None


def _from(race, first, stops, saved=0.0):
    """The plan with its first stop at the end of lap `first`, long stints first."""
    laps = [first] if stops else []
    if stops:
        whole, longer = divmod(race.laps_left - first, stops)
        for number_ in range(stops - 1):
            laps.append(laps[-1] + whole + (number_ < longer))
    return evaluate(race, laps, saved)


def surely_faster(one, other):
    """True where the ranges do not touch, by every rule of service that may
    hold; touching is not faster."""
    return None not in (one['time'], other['time']) and all(
        theirs[1] - ours[2] > SAME for ours, theirs in zip(one['cases'], other['cases']))


def _useless(result, others):
    """True where a plan that saves less is at least as fast for sure."""
    return result['time'] is not None and any(
        other['time'] is not None and all(theirs[2] <= ours[1] + SAME for ours, theirs in zip(result['cases'], other['cases']))
        for other in others)


def _b_candidates(race, worst, first):
    """(litres saved per lap, why, lap of the first stop) of what B can aim
    at, the smallest saving first."""
    highest, fuel, usable = worst.per_lap, worst.fuel - race.reserve, race.capacity - race.reserve
    if first is None:
        return [(highest - min(fuel, usable), 'Stopp erst so möglich', None)]
    earliest, latest = first['window']
    found = [(highest - fuel / (latest + 1), 'Stoppfenster', latest + 1)]
    if earliest > 1:
        stint = math.floor(usable / first['per_lap'] + EPS) + 1
        lap = max(1, race.laps_left - first['stops'] * stint)
        found.append((highest - min(usable / stint, fuel / lap), 'Stoppfenster', lap))
    rate, tyres = race.middle('rate'), race.middle('tyre_time')
    if race.service == PARALLEL and rate and tyres and max(first['litres']) > rate * tyres + EPS:
        ends, fuel = (*first['laps'][1:], race.laps_left), race.middle('fuel') - race.reserve
        # In front, so that it is taken where both aims ask for the same saving.
        found.insert(0, (first['per_lap'] - min([(rate * tyres + fuel) / ends[0]]
                                                + [rate * tyres / (b - a) for a, b in zip(first['laps'][1:], ends[1:])]),
                         'kürzeres Tanken', None))
    return sorted(found, key=lambda aim: round(aim[0], 9))


def _plan_b(race, worst, first):
    reason = None
    for saved, why, lap in _b_candidates(race, worst, first):
        expected, window = _window(race, race.middle('per_lap') - saved)
        result, stops = None, expected
        if why != 'kürzeres Tanken':
            stops, window = _window(worst, worst.per_lap - saved)
        if not stops or expected is not None and expected < (first['stops'] if first else 1):
            problem = 'die nötige Ersparnis spart schon einen Stopp'
        elif why == 'kürzeres Tanken':
            result, problem = evaluate(race, first['laps'], saved)
        else:
            result, problem = _from(race, lap or window[1], stops, saved)
        if result:
            result.update(window=window, why=why)
            if why != 'kürzeres Tanken' or window != first['window'] or not _useless(result, [first]):
                return result, None
            problem = 'nicht schneller als ein Plan mit weniger Sparen'
        reason = reason or problem
    return None, reason


def _most(worst, stops):
    """The most litres per lap with which `stops` stops are enough."""
    per_lap, needed = worst.per_lap, _window(worst, worst.per_lap)[0]
    if stops and needed is None:
        # Not even the first stop is reached, or no lap done on a full tank.
        per_lap = min(worst.fuel, worst.capacity) - worst.reserve
        needed = _window(worst, per_lap)[0]
    while needed is None or needed > stops:
        less = saving(worst.fuel, per_lap, worst.laps_left, worst.capacity, worst.reserve, worst.refuel)
        per_lap, needed = per_lap - less['saving'], less['stops']
    return per_lap


def variants(race):
    """{'A': plan or None, 'B': ..., 'C': ..., 'reasons': {name: why it is missing}}

    `gain` is the seconds a plan is expected to save against A, None where one
    of the times is not known; only with `better` is it more than the
    uncertainty of both. Where the rule of service is not known it is what both
    rules agree on, and None where one calls the plan faster, the other slower.
    """
    fuel, per_lap = race.middle('fuel'), race.middle('per_lap')
    now = plan(fuel, per_lap, race.laps_left, race.capacity, race.reserve, race.refuel)
    out, reasons = dict.fromkeys('ABC'), {}
    if now['stops'] is None:
        reasons['A'] = now['note']
    else:
        out['A'], reasons['A'] = _from(race, now['latest'], now['stops'])
        if now['stops']:
            out['A']['window'] = now['earliest'], now['latest']
    less = saving(fuel, per_lap, race.laps_left, race.capacity, race.reserve, race.refuel)
    if less['saving'] is None:
        reasons['B'] = reasons['C'] = less['note']
    elif end(known(race.fuel), -1) <= race.reserve:
        reasons['B'] = reasons['C'] = 'Tank am unteren Ende der Unsicherheit nicht über der Reserve'
    else:
        worst = replace(race, fuel=end(known(race.fuel), -1), per_lap=end(known(race.per_lap), 1))
        if race.refuel is True and race.capacity is not None and race.capacity > race.reserve:
            out['B'], reasons['B'] = _plan_b(race, worst, out['A'])
        else:
            reasons['B'] = now['note']
        most = _most(worst, now['stops'] - 1 if now['stops'] else 0)
        stops, window = _window(worst, most)
        out['C'], reasons['C'] = _from(race, window and window[1], stops, worst.per_lap - most)
        if out['C']:
            out['C'].update(window=window, why='ein Stopp weniger' if now['stops'] else 'ohne Stopp ins Ziel')
            if _useless(out['C'], [out[name] for name in 'AB' if out[name]]):
                out['C'], reasons['C'] = None, 'nicht schneller als ein Plan mit weniger Sparen'
    for name in 'BC':
        if out['A'] and out[name] and None not in (out['A']['time'], out[name]['time']):
            gains = [theirs[0] - ours[0] for ours, theirs in zip(out[name]['cases'], out['A']['cases'])]
            out[name].update(gain=min(gains, key=abs) if min(gains) * max(gains) >= 0 else None,
                             better=surely_faster(out[name], out['A']))
    out['reasons'] = {name: reason for name, reason in reasons.items() if reason}
    return out


def replan(race, laps, saved=0.0):
    """Whether to stay with the plan that stops at `laps`, counted from now.

    Returns (plan, changed, why). The plan is kept unless another one is
    better by more than the uncertainty of both and works out at the highest
    consumption, or the plan cannot be driven any more. Then the first variant
    that can takes its place and is held to the same rule.
    """
    found = variants(race)
    shown = [found[name] for name in 'ABC' if found[name]]
    current, reason = evaluate(race, laps, saved)
    base = current or (shown[0] if shown else None)
    if base is None:
        return None, True, reason
    faster = [other for other in shown if surely_faster(other, base)]
    better = [other for other in faster if other['robust'] is not False]
    if better:
        return min(better, key=lambda other: other['time']), True, reason or 'schneller um mehr als die Unsicherheit beider Pläne'
    return base, current is None, reason or (
        'Zeit unbekannt' if base['time'] is None else 'kein Vorteil über der Unsicherheit' if not faster
        else 'der schnellere Plan geht beim höchsten Verbrauch nicht auf')


def fresh_tyres(age, laps, tyre_time, gain, litres=None, rate=None, drive=None, service=UNKNOWN, base=0.0):
    """Net seconds a tyre change brings, for tyres `age` minutes old.

    `gain` is the measured seconds per lap of fresh tyres over the `laps` left
    after the change. With `litres` the change is made at a planned stop and
    costs what that stop then lasts longer; without it the change costs a stop
    of its own. `better` only where the whole range is a gain.
    """
    out = dict(net=None, low=None, high=None, better=False, note=None)
    gain, tyre_time, base, other = known(gain), known(tyre_time), known(base), known(drive if litres is None else rate)
    if age < TYRE_AGE:
        out['note'] = 'Reifen jünger als 30 Minuten'
    elif gain is None:
        out['note'] = 'Gewinn frischer Reifen nicht gemessen'
    elif None in (tyre_time, base, other) or litres is not None and end(other, -1) <= 0:
        out['note'] = 'Boxenzeiten fehlen'
    else:
        def net(rule, side):
            if litres is None:
                cost = end(other, -side) + end(base, -side) + end(tyre_time, -side)
            else:
                fuelling = litres / end(other, -side)
                cost = together(rule, fuelling, end(tyre_time, -side)) - fuelling
            return laps * end(gain, side) - cost
        nets = [[net(rule, side) for rule in RULES[service]] for side in (0, -1, 1)]
        out.update(net=sum(nets[0]) / len(nets[0]), low=min(nets[1]), high=max(nets[2]), better=min(nets[1]) > SAME)
    return out


def _usable(stops):
    """(refuelling seconds, tyres changed, standing, standing without service)
    of the measured stops that tell about the service: no repair, all known."""
    return [(stop['fuel_seconds'] or 0.0, bool(stop['tyres']), stop['standing'], stop['standing'] - stop['service'])
            for stop in stops if None not in (stop['tyres'], stop['standing'], stop['service'])
            and not stop.get('repair') and not stop.get('optional_repair')]


def _fits(usable, rule):
    """True where one tyre time brings the rule within HIT of every stop."""
    base = median(stop[3] for stop in usable)
    # The longest change no stop with tyres speaks against: what is too short
    # with it is too short with any.
    longest = HIT + min(standing - base - (fuelling if rule == SERIAL else 0)
                        for fuelling, tyres, standing, _ in usable if tyres)
    return longest >= 0 and all(abs(base + together(rule, fuelling, longest if tyres else 0.0) - standing) <= HIT + SAME
                                for fuelling, tyres, standing, _ in usable)


def find_service(stops):
    """How a car is serviced, from its measured stops: (PARALLEL, SERIAL or
    UNKNOWN, why it is unknown).

    `stops` are dicts with `standing`, `service` (seconds the service is on),
    `fuel_seconds`, `tyres`, and `repair` and `optional_repair` if measured.
    A stop with tyres is taken to change the same number of them each time.
    """
    usable = _usable(stops)
    if not any(fuelling and tyres for fuelling, tyres, _, _ in usable):
        return UNKNOWN, 'kein Stopp mit Tanken und Reifen'
    if not any(bool(fuelling) != tyres for fuelling, tyres, _, _ in usable):
        return UNKNOWN, 'kein Stopp mit nur Tanken oder nur Reifen'
    fitting = [rule for rule in RULES[UNKNOWN] if _fits(usable, rule)]
    if len(fitting) == 1:
        return fitting[0], None
    return UNKNOWN, ('beide Regeln treffen' if fitting else 'keine Regel trifft') + f' alle Stopps auf {number(HIT, 0)} s'


def service_parts(stops, rule):
    """(base, tyre time) of measured stops as Values, the median and the
    largest distance from it; None for what no stop tells.

    At the same time the tyres only show where they last longer than the
    refuelling by more than HIT, or where nothing is refuelled.
    """
    def spread(values):
        return Value(median(values), max(abs(value - median(values)) for value in values)) if values else None

    usable = _usable(stops)
    base = spread([stop[3] for stop in usable])
    return base, spread([standing - base.value - (fuelling if rule == SERIAL else 0)
                         for fuelling, tyres, standing, _ in usable
                         if tyres and (rule == SERIAL or not fuelling or standing - base.value - fuelling > HIT)])


def predict_standing(fuel_seconds, tyres, others, rule):
    """The standing time of a stop by one rule from the other stops of the
    car, None where they do not tell it."""
    base, tyre_time = service_parts(others, rule)
    if base is None or tyres and tyre_time is None:
        return None
    return base.value + together(rule, fuel_seconds or 0.0, tyre_time.value if tyres else 0.0)


def predict_stop(litres, tyres, others, service=UNKNOWN):
    """The loss of a stop from the parts measured at other stops of the same
    car and layout.

    `others` are dicts with `drive` (loss without standing), `rate` (litres
    per second), `tyre_time` and `base`, each None where that stop does not
    tell it; without any `base` it is 0. Taken are the medians, and the middle
    of both rules where the service is not known; the range comes from the
    extremes. Repairs and what is lost after the stop are not in it.
    """
    def parts(name):
        return [other[name] for other in others if other.get(name) is not None]

    drive, rate, tyre_time = parts('drive'), parts('rate') if litres else [1.0], parts('tyre_time') if tyres else [0.0]
    out = dict(loss=None, low=None, high=None, count=len(drive), note=None)
    if litres is None or tyres is None:
        out['note'] = 'Liter oder Reifenwunsch unbekannt'
        return out
    if not drive or not rate or not tyre_time:
        out['note'] = 'kein anderer Stopp mit ' + ('Durchfahrt' if not drive else 'Tankgeschwindigkeit' if not rate else 'Reifenzeit')
        return out
    base, rules = parts('base') or [0.0], RULES[service]
    out.update(loss=median(drive) + median(base) + sum(together(rule, litres / median(rate), median(tyre_time)) for rule in rules) / len(rules),
               low=min(drive) + min(base) + together(rules[0], litres / max(rate), min(tyre_time)),
               high=max(drive) + max(base) + together(rules[-1], litres / min(rate), max(tyre_time)))
    if 1 in (len(drive), litres and len(rate), tyres and len(tyre_time)):
        out['note'] = 'Einzelwert, Streuung unbekannt'
    return out


def check_stops(stops, service=UNKNOWN):
    """Each stop predicted from all the others. On top of the parts a stop has
    its `litres`, `tyres` (changed or not, None if not known) and the measured
    `loss`; `error` is predicted minus measured, None where one is missing."""
    results = []
    for index, stop in enumerate(stops):
        result = predict_stop(stop['litres'], stop['tyres'], stops[:index] + stops[index + 1:], service)
        result['error'] = None if None in (result['loss'], stop['loss']) else result['loss'] - stop['loss']
        results.append(result)
    return results


def number(value, digits=1):
    return f'{value:.{digits}f}'.replace('.', ',')


def report(race, found):
    """The variants as text. Nothing in it has been driven."""
    def span(seconds):
        tenths = round(seconds * 10)
        return f'{tenths // 600}:{tenths % 600 // 10:02d},{tenths % 10}'

    lines = ['Simulation: keiner dieser Pläne wurde gefahren. Runden zählen ab jetzt.']
    if race.middle('tyre_time'):
        lines.append('Tanken und Reifenwechsel: ' + race.service
                     + (', die Zeiten reichen von gleichzeitig bis nacheinander' if race.service == UNKNOWN else ''))
    for name in 'ABC':
        result = found[name]
        if result is None:
            lines.append(f"Plan {name}: entfällt – {found['reasons'][name]}")
            continue
        lines.append(f"Plan {name}" + (f" ({result['why']})" if result['why'] else ' (volle Pace)') + f": Stopps {result['stops']}")
        lines += [f'  Stopp am Ende von Runde {lap}: {number(litres)} l' for lap, litres in zip(result['laps'], result['litres'])]
        if result['window']:
            lines.append('  Fenster des ersten Stopps: Runde {} bis {}'.format(*result['window'])
                         + (', auch beim höchsten Verbrauch' if name != 'A' and result['robust'] and result['why'] != 'kürzeres Tanken' else ''))
        lines.append(f"  Verbrauch {number(result['per_lap'], 3)} l je Runde, gespart {number(result['saved'], 3)} l"
                     f" · im Ziel {number(result['left'])} l, Reserve {number(race.reserve)} l")
        if result['robust'] is not None:
            lines.append('  Geht auch beim höchsten Verbrauch und niedrigsten Tankstand auf: ' + ('ja' if result['robust'] else 'nein'))
        if result['time'] is None:
            lines.append(f'  Zeit bis ins Ziel: {UNKNOWN}')
        else:
            lines.append(f"  Zeit bis ins Ziel: {span(result['time'])} ({span(result['low'])} bis {span(result['high'])})")
        if result['gain'] is not None:
            certain = result['better'] or surely_faster(found['A'], result)
            lines.append(f"  Gegen Plan A: {number(abs(result['gain']))} s {'schneller' if result['gain'] >= 0 else 'langsamer'}, "
                         + ('mehr als die' if certain else 'innerhalb der') + ' Unsicherheit beider Pläne')
        elif name != 'A' and found['A'] and None not in (found['A']['time'], result['time']):
            lines.append('  Gegen Plan A: schneller oder langsamer, je nachdem ob Tanken und Reifen gleichzeitig laufen')
    return '\n'.join(lines)


def main(argv):
    def value(text):
        return Value(*map(float, text.split(':')))

    parser = argparse.ArgumentParser(prog='python -m engineer.strategy.plans',
                                     description='Pläne A, B und C. Messwerte als Zahl oder Zahl:Halbbreite, etwa 3:0.05.')
    parser.add_argument('fuel', type=value, help='Tank in l')
    parser.add_argument('per_lap', type=value, help='Verbrauch in l je Runde')
    parser.add_argument('laps_left', type=int, help='Runden bis ins Ziel')
    parser.add_argument('--capacity', type=float, help='Tankvolumen in l')
    parser.add_argument('--reserve', type=float, default=0.0, help='Reserve in l')
    parser.add_argument('--refuel', choices=('ja', 'nein'), help='Betankung erlaubt; ohne Angabe ungeklärt')
    parser.add_argument('--limit', type=float, help='Sparpotenzial in l je Runde')
    parser.add_argument('--lap-time', type=value, help='Rundenzeit in s')
    parser.add_argument('--drive', type=value, help='Verlust der Durchfahrt in s')
    parser.add_argument('--rate', type=value, help='Tankgeschwindigkeit in l je s')
    parser.add_argument('--tyre-time', type=value, default=0.0, help='Reifenwechsel in s, ohne Angabe keiner')
    parser.add_argument('--service', choices=tuple(RULES), default=UNKNOWN, help='Tanken und Reifenwechsel')
    parser.add_argument('--base', type=value, default=0.0, help='Stand ohne Service in s')
    parser.add_argument('--price', type=value, help='Preis des Sparens in s je Runde und l')
    inputs = vars(parser.parse_args(argv))
    inputs['refuel'] = {'ja': True, 'nein': False, None: None}[inputs['refuel']]
    race = Race(**inputs)
    print(report(race, variants(race)))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
