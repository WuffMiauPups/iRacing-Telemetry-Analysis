"""Feeds every sim tick to the CSV logger, the channel archive and the track
mapper. Shared by the GUI worker and the terminal version."""

from telemetry.channel_archive import ChannelRecorder
from telemetry.data_logger import DataLogger


class SessionRecorder:
    def __init__(self, session_dir, track_mapper):
        self.logger = DataLogger(session_dir)
        self.archive = ChannelRecorder(session_dir)
        self.track_mapper = track_mapper
        self._reported = set()

    def process(self, conn, gap_ahead=None, gap_behind=None):
        """Record all ticks that arrived since the last call.

        Afterwards `conn` reads from the newest of them.
        """
        for tick in conn.drain_ticks():
            conn.use_tick(tick)
            player_idx = conn.get('PlayerCarIdx')
            if not conn.get('IsOnTrack') or player_idx is None:
                continue
            self._guard(self.logger.log_tick, conn, player_idx, gap_ahead=gap_ahead,
                        gap_behind=gap_behind, now=tick.time)
            self._guard(self.archive.add, tick, gap_ahead, gap_behind)
            if not self.track_mapper.mapping_complete:
                self._guard(self._map_track, conn, player_idx)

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
