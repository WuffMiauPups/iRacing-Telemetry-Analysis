"""Feeds every sim tick to the CSV logger, the channel archive and the track
mapper. Shared by the GUI worker and the terminal version."""

import json
import math
import os
from types import SimpleNamespace

from telemetry.channel_archive import ChannelRecorder
from telemetry.session_meta import capture_setup
from telemetry.data_logger import DataLogger

# All that is in the folder if nobody drove, next to the empty one of the archive.
UNDRIVEN = {'session_meta.json', 'setup_history.jsonl', 'tick_losses.json',
            'telemetry_detailed.csv', 'lap_summary.csv'}


class SessionRecorder:
    def __init__(self, session_dir, track_mapper):
        self.logger = DataLogger(session_dir)
        self.archive = ChannelRecorder(session_dir)
        self.track_mapper = track_mapper
        self.listeners = []  # called with every tick, on track or not
        self.driven = False  # whether a tick on track came, no matter if it could be written
        self._reported = set()
        self._folder = session_dir
        self._last_setup = None
        self._last_check = None
        self._reader = None
        self._written = None  # tick losses last written to the folder

    def process(self, conn, gap_ahead=None, gap_behind=None, ticks=None):
        """Record all ticks that arrived since the last call, or those given.

        Afterwards `conn` reads from the newest of them.
        """
        received = False
        for tick in conn.drain_ticks() if ticks is None else ticks:
            received = True
            conn.use_tick(tick)
            for listener in self.listeners:
                self._guard(listener, tick)
            if not conn.get('IsOnTrack'):
                continue
            self.driven = True
            player_idx = conn.get('PlayerCarIdx')
            if player_idx is None:
                continue
            self._guard(self.logger.log_tick, conn, player_idx, gap_ahead=gap_ahead,
                        gap_behind=gap_behind, now=tick.time)
            self._guard(self.archive.add, tick, gap_ahead, gap_behind)
            if not self.track_mapper.mapping_complete:
                self._guard(self._map_track, conn, player_idx)

        # Query the current SDK setup once per batch, never once per archived tick.
        if received:
            self._guard(self._snapshot,conn)
            self._reader = getattr(conn, 'reader', None)
            if self._reader is not None and self._reader.lost != self._written:
                self._guard(self._write_losses)

    def _write_losses(self):
        """The reader's losses to tick_losses.json, replaced as a whole."""
        gaps = self._reader.gaps
        lost = sum(gap['lost'] for gap in gaps)
        path = os.path.join(self._folder, 'tick_losses.json')
        with open(path + '.tmp', 'w', encoding='utf-8') as f:
            f.write(json.dumps({'schema': 1, 'lost': lost, 'gaps': gaps}))  # several times faster than json.dump
        os.replace(path + '.tmp', path)
        self._written = lost

    def _snapshot(self,conn):
        now = conn.get("SessionTime")
        state = (conn.get("SessionNum"),bool(conn.get("IsOnTrack")))
        if now is None:
            return
        if not self._last_check or state!=self._last_check[0] or abs(now-self._last_check[1])>=2:
            self._last_setup = capture_setup(self._folder,conn,self._last_setup)
            self._last_check = (state,now)

    def _map_track(self, conn, player_idx):
        # The car does not move where it points: on an oval it is always turned in a bit.
        slip = math.atan2(conn.get('VelocityY') or 0, conn.get('VelocityX') or 0)
        self.track_mapper.record_tick(
            conn.get('CarIdxLapDistPct')[player_idx], conn.get('Speed'),
            conn.get('YawNorth') - slip, now=conn.get('SessionTime'), on_pit_road=conn.get('OnPitRoad'))

    def _guard(self, step, *args, **kwargs):
        """One failing consumer must not stop the others. Report it once."""
        try:
            step(*args, **kwargs)
        except Exception as e:
            message = f'{step.__qualname__}: {type(e).__name__}: {e}'
            if message not in self._reported:
                self._reported.add(message)
                print(f'[recorder] {message}')

    def leave(self, ticks):
        """Let go of the reader, which goes on for another recording: `ticks` are
        those of it that came already. close() can run beside that one then."""
        if self._reader is not None:
            self._reader = SimpleNamespace(gaps=self._reader.cut(ticks))

    def close(self):
        if self._reader is not None:
            self._guard(self._write_losses)
        self.archive.close()
        self.logger.close()

    def discard(self):
        """Remove the folder of a closed recording nobody drove in. If it holds
        anything that was not made here, it stays as it is."""
        names = set(os.listdir(self._folder)) - {self.archive.folder.name}
        if names <= UNDRIVEN:
            os.rmdir(self.archive.folder)  # comes first, it fails if something is in there
            for name in names:
                os.remove(os.path.join(self._folder, name))
            os.rmdir(self._folder)
