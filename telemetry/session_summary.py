import os
from datetime import datetime

import matplotlib
matplotlib.use('Agg')  # Non-interactive backend (no GUI needed)
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker

from telemetry.lap_data import drop_fragments, filter_laps, load_with_metadata
from telemetry.session_meta import load_session_meta


def _safe_int(val, default=None):
    """Parse a value to int, returning default if invalid."""
    if val is None or val == '' or val == 'None':
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def _safe_float(val, default=0.0):
    """Parse a value to float, returning default if invalid."""
    if val is None or val == '' or val == 'None':
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def _normal_laps(session_dir, session_type):
    """The laps the lap analysis compares, by `Lap` of telemetry_detailed.csv.
    That number goes up with every row of the lap summary."""
    laps, lap_meta, race_bounds = load_with_metadata(
        os.path.join(session_dir, 'telemetry_detailed.csv'))
    meta = load_session_meta(session_dir) or {}
    kept, _ = filter_laps(drop_fragments(laps, lap_meta), lap_meta, race_bounds,
                          meta.get('session_type') or session_type)
    return kept


def generate_session_summary(session_dir, lap_data, track_name='', session_type=''):
    """Generate a session summary .txt and position graph .png.

    `lap_data` are the rows of DataLogger.get_lap_data(), whose files in
    `session_dir` are complete.
    """
    if not lap_data:
        return

    # Parse lap data
    laps = []
    for index, row in enumerate(lap_data):
        lap_num = _safe_int(row.get('Lap'), 0)
        lap_time = _safe_float(row.get('LapTime'), None)
        if lap_time is not None and lap_time <= 0:
            lap_time = None
        position = _safe_int(row.get('Position'))
        # Filter out Position 0 (not classified / in pit)
        if position is not None and position <= 0:
            position = None
        pos_change = _safe_int(row.get('PositionChange'), 0)
        incidents = _safe_int(row.get('Incidents'), 0)
        # Clamp negative incidents to 0 (counter reset)
        if incidents < 0:
            incidents = 0

        laps.append({
            'index': index,
            'done': _safe_int(row.get('LapsDone'), 0),
            'lap': lap_num,
            'time': lap_time,
            'position': position,
            'pos_change': pos_change,
            'incidents': incidents,
            'avg_speed': _safe_float(row.get('AvgSpeed_kmh')),
            'max_speed': _safe_float(row.get('MaxSpeed_kmh')),
            'avg_throttle': _safe_float(row.get('AvgThrottle')),
            'avg_brake': _safe_float(row.get('AvgBrake')),
            'gear_shifts': _safe_int(row.get('GearShifts'), 0),
        })

    if not laps:
        return

    # --- Only the laps that count: LapsDone goes up with each of them ---
    valid_laps = []
    for lap in laps:
        if lap['done'] < len(valid_laps):  # another session, or the race again
            valid_laps = []
        if lap['done'] > len(valid_laps):
            valid_laps.append(lap)

    # Best/worst/avg only of the laps that can be compared
    normal = _normal_laps(session_dir, session_type)
    normal_laps = [l for l in valid_laps if l['index'] in normal]
    timed_laps = [l for l in normal_laps if l['time'] is not None]

    # Only a race has a starting position. The place after the last lap is
    # unknown when the recording ends right behind the line.
    starting_pos = lap_data[0]['StartPosition']
    placed_laps = [l for l in valid_laps if l['position'] is not None]
    finishing_pos = placed_laps[-1]['position'] if placed_laps else None

    best_lap = min(timed_laps, key=lambda l: l['time']) if timed_laps else None
    worst_lap = max(timed_laps, key=lambda l: l['time']) if timed_laps else None
    avg_time = sum(l['time'] for l in timed_laps) / len(timed_laps) if timed_laps else 0

    total_overtakes_gained = sum(l['pos_change'] for l in valid_laps if l['pos_change'] > 0)
    total_positions_lost = sum(abs(l['pos_change']) for l in valid_laps if l['pos_change'] < 0)
    total_incidents = sum(l['incidents'] for l in laps)

    # Fuel — of the whole recording. Adding up the laps would miss the last,
    # unfinished one, and not all of them were driven from line to line.
    total_fuel = lap_data[0]['FuelTotal']
    avg_fuel_per_lap = lap_data[0]['FuelPerLap']

    # --- Write summary text ---
    summary_path = os.path.join(session_dir, 'session_summary.txt')
    started = datetime.fromtimestamp(lap_data[0]['StartTime'])

    with open(summary_path, 'w', encoding='utf-8') as f:
        f.write('=' * 60 + '\n')
        f.write('  iRacing Session Summary\n')
        f.write('=' * 60 + '\n\n')

        f.write(f'  Datum:    {started.strftime("%d.%m.%Y %H:%M")}\n')
        f.write(f'  Strecke:  {track_name}\n')
        f.write(f'  Session:  {session_type}\n')
        f.write(f'  Runden:   {len(valid_laps)}\n\n')

        f.write('-' * 60 + '\n')
        f.write('  ERGEBNIS\n')
        f.write('-' * 60 + '\n')
        f.write(f'  Startposition:  P{starting_pos}\n' if starting_pos else '  Startposition:  --\n')
        if not finishing_pos:
            f.write('  Endposition:    --\n')
        elif placed_laps[-1] is valid_laps[-1]:
            f.write(f'  Endposition:    P{finishing_pos}\n')
        else:
            f.write(f'  Endposition:    P{finishing_pos} (nach Runde {placed_laps[-1]["lap"]})\n')
        pos_diff = None
        if starting_pos and finishing_pos:
            pos_diff = starting_pos - finishing_pos
        if pos_diff is None:
            f.write('  Veraenderung:   --\n')
        elif pos_diff > 0:
            f.write(f'  Veraenderung:   +{pos_diff} Plaetze gewonnen\n')
        elif pos_diff < 0:
            f.write(f'  Veraenderung:   {abs(pos_diff)} Plaetze verloren\n')
        else:
            f.write(f'  Veraenderung:   Keine\n')
        f.write('\n')

        f.write('-' * 60 + '\n')
        f.write('  RUNDENZEITEN (ohne Start-, Box- und Zielrunde)\n' if starting_pos else
                '  RUNDENZEITEN (ohne erste Runde der Aufzeichnung und Boxenrunden)\n')
        f.write('-' * 60 + '\n')
        if not timed_laps:
            f.write('  Keine solche Runde mit gültiger Zeit.\n')
        if best_lap:
            f.write(f'  Beste Runde:    {_fmt_time(best_lap["time"])} (Runde {best_lap["lap"]})\n')
        if worst_lap:
            f.write(f'  Schlechteste:   {_fmt_time(worst_lap["time"])} (Runde {worst_lap["lap"]})\n')
        if avg_time > 0:
            f.write(f'  Durchschnitt:   {_fmt_time(avg_time)}\n')
        if best_lap and worst_lap:
            spread = worst_lap['time'] - best_lap['time']
            f.write(f'  Streuung:       {spread:.3f}s (Worst - Best)\n')
        f.write('\n')

        f.write('-' * 60 + '\n')
        f.write('  UEBERHOLMANOEVER\n')
        f.write('-' * 60 + '\n')
        f.write(f'  Plaetze gewonnen:   {total_overtakes_gained}\n')
        f.write(f'  Plaetze verloren:   {total_positions_lost}\n')
        net = total_overtakes_gained - total_positions_lost
        f.write(f'  Netto:              {net:+d}\n\n')

        f.write('  Runde  Pos  Veraenderung\n')
        f.write('  ' + '-' * 30 + '\n')
        for l in valid_laps:
            pos_str = f'P{l["position"]}' if l['position'] else '--'
            change_str = ''
            if l['pos_change'] > 0:
                change_str = f'+{l["pos_change"]}'
            elif l['pos_change'] < 0:
                change_str = f'{l["pos_change"]}'
            f.write(f'  {l["lap"]:>4}   {pos_str:<4} {change_str}\n')
        f.write('\n')

        f.write('-' * 60 + '\n')
        f.write('  INCIDENTS\n')
        f.write('-' * 60 + '\n')
        f.write(f'  Gesamt:  {total_incidents}x\n')
        for l in laps:
            if l['incidents'] > 0:
                f.write(f'  Runde {l["lap"]}: +{l["incidents"]}x\n')
        if total_incidents == 0:
            f.write('  Saubere Session!\n')
        f.write('\n')

        f.write('-' * 60 + '\n')
        f.write('  KRAFTSTOFF\n')
        f.write('-' * 60 + '\n')
        f.write(f'  Verbrauch gesamt:    {total_fuel:.2f} L\n')
        if avg_fuel_per_lap is not None:
            f.write(f'  Verbrauch pro Runde: {avg_fuel_per_lap:.2f} L\n\n')
        else:
            f.write('  Verbrauch pro Runde: -- (keine ganze Runde)\n\n')

        f.write('-' * 60 + '\n')
        f.write('  GESCHWINDIGKEIT\n')
        f.write('-' * 60 + '\n')
        if normal_laps:
            # Of the same laps as above. They are equally long, so the distance
            # over the time is the harmonic mean.
            avg_speed = len(normal_laps) / sum(1 / l['avg_speed'] for l in normal_laps)
            f.write(f'  Durchschnitt:  {avg_speed:.1f} km/h\n')
        f.write(f'  Hoechste:      {max(l["max_speed"] for l in laps):.1f} km/h\n')
        f.write('\n')

        f.write('-' * 60 + '\n')
        f.write('  RUNDENDETAILS\n')
        f.write('-' * 60 + '\n')
        f.write(f'  {"Runde":>5}  {"Zeit":>10}  {"Pos":>4}  {"Avg km/h":>8}  '
                f'{"Max km/h":>8}  {"Gas%":>5}  {"Bremse%":>7}  {"Schaltv.":>8}\n')
        f.write('  ' + '-' * 65 + '\n')
        for l in valid_laps:
            time_str = _fmt_time(l['time']) if l['time'] else '---'
            pos_str = f'P{l["position"]}' if l['position'] else '--'
            f.write(f'  {l["lap"]:>5}  {time_str:>10}  {pos_str:>4}  '
                    f'{l["avg_speed"]:>8.1f}  {l["max_speed"]:>8.1f}  '
                    f'{l["avg_throttle"]:>5.1f}  {l["avg_brake"]:>7.1f}  '
                    f'{l["gear_shifts"]:>8}\n')
        f.write('\n')

        f.write('=' * 60 + '\n')
        f.write('  Generated by iRacing Telemetry Tool\n')
        f.write('=' * 60 + '\n')

    # --- Generate position graph PNG ---
    grid = [{'lap': 0, 'position': starting_pos}] if starting_pos else []
    _generate_position_graph(session_dir, grid + valid_laps, track_name, started)

    return summary_path


def _generate_position_graph(session_dir, laps, track_name, timestamp):
    """Create a lap-by-lap position chart as PNG, from the grid as lap 0.

    Only uses laps with valid positions (> 0).
    """
    graph_path = os.path.join(session_dir, 'position_graph.png')

    # Only plot laps with valid position
    lap_nums = [l['lap'] for l in laps if l['position'] is not None and l['position'] > 0]
    positions = [l['position'] for l in laps if l['position'] is not None and l['position'] > 0]

    if len(lap_nums) < 2:
        return

    fig, ax = plt.subplots(figsize=(12, 5))

    # Dark theme
    fig.patch.set_facecolor('#1a1a2e')
    ax.set_facecolor('#16213e')

    # Plot position line
    ax.plot(lap_nums, positions, color='#00ff88', linewidth=2.5, marker='o',
            markersize=6, markerfacecolor='#00ff88', markeredgecolor='white',
            markeredgewidth=1, zorder=5)

    # Fill area under the line
    max_pos = max(positions)
    ax.fill_between(lap_nums, positions, max_pos + 1,
                     color='#00ff88', alpha=0.1)

    # Highlight best position
    best_pos = min(positions)
    best_lap_idx = positions.index(best_pos)
    ax.plot(lap_nums[best_lap_idx], best_pos, marker='*', markersize=15,
            color='#FFD700', zorder=10)
    ax.annotate(f'P{best_pos}', (lap_nums[best_lap_idx], best_pos),
                textcoords="offset points", xytext=(10, -15),
                color='#FFD700', fontsize=10, fontweight='bold')

    # Invert Y axis (P1 at top)
    ax.invert_yaxis()

    # Y limits: ensure P1 is always visible, add padding
    ax.set_ylim(max_pos + 0.5, 0.5)

    # Labels
    ax.set_xlabel('Runde', color='white', fontsize=12)
    ax.set_ylabel('Position', color='white', fontsize=12)
    ax.set_title(f'Positionsverlauf - {track_name}\n{timestamp.strftime("%d.%m.%Y")}',
                 color='white', fontsize=14, fontweight='bold', pad=15)

    # Grid
    ax.grid(True, alpha=0.2, color='white')
    ax.tick_params(colors='white')

    # Y-axis: only integer positions
    ax.yaxis.set_major_locator(ticker.MaxNLocator(integer=True))
    ax.xaxis.set_major_locator(ticker.MaxNLocator(integer=True))

    # Spine colors
    for spine in ax.spines.values():
        spine.set_color('#333333')

    # Start/finish annotations
    if lap_nums[0] == 0:
        ax.annotate(f'Start P{positions[0]}', (lap_nums[0], positions[0]),
                    textcoords="offset points", xytext=(15, 5),
                    color='#aaaaaa', fontsize=9)
    if laps[-1]['position']:
        ax.annotate(f'Finish P{positions[-1]}', (lap_nums[-1], positions[-1]),
                    textcoords="offset points", xytext=(-60, 5),
                    color='#aaaaaa', fontsize=9)

    plt.tight_layout()
    plt.savefig(graph_path, dpi=150, facecolor=fig.get_facecolor(), edgecolor='none')
    plt.close(fig)


def _fmt_time(seconds):
    """Format seconds to M:SS.mmm"""
    if seconds is None or seconds <= 0:
        return '--:--.---'
    minutes = int(seconds // 60)
    secs = seconds % 60
    return f'{minutes}:{secs:06.3f}'
