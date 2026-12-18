"""Feeds every sim tick to the CSV logger, the channel archive and the track
mapper. Shared by the GUI worker and the terminal version."""

from telemetry.channel_archive import ChannelRecorder
from telemetry.session_meta import capture_setup
from telemetry.data_logger import DataLogger


class SessionRecorder:
    def __init__(self, session_dir, track_mapper):
        self.logger = DataLogger(session_dir)
        self.archive = ChannelRecorder(session_dir)
        self.track_mapper = track_mapper
        self.listeners = []  # called with every tick, on track or not
        self._reported = set()
        self._folder = session_dir
        self._last_setup = None
        self._last_check = None

    def process(self, conn, gap_ahead=None, gap_behind=None):
        """Record all ticks that arrived since the last call.

        Afterwards `conn` reads from the newest of them.
        """
        received = False
        for tick in conn.drain_ticks():
            received = True
            conn.use_tick(tick)
            for listener in self.listeners:
                self._guard(listener, tick)
            player_idx = conn.get('PlayerCarIdx')
            if not conn.get('IsOnTrack') or player_idx is None:
                continue
            self._guard(self.logger.log_tick, conn, player_idx, gap_ahead=gap_ahead,
                        gap_behind=gap_behind, now=tick.time)
            self._guard(self.archive.add, tick, gap_ahead, gap_behind)
            if not self.track_mapper.mapping_complete:
                self._guard(self._map_track, conn, player_idx)

        # Query the current SDK setup once per batch, never once per archived tick.
        if received:
            self._guard(self._snapshot,conn)

    def _snapshot(self,conn):
        now = conn.get("SessionTime")
        state = (conn.get("SessionNum"),bool(conn.get("IsOnTrack")))
        if now is None:
            return
        if not self._last_check or state!=self._last_check[0] or abs(now-self._last_check[1])>=2:
            self._last_setup = capture_setup(self._folder,conn,self._last_setup)
            self._last_check = (state,now)

    def _map_track(self, conn, player_idx):
        yaw = conn.get('YawNorth')
        self.track_mapper.record_tick(
            conn.get('CarIdxLapDistPct')[player_idx], conn.get('Speed'),
            conn.get('Yaw') if yaw is None else yaw, now=conn.get('SessionTime'))

    def _guard(self, step, *args, **kwargs):
        """One failing consumer must not stop the others. Report it once."""
        try:
            step(*args, **kwargs)
        except Exception as e:
            message = f'{step.__qualname__}: {type(e).__name__}: {e}'
            if message not in self._reported:
                self._reported.add(message)
                print(f'[recorder] {message}')

    def close(self):
        self.archive.close()
        self.logger.close()
