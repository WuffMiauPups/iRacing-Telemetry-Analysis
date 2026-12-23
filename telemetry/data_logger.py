import csv
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional

import config
from telemetry.lap_data import FLAG_CHECKERED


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
    'Lap',     # goes up with every change of the sim's lap counter
    'SimLap',  # that counter itself; it can jump back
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

# iRacing publishes a lap's time (CarIdxLastLapTime) up to ~2 s and the place
# after it (CarIdxPosition) up to ~4 s after the S/F crossing. Until then both
# belong to the lap before, so a finished lap's summary row is held back for
# this many seconds.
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

# No car is faster, in m/s.
TOP_SPEED = 110

# Lap summary columns. There is a row for every change of the sim's lap counter,
# and 'Lap' is the number it had. It also changes when the driver gets into the
# car, on the grid and after the finish, so not every row is a lap that counts.
# 'LapsDone' goes up by one with those that do: in a race the laps up to the
# driver's finish, else the ones driven from line to line. It starts over with
# every session.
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
    'LapsDone',
]


@dataclass
class _LapAccumulator:
    """Per-lap aggregation state.

    Replaces a fistful of loose self._lap_* fields. Atomically reset
    via reset() so a partially-initialised lap can never leak data
    from the previous one.
    """
    burned: float = 0.0  # litres
    start_incidents: int = 0
    last_gear: Optional[int] = None
    gear_shifts: int = 0
    speeds: List[float] = field(default_factory=list)
    throttles: List[float] = field(default_factory=list)
    brakes: List[float] = field(default_factory=list)

    def reset(self, start_incidents):
        self.burned = 0.0
        self.start_incidents = start_incidents
        self.gear_shifts = 0
        self.speeds = []
        self.throttles = []
        self.brakes = []

    def record(self, speed_kmh, throttle, brake, gear):
        self.speeds.append(speed_kmh)
        if throttle is not None:
            self.throttles.append(throttle)
        if brake is not None:
            self.brakes.append(brake)
        # Every shift passes through neutral. The gear before it is kept across
        # the line, where a shift may still be under way.
        if gear:
            if self.last_gear is not None and gear != self.last_gear:
                self.gear_shifts += 1
            self.last_gear = gear


@dataclass
class _Session:
    """What the laps of the current session are counted with. A new one begins
    with every session, and with a race that is started again."""
    is_race: bool = False
    grid_place: Optional[int] = None
    first_place: Optional[int] = None  # the first one the sim reports
    last_place: Optional[int] = None   # after the last lap whose place is known
    laps_done: int = 0
    finished: bool = False

    @property
    def start_place(self):
        return self.grid_place or self.first_place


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
    - Position=0 means not classified (in pit/garage) — left empty in the summary
    - Lap counter resets when returning to pit — uses continuous numbering for
      the ticks, and the summary tells which laps count
    - Incident counter can reset — clamps negative deltas to 0
    - Fuel can increase on refuel, and the sim sets a level of its own when the
      car is put on the track anew — a lap's usage is only what the engine burned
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

        # Per-lap and per-session state (atomic via dataclass)
        self._lap = _LapAccumulator()
        self._session = _Session()
        self._clock = None  # SessionNum and SessionTime of the previous tick
        self._last_valid_position = None  # Last position > 0

        # SessionTime when this lap began at the line, None if it did not or if
        # the car was put on the track anew since.
        self._line_time = None
        self._track_length = None  # metres

        # Finished lap whose official lap time and place the sim has not
        # published yet: {'row': dict, 'stale_time': float|None, 'timed': bool,
        # 'since': float, 'done': bool, 'seconds': float|None} or None.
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
        session_num = conn.get('SessionNum')
        session_time = conn.get('SessionTime')
        fuel = conn.get('FuelLevel')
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

        pause = self._pause(session_num, session_time or 0)
        follows = pause is not None and pause <= MAX_PAUSE_S

        # Track last valid position (> 0 means actually racing/classified)
        if position is not None and position > 0:
            self._last_valid_position = position
            if self._session.first_place is None:
                self._session.first_place = position

        if self._track_length is None and pct is not None and pct > 0.1:
            self._track_length = (conn.get('LapDist') or 0) / pct

        row = {
            'Timestamp': round(elapsed, 3),
            'SessionTime': session_time,
            'Lap': self._continuous_lap,
            'SimLap': iracing_lap,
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
            'FuelLevel': round(fuel or 0, 3),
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

        self._track_fuel(follows, fuel)
        if pause is not None and not follows:
            follows = self._drove_on(pause, iracing_lap, pct, speed, conn.get('OnPitRoad'))
        if not follows:
            self._line_time = None

        # --- Detect new lap (handles iRacing lap counter resets) ---
        # After a pause the place may be that of a later lap.
        self._settle_pending_lap(last_lap, position if follows else None, now)

        if iracing_lap is not None and iracing_lap != self._iracing_lap:
            at_line = follows and self._crossed_line(iracing_lap, pct)
            if self._iracing_lap is not None:
                # Lap changed — finalize previous lap
                self._write_pending_lap()
                self._identify_session(conn, session_num, player_idx)
                self._finalize_lap(self._lap_counts(iracing_lap, at_line, conn),
                                   session_time, incidents,
                                   self._prev_last_lap_time, now)
                # The sim occasionally publishes the time on this very tick.
                self._settle_pending_lap(last_lap, None, now)
                self._continuous_lap += 1

            # Start tracking new lap
            self._iracing_lap = iracing_lap
            self._line_time = session_time if at_line else None
            self._lap.reset(start_incidents=incidents)

        # Accumulate per-lap stats
        self._lap.record(speed * 3.6, throttle, brake, gear)
        self._prev_last_lap_time = last_lap

        self._track_whole_lap(session_num, iracing_lap, pct, fuel,
                              conn.get('OnPitRoad'))

    def _pause(self, session_num, session_time):
        """Seconds since the previous tick. None if it has nothing to do with this
        one: in a new session, or a race that is started again."""
        before, self._clock = self._clock, (session_num, session_time)
        if before is None or session_num != before[0] or session_time < before[1]:
            self._write_pending_lap()
            self._session = _Session()
            return None
        return session_time - before[1]

    def _drove_on(self, pause, lap, pct, speed, on_pit_road):
        """Whether ticks were lost while the car simply drove on. One that is put
        on the track anew stands in the pits, or is farther away than it could get.
        `pct` is 0 until the sim has placed it."""
        _, last_lap, last_pct, *_ = self._prev_tick
        if not pct or None in (lap, last_lap, last_pct) or on_pit_road and speed < 1:
            return False
        laps = lap + pct - last_lap - last_pct
        return -LINE_PCT < laps < 0.5 and laps * (self._track_length or 0) < pause * TOP_SPEED

    def _identify_session(self, conn, session_num, player_idx):
        """Ask the sim whether this is a race and where the car starts."""
        session = self._session
        for entry in (conn.get('SessionInfo') or {}).get('Sessions') or []:
            if entry.get('SessionNum') == session_num:
                session.is_race = entry.get('SessionType') == 'Race'
        if session.is_race and session.grid_place is None:
            grid = (conn.get('QualifyResultsInfo') or {}).get('Results') or []
            session.grid_place = next((entry['Position'] + 1 for entry in grid
                                       if entry.get('CarIdx') == player_idx), None)

    def _crossed_line(self, lap, pct):
        """Whether the lap counter goes up by one because the car crosses the
        line. A few ticks may be missing there."""
        if self._iracing_lap is None or lap != self._iracing_lap + 1:
            return False
        before = self._prev_tick[2]
        return before is not None and pct is not None and pct < 0.5 < before

    def _lap_counts(self, lap, at_line, conn):
        """Whether the lap that has just ended is one of LapsDone."""
        session = self._session
        if not session.is_race:
            return at_line and self._line_time is not None
        if session.finished or self._iracing_lap < 1 or lap != self._iracing_lap + 1:
            return False
        # The finish is the first crossing with the checkered flag shown.
        session.finished = bool((conn.get('SessionFlags') or 0) & FLAG_CHECKERED)
        return True

    def _track_fuel(self, follows, fuel):
        """Tell what the engine burned from what was filled in. A new session or
        a car put back on the track is neither: the sim just sets a level."""
        before, self._prev_fuel = self._prev_fuel, fuel
        if not follows or before is None or fuel is None:
            return
        burned = max(before - fuel, 0)
        self._lap.burned += burned
        self._fuel_burned += burned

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

    def _finalize_lap(self, done, session_time, current_incidents,
                      stale_lap_time, now):
        """Aggregate a completed lap and hold its summary row back until the
        sim publishes the lap time and the place.

        `stale_lap_time` is CarIdxLastLapTime as of the tick before the lap
        change, i.e. still the PREVIOUS lap's time; the row is written by
        `_settle_pending_lap`. `done` tells whether the lap counts.
        """
        lap = self._lap
        self._session.laps_done += done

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

        row = {
            'Lap': self._iracing_lap,
            'LapTime': None,  # filled in by _settle_pending_lap
            'Position': None,  # both filled in by _write_pending_lap
            'PositionChange': 0,
            'Incidents': incidents_this_lap,
            'FuelUsed': round(lap.burned, 3),
            'AvgSpeed_kmh': round(avg_speed, 3),
            'MaxSpeed_kmh': round(max_speed, 1),
            'AvgThrottle': round(avg_throttle * 100, 1),
            'AvgBrake': round(avg_brake * 100, 1),
            'GearShifts': lap.gear_shifts,
            'LapsDone': self._session.laps_done,
        }

        self._pending_lap = {
            'row': row,
            'stale_time': _valid_lap_time(stale_lap_time),
            'timed': False,
            'since': now,
            'done': done,
            'seconds': None if self._line_time is None else session_time - self._line_time,
        }

    def _settle_pending_lap(self, last_lap_time, place, now):
        """Note the held-back lap's time when the sim changes it, and write the
        row when the place is settled too."""
        pending = self._pending_lap
        if pending is None:
            return
        current = _valid_lap_time(last_lap_time)
        if not pending['timed'] and current != pending['stale_time']:
            # Only the first change is about this lap. A driver who is back in
            # the session sees no time at first and then that of an old lap.
            pending['timed'] = True
            pending['row']['LapTime'] = None if current is None else round(current, 3)
        if now - pending['since'] >= LAP_TIME_SETTLE_S:
            self._write_pending_lap(place)

    def _write_pending_lap(self, place=None):
        """Write the held-back row now. Without `place` the sim may still show
        the one of the lap before, so the row says nothing about it."""
        pending, self._pending_lap = self._pending_lap, None
        if pending is None:
            return
        row, session = pending['row'], self._session
        seconds = row['LapTime'] or pending['seconds']
        if pending['done'] and seconds and self._track_length:
            # A lap is as long as the track, whatever line the car took.
            row['AvgSpeed_kmh'] = round(self._track_length / seconds * 3.6, 3)
        if place is not None and place > 0:
            row['Position'] = place
            # In practice and qualifying the place goes by the best lap time.
            if pending['done'] and session.is_race:
                row['PositionChange'] = (session.last_place or session.start_place) - place
                session.last_place = place
        self._lap_writer.writerow(row)
        self._lap_file.flush()

    def flush_pending_lap(self):
        """Write a still-held-back lap row with what is known of it. Call before
        reading the summary at shutdown."""
        self._write_pending_lap()

    def get_lap_data(self):
        """Read back the lap summary data for session summary generation.

        The summary is made by another process and knows nothing but these rows
        and the files of the session. So each row also carries, as a plain
        value, what belongs to the whole recording:
        - 'FuelTotal': everything burned
        - 'FuelPerLap': the mean of the whole laps, None without one
        - 'StartTime': when it began, in seconds since 1970
        - 'StartPosition': the place on the grid, else the first one the sim
          reported; None if this is no race
        """
        self._lap_file.flush()
        whole, session = self._recorded_lap_fuel, self._session
        recording = {'FuelTotal': self._fuel_burned,
                     'FuelPerLap': sum(whole) / len(whole) if whole else None,
                     'StartTime': self._start_time,
                     'StartPosition': session.start_place if session.is_race else None}
        laps = []
        try:
            with open(self._lap_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    laps.append({**row, **recording})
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
