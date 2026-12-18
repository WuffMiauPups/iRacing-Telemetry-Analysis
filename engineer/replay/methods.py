"""Compare ways to estimate the fuel per lap on a recorded race.

    python -m engineer.replay.methods <.ibt file>
"""

import statistics
import sys
from pathlib import Path

from engineer.replay.fuel import replay
from telemetry.pit_window import DEFAULT_FUEL_KG_PER_LITER, compute_pit_window
from telemetry.recordings import read_ibt

WEIGHTS = (1, 2, 3)  # the last three laps, the latest counts most
METHODS = ('Mittel', 'Median', 'Gewichtet', 'Pit-Window', 'PW ohne Runden')


def estimates(used, rate, lap_time, density):
    """Fuel per lap by every method, None where a method has no answer.

    `used` is the fuel of each race lap driven so far, `rate` and `lap_time`
    are FuelUsePerHour and LapLastLapTime as they read at the line.
    """
    def pit_window(history):
        return compute_pit_window(None, rate, lap_time, history, density)['fuel_per_lap']

    latest = used[-len(WEIGHTS):]
    weights = WEIGHTS[len(WEIGHTS) - len(latest):]
    return {
        'Mittel': sum(used) / len(used) if used else None,
        'Median': statistics.median(used) if used else None,
        'Gewichtet': sum(w * u for w, u in zip(weights, latest)) / sum(weights) if used else None,
        'Pit-Window': pit_window(used),
        'PW ohne Runden': pit_window(None),
    }


def compare(data, session, hz=60, density=None):
    """The race and, for every forecast of the fuel replay, each method's answer.

    The laps to go are those of the fuel replay for every method. A row
    holds only what was known at its line crossing, except the errors and the
    laps that really followed.
    """
    missing = [name for name in ('FuelUsePerHour', 'LapLastLapTime') if name not in data]
    if missing:
        raise ValueError('Der Vergleich ist nicht rechenbar, es fehlt ' + ', '.join(missing))
    whole, rows = replay(data, session, hz)
    used, table = [], []
    for row in rows:
        if row['used'] is not None:
            used.append(row['used'])
        if row['laps_left'] is None:
            continue
        index, left = row['index'], row['laps_left']
        entry = {'lap': row['lap'], 'laps_left': left, 'laps_left_real': row['laps_left_real']}
        per_lap = estimates(list(used), float(data['FuelUsePerHour'][index]), float(data['LapLastLapTime'][index]), density)
        for method in METHODS:
            value = per_lap[method]
            rest = None if value is None else row['fuel'] - left * value
            known = rest is not None and row['error'] is not None
            entry[method] = {'per_lap': value, 'rest': rest,
                             'rest_extra': None if rest is None else rest - value,
                             'error': rest - whole['finish']['fuel'] if known else None}
        table.append(entry)
    return whole, table


def report(whole, table):
    def block(title, key, signed=False):
        lines = ['', title, f"{'Runde':>5}{'noch':>6}" + ''.join(f'{method:>16}' for method in METHODS)]
        for entry in table:
            cells = (entry[method][key] for method in METHODS)
            lines.append(f"{entry['lap']:>5}{entry['laps_left']:>6}" + ''.join(
                f'{"-":>16}' if cell is None else f'{cell:>+16.3f}' if signed else f'{cell:>16.3f}' for cell in cells))
        return lines

    finish = whole['finish']
    lines = ['Zielrest tatsächlich: ' + (f"{finish['fuel']:.3f} l nach {len(whole['laps'])} Rennrunden"
                                         if finish else 'unbekannt, keine Zieldurchfahrt')]
    lines += block('Verbrauch je Runde, geschätzt (l)', 'per_lap')
    lines += block('Zielrest (l)', 'rest')
    lines += block('Zielrest mit einer Runde mehr (l)', 'rest_extra')
    lines += block('Fehler des Zielrests (l), Prognose minus tatsächlich', 'error', signed=True)
    # As printed, to three places; of equal errors the earliest lap is named.
    errors = {method: [(abs(round(entry[method]['error'], 3)), -entry['lap']) for entry in table
                       if entry[method]['error'] is not None] for method in METHODS}
    if any(errors.values()):
        def row(label, cell):
            return f'{label:>11}' + ''.join(f'{cell(errors[method]) if errors[method] else "-":>16}' for method in METHODS)

        lines += [
            row('Mittel |F|', lambda values: f'{sum(value for value, _ in values) / len(values):.3f}'),
            row('größter |F|', lambda values: f'{max(values)[0]:.3f} (R{-max(values)[1]})'),
            row('Runden', len),
        ]
    return '\n'.join(lines)


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    try:
        meta, data = read_ibt(Path(argv[0]))
        if 'Race' not in meta['sessions']:
            raise ValueError('Die Aufzeichnung enthält kein Rennen')
        density = float(meta.get('session', {}).get('DriverCarFuelKgPerLtr') or 0) or None
        whole, table = compare(data, meta['sessions'].index('Race'), meta['hz'], density)
    except (OSError, ValueError) as e:
        print(e)
        return 1
    print(f'Aufzeichnung: {Path(argv[0]).name}')
    print('Dichte für das Pit-Window: ' + (f'{density:.3f} kg/l aus der Aufzeichnung' if density
                                           else f'{DEFAULT_FUEL_KG_PER_LITER:.3f} kg/l, Vorgabe von telemetry.pit_window'))
    print('Runden noch: wie in engineer.replay.fuel, für alle Verfahren gleich.')
    print('Gewichtet: die letzten drei Rennrunden mit 1, 2, 3. Pit-Window: telemetry.pit_window mit den')
    print('Rennrunden bis dahin. PW ohne Runden: dasselbe ohne Rundenliste, aus FuelUsePerHour und')
    print('LapLastLapTime an der Linie.')
    print(report(whole, table))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
