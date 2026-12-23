import csv
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

import config


# Channels of the per-tick CSV used by the Analyze and Compare tabs. The
# complete set of channels goes into the channel archive.
# Optional scalar SDK channels. Missing fields are kept empty.
EXTRA_CHANNELS = (
    "SessionNum", "YawRate", "RollRate", "PitchRate", "VertAccel",
    "LongAccel", "BrakeABSactive", "dcBrakeBias", "dcABS", "dcTractionControl",
    "TrackTempCrew", "AirTemp", "TrackWetness", "WindVel", "WindDir",
    "Precipitation", "PlayerTrackSurface", "PlayerTireCompound",
    "PlayerCarWeightPenalty", "PlayerCarPowerAdjust",
)
TICK_COLUMNS = [
    'Timestamp',
    'SessionTime',
    'Lap',
    'LapDistPct',
    'Speed_ms',
    'Speed_kmh',
    'Throttle',
    'Brake',
    'Clutch',
    'Gear',
    'RPM',
    'SteeringWheelAngle',
    'SteeringWheelTorque',
    'Position',
    'ClassPosition',
    'LapCurrentLapTime',
    'LastLapTime',
    'BestLapTime',
    'Gap_Ahead_s',
    'Gap_Behind_s',
    'Incidents',
    'FuelLevel',
    'FuelUsePerHour',
    'LatAccel',
    'LonAccel',
    'YawNorth',
    'Pitch',
    'Roll',
    'VelocityX',
    'VelocityY',
    'VelocityZ',
    'OilTemp',
    'OilPress',
    'WaterTemp',
    'Voltage',
    'SessionFlags',
    'OnPitRoad',
    'PlayerCarInPitStall',
    'LapDeltaToBestLap',
    'LapDeltaToBestLap_OK',
    *EXTRA_CHANNELS,
]

# iRacing publishes a lap's time (CarIdxLastLapTime) up to ~2 s after the
# S/F crossing. A finished lap's summary row is held back until the value
# changes, or for at most this many seconds.
LAP_TIME_SETTLE_S = 5.0

# The last tick before the start/finish line and the first one after it must
# be this close to it (share of a lap). A car moves far less than that in one
# tick; a wider step is a hole in the recording, and the fuel at the line is
# unknown.
LINE_PCT = 0.01

# Only driven ticks are recorded. After a longer pause than this many seconds
# the car was put on the track anew, or ticks were lost. What the fuel level
# changed by meanwhile counts neither as burned nor as filled in.
MAX_PAUSE_S = 1.0

# Lap summary columns (one row per completed lap)
LAP_COLUMNS = [
    'Lap',
    'LapTime',
    'Position',
    'PositionChange',
    'Incidents',
    'FuelUsed',
    'AvgSpeed_kmh',
    'MaxSpeed_kmh',
    'AvgThrottle',
    'AvgBrake',
    'GearShifts',
]


@dataclass
class _LapAccumulator:
    """Per-lap aggregation state.

    Replaces a fistful of loose self._lap_* fields. Atomically reset
    via reset() so a partially-initialised lap can never leak data
    from the previous one.
    """
    start_fuel: Optional[float] = None
    refuelled: float = 0.0
    start_pos: Optional[int] = None
    start_incidents: int = 0
    last_gear: Optional[int] = None
    gear_shifts: int = 0
    speeds: List[float] = field(default_factory=list)
    throttles: List[float] = field(default_factory=list)
    brakes: List[float] = field(default_factory=list)

    def reset(self, start_fuel, start_pos, start_incidents, start_gear):
        self.start_fuel = start_fuel
        self.refuelled = 0.0
        self.start_pos = start_pos
        self.start_incidents = start_incidents
        self.last_gear = start_gear
        self.gear_shifts = 0
        self.speeds = []
        self.throttles = []
        self.brakes = []

    def record(self, speed_kmh, throttle, brake, gear):
        if speed_kmh is not None and speed_kmh > 3.6:  # > 1 m/s
            self.speeds.append(speed_kmh)
        if throttle is not None:
            self.throttles.append(throttle)
        if brake is not None:
            self.brakes.append(brake)
        if gear is not None and self.last_gear is not None and gear != self.last_gear:
            self.gear_shifts += 1
        self.last_gear = gear


def _valid_lap_time(value):
    """Normalise a sim lap time: None for missing / invalid (<= 0)."""
    if value is None or value <= 0:
        return None
    return value


class _TickFile:
    """The tick CSV, written by a thread of its own: on a busy disk one write can
    take a second, and the live display must not stand still for that."""

    def __init__(self, path):
        self._file = open(path, 'w', newline='', encoding='utf-8')
        self._rows = []
        self._jobs = queue.Queue()
        self._writer = threading.Thread(target=self._write_rows,
                                        name='TickWriter', daemon=True)
        self._writer.start()

    def write(self, row):
        self._rows.append(row)

    def flush(self):
        """Hand the rows over to the thread."""
        self._jobs.put(''.join(self._rows))
        self._rows = []

    def close(self):
        """Complete the file."""
        self.flush()
        self._jobs.put(None)
        self._writer.join()

    def _write_rows(self):
        reported = False
        while (rows := self._jobs.get()) is not None:
            try:
                self._file.write(rows)
                self._file.flush()
            except Exception as e:
                if not reported:
                    print(f'[data_logger] {type(e).__name__}: {e}')
                reported = True
        self._file.close()


class DataLogger:
    """Logs telemetry data to CSV files.

    Creates two CSV files per session:
    - telemetry_detailed.csv: one row per sim tick (60 Hz)
    - lap_summary.csv: One row per completed lap with aggregated stats

    Handles Practice mode quirks:
    - Position=0 means not classified (in pit/garage) — tracked but filtered in summary
    - Lap counter resets when returning to pit — uses continuous numbering
    - Incident counter can reset — clamps negative deltas to 0
    - Fuel can increase on refuel — a lap's usage leaves out what was filled in
    - Fuel can increase on reset — clamps negative usage to 0
    """

    def __init__(self, session_dir):
        self.session_dir = session_dir
        os.makedirs(session_dir, exist_ok=True)

        # Tick CSV
        self._tick_path = os.path.join(session_dir, 'telemetry_detailed.csv')
        self._tick_file = _TickFile(self._tick_path)
        self._tick_writer = csv.DictWriter(self._tick_file, fieldnames=TICK_COLUMNS,
                                           extrasaction='ignore')
        self._tick_writer.writeheader()

        # Lap CSV
        self._lap_path = os.path.join(session_dir, 'lap_summary.csv')
        self._lap_file = open(self._lap_path, 'w', newline='', encoding='utf-8')
        self._lap_writer = csv.DictWriter(self._lap_file, fieldnames=LAP_COLUMNS,
                                          extrasaction='ignore')
        self._lap_writer.writeheader()

        # Continuous lap counter (doesn't reset like iRacing's CarIdxLap)
        self._continuous_lap = 0
        self._iracing_lap = None  # Last seen CarIdxLap value

        # Per-lap aggregation state (atomic via dataclass)
        self._lap = _LapAccumulator()
        self._last_valid_position = None  # Last position > 0

        # Finished lap whose official lap time the sim has not published yet:
        # {'row': dict, 'stale_time': float|None, 'since': float} or None.
        self._pending_lap = None
        # CarIdxLastLapTime as of the previous tick.
        self._prev_last_lap_time = None

        # Litres used in each whole lap of the current session, oldest first.
        self.whole_lap_fuel = []
        # Fuel at the line where this lap began, None if it is no whole lap.
        self._line_fuel = None
        self._prev_tick = None  # what _track_whole_lap saw last

        # The same for the whole recording, which may cover several sessions,
        # and every litre burned in it.
        self._recorded_lap_fuel = []
        self._fuel_burned = 0.0
        self._prev_fuel = None  # what _track_fuel saw last

        self._tick_count = 0
        self._start_time = time.time()

    def log_tick(self, conn, player_idx, gap_ahead=None, gap_behind=None,
                 now=None):
        """Log one telemetry tick. `now` is the time it was captured."""
        if player_idx is None:
            return

        if now is None:
            now = time.time()
        elapsed = now - self._start_time

        # Read all telemetry values
        speed = conn.get('Speed') or 0
        throttle = conn.get('Throttle')
        brake = conn.get('Brake')
        gear = conn.get('Gear')
        rpm = conn.get('RPM')

        laps = conn.get('CarIdxLap')
        iracing_lap = laps[player_idx] if laps else None
        positions = conn.get('CarIdxPosition')
        position = positions[player_idx] if positions else None
        pcts = conn.get('CarIdxLapDistPct')
        pct = pcts[player_idx] if pcts else None
        last_lap_times = conn.get('CarIdxLastLapTime')
        last_lap = last_lap_times[player_idx] if last_lap_times else None
        best_lap_times = conn.get('CarIdxBestLapTime')
        best_lap = best_lap_times[player_idx] if best_lap_times else None
        incidents = conn.get('PlayerCarMyIncidentCount') or 0

        # Track last valid position (> 0 means actually racing/classified)
        if position is not None and position > 0:
            self._last_valid_position = position

        row = {
            'Timestamp': round(elapsed, 3),
            'SessionTime': conn.get('SessionTime'),
            'Lap': self._continuous_lap,
            'LapDistPct': round(pct, 7) if pct is not None else None,
            'Speed_ms': round(speed, 2),
            'Speed_kmh': round(speed * 3.6, 1),
            'Throttle': round(throttle, 3) if throttle is not None else None,
            'Brake': round(brake, 3) if brake is not None else None,
            'Clutch': round(conn.get('Clutch') or 0, 3),
            'Gear': gear,
            'RPM': round(rpm, 0) if rpm is not None else None,
            'SteeringWheelAngle': round(conn.get('SteeringWheelAngle') or 0, 4),
            'SteeringWheelTorque': round(conn.get('SteeringWheelTorque') or 0, 4),
            'Position': position if position and position > 0 else self._last_valid_position,
            'ClassPosition': conn.get('PlayerCarClassPosition'),
            'LapCurrentLapTime': conn.get('LapCurrentLapTime'),
            'LastLapTime': last_lap if last_lap and last_lap > 0 else None,
            'BestLapTime': best_lap if best_lap and best_lap > 0 else None,
            'Gap_Ahead_s': round(gap_ahead, 3) if gap_ahead is not None else None,
            'Gap_Behind_s': round(gap_behind, 3) if gap_behind is not None else None,
            'Incidents': incidents,
            'FuelLevel': round(conn.get('FuelLevel') or 0, 3),
            'FuelUsePerHour': round(conn.get('FuelUsePerHour') or 0, 3),
            'LatAccel': round(conn.get('LatAccel') or 0, 3),
            'LonAccel': round(conn.get('LongAccel') or 0, 3),
            'YawNorth': round(conn.get('YawNorth') or 0, 4),
            'Pitch': round(conn.get('Pitch') or 0, 4),
            'Roll': round(conn.get('Roll') or 0, 4),
            'VelocityX': round(conn.get('VelocityX') or 0, 3),
            'VelocityY': round(conn.get('VelocityY') or 0, 3),
            'VelocityZ': round(conn.get('VelocityZ') or 0, 3),
            'OilTemp': conn.get('OilTemp'),
            'OilPress': conn.get('OilPress'),
            'WaterTemp': conn.get('WaterTemp'),
            'Voltage': conn.get('Voltage'),
            'SessionFlags': conn.get('SessionFlags'),
            'OnPitRoad': conn.get('OnPitRoad'),
            'PlayerCarInPitStall': conn.get('PlayerCarInPitStall'),
            'LapDeltaToBestLap': conn.get('LapDeltaToBestLap'),
            'LapDeltaToBestLap_OK': conn.get('LapDeltaToBestLap_OK'),
        }

        row.update({name: conn.get(name) for name in EXTRA_CHANNELS})
        self._tick_writer.writerow(row)
        self._tick_count += 1

        if self._tick_count % config.TICK_FLUSH_INTERVAL == 0:
            self._tick_file.flush()

        self._track_fuel(conn.get('SessionNum'), conn.get('SessionTime') or 0,
                         conn.get('FuelLevel'))

        # --- Detect new lap (handles iRacing lap counter resets) ---
        self._settle_pending_lap(last_lap, now)

        if iracing_lap is not None and iracing_lap != self._iracing_lap:
            if self._iracing_lap is not None:
                # Lap changed — finalize previous lap
                # Use the best position we saw (last_valid_position), not 0
                self._write_pending_lap(last_lap)
                effective_pos = self._last_valid_position or position
                self._finalize_lap(effective_pos, incidents,
                                   conn.get('FuelLevel'),
                                   self._prev_last_lap_time, now)
                # The sim occasionally publishes on this very tick.
                self._settle_pending_lap(last_lap, now)
                self._continuous_lap += 1

            # Start tracking new lap
            self._iracing_lap = iracing_lap
            self._lap.reset(
                start_fuel=conn.get('FuelLevel'),
                start_pos=self._last_valid_position or position,
                start_incidents=incidents,
                start_gear=gear,
            )

        # Accumulate per-lap stats
        self._lap.record(speed * 3.6 if speed else None, throttle, brake, gear)
        self._prev_last_lap_time = last_lap

        self._track_whole_lap(conn.get('SessionNum'), iracing_lap, pct,
                              conn.get('FuelLevel'), conn.get('OnPitRoad'))

    def _track_fuel(self, session, session_time, fuel):
        """Tell what the engine burned from what was filled in. A new session or
        a car put back on the track is neither: the sim just sets a level."""
        before = self._prev_fuel
        self._prev_fuel = (session, session_time, fuel)
        if before is None or before[2] is None or fuel is None:
            return
        if session != before[0] or not 0 <= session_time - before[1] <= MAX_PAUSE_S:
            return
        change = fuel - before[2]
        if change > 0:
            self._lap.refuelled += change
        else:
            self._fuel_burned -= change

    def _track_whole_lap(self, session, lap, pct, fuel, on_pit_road):
        """Collect the fuel of laps driven from line to line.

        The line counts as crossed when the lap counter goes up by one right
        there; the counter also changes on the grid and can jump back. Pit
        road, a rising fuel level or an unknown value spoil the lap.
        """
        tick = (session, lap, pct, fuel, on_pit_road)
        before, self._prev_tick = self._prev_tick, tick
        if before is None or session != before[0]:
            self.whole_lap_fuel = []
            self._line_fuel = None
            return
        if None in before or None in tick:
            self._line_fuel = None
            return
        _, prev_lap, prev_pct, prev_fuel, _ = before
        if on_pit_road or fuel > prev_fuel:
            self._line_fuel = None
        if lap != prev_lap:
            at_line = (lap == prev_lap + 1
                       and prev_pct > 1 - LINE_PCT and pct < LINE_PCT)
            if at_line and self._line_fuel is not None:
                self.whole_lap_fuel.append(self._line_fuel - fuel)
                self._recorded_lap_fuel.append(self._line_fuel - fuel)
            self._line_fuel = fuel if at_line and not on_pit_road else None

    def _finalize_lap(self, current_pos, current_incidents, current_fuel,
                      stale_lap_time, now):
        """Aggregate a completed lap and hold its summary row back until the
        sim publishes the lap time.

        `stale_lap_time` is CarIdxLastLapTime as of the tick before the lap
        change, i.e. still the PREVIOUS lap's time; the row is written by
        `_settle_pending_lap` once the value changes.
        """
        lap = self._lap

        # Position change (positive = gained positions)
        pos_change = 0
        start_pos = lap.start_pos
        if start_pos and start_pos > 0 and current_pos and current_pos > 0:
            pos_change = start_pos - current_pos

        # Fuel used — clamp to 0 if negative (reset)
        fuel_used = 0
        if lap.start_fuel is not None and current_fuel is not None:
            fuel_used = lap.start_fuel + lap.refuelled - current_fuel
            if fuel_used < 0:
                fuel_used = 0  # Reset to a higher level — don't show negative

        # Incidents — clamp to 0 if negative (counter reset)
        incidents_this_lap = 0
        if current_incidents is not None:
            incidents_this_lap = current_incidents - lap.start_incidents
            if incidents_this_lap < 0:
                incidents_this_lap = 0  # Counter reset

        avg_speed = sum(lap.speeds) / len(lap.speeds) if lap.speeds else 0
        max_speed = max(lap.speeds) if lap.speeds else 0
        avg_throttle = sum(lap.throttles) / len(lap.throttles) if lap.throttles else 0
        avg_brake = sum(lap.brakes) / len(lap.brakes) if lap.brakes else 0

        # Use last valid position if current is 0/None
        display_pos = current_pos if current_pos and current_pos > 0 else self._last_valid_position

        row = {
            'Lap': self._continuous_lap + 1,  # 1-based for display
            'LapTime': None,  # filled in by _settle_pending_lap
            'Position': display_pos if display_pos and display_pos > 0 else None,
            'PositionChange': pos_change,
            'Incidents': incidents_this_lap,
            'FuelUsed': round(fuel_used, 3),
            'AvgSpeed_kmh': round(avg_speed, 1),
            'MaxSpeed_kmh': round(max_speed, 1),
            'AvgThrottle': round(avg_throttle * 100, 1),
            'AvgBrake': round(avg_brake * 100, 1),
            'GearShifts': lap.gear_shifts,
        }

        self._pending_lap = {
            'row': row,
            'stale_time': _valid_lap_time(stale_lap_time),
            'since': now,
        }

    def _settle_pending_lap(self, last_lap_time, now):
        """Write the held-back lap row once its lap time is known."""
        pending = self._pending_lap
        if pending is None:
            return
        current = _valid_lap_time(last_lap_time)
        if current != pending['stale_time']:
            self._write_pending_lap(last_lap_time)
        elif now - pending['since'] >= LAP_TIME_SETTLE_S:
            # The sim never published a new value: no valid time for this lap.
            self._write_pending_lap(None)

    def _write_pending_lap(self, last_lap_time):
        """Write the held-back row now. The lap time is only used when it
        differs from the stale value seen at the lap change."""
        pending = self._pending_lap
        if pending is None:
            return
        self._pending_lap = None
        current = _valid_lap_time(last_lap_time)
        if current is not None and current != pending['stale_time']:
            pending['row']['LapTime'] = round(current, 3)
        self._lap_writer.writerow(pending['row'])
        self._lap_file.flush()

    def flush_pending_lap(self):
        """Write a still-held-back lap row (without a lap time). Call before
        reading the summary at shutdown."""
        self._write_pending_lap(None)

    def get_lap_data(self):
        """Read back the lap summary data for session summary generation.

        The summary knows nothing but these rows, so each also carries the
        fuel of the recording: 'FuelTotal', everything burned, and
        'FuelPerLap', the mean of the whole laps (None without one).
        """
        self._lap_file.flush()
        whole = self._recorded_lap_fuel
        fuel = {'FuelTotal': self._fuel_burned,
                'FuelPerLap': sum(whole) / len(whole) if whole else None}
        laps = []
        try:
            with open(self._lap_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    laps.append({**row, **fuel})
        except Exception:
            pass
        return laps

    def close(self):
        """Close CSV files."""
        try:
            self.flush_pending_lap()
        except Exception:
            pass
        try:
            self._tick_file.close()
        except Exception:
            pass
        try:
            self._lap_file.flush()
            self._lap_file.close()
        except Exception:
            pass
