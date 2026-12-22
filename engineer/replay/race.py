"""Cut a recorded race into its start, its laps and its finish.

    python -m engineer.replay.race <.ibt file>
"""

import sys
from pathlib import Path

import numpy as np

from telemetry.recordings import read_ibt

RACING = 4       # irsdk_SessionState: the race is under way
GATHERING = (1, 2)  # irsdk_SessionState: getting in the car, warm-up; no race has begun
CHECKERED = 0x1  # irsdk_Flags: the chequered flag is shown to the driver
JUMP = .01       # share of a lap from one sample to the next: at most .0013 driven, at least .013 set by a tow
NEEDED = ('SessionTick', 'SessionNum', 'SessionState', 'SessionFlags',
          'LapDistPct', 'FuelLevel', 'OnPitRoad')


def green_past_line(before, state, position):
    """Whether the race goes green, from one sample to the next, with the car
    already past the line. Takes single values and arrays."""
    return (before < RACING) & (state == RACING) & (position >= 0) & (position < .5)


def left_line(before, position):
    """Whether the car, from one sample to the next, was away from the line: in
    the part of the lap where no crossing begins or ends, or moved by a jump, as
    a tow and lost ticks do it. Takes single values and arrays."""
    return (position >= .1) & (position <= .9) | (abs((position - before + .5) % 1 - .5) > JUMP)


def race(data, session, hz=60):
    """Start, line crossings and finish of the race held in one session.

    A point is the first sample past the line: its index, the seconds since
    the first sample of the recording and the fuel in litres. Time counts
    ticks, because the session clock repeats and skips values.

    The start is the first crossing while the race is under way, or the first
    sample under green if the car is past the line then. The first lap is
    shorter than the others in that case, and the start says so by `behind`,
    the share of the lap that lay behind the car. Where the change to green is
    not in the recording, the start is the crossing.

    A car that rolls back over the line and crosses it again has driven no lap:
    a crossing counts only if the car left the line between the point before and it.

    A race that is started again in the same session goes back to getting in the
    car. Only the last attempt is told, nothing of the ones before.

    A line crossing says by `pit` that the car was on pit road at any sample
    since the point before it.

    The finish is the driver's first crossing with the chequered flag shown. It
    is None while that has not happened, so neither the change of the session
    state, nor the last lap counted, nor the end of the recording stands in for it.
    """
    missing = [name for name in NEEDED if name not in data]
    if missing:
        raise ValueError('Das Rennen ist nicht zerlegbar, es fehlt ' + ', '.join(missing))
    tick = np.asarray(data['SessionTick']).astype(np.int64)
    fuel = np.asarray(data['FuelLevel'], dtype=float)
    position = np.asarray(data['LapDistPct'], dtype=float)
    inside = np.asarray(data['SessionNum']) == session
    state = np.asarray(data['SessionState'])
    flagged = (np.asarray(data['SessionFlags']).astype(np.int64) & CHECKERED) != 0
    pit = np.asarray(data['OnPitRoad']).astype(bool)

    def point(index):
        return {'index': int(index), 'time': float(tick[index] - tick[0]) / hz,
                'fuel': float(fuel[index])}

    both = inside[1:] & inside[:-1]
    crossed = both & (position[:-1] > .9) & (position[1:] < .1)
    beyond = both & ~crossed & green_past_line(state[:-1], state[1:], position[1:])
    result = {'begin': point(0), 'start': None, 'laps': [], 'finish': None,
              'pit_entry': None, 'end': point(len(tick) - 1)}
    started = np.flatnonzero(beyond | crossed & (state[1:] == RACING)) + 1
    gathering = np.flatnonzero(inside & np.isin(state, GATHERING))
    if len(gathering):
        started = started[started > gathering[-1]]
    if not len(started):
        return result
    result['start'] = point(started[0])
    if beyond[started[0] - 1]:
        result['start']['behind'] = float(position[started[0]])
    left = np.r_[False, left_line(position[:-1], position[1:])]
    later, last = [], started[0]
    for index in np.flatnonzero(crossed) + 1:
        if left[last + 1:index].any():
            later.append(index)
            last = index
    later = np.array(later, dtype=int)
    finished = later[flagged[later]]
    if len(finished):
        later = later[later <= finished[0]]
        result['finish'] = point(finished[0])
        entries = np.flatnonzero(pit[1:] & ~pit[:-1]) + 1
        entries = entries[entries > finished[0]]
        if len(entries):
            result['pit_entry'] = point(entries[0])
    result['laps'] = [point(index) for index in later]
    for before, lap in zip([result['start']] + result['laps'], result['laps']):
        if pit[before['index'] + 1:lap['index'] + 1].any():
            lap['pit'] = True
    return result


def clock(seconds):
    hundredths = round(seconds * 100)
    return f'{hundredths // 6000:02d}:{hundredths % 6000 // 100:02d},{hundredths % 100:02d}'


def report(result):
    def row(label, point):
        if point is None:
            return f'{label:<46}{"unbekannt":>10}{"unbekannt":>12}'
        return f'{label:<46}{clock(point["time"]):>10}{point["fuel"]:>10.3f} l'

    finish, laps = result['finish'], result['laps']
    behind = (result['start'] or {}).get('behind')
    lines = [
        f"{'Messpunkt':<46}{'Zeit':>10}{'Tank':>12}",
        row('Aufzeichnungsbeginn', result['begin']),
        row('Erste Startlinienüberfahrt im laufenden Rennen' if behind is None
            else 'Start bei Grün, schon hinter der Linie', result['start']),
        row('Eigene Zieldurchfahrt unter Zielflagge', finish),
        row('Einfahrt in die Boxengasse nach dem Ziel', result['pit_entry']),
        row('Aufzeichnungsende', result['end']),
        '',
        f"Rennrunden: {len(laps) if finish else 'unbekannt'}"
        + ('' if finish else f' (bisher {len(laps)} Überfahrten nach dem Start)'),
    ]
    if behind is not None:
        lines.append(f'Runde 1 ist keine ganze Runde: {behind:.2%} lagen beim Start schon hinter dem Auto.')
    if laps:
        lines += ['', f"{'Runde':>5}{'Linie':>11}{'Rundenzeit':>12}{'Tank':>10}{'Verbrauch':>11}"]
        before = result['start']
        for number, lap in enumerate(laps, 1):
            lines.append(f"{number:>5}{clock(lap['time']):>11}{lap['time'] - before['time']:>12.2f}"
                         f"{lap['fuel']:>10.3f}{before['fuel'] - lap['fuel']:>11.3f}")
            before = lap
    return '\n'.join(lines)


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    try:
        meta, data = read_ibt(Path(argv[0]))
        if 'Race' not in meta['sessions']:
            raise ValueError('Die Aufzeichnung enthält kein Rennen')
        result = race(data, meta['sessions'].index('Race'), meta['hz'])
    except (OSError, ValueError) as e:
        print(e)
        return 1
    print(f'Aufzeichnung: {Path(argv[0]).name}')
    print(report(result))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
