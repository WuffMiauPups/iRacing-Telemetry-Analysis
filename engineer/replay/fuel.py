"""Forecast the fuel left at the finish after every lap of a recorded race.

    python -m engineer.replay.fuel <.ibt file> [lap]
"""

import math
import sys
from pathlib import Path

import numpy as np

from engineer.replay.race import NEEDED, clock, race
from telemetry.recordings import read_ibt

UNLIMITED = 604800  # irsdk: the seconds on the clock of a session without a limit of time


def whole_laps(points):
    """The points from which every lap is a whole one: all of them, or all but
    a start past the line."""
    return points[1:] if 'behind' in points[0] else points


def counts(before, after):
    """Whether the lap between two points tells the fuel and the time of a lap:
    not one with pit road in it, nor one over which the tank did not fall."""
    return not after.get('pit') and before['fuel'] > after['fuel']


def forecast(points, remaining, limit):
    """The fuel left at the finish, judged at the last of `points`.

    `points` are the start and the line crossings driven so far, `remaining`
    the seconds left on the race clock at the last one and `limit` the laps the
    sim says are left there in a race over a number of laps, 32767 in one that
    is not. Fuel per lap is the mean over the whole laps that count, the pace is
    the fastest of the last three of them, so that one slow lap does not take
    laps off the race. The race is taken to end at the first own crossing after
    the clock has run out, so at least one lap is still to go, or with the laps
    of `limit` if that is sooner. It really ends with the leader's crossing,
    which often takes one lap more: that is what `rest_extra` is for. The time
    of a stop to come is not in it.

    The laps of `limit` are counted for the leader. A lapped car has as many to
    go as he does: at his pace it is over the line once after each of his crossings.

    Without a lap that counts the forecast is unknown. `counted` says whether
    the last lap does.
    """
    now, driven = points[-1], whole_laps(points)
    laps = list(zip(driven, driven[1:]))
    good = [counts(before, after) for before, after in laps]
    result = {'lap': len(points) - 1, 'index': now['index'], 'fuel': now['fuel'], 'remaining': remaining,
              'used': laps[-1][0]['fuel'] - now['fuel'] if laps else None, 'counted': bool(good and good[-1]),
              'per_lap': None, 'pace': None,
              'laps_left': None, 'rest': None, 'rest_extra': None}
    if any(good):
        # Laps that follow each other are taken from end to end.
        burnt, begin = 0.0, None
        for (before, after), counted, following in zip(laps, good, good[1:] + [False]):
            begin = before if begin is None else begin
            if counted and not following:
                burnt += begin['fuel'] - after['fuel']
            if not (counted and following):
                begin = None
        times = [after['time'] - before['time'] for (before, after), counted in zip(laps, good) if counted]
        per_lap, pace = burnt / sum(good), min(times[-3:])
        laps_left = max(1, min(math.ceil(remaining / pace), limit))
        result.update(per_lap=per_lap, pace=pace, laps_left=laps_left,
                      rest=now['fuel'] - laps_left * per_lap,
                      rest_extra=now['fuel'] - (laps_left + 1) * per_lap)
    return result


def replay(data, session, hz=60):
    """The race and one forecast per line crossing before the finish.

    Every forecast is made from the samples up to its crossing and from
    nothing later. Only afterwards is it compared with the whole recording:
    `lasted` says whether the fuel did last from there to the finish. It is
    False if the tank read empty on the way, True if the car finished without
    the tank ever rising, and None otherwise. The errors are forecast minus
    the fuel really left at the finish, so a positive error was too hopeful.
    """
    whole = race(data, session, hz)
    limits = 'SessionTimeRemain', 'SessionLapsRemainEx'
    missing = [name for name in limits if name not in data]
    if missing:
        raise ValueError('Die Prognose ist nicht rechenbar, es fehlt ' + ', '.join(missing))
    start, finish = whole['start'], whole['finish']

    rows = []
    for point in ([start] if start else []) + whole['laps']:
        upto = {name: np.asarray(data[name])[:point['index'] + 1] for name in NEEDED + limits}
        seen = race(upto, session, hz)
        if seen['finish']:
            break
        rows.append(forecast([seen['start']] + seen['laps'], *(upto[name][-1].item() for name in limits)))

    fuel = np.asarray(data['FuelLevel'], dtype=float)
    last = finish['index'] if finish else len(fuel) - 1
    for row in rows:
        span = fuel[row['index']:last + 1]
        if (span <= 0).any():
            lasted = False
        elif finish and not (np.diff(span) > 0).any():
            lasted = True
        else:
            lasted = None
        known = lasted and row['rest'] is not None
        row.update(lasted=lasted,
                   laps_left_real=len(whole['laps']) - row['lap'] if finish else None,
                   error=row['rest'] - finish['fuel'] if known else None,
                   error_extra=row['rest_extra'] - finish['fuel'] if known else None)
    return whole, rows


def settled(rows, key):
    """The lap from which every forecast answers as the last one does.

    The answer is whether the value under `key` is above zero. A forecast
    without a value ends the run; None if the last forecast has none.
    """
    lap = None
    for row in reversed(rows):
        if row[key] is None or (row[key] > 0) != (rows[-1][key] > 0):
            break
        lap = row['lap']
    return lap


def one_lap_more(whole, rows):
    """The fuel one lap more than the race had would have left.

    Reckoned, not driven: the fuel at the finish less the thirstiest whole lap
    of the race. None without one, and unless the fuel lasted from the start to
    the finish.
    """
    if not rows or not rows[0]['lasted']:
        return None
    chain = whole_laps([whole['start']] + whole['laps'])
    if len(chain) < 2:
        return None
    return whole['finish']['fuel'] - max(before['fuel'] - after['fuel'] for before, after in zip(chain, chain[1:]))


def decision(rows, lap):
    """What the forecast after `lap` said, and how much room it left."""
    row = next((row for row in rows if row['lap'] == lap and row['rest'] is not None), None)
    if row is None:
        raise ValueError(f'Zu Runde {lap} gibt es keine Prognose')

    def line(label, rest, laps):
        return (f"  {label} {rest:.3f} l, reicht {'ja' if rest > 0 else 'nein'}; "
                f"Spielraum {rest / laps:+.3f} l je Runde ({rest / laps / row['per_lap']:+.1%})")

    return [
        f"Nach Runde {lap}: Tank {row['fuel']:.3f} l, Mittel {row['per_lap']:.3f} l, {row['laps_left']} Runden noch",
        line('Zielrest', row['rest'], row['laps_left']),
        line('mit einer Runde mehr', row['rest_extra'], row['laps_left'] + 1),
        '  Spielraum: so viel darf der Verbrauch je Runde steigen, bis der Zielrest 0 ist.',
        '  Keine Empfehlung: den Verbrauch ohne Sparen kennt die Prognose nicht.',
    ]


def report(whole, rows):
    def cell(value, width, digits=3, signed=False):
        if value is None:
            return f'{"-":>{width}}'
        return f'{value:>{width}.{digits}f}' if not signed else f'{value:>+{width}.{digits}f}'

    def enough(value):
        return f'{"-" if value is None else "ja" if value > 0 else "nein":>8}'

    finish = whole['finish']
    judged = [row for row in rows if row['rest'] is not None and row['lasted'] is not None]
    lines = [
        'Zielrest tatsächlich: ' + (f"{finish['fuel']:.3f} l nach {len(whole['laps'])} Rennrunden"
                                    if finish else 'unbekannt, keine Zieldurchfahrt'),
        'Prognose an jeder Linienüberfahrt, nur aus den Daten bis dahin.',
        'Fehler = Prognose minus tatsächlicher Zielrest, positiv = zu optimistisch.',
        'Die Spalten real (Runden, die wirklich noch kamen) und Fehler stehen erst nach dem Rennen fest.',
        '',
        f"{'Runde':>5}{'Tank':>9}{'Ist':>8}{'Mittel':>8}{'Restzeit':>10}{'noch':>6}{'real':>6}"
        f"{'Zielrest':>10}{'Fehler':>9}{'reicht':>8}{'+1 Runde':>10}{'Fehler':>9}{'reicht':>8}",
    ]
    if whole['start'] and 'behind' in whole['start']:
        lines.insert(4, 'Runde 1 begann hinter der Linie; sie zählt als Runde, aber nicht zum Mittel.')
    if any(row['used'] is not None and not row['counted'] for row in rows):
        lines.insert(4, 'Runden mit Boxengasse oder ohne sinkenden Tank zählen nicht zum Mittel.')
    for row in rows:
        lines.append(
            f"{row['lap']:>5}{row['fuel']:>9.3f}{cell(row['used'], 8)}{cell(row['per_lap'], 8)}"
            f"{'-' if row['remaining'] >= UNLIMITED else clock(max(row['remaining'], 0)):>10}"
            f"{'-' if row['laps_left'] is None else row['laps_left']:>6}"
            f"{'-' if row['laps_left_real'] is None else row['laps_left_real']:>6}"
            f"{cell(row['rest'], 10)}{cell(row['error'], 9, signed=True)}{enough(row['rest'])}"
            f"{cell(row['rest_extra'], 10)}{cell(row['error_extra'], 9, signed=True)}{enough(row['rest_extra'])}")
    lines += [
        '',
        f'Prognosen: {len(rows)}, davon gegen den Ausgang beurteilbar: {len(judged)}',
        f'„reicht“ fälschlich: {sum(row["rest"] > 0 and not row["lasted"] for row in judged)}'
        + (' (zwangsläufig: von jeder beurteilten Prognose bis ins Ziel stieg der Tank nie und war nie leer)'
           if judged and all(row['lasted'] for row in judged) else ''),
        f'„reicht nicht“ fälschlich: {sum(row["rest"] <= 0 and row["lasted"] for row in judged)}',
        'Rundenzahl daneben: '
        + (str(sum(row['laps_left'] is not None and row['laps_left'] != row['laps_left_real'] for row in rows))
           if finish else 'unbekannt'),
        '',
    ]
    for label, key in (('reicht', 'rest'), ('reicht mit einer Runde mehr', 'rest_extra')):
        lap = settled(rows, key)
        lines.append(f'Aussage „{label}“: ' + ('keine' if lap is None else
                     f"zuletzt {'ja' if rows[-1][key] > 0 else 'nein'}, unverändert seit Runde {lap}"))
    more = one_lap_more(whole, rows)
    if more is None:
        lines.append('Eine Runde mehr: nicht beurteilbar')
    else:
        said = [row for row in rows if row['rest_extra'] is not None]
        lines += [
            f'Eine Runde mehr hätte {more:.3f} l gelassen '
            '(gerechnet, nicht gefahren: Zielrest minus teuerste Rennrunde).',
            'Aussage „reicht mit einer Runde mehr“ dagegen falsch: '
            f"{sum((row['rest_extra'] > 0) != (more > 0) for row in said)} von {len(said)}",
        ]
    # As printed, to three places; of equal errors the earliest lap is named.
    errors = [(round(row['error'], 3), row['lap']) for row in rows if row['error'] is not None]
    if errors:
        low, high = min(errors), max(errors, key=lambda error: (error[0], -error[1]))
        lines.append('Ja oder nein misst nicht, wie gut der Zielrest getroffen war: sein Fehler lag zwischen '
                     f'{low[0]:+.3f} l (Runde {low[1]}) und {high[0]:+.3f} l (Runde {high[1]}).')
    return '\n'.join(lines)


def main(argv):
    if not argv or len(argv) > 2 or not all(arg.isdecimal() for arg in argv[1:]):
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    try:
        meta, data = read_ibt(Path(argv[0]))
        if 'Race' not in meta['sessions']:
            raise ValueError('Die Aufzeichnung enthält kein Rennen')
        whole, rows = replay(data, meta['sessions'].index('Race'), meta['hz'])
        asked = decision(rows, int(argv[1])) if argv[1:] else []
    except (OSError, ValueError) as e:
        print(e)
        return 1
    print(f'Aufzeichnung: {Path(argv[0]).name}')
    print(report(whole, rows))
    if asked:
        print('\n' + '\n'.join(asked))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
