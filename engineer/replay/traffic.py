"""Measure the forecast of the other cars on a recorded race.

    python -m engineer.replay.traffic <session folder> [<file for the single cases>]
"""

import csv
import sys
from pathlib import Path

import numpy as np

from engineer.replay.race import RACING
from engineer.strategy.traffic import CHANNELS, DRIVING, JUMP, SECTORS, STATES, UNSEEN, Traffic
from telemetry.channel_archive import ChannelArchive

EVERY = 5               # seconds between two forecasts
HORIZONS = (10, 30, 60)
METHODS = ('Letzte Runde', 'Abstand bleibt', 'Sektorprofil')
CLEAR, RACE_END, NOT_REACHED = 'frei', 'Rennende', 'nicht erreicht'


def forecasts(traffic, car, seconds):
    """Progress by every method, NaN where a method has no answer.

    The two references: the car goes on evenly at the speed of its last lap,
    or it moves as far as the own car does at the speed of its last lap.
    """
    start, own = traffic.progress[car], traffic.own
    by_profile = traffic.ahead(car, seconds)
    return (float(start + seconds / traffic.lap[car]),
            float(start + seconds / traffic.lap[own]) if traffic.state[own] == DRIVING else np.nan,
            np.nan if by_profile is None else by_profile)


def passage(now, progress, rows, place):
    """When the car passed a place between two neighbouring samples in which
    it was seen; `rows` are the candidates for the later one."""
    if not len(rows) or rows[0] == 0:
        return np.nan
    k = rows[0]
    step = progress[k] - progress[k - 1]
    if not 0 < step < JUMP:
        return np.nan
    return now[k - 1] + (place - progress[k - 1]) / step * (now[k] - now[k - 1])


def drive(data, hz=60):
    """Feed the race to Traffic state by state. Forecasts and gaps are taken
    while the race is under way, at the first state of every 5 seconds."""
    racing = np.asarray(data['SessionState']) == RACING
    if not racing.any():
        raise ValueError('In der Sitzung läuft kein Rennen')
    traffic, progress, state, made, gaps = Traffic(hz), [], [], [], []
    channels = {name: data[name] for name in CHANNELS}
    due = None
    for row in range(len(racing)):
        traffic.feed({name: values[row] for name, values in channels.items()})
        progress.append(np.where(traffic.state == UNSEEN, np.nan, traffic.progress))
        state.append(traffic.state)
        if not racing[row] or (due is not None and traffic.tick < due):
            continue
        due = (traffic.tick if due is None else due) + EVERY * hz
        cars = np.flatnonzero((traffic.state == DRIVING) & ~np.isnan(traffic.progress))
        for car in cars:
            made += [(row, int(car), h, forecasts(traffic, car, h)) for h in HORIZONS]
            others = cars[cars != car]
            if len(others):
                distance = (traffic.progress[others] - traffic.progress[car]) % 1
                front = int(others[distance.argmin()])
                gaps.append((row, int(car), front, traffic.gap(car, front)))
    now = np.asarray(data['SessionTick']).astype(np.int64) / hz
    return traffic, now, np.array(progress), np.array(state), made, gaps


def judge(now, progress, state, made, end):
    """Hold every forecast against what the car did later.

    The error is the time the car needed to the predicted progress minus the
    horizon: positive if it got there later than predicted. The outcome is
    the first thing other than driving that happened to the car until the
    horizon was over and it had passed every predicted place.
    """
    cases = []
    for row, car, horizon, predicted in made:
        way, over = progress[:, car], now[row] + horizon
        reached = [passage(now, way, row + np.flatnonzero(way[row:] >= place)[:1], place)
                   if place == place else np.nan for place in predicted]
        open_end = any(place == place and time != time for place, time in zip(predicted, reached))
        last = len(now) if open_end else np.searchsorted(now, max([over] + [t for t in reached if t == t])) + 1
        other = np.flatnonzero(state[row:last, car] != DRIVING)
        k = int(np.searchsorted(now, over))
        if over > now[end]:
            outcome, real = RACE_END, np.nan
        else:
            outcome = (STATES[state[row + other[0], car]] if len(other)
                       else NOT_REACHED if open_end else CLEAR)
            real = way[k - 1] + (over - now[k - 1]) / (now[k] - now[k - 1]) * (way[k] - way[k - 1])
        cases.append({'row': row, 'car': car, 'horizon': horizon, 'outcome': outcome,
                      'start': float(way[row]), 'real': float(real), 'predicted': predicted,
                      'errors': tuple(float(t - now[row] - horizon) for t in reached)})
    return cases


def judge_gaps(now, progress, gaps):
    """The gap told at the time against the two passages of the same place in
    the recording, both between neighbouring samples."""
    out = []
    for row, car, front, told in gaps:
        place = progress[row, car] + np.floor(progress[row, front] - progress[row, car])
        way = progress[:row + 1, front]
        rows = np.flatnonzero((way[:-1] < place) & (way[1:] >= place)) + 1
        real = now[row] - passage(now, way, rows[-1:], place)
        out.append((None if told is None else told[1], real))
    return out


def measure(data, hz=60):
    missing = [name for name in (*CHANNELS, 'SessionState') if name not in data]
    if missing:
        raise ValueError('Der Verkehr ist nicht auswertbar, es fehlt ' + ', '.join(missing))
    traffic, now, progress, state, made, gaps = drive(data, hz)
    end = int(np.flatnonzero(np.asarray(data['SessionState']) == RACING)[-1])
    return {'traffic': traffic, 'progress': progress, 'state': state, 'end': end,
            'cases': judge(now, progress, state, made, end), 'gaps': judge_gaps(now, progress, gaps)}


def spread(errors):
    size = np.abs(errors)
    return f'{np.median(size):>9.3f}{np.percentile(size, 90):>9.3f}{size.max():>9.2f}{np.median(errors):>+9.3f}'


def report(result):
    cases = result['cases']
    lines = [
        'Fehler in Sekunden = Zeit, die das Auto bis zum vorhergesagten Fortschritt wirklich brauchte,',
        'minus Horizont. Positiv: es kam später an als vorhergesagt. Median, 90 % und Größter vom Betrag.',
        f'Vorhersagen alle {EVERY} s im laufenden Rennen, nur für Autos, die in dem Moment fahren.',
        'Letzte Runde: Fortschritt + Horizont / letzte Rundenzeit des Autos.',
        'Abstand bleibt: Fortschritt + Horizont / letzte Rundenzeit des eigenen Autos.',
        f'Sektorprofil: jeder der {SECTORS} Sektoren so schnell wie beim letzten sauberen Durchfahren.',
        'Ausgang: was dem Auto als Erstes geschah, bis der Horizont vorbei und jeder vorhergesagte Ort',
        'erreicht war. frei = es fuhr durchgehend. Rennende = der Horizont reicht über das Rennen hinaus.',
        '', 'Ausgang der Fälle', f"{'Horizont':>8}  " + f"{'Ausgang':<16}{'Fälle':>7}" +
        ''.join(f'{"mit " + m:>20}' for m in METHODS),
    ]
    for horizon in HORIZONS:
        at = [c for c in cases if c['horizon'] == horizon]
        for outcome in (CLEAR, *STATES[1:], RACE_END, NOT_REACHED):
            some = [c for c in at if c['outcome'] == outcome]
            if some:
                lines.append(f'{horizon:>6} s  {outcome:<16}{len(some):>7}' + ''.join(
                    f'{sum(c["predicted"][m] == c["predicted"][m] for c in some):>20}' for m in range(len(METHODS))))
    for title, chosen in (
            ('Fehler, freie Fälle mit einer Vorhersage aus allen Verfahren', lambda c, m: not np.isnan(c['errors']).any()),
            ('Fehler, freie Fälle, jedes Verfahren mit allen seinen Vorhersagen', lambda c, m: c['errors'][m] == c['errors'][m])):
        lines += ['', title, f"{'Horizont':>8}  {'Verfahren':<16}{'Fälle':>7}{'Median':>9}{'90 %':>9}{'Größter':>9}{'mit Vz.':>9}"]
        for horizon in HORIZONS:
            for m, method in enumerate(METHODS):
                errors = [c['errors'][m] for c in cases
                          if c['horizon'] == horizon and c['outcome'] == CLEAR and chosen(c, m)]
                lines.append(f'{horizon:>6} s  {method:<16}{len(errors):>7}' + (spread(np.array(errors)) if errors else ''))
    lines += ['', 'Fehler der Fälle, in denen das Auto nicht durchgehend fuhr (Sektorprofil, soweit der Ort erreicht wurde)',
              f"{'Horizont':>8}  {'Ausgang':<16}{'Fälle':>7}{'Median':>9}{'90 %':>9}{'Größter':>9}{'mit Vz.':>9}"]
    for horizon in HORIZONS:
        for outcome in STATES[1:]:
            errors = [c['errors'][-1] for c in cases if c['horizon'] == horizon and c['outcome'] == outcome
                      and c['errors'][-1] == c['errors'][-1]]
            if errors:
                lines.append(f'{horizon:>6} s  {outcome:<16}{len(errors):>7}{spread(np.array(errors))}')
    told = [(t, real) for t, real in result['gaps'] if t is not None and real == real]
    lines += ['', 'Abstand zum nächsten Auto davor auf der Strecke, gegen die gemessenen Durchfahrten derselben Stelle',
              f"Fälle {len(result['gaps'])}, ohne Abstand {sum(t is None for t, _ in result['gaps'])}, verglichen {len(told)}"]
    if told:
        lines += [f"{'':>8}  {'':<16}{'Fälle':>7}{'Median':>9}{'90 %':>9}{'Größter':>9}{'mit Vz.':>9}",
                  f"{'':>8}  {'Fehler in s':<16}{len(told):>7}{spread(np.array([t - real for t, real in told]))}"]
    return '\n'.join(lines)


def write_cases(result, data, path):
    with Path(path).open('w', encoding='utf-8', newline='') as stream:
        out = csv.writer(stream, lineterminator='\n')
        out.writerow(['Zeit_s', 'Tick', 'Auto', 'Horizont_s', 'Ausgang', 'Fortschritt', 'Fortschritt_wirklich',
                      *(f'Vorhersage {m}' for m in METHODS), *(f'Fehler_s {m}' for m in METHODS)])
        shown = lambda value, places: '' if value != value else f'{value:.{places}f}'
        for c in result['cases']:
            out.writerow([f"{data['SessionTime'][c['row']]:.3f}", int(data['SessionTick'][c['row']]), c['car'],
                          c['horizon'], c['outcome'], shown(c['start'], 6), shown(c['real'], 6),
                          *(shown(p, 6) for p in c['predicted']), *(shown(e, 4) for e in c['errors'])])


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
            raise ValueError('Der Verkehr ist nicht auswertbar, es fehlt ' + ', '.join(missing))
        session = archive['SessionNum']
        inside = session == session[-1]
        data = {name: archive[name][inside] for name in (*CHANNELS, 'SessionState')}
        result = measure(data)
    except ValueError as e:
        print(e)
        return 1
    print(f'Aufzeichnung: {folder.name}')
    print(f'Sitzung {int(session[-1])}, die letzte der Aufzeichnung. Welcher Art sie ist, steht nicht in den Kanälen.')
    print(report(result))
    if len(argv) == 2:
        write_cases(result, data, argv[1])
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
