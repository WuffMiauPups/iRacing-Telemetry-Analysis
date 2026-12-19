"""Measure the forecast of the return after a stop on a recorded race.

    python -m engineer.replay.rejoin <session folder> [<file for the single cases>]
"""

import copy
import csv
import sys
from pathlib import Path

import numpy as np

from engineer.replay.race import RACING
from engineer.strategy.rejoin import comeback, describe, free_gap, neighbours, next_at, passing, rejoin
from engineer.strategy.traffic import CHANNELS, DRIVING, JUMP, PIT, STANDING, UNSEEN, Traffic
from telemetry.channel_archive import ChannelArchive

EVERY = 30               # seconds between two imagined stops of a car
LOSSES = (20., 28., 40.)
ASSUMED = (28., 8.)      # loss and uncertainty before the real stop: assumed, not measured
BACK = .1                # laps after the pit exit at which a stopped car counts as back
WAY = .178               # laps from an imagined stop to the return, as from the entry of the real one
METHODS = ('Sektorprofil', 'Abstand bleibt')
CLEAR_RUN, STOPPED, CAME = 'frei', 'hielt/verschwand', 'kam dazu'
NO_FORECAST, NOT_DRIVEN, RACE_END = 'ohne eigene Vorhersage', 'Auto fuhr nicht durch', 'Rennende'
QUANTITIES = ('Strecke vorn', 'Strecke hinten', 'Rang vorn', 'Rang hinten', 'Platz', 'Platz Klasse')


def as_now(traffic, car):
    """The simple reference: the others move as far as this car would without a stop."""
    def when(traffic, other, place):
        return passing(traffic, car, traffic.progress[car] + place - traffic.progress[other])
    return when


def drive(data, hz=60):
    """Feed the race to Traffic state by state. Imagined stops are forecast
    every 30 s; at each way into the pit lane a copy of the state is kept."""
    racing = np.asarray(data['SessionState']) == RACING
    if not racing.any():
        raise ValueError('In der Sitzung läuft kein Rennen')
    traffic, progress, state, entries, made, due = Traffic(hz), [], [], {}, [], None
    channels = {name: data[name] for name in CHANNELS}
    for row in range(len(racing)):
        traffic.feed({name: values[row] for name, values in channels.items()})
        progress.append(traffic.progress.copy())
        state.append(traffic.state)
        if not racing[row]:
            continue
        if row:
            for car in np.flatnonzero((state[-1] == PIT) & (state[-2] == DRIVING)):
                entries[int(car), row] = copy.deepcopy(traffic)
        if due is not None and traffic.tick < due:
            continue
        due = (traffic.tick if due is None else due) + EVERY * hz
        for car in map(int, np.flatnonzero((traffic.state == DRIVING) & ~np.isnan(traffic.progress))):
            place = float(traffic.progress[car]) + WAY
            made += [(row, car, place, loss, (comeback(traffic, car, place, loss),
                                              comeback(traffic, car, place, loss, when=as_now(traffic, car))))
                     for loss in LOSSES]
    return {'now': np.asarray(data['SessionTick']).astype(np.int64) / hz, 'progress': np.array(progress).T,
            'state': np.array(state).T, 'classes': traffic.classes, 'end': int(np.flatnonzero(racing)[-1]),
            'entries': entries, 'made': made}


def crossings(run, car, place):
    """When the car passed the place on any lap until the end of the race:
    (earliest, latest, whether it was the lap of `place`). The two are the
    same unless it was out of sight on the way. Being put somewhere else in
    sight is no passing."""
    way, state, now = run['progress'][car, :run['end'] + 1], run['state'][car], run['now']
    lap = np.floor(way - place)
    found = []
    for k in np.flatnonzero(lap[1:] > lap[:-1]) + 1:
        step, mine = way[k] - way[k - 1], bool(lap[k - 1] < 0 <= lap[k])
        if UNSEEN in state[k - 1:k + 1]:
            found.append((float(now[np.flatnonzero(state[:k] != UNSEEN)[-1]]), float(now[k]), mine))
        elif step < JUMP:
            time = float(now[k] - (way[k] - place - lap[k]) / step * (now[k] - now[k - 1]))
            found.append((time, time, mine))
    return found


def real_gaps(passings, moment):
    """neighbours() of what was recorded. A side is (None, NaN) if a passing
    out of sight may have been nearer. Entries are (car, earliest, latest)."""
    gaps = neighbours([(car, early) for car, early, late in passings if early == late], moment)
    vague = [(early, late) for car, early, late in passings if early != late]
    reach = [gap[1] if gap else np.inf for gap in gaps]
    hidden = (any(early <= moment and late > moment - reach[0] for early, late in vague),
              any(late > moment and early < moment + reach[1] for early, late in vague))
    return tuple((None, np.nan) if hide else gap for hide, gap in zip(hidden, gaps))


def truth(run, car, place, passes, moment):
    """Rank and gaps the car has if it reaches the place at that moment while
    the others do what they did. On the road are those that drive or stand
    there at that moment."""
    row = int(np.searchsorted(run['now'], moment, 'right')) - 1
    mates = {o for o in passes if run['classes'][o] == run['classes'][car]}
    past = [o for o in passes if run['progress'][o, row] >= place]
    by_rank = [(o, early, late) for o in passes for early, late, mine in passes[o] if mine]
    road = [(o, early, late) for o in passes if run['state'][o, row] in (DRIVING, STANDING)
            for early, late, _ in passes[o]]
    return {'row': row, 'road': real_gaps(road, moment),
            'free': free_gap([(o, early) for o, early, late in road if early == late], moment),
            'all': {'rank': 1 + len(past), 'gaps': real_gaps(by_rank, moment)},
            'class': {'rank': 1 + len(mates.intersection(past)),
                      'gaps': real_gaps([p for p in by_rank if p[0] in mates], moment)}}


def errors(found, real):
    """Forecast minus recording for each quantity, NaN where one of the two
    is missing or the forecast rank is a range."""
    out = []
    for told, was in zip((*found['road'], *found['all']['gaps']), (*real['road'], *real['all']['gaps'])):
        out.append(told[1] - was[1] if told and was else np.nan)
    for part in ('all', 'class'):
        best, worst = found[part]['rank']
        out.append(float(best - real[part]['rank']) if best == worst else np.nan)
    return out


def others(run, car):
    return [o for o in range(len(run['progress'])) if o != car and not np.isnan(run['progress'][o]).all()]


def arrival(run, car, place, row):
    """When the car really reached the place after that row, NaN if not seen."""
    return next((early for early, late, mine in crossings(run, car, place)
                 if mine and early == late >= run['now'][row]), np.nan)


def halted(run, cars, row, until):
    """The cars that drove in that row and did anything else up to another."""
    return [o for o in cars if run['state'][o, row] == DRIVING and (run['state'][o, row:until + 1] != DRIVING).any()]


def judge(run):
    """Every imagined stop against what the others did."""
    cases, passes, last = [], None, None
    for row, car, place, loss, found in run['made']:
        case = {'row': row, 'car': car, 'loss': loss, 'found': found, 'outcome': NO_FORECAST, 'real': None}
        cases.append(case)
        if found[0] is None:
            continue
        if (row, car) != last:
            last, there = (row, car), arrival(run, car, place, row)
            passes = {o: crossings(run, o, place) for o in others(run, car)}
        upto = int(np.searchsorted(run['now'], there)) if there == there else run['end']
        if (run['state'][car, row:upto + 1] != DRIVING).any():
            case['outcome'] = NOT_DRIVEN
            continue
        if not there + loss <= run['now'][run['end']]:
            case['outcome'] = RACE_END
            continue
        real = case['real'] = truth(run, car, place, passes, there + loss)
        stretch = run['state'][list(passes), row:real['row'] + 1]
        case['outcome'] = (STOPPED if halted(run, passes, row, real['row'])
                           else CAME if (stretch[stretch[:, 0] != DRIVING] == DRIVING).any() else CLEAR_RUN)
        case['errors'] = tuple(errors(f, real) for f in found)
    return cases


def real_stops(run):
    """Stops of cars that drove a whole lap before and after one: (car, row
    of the entry, row of the exit)."""
    found = []
    for car, row in run['entries']:
        way, pit = run['progress'][car, :run['end'] + 1], run['state'][car, :run['end'] + 1] == PIT
        out = row + int(np.argmin(pit[row:]))
        around = (way >= way[row] - 1) & (way <= way[out] + 1)
        around[row:out] = False
        if pit[out] or way[out] + 1 > way[-1] or way[row] - 1 < np.nanmin(way) or (pit & around).any():
            continue
        found.append((car, row, out))
    return found


def measure(data, hz=60):
    missing = [name for name in (*CHANNELS, 'SessionState') if name not in data]
    if missing:
        raise ValueError('Die Rückkehr ist nicht auswertbar, es fehlt ' + ', '.join(missing))
    run = drive(data, hz)
    stops = []
    for car, row, out in real_stops(run):
        traffic = run['entries'][car, row]
        share = float(run['progress'][car, out] + BACK) % 1
        place = next_at(traffic, car, share)
        there, alone = arrival(run, car, place, row), passing(traffic, car, place)
        stop = {'car': car, 'row': row, 'out': out, 'place': place, 'way': place - float(run['progress'][car, row])}
        stops.append(stop)
        if alone is None or there != there:
            continue
        stop['loss'] = there - run['now'][row] - alone
        stop['real'] = truth(run, car, place, {o: crossings(run, o, place) for o in others(run, car)}, there)
        stop['halted'] = halted(run, others(run, car), row, stop['real']['row'])
        stop['after'] = rejoin(traffic, car, share, max(stop['loss'], 0.))[1]
        stop['before'] = rejoin(traffic, car, share, *ASSUMED)
        stop['reference'] = [comeback(traffic, car, place, loss, when=as_now(traffic, car))
                             for loss in (max(stop['loss'], 0.), ASSUMED[0])]
    return {'run': run, 'stops': stops, 'cases': judge(run)}


def number(value, places=2, sign=''):
    return '–' if value != value else f'{value:{sign}.{places}f}'


def stop_report(run, stop, tick):
    lines = [f"Auto {stop['car']}: Einfahrt Tick {tick[stop['row']]}, Ausfahrt Tick {tick[stop['out']]}, zurück bei "
             f"Fortschritt {stop['place']:.3f}, {stop['way']:.3f} Runden nach der Einfahrt."]
    if 'real' not in stop:
        return lines + ['Keine Vorhersage oder die Rückkehr ist nicht aufgezeichnet.']
    real = stop['real']
    side = lambda gap: 'niemand' if not gap else '–' if gap[0] is None else f'Auto {gap[0]} {gap[1]:.2f} s'
    free = real['free']
    lines += [f"Gemessener Verlust {stop['loss']:.2f} s: Einfahrt bis zu diesem Ort minus dieselbe Strecke im Sektorprofil "
              'des Autos bei der Einfahrt.',
              f"Wirklich: Platz {real['all']['rank']}, Klasse {real['class']['rank']}; auf der Strecke vorn "
              f"{side(real['road'][0])}, hinten {side(real['road'][1])}; nach Rang vorn {side(real['all']['gaps'][0])}, "
              f"hinten {side(real['all']['gaps'][1])}; freie Lücke " +
              (f'nach {free:g} s mehr.' if free is not None else 'keine.'),
              'Andere Autos, die bis dahin hielten oder verschwanden (nicht vorhersehbar): ' +
              (', '.join(f'Auto {o}' for o in stop['halted']) or 'keines') + '.',
              f'Die {ASSUMED[0]:g} ± {ASSUMED[1]:g} s in B sind vorgegeben, nicht aus diesem Rennen vor dem Stopp gemessen.', '']
    named = [('A  mit dem gemessenen Verlust. RÜCKSCHAU: bei der Einfahrt war er nicht bekannt, die eigene Ankunft '
              'stimmt deshalb von selbst.', stop['after'])]
    named += [(f'B  Annahme vor dem Stopp: {ASSUMED[0]:g} s, Standzeit unbekannt, deshalb ± {ASSUMED[1]:g} s. {which}', f)
              for which, f in zip(('Unteres Ende.', 'Erwartet.', 'Oberes Ende.'), stop['before'])]
    named += [(f"Referenz „Abstand bleibt“ mit {which}", f)
              for which, f in zip(('dem gemessenen Verlust (Rückschau)', f'{ASSUMED[0]:g} s'), stop['reference'])]
    for title, found in named:
        lines += [title, describe(found), '  Fehler (Vorhersage minus wirklich): ' + ', '.join(
            f'{name} {number(e, 0 if name.startswith("Platz") else 2, "+")}' + ('' if name.startswith('Platz') else ' s')
            for name, e in zip(QUANTITIES, errors(found, real))), '']
    return lines


def report(result, tick):
    run, cases = result['run'], result['cases']
    lines = ['(a) Wirkliche Stopps: eingefahren, gehalten oder durchgefahren, davor und danach je eine Runde gefahren.',
             f'Ort der Rückkehr: {BACK:g} Runden nach der Ausfahrt, nicht der Boxenausgang selbst. Der Ort der Ausfahrt '
             'ist aus der Aufzeichnung genommen.']
    if len(result['stops']) == 1:
        lines.append('EINZELFALL: ein Stopp. Daraus folgt keine allgemeine Genauigkeit.')
    lines.append('' if result['stops'] else 'Keiner in dieser Aufzeichnung.')
    for stop in result['stops']:
        lines += stop_report(run, stop, tick)
    lines += [
        '(b) SIMULATION: gedachte Stopps. Keiner davon hat stattgefunden.',
        f'Alle {EVERY} s im laufenden Rennen für jedes Auto, das fährt: es verliert ab jetzt 20, 28 oder 40 s und ist',
        f'{WAY:g} Runden weiter zurück (so weit wie beim wirklichen Stopp von der Einfahrt an), als läge die Boxengasse hier.',
        'Istwert: das Auto kommt dort um genau den Verlust später an, als es wirklich ankam. Die anderen Autos',
        'fahren, wie sie gefahren sind. Dass sie auf den Stopp reagiert hätten, ist nicht enthalten.',
        'Wer in dem Moment nicht sichtbar oder in der Boxengasse ist, zählt im Istwert nicht als auf der Strecke, beim',
        'Platz mit dem zuletzt gesehenen Fortschritt. Ob ein nicht sichtbares Auto dort fuhr, ist nicht bekannt.',
        'Abstand bleibt: jedes andere Auto kommt so weit, wie das gedachte Auto ohne Stopp gekommen wäre.',
        'Die Fälle überlappen sich und sind nicht unabhängig.', '',
        f"{'Verlust':>7}  {'Ausgang':<24}{'Fälle':>7}{'ohne Vorhersage für':>21}{'Platz nur als':>15}",
        f"{'':>7}  {'':<24}{'':>7}{'mind. ein Auto':>21}{'Bereich':>15}"]
    for loss in LOSSES:
        at = [c for c in cases if c['loss'] == loss]
        for outcome in (CLEAR_RUN, STOPPED, CAME, RACE_END, NOT_DRIVEN, NO_FORECAST):
            some = [c for c in at if c['outcome'] == outcome]
            if some:
                share = lambda key: '–' if outcome == NO_FORECAST else \
                    f"{sum(bool(c['found'][0][key]) for c in some)} = {np.mean([bool(c['found'][0][key]) for c in some]):.0%}"
                lines.append(f"{loss:>5.0f} s  {outcome:<24}{len(some):>7}{share('unknown'):>21}{share('unclear'):>15}")
    lines += ['', 'frei = kein anderes Auto hielt, verschwand oder kam dazu, bis das gedachte Auto zurück war.',
              'hielt/verschwand = ein anderes fahrendes Auto war dazwischen in der Boxengasse, stand oder war nicht sichtbar.',
              'kam dazu = ein Auto, das beim gedachten Stopp nicht fuhr, fuhr dazwischen wieder.',
              'Das steht erst hinterher fest. Eine Trefferquote gibt es für gedachte Stopps nicht.', '',
              'Fehler als Betrag, Lücken in Sekunden, Platz in Plätzen. Nur Fälle mit Wert aus beiden Verfahren und Istwert.',
              'Lücke zum nächsten Auto vorn und hinten, gleich welches es ist. Plätze nur, wo die Vorhersage einen nennt.']
    for which, quantity in enumerate(QUANTITIES):
        lines += ['', quantity, f"{'Verlust':>7}  {'Ausgang':<18}{'Fälle':>6}" +
                  ''.join(f'{m + " Median":>24}{"90 %":>8}' for m in METHODS)]
        for loss in LOSSES:
            for outcome in (CLEAR_RUN, STOPPED, CAME):
                pairs = np.abs([[e[which] for e in c['errors']] for c in cases
                                if c['loss'] == loss and c['outcome'] == outcome]).reshape(-1, 2)
                pairs = pairs[~np.isnan(pairs).any(axis=1)]
                if len(pairs):
                    lines.append(f'{loss:>5.0f} s  {outcome:<18}{len(pairs):>6}' + ''.join(
                        f'{np.median(p):>24.2f}{np.percentile(p, 90):>8.2f}' for p in pairs.T))
    return '\n'.join(lines)


def write_cases(result, data, path):
    with Path(path).open('w', encoding='utf-8', newline='') as stream:
        out = csv.writer(stream, lineterminator='\n')
        out.writerow(['Simulation', 'Zeit_s', 'Tick', 'Auto', 'Verlust_s', 'Ausgang', 'ohne Vorhersage', 'Platz offen um',
                      'Platz', 'Platz bis', 'Platz wirklich', *(f'{q} {w}' for q in QUANTITIES[:4] for w in
                                                                ('Auto', 's', 'Auto wirklich', 's wirklich')),
                      *(f'Fehler {m} {q}' for m in METHODS for q in QUANTITIES)])
        gap = lambda g: ['', ''] if not g or g[0] is None else [g[0], f'{g[1]:.3f}']
        for c in result['cases']:
            found, real = c['found'][0], c['real']
            row = ['gedachter Stopp', f"{data['SessionTime'][c['row']]:.3f}", int(data['SessionTick'][c['row']]), c['car'],
                   f"{c['loss']:g}", c['outcome']]
            if found:
                row += [' '.join(map(str, found['unknown'])), ' '.join(map(str, found['unclear'])), *found['all']['rank'],
                        real['all']['rank'] if real else '']
                for k in range(4):
                    row += gap((*found['road'], *found['all']['gaps'])[k])
                    row += gap((*real['road'], *real['all']['gaps'])[k] if real else None)
            if real:
                row += ['' if e != e else f'{e:.3f}' for part in c['errors'] for e in part]
            out.writerow(row)


def main(argv):
    if len(argv) not in (1, 2):
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    folder = Path(argv[0])
    if len(argv) == 2 and Path(argv[1]).resolve().is_relative_to(folder.resolve()):
        print('Die Ausgabe darf nicht in der Aufzeichnung liegen')
        return 2
    archive = ChannelArchive.find(folder)
    if archive is None:
        print(f'Keine Kanalaufzeichnung in {folder}')
        return 1
    try:
        missing = [name for name in (*CHANNELS, 'SessionState', 'SessionNum') if name not in archive]
        if missing:
            raise ValueError('Die Rückkehr ist nicht auswertbar, es fehlt ' + ', '.join(missing))
        session = archive['SessionNum']
        data = {name: archive[name][session == session[-1]] for name in (*CHANNELS, 'SessionState')}
        result = measure(data)
    except ValueError as e:
        print(e)
        return 1
    print(f'Aufzeichnung: {folder.name}')
    print(f'Sitzung {int(session[-1])}, die letzte der Aufzeichnung. Autos nur mit ihrem Index.')
    print()
    print(report(result, np.asarray(data['SessionTick']).astype(int)))
    if len(argv) == 2:
        write_cases(result, data, argv[1])
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
