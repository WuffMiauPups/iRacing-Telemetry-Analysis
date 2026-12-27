"""Telemetry worker for the PySide6 GUI.

Runs in its own QThread. Ten times per second it records all sim ticks (60 Hz)
that arrived meanwhile, builds one snapshot dict, and emits it for the GUI. The loop
logic is lifted from main.py and adapted so the worker can shut down
responsively.

Every session gets a recording of its own. A tick that does not simply follow
the one before waits until it is clear which session it belongs to.
"""

import os
import threading
import time
import copy
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime

from PySide6.QtCore import QObject, Signal, Slot

import config
from telemetry.connection import IRacingConnection
from telemetry.timing import TimingMonitor
from telemetry.session import SessionMonitor
from telemetry.track_map import TrackMapper
from telemetry.track_db import get_track_key, load_sector_splits
from telemetry.recorder import SessionRecorder
from telemetry.finish import finish
from telemetry.session_meta import write_session_meta
from telemetry.session_history import get_track_pb
from telemetry.tick_source import Moment, how_far, moment
from engineer.strategy.advice import Advisor
from engineer.strategy import pitlane
from engineer.strategy.fuel import STOP_COST, TYRE_TIME, standing


RACE_LOGS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'race_logs')
PIT_LANES = os.path.join(RACE_LOGS_DIR, 'pit_lanes.json')  # what the cars showed on tracks that were not known

# Finish the recording this many seconds after iRacing drops, provided at
# least one completed lap was recorded.
AUTO_FINALIZE_DISCONNECT_SEC = 5
# A sim that was started anew may still show the session data of before. This
# long they get to change.
SESSION_DATA_SEC = 5


def _detect_session_type(conn):
    try:
        si = conn.session_info
        if si and 'Sessions' in si:
            sessions = si['Sessions']
            session_num = conn.get('SessionNum')
            if session_num is not None and session_num < len(sessions):
                return sessions[session_num].get('SessionType', 'Session')
    except Exception:
        pass
    return 'Session'


def _car(info):
    """The name of the driver's own car, None while it is not known."""
    return next((d.get('CarScreenName') for d in info.get('Drivers') or []
                 if d.get('CarIdx') == info.get('DriverCarIdx')), None)


def _tank(info):
    """The litres the tank may hold in this session, None while that is not known."""
    return (float(info.get('DriverCarFuelMaxLtr') or 0)
            * float(info.get('DriverCarMaxFuelPct') or 0)) or None


def _create_session_dir(track_name, session_type):
    date_str = datetime.now().strftime('%Y-%m-%d_%H-%M')
    safe_track = ''.join(c if c.isalnum() or c in ' -_' else '_'
                         for c in (track_name or 'Unknown'))
    safe_track = safe_track.strip().replace('  ', ' ').replace(' ', '_')
    safe_session = (session_type or 'Session').replace(' ', '_')

    folder = f'{date_str}_{safe_track}_{safe_session}'
    path = os.path.join(RACE_LOGS_DIR, folder)
    if os.path.exists(path):
        suffix = 2
        while os.path.exists(f'{path}_{suffix}'):
            suffix += 1
        path = f'{path}_{suffix}'
    os.makedirs(path, exist_ok=True)
    return path


class TelemetryWorker(QObject):
    """Owns the iRacing connection + telemetry state. Emits snapshot(dict)."""

    snapshot = Signal(dict)
    recorded = Signal()  # a recording is finished, with its summary and images

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False
        # Reserve in litres and whether refuelling is allowed (None: not known).
        # Set from the GUI thread as one value, like stop().
        self.fuel_settings = (0.0, None)
        # Lazily created so a paused-not-connected state is possible.
        self.conn = None
        self._reading = False  # whether the reader of the ticks was started
        self._finishing = []   # threads that finish the recordings before
        # What is known of the last session recorded, and what came after it.
        self._place = (None, None, None)  # track, own car and server
        self._track_name = 'Unknown'
        self._session_type = 'Session'
        self._track_pb = None
        self._at = None        # the last tick, as a Moment
        self._seam = False     # whether the next one has to be shown to go on from it
        self._waiting = []     # ticks not known to belong to a recording
        self._clear()

    def _clear(self):
        """Everything that belongs to one recording."""
        self.timing = None
        self.session = None
        self.track_mapper = None
        self.recorder = None
        self._shadow = None
        self._lane = None     # the pit lane of the track, if stops are to be planned there
        self._display = None
        self.data_logger = None
        self.advisor = None
        self._fuel_error = None
        self._unclear = None  # since when it is open what the waiting ticks belong to

        self._session_dir = None
        self._track_saved = False
        self._cached_gap_ahead = None
        self._cached_gap_behind = None
        self._last_session_refresh = 0
        # Live sector-delta tracking (3 main sectors).
        self._session_sector_bests = [None, None, None]
        self._last_completed_sector_count = 0
        self._last_sector_delta = None  # dict or None

    @Slot()
    def run(self):
        """Entry point posted by QThread.started. Records one session after the
        other until stop()."""
        self.conn = IRacingConnection()
        self._emit_waiting("Warte auf iRacing …")
        self._poll_startup()
        more = not self._stop
        while more:
            self._clear()
            self._session()
            more = self._await_next()
        try:
            self.conn.shutdown()
        except Exception:
            pass
        for thread in self._finishing:
            thread.join()

    def _session(self):
        """One recording from its first tick to its last."""
        try:
            self._setup()
            self._main_loop()
        except Exception as e:
            print(f"[worker] Loop aborted: {e}")
            # Begun again it would most likely fail again, with a new folder each
            # time. What still comes of this session is passed over.
            self._seam = False
            self._emit_waiting("Aufzeichnung nach einem Fehler beendet. Weiter mit der nächsten Session.")
        finally:
            try:
                self._shutdown()
            finally:
                if self._display is not None:
                    self._display.close()
                if self._shadow is not None:
                    error = self._shadow.close()
                    if error:
                        print(f'[worker] strategy log incomplete: {error}')

    def stop(self):
        self._stop = True

    # ------------------------------------------------------------------
    # Setup / shutdown
    # ------------------------------------------------------------------
    def _setup(self):
        if self._waiting:  # the first ticks of the session; none if the app was just started
            self.conn.use_tick(self._waiting[0])
            if self.conn.reader is not None:
                self.conn.reader.cut(self._waiting)  # losses before them are none of its own
        # What is recorded comes first: if a later step fails, the session counts as begun.
        self._at, self._seam = Moment(self.conn.get('SessionNum'), None, None), False
        self._place = self._where()
        self._session_type = _detect_session_type(self.conn)
        self.session = SessionMonitor(self.conn)
        track_name = (self.session.get_session_info() or {}).get('track_name', 'Unknown')
        if track_name != self._track_name:
            self._track_name, self._track_pb = track_name, None
        if not self._reading:
            self._reading = True
            self.conn.start_reader()

        _track_key = self._place[0]
        splits = load_sector_splits(_track_key) if _track_key else None

        self.timing = TimingMonitor(self.conn, sector_splits=splits)
        self.track_mapper = TrackMapper()

        if _track_key and self.track_mapper.load_from_db(_track_key):
            self._track_saved = True

        # A busy disk can take seconds for a new folder. The display goes on meanwhile.
        with ThreadPoolExecutor(1) as pool:
            made = pool.submit(self._make_recorder, _track_key)
            while not wait([made], .2).done:
                self._emit_waiting("Aufzeichnung wird angelegt …", connected=True)
        self.recorder = made.result()
        self._watch_fuel()
        if os.environ.get('IRACING_STRATEGY_SHADOW') == '1':
            try:
                from engineer.strategy.shadow import Shadow
                target = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                      'AI_Development', 'LS06', os.path.basename(self._session_dir))
                self._shadow = Shadow(target, hz=config.SAMPLE_HZ)
                self.recorder.listeners.append(self._shadow.take)
            except Exception as exc:
                print(f'[worker] strategy measurement unavailable: {exc}')
        self.data_logger = self.recorder.logger
        self._track_key = _track_key
        # All-time PB at this track. The first time its recordings are read, which
        # takes seconds; only a quick answer is waited for.
        thread = threading.Thread(target=self._look_up_pb, args=(self._track_name,), daemon=True)
        thread.start()
        thread.join(.2)

    def _make_recorder(self, track_key):
        self._session_dir = _create_session_dir(self._track_name, self._session_type)
        write_session_meta(self._session_dir, self.conn, track_key,
                            self._track_name, self._session_type)
        return SessionRecorder(self._session_dir, self.track_mapper)

    def _look_up_pb(self, track_name):
        try:
            track_pb = get_track_pb(RACE_LOGS_DIR, track_name)
        except Exception as e:
            print(f"[worker] track PB lookup failed: {e}")
            return
        if track_name == self._track_name:
            self._track_pb = track_pb

    def _poll_startup(self):
        """Like conn.connect(), but looks more often and respects the stop flag,
        so neither the live view nor window-close hangs on a 2-second sleep."""
        while not self._stop:
            try:
                if self.conn.ir.startup():
                    self.conn.connected = True
                    self.conn._last_reinit = time.time()
                    self.conn._cache_session_data()
                    return
            except Exception:
                pass
            time.sleep(0.5)

    def _shutdown(self):
        if self.recorder is None:
            return
        self._record_ticks()
        self.recorder.leave(self._waiting)
        # Writing the last files takes up to a second, summary and images many.
        # The next recording does not wait for them.
        thread = threading.Thread(target=self._finish, daemon=True, args=(
            self.recorder, self._session_dir, self._track_name, self._session_type))
        self._finishing = [t for t in self._finishing if t.is_alive()] + [thread]
        self.recorder = None
        thread.start()

    def _finish(self, recorder, session_dir, track_name, session_type):
        # Session summaries (mirrors main.py finally block).
        try:
            recorder.logger.flush_pending_lap()
            laps = recorder.logger.get_lap_data()
            recorder.close()  # complete files before analysing them
            if recorder.driven:
                finish(session_dir, laps, track_name, session_type)
            else:
                recorder.discard()
        except Exception as e:
            print(f"[worker] Finishing the recording failed: {e}")
        self.recorded.emit()

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    def _main_loop(self):
        disconnect_at = None  # set when iRacing drops; reset on reconnect
        while not self._stop:
            now = time.time()
            try:
                is_connected = self.conn.check_connection()
            except Exception:
                self._record_ticks()
                # If check_connection itself blows up, sleep briefly and retry.
                time.sleep(0.5)
                continue

            # Auto-finalize on sustained disconnect with recorded lap data.
            if not is_connected:
                if disconnect_at is None:
                    disconnect_at = now
                    # What came before the break. Later ticks wait until it is
                    # known where the sim is then.
                    self._record_ticks(more=False)
                    self._seam, self._unclear = True, None
                elif (now - disconnect_at >= AUTO_FINALIZE_DISCONNECT_SEC
                      and self.data_logger is not None
                      and self.data_logger._continuous_lap > 0):
                    print(f"[worker] iRacing seit {now - disconnect_at:.0f}s offline, "
                          f"{self.data_logger._continuous_lap} Runde(n) aufgezeichnet. "
                          f"Session wird automatisch finalisiert.")
                    self._emit_waiting(
                        "Session beendet — Analyse verfügbar im Analyze-Tab.")
                    return  # _session() finishes the files, run() waits for iRacing
                # Still disconnected: show waiting + poll.
                self._emit_waiting("Warte auf iRacing …")
                time.sleep(config.TICK_RATE)
                continue
            elif disconnect_at is not None:
                print(f"[worker] iRacing reconnected after {now - disconnect_at:.0f}s.")
                disconnect_at = None

            self._record_ticks()
            another = self._elsewhere() or self._verdict()
            if another:
                print('[worker] Andere Session. Neue Aufzeichnung.')
                self._seam = True
                return  # _session() finishes the files, run() begins the next
            if another is False:
                self._go_on()
                self._record_ticks()

            on_track = self.conn.get('IsOnTrack')
            on_track = bool(on_track) if on_track is not None else False
            player_idx = self.conn.get('PlayerCarIdx')

            if not self._waiting and now - self._last_session_refresh > config.SESSION_REFRESH:
                self.conn.refresh_session_data()
                self._last_session_refresh = now
                # The list of sessions may not have been readable at the start.
                self._session_type = _detect_session_type(self.conn)
                self._sync_display()

            snap = self._build_snapshot(on_track, player_idx)
            self.snapshot.emit(snap)

            time.sleep(config.TICK_RATE)

        # Stopped. Whether the last ticks go on will not be found out any more,
        # the session number has to do.
        self._record_ticks()
        self._go_on()
        self._record_ticks(more=False)

    def _await_next(self):
        """Wait until there is another session to record and it is clear which.

        After a longer break that may also be the same one. False if the worker
        is stopped before.
        """
        while True:
            self._record_ticks()
            self._seam = self._seam or self._elsewhere()
            another = self._verdict()
            if another or another is False and self._seam:
                return True
            if another is False:
                self._go_on()
            if self._stop:
                return False
            if len(self._waiting) > 1:  # the sim is there, but what it does is not clear yet
                self._emit_waiting("Session wird erkannt …", connected=True)
            else:
                self._emit_waiting("Warte auf iRacing …")
            time.sleep(config.TICK_RATE)
            if self.conn.connected:
                try:
                    self.conn.check_connection()
                except Exception:
                    pass
            else:
                gone_at = time.time()
                self._poll_startup()
                self._unclear = None
                if time.time() - gone_at >= AUTO_FINALIZE_DISCONNECT_SEC:
                    self._seam = True

    def _where(self):
        weekend = self.conn.weekend_info
        return (get_track_key(weekend), _car(self.conn.driver_info or {}),
                (weekend or {}).get('SubSessionID'))

    def _elsewhere(self):
        """Whether track, own car or server are others than in the last recording.

        What cannot be read at the moment says nothing. Without a server, in a
        test drive or against the AI, its number is 0.
        """
        now = self._where()
        moved = any(None not in (a, b) and a != b for a, b in zip(self._place, now))
        if not moved:
            self._place = tuple(b if a is None else a for a, b in zip(self._place, now))
        return moved

    def _verdict(self):
        """Whether the ticks that wait are of another session than the ones before
        them, None while that is not clear."""
        if len(self._waiting) < 2:
            return None
        last, first = self._at, moment(self._waiting[0])
        steps = 0 if last.tick is None else first.tick - last.tick
        kind = self._session_kind(first.session)
        other = first.session != last.session
        moved = self._elsewhere() or not other and kind and self._session_type not in ('Session', kind)
        if other:  # the next one of the same server, where the counter goes on
            follows = 0 <= steps <= config.SAMPLE_HZ
        else:  # the same one after a break, with its clock in step with the counter
            follows = steps > 0 and abs(
                steps - (first.time - last.time) * config.SAMPLE_HZ) <= config.SAMPLE_HZ
        if kind is None or not (moved or follows):
            self._unclear = self._unclear or time.time()
            if time.time() - self._unclear < SESSION_DATA_SEC:
                self.conn.refresh_session_data()
                return None
        return bool(moved or other)

    def _go_on(self):
        """Take the ticks that wait for ones of the same session."""
        self._at, self._seam, self._unclear = Moment(self._at.session, None, None), False, None

    def _sync_display(self):
        # Only a race gets the secondary, bounded consumer.
        try:
            number = self.conn.get('SessionNum')
            race = self._session_type == 'Race' and number is not None
            weekend = self.conn.weekend_info or {}
            track = weekend.get('TrackName')
            info = self.conn.driver_info or {}
            drivers = info.get('Drivers') or []
            car = _car(info)
            numbers = {d['CarIdx']:str(d['CarNumber']) for d in drivers if 'CarNumber' in d}
            if self._display is not None:
                # Session data that cannot be read for a moment says nothing;
                # the type is then the fallback of _detect_session_type.
                if (self._session_type in ('Race', 'Session') and self._display.session == number
                        and track in (None, self._lane.track) and car in (None, self._display.engine.car)):
                    if numbers:
                        self._display.engine.numbers = numbers
                    self._display.engine.tank = _tank(info) or self._display.engine.tank
                    return
                self.recorder.listeners.remove(self._display.take)
                self._display.close()
                self._display = None
            if self._lane and self._lane.take in self.recorder.listeners:
                self.recorder.listeners.remove(self._lane.take)
            if track and (self._lane is None or self._lane.track != track):
                self._lane = pitlane.find(weekend, info.get('DriverPitTrkPct'), PIT_LANES)
            if not race or not car or not track or not self._lane:
                if self._lane and self._lane.missing:  # whoever drives in or out shows where that is; the display does it itself
                    self.recorder.listeners.append(self._lane.take)
                return
            from engineer.strategy.calls import LOG
            from engineer.strategy.driver import Driver, LiveDriver
            self._display = LiveDriver(Driver(track,car,numbers,config.SAMPLE_HZ,_tank(info),self._lane),number)
            if self._session_dir:
                self._display.log = os.path.join(self._session_dir, LOG)
            self.recorder.listeners.append(self._display.take)
        except Exception as exc:
            print(f'[worker] Strategy display unavailable: {exc}')

    def _record_ticks(self, more=True):
        """Record the ticks that go on from the last one, the others wait. Without
        a recording they are passed over. `more` is False where a break begins."""
        new = self.conn.drain_ticks()
        self._waiting += new
        own, self._at = (0, self._at) if self._seam else how_far(self._at, self._waiting, more)
        ticks, self._waiting = self._waiting[:own], self._waiting[own:]
        if self.recorder is not None:
            self.recorder.process(self.conn, gap_ahead=self._cached_gap_ahead,
                                  gap_behind=self._cached_gap_behind, ticks=ticks)
        if new:
            self.conn.use_tick(new[-1])  # the display does not wait

    def _watch_fuel(self):
        """Let the strategy see every tick the recorder gets."""
        self.advisor = Advisor(self._session_kind, config.SAMPLE_HZ)
        self.recorder.listeners.append(self.advisor.take)

    def _session_kind(self, number):
        sessions = (self.conn.session_info or {}).get('Sessions') or []
        return sessions[number].get('SessionType') if 0 <= number < len(sessions) else None

    def _fuel_plan(self):
        """The finished fuel plan for the display; None if it cannot be made.

        The ticks carry time.time() from the reader, so the age of the data
        is taken on that clock.
        """
        try:
            info = self.conn.driver_info or {}
            reserve, refuel = self.fuel_settings
            car = _car(info)
            cost = STOP_COST.get((car, (self.conn.weekend_info or {}).get('TrackName')))
            if cost is None and car and self._lane:  # not measured with this car here
                still, rate, _ = standing(car)
                cost = self._lane.cost()[1] + still, rate
            return self.advisor.advice(time.time(), _tank(info), reserve, refuel, cost, TYRE_TIME.get(car))
        except Exception as e:
            message = f'{type(e).__name__}: {e}'
            if message != self._fuel_error:
                self._fuel_error = message
                print(f'[worker] fuel plan failed: {message}')
            return None

    def _build_snapshot(self, on_track, player_idx):
        """Build one snapshot dict from the current iRacing state."""
        snap = {
            'connected': bool(self.conn and self.conn.connected),
            'on_track': on_track,
            'player_idx': player_idx,
            'session_info': self.session.get_session_info() if self.session else None,
            'session_type': self._session_type,
            'timing_data': None,
            'qual_data': None,
            'track_outline': None,
            'cars': [],
            'map_status': 'Nicht auf der Strecke',
            'track_pb': self._track_pb,
            'track_name': self._track_name,
            'fuel_plan': self._fuel_plan(),
            'strategy': self._display.current() if self._display is not None else None,
            'lost_ticks': self.conn.reader.lost
            if getattr(self.conn, 'reader', None) is not None else 0,
            'car_status': {
                'rpm': self.conn.get('RPM') if self.conn else None,
                'oil_temp': self.conn.get('OilTemp') if self.conn else None,
                'water_temp': self.conn.get('WaterTemp') if self.conn else None,
                'voltage': self.conn.get('Voltage') if self.conn else None,
                'rpm_redline': (self.conn.get('DriverCarRedLine')
                                or self.conn.get('DriverCarSLShiftRPM')
                                if self.conn else None),
            },
        }

        if not (on_track and player_idx is not None):
            return snap

        snap["drive"] = {key:self.conn.get(channel) for key,channel in (
            ("speed","Speed"),("gear","Gear"),("position","PlayerCarPosition"),("lap","Lap"),
            ("fuel","FuelLevel"),("brake","Brake"),("throttle","Throttle"))}

        # Track mapping (first lap only, fed by the recorder)
        if not self.track_mapper.mapping_complete:
            if self.track_mapper.try_finish_mapping() and not self._track_saved:
                if self._track_key:
                    self.track_mapper.save_to_db(self._track_key)
                    self._track_saved = True
            snap['map_status'] = f"Erfasse … {self.track_mapper.coverage_pct}% Abdeckung"

        # Map: track outline + live cars
        if self.track_mapper.mapping_complete:
            snap['track_outline'] = list(self.track_mapper.get_track_outline())
            positions = self.conn.get('CarIdxPosition')
            lap_dist_pcts = self.conn.get('CarIdxLapDistPct')
            cars = []
            if positions and lap_dist_pcts:
                for car_idx in range(len(positions)):
                    pos = positions[car_idx]
                    if pos is None or pos <= 0:
                        continue
                    if car_idx >= len(lap_dist_pcts):
                        continue
                    pct = lap_dist_pcts[car_idx]
                    if pct is None or pct < 0:
                        continue
                    xy = self.track_mapper.get_position(pct)
                    if xy is None:
                        continue
                    x, y = xy
                    cars.append({
                        'x': x,
                        'y': y,
                        'car_number': self.timing.get_car_number(car_idx),
                        'driver_name': self.timing.get_driver_name(car_idx),
                        'position': pos,
                        'is_player': car_idx == player_idx,
                    })
            snap['cars'] = cars
            src = 'DB' if self._track_saved else 'Live'
            snap['map_status'] = f"Map aktiv [{src}] ({self.track_mapper.point_count} Punkte)"

        # Timing data (expensive YAML-touching bits)
        try:
            self.timing.update_sectors()
            timing_data = self.timing.get_timing_data()
            snap['timing_data'] = timing_data
            if timing_data:
                ca = timing_data.get('catch_ahead')
                cb = timing_data.get('catch_behind')
                self._cached_gap_ahead = ca.get('gap') if ca else None
                self._cached_gap_behind = cb.get('gap') if cb else None
        except Exception:
            pass

        # Live sector-delta: detect newly completed sectors and update bests.
        self._update_sector_delta(player_idx)
        snap['sector_delta'] = self._last_sector_delta
        snap['sector_bests'] = list(self._session_sector_bests)

        # Qualifying display data (best/last/delta)
        snap['qual_data'] = self._build_qual_data(snap.get('timing_data'), player_idx)

        return snap

    def _update_sector_delta(self, player_idx):
        """Detect sector completions via SectorTracker's completed_sectors
        list. Populate self._last_sector_delta with the most recent one."""
        try:
            current = self.timing.sector_tracker.get_current_sectors(player_idx) or []
        except Exception:
            return

        prev_count = self._last_completed_sector_count
        curr_count = len(current)

        newly_completed = []  # list of (sector_idx_0_based, time)
        if curr_count > prev_count:
            # One sector just completed mid-lap (idx 0 or 1 for 3-sector setup).
            newly_completed.append((curr_count - 1, current[-1]))
        elif curr_count == 0 and prev_count > 0:
            # S/F crossed — the final sector (last one) just landed in
            # last_lap_sectors. Pull its time from there.
            last = self.timing.sector_tracker.get_last_lap_sectors(player_idx) or []
            n = self.timing.sector_tracker.num_sectors
            if len(last) == n:
                newly_completed.append((n - 1, last[-1]))

        self._last_completed_sector_count = curr_count

        for idx, t in newly_completed:
            # Grow the bests list if the tracker has more sectors than expected.
            while len(self._session_sector_bests) <= idx:
                self._session_sector_bests.append(None)
            prev_best = self._session_sector_bests[idx]
            is_new_best = (prev_best is None) or (t < prev_best)
            if is_new_best:
                self._session_sector_bests[idx] = t
            self._last_sector_delta = {
                'sector_idx': idx,
                'time': t,
                'best': self._session_sector_bests[idx],
                'delta': 0.0 if is_new_best else (t - prev_best),
                'is_new_best': is_new_best,
            }

    def _build_qual_data(self, timing_data, player_idx):
        """Compact dict specifically for QualifyingPanel."""
        player = (timing_data or {}).get('player') if timing_data else None
        best = None
        last = None
        if player:
            best = player.get('best_lap')
            last = player.get('last_lap')
        # Fall back to the sim's personal best if timing_data was unavailable.
        if best is None:
            b = self.conn.get('LapBestLapTime')
            if b is not None and b > 0:
                best = b
        if last is None:
            l = self.conn.get('LapLastLapTime')
            if l is not None and l > 0:
                last = l

        delta = None
        if best is not None and last is not None:
            delta = last - best

        sectors_last = []
        sectors_best_total = None
        if player_idx is not None and self.timing is not None:
            try:
                sectors_last = list(self.timing.sector_tracker.get_last_lap_sectors(player_idx) or [])
                if sectors_last:
                    sectors_best_total = sum(sectors_last)
            except Exception:
                sectors_last = []

        return {
            'best_lap': best,
            'last_lap': last,
            'delta': delta,
            'sectors_last': sectors_last,
            'sectors_best_total': sectors_best_total,
        }

    def _emit_waiting(self, msg, connected=False):
        self.snapshot.emit({
            'connected': connected,
            'on_track': False,
            'player_idx': None,
            'session_info': None,
            'session_type': '',
            'timing_data': None,
            'qual_data': None,
            'track_outline': None,
            'cars': [],
            'map_status': msg,
        })
