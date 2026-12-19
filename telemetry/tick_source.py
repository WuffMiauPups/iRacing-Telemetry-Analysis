"""Gap-free 60 Hz reader for the sim's shared memory.

The sim keeps its last few ticks in a small ring of buffers. A thread polls
that ring far faster than the sim writes and copies every new buffer as a
whole. Each tick is therefore consistent in itself, and slow consumers
(YAML parsing, GUI snapshots) only lengthen the queue instead of losing data.
"""

import struct
import threading
import time
from collections import deque, namedtuple

import irsdk
import numpy as np

import config

_HEADER = struct.Struct('<12i')       # irsdk_header up to the buffer table
_BUFFER = struct.Struct('<3i')        # tickCount, bufOffset, tickCountBegin
_BUFFER_TABLE, _BUFFER_SIZE = 48, 16
_VAR = struct.Struct('<4i32s64s32s')  # irsdk_varHeader, 144 bytes
_FORMATS = ('B', '?', 'i', 'I', 'f', 'd')
_DTYPES = ('u1', '?', '<i4', '<u4', '<f4', '<f8')

Tick = namedtuple('Tick', 'number time layout data')


def _text(raw):
    return raw.split(b'\0')[0].decode('cp1252', 'replace')


class Layout:
    """Where each channel sits inside a tick buffer."""

    def __init__(self, raw, row_size):
        self.raw = raw
        self.row_size = row_size
        self.channels = {}
        self._readers = {}
        names, formats, offsets = [], [], []
        for at in range(0, len(raw), _VAR.size):
            kind, offset, count, _, name, desc, unit = _VAR.unpack_from(raw, at)
            name = _text(name)
            if not (name and 0 <= kind < len(_FORMATS) and count > 0):
                continue
            dtype = np.dtype(_DTYPES[kind])
            if not 0 <= offset <= row_size - count * dtype.itemsize:
                continue
            self.channels[name] = {'unit': _text(unit), 'desc': _text(desc),
                                   'type': kind, 'count': count}
            self._readers[name] = (struct.Struct('<' + _FORMATS[kind] * count),
                                   offset, count)
            names.append(name)
            formats.append((dtype, (count,)) if count > 1 else dtype)
            offsets.append(offset)
        self.dtype = np.dtype({'names': names, 'formats': formats,
                               'offsets': offsets, 'itemsize': row_size})

    def __contains__(self, name):
        return name in self._readers

    def value(self, data, name):
        reader, offset, count = self._readers[name]
        values = reader.unpack_from(data, offset)
        return values[0] if count == 1 else list(values)


class BufferRing:
    """Copies ticks that have not been seen yet out of the shared memory."""

    def __init__(self, memory):
        self._memory = memory
        self._last = None
        self._key = None
        self._layout = None
        self.lost = 0
        self.gaps = []  # one entry per loss, at the first tick seen again

    def _current_layout(self, header):
        _, _, _, info_update, _, _, count, offset, _, row_size, _, _ = header
        key = (info_update, count, offset, row_size)
        if key != self._key:
            raw = bytes(self._memory[offset:offset + count * _VAR.size])
            if (self._layout is None or raw != self._layout.raw
                    or row_size != self._layout.row_size):
                self._layout = Layout(raw, row_size)
            self._key = key
        return self._layout

    def read_new(self):
        """All unseen ticks, oldest first."""
        header = _HEADER.unpack_from(self._memory, 0)
        buffers = range(header[8])
        table = [(_BUFFER.unpack_from(self._memory, _BUFFER_TABLE + _BUFFER_SIZE * i), i)
                 for i in buffers]
        if not table or header[6] <= 0:
            return []
        newest = max(entry[0][0] for entry in table)
        if self._last is None or newest < self._last:
            # First read, or the sim restarted its counter for a new session.
            self._last = newest - 1
        if newest == self._last:
            return []

        layout = self._current_layout(header)
        now = time.time()
        ticks = []
        for (number, offset, _), i in sorted(table):
            if number <= self._last:
                continue
            data = bytes(self._memory[offset:offset + layout.row_size])
            after, _, begun = _BUFFER.unpack_from(
                self._memory, _BUFFER_TABLE + _BUFFER_SIZE * i)
            # Skip an older buffer the sim is already overwriting. The newest
            # one is never next in line, and older sim builds leave the
            # "begun" counter at zero.
            torn = number != newest and begun not in (0, number)
            if after != number or torn:
                continue
            ticks.append(Tick(number, now - (newest - number) / config.SAMPLE_HZ,
                              layout, data))
        last = self._last
        for tick in ticks:
            if tick.number - last > 1:
                self.gaps.append({
                    'tick': tick.number, 'lost': tick.number - last - 1, 'time': tick.time,
                    'session_tick': layout.value(tick.data, 'SessionTick')
                    if 'SessionTick' in layout else None,
                    'session': layout.value(tick.data, 'SessionNum')
                    if 'SessionNum' in layout else None})
            last = tick.number
        if ticks:
            self.lost += ticks[-1].number - self._last - len(ticks)
            self._last = ticks[-1].number
        return ticks


class TickReader(threading.Thread):
    """Collects every sim tick in the background until it is drained."""

    def __init__(self):
        super().__init__(name='TickReader', daemon=True)
        self._stop_event = threading.Event()
        self._queue = deque(maxlen=config.SAMPLE_HZ * config.TICK_QUEUE_S)
        self._lost_before = 0
        self._gaps_before = []
        self._ring = None

    @property
    def lost(self):
        """Ticks the sim published but this reader never saw."""
        return self._lost_before + (self._ring.lost if self._ring else 0)

    @property
    def gaps(self):
        """Where the lost ticks were, earlier connections first."""
        return self._gaps_before + (self._ring.gaps if self._ring else [])

    def drain(self):
        ticks = []
        while self._queue:
            ticks.append(self._queue.popleft())
        return ticks

    def stop(self):
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=2)

    def run(self):
        ir = irsdk.IRSDK()
        next_check = 0.0
        while not self._stop_event.is_set():
            try:
                now = time.monotonic()
                if now >= next_check:
                    next_check = now + 0.25
                    if not (ir.is_initialized and ir.is_connected):
                        self._drop_ring()
                        ir.shutdown()
                        if not ir.startup():
                            self._stop_event.wait(0.5)
                            continue
                        self._ring = BufferRing(ir._shared_mem)
                if self._ring is not None:
                    self._queue.extend(self._ring.read_new())
            except Exception as e:
                print(f'[tick_source] {type(e).__name__}: {e}')
                self._drop_ring()
                ir.shutdown()
                self._stop_event.wait(0.5)
            self._stop_event.wait(config.TICK_POLL_S)
        self._drop_ring()
        ir.shutdown()

    def _drop_ring(self):
        self._lost_before = self.lost
        self._gaps_before = self.gaps
        self._ring = None
