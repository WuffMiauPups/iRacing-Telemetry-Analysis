"""Gap-free 60 Hz reader for the sim's shared memory.

The sim keeps its last few ticks in a small ring of buffers. A thread polls
that ring far faster than the sim writes and copies every new buffer as a
whole. Each tick is therefore consistent in itself, and slow consumers
(YAML parsing, GUI snapshots) only lengthen the queue instead of losing data.
Ticks that fall out of the full queue are counted like the ones never seen.
"""

import ctypes
import struct
import threading
import time
from collections import deque, namedtuple
from contextlib import contextmanager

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
# How far a session is; tick and time are None before the first tick of it.
Moment = namedtuple('Moment', 'session tick time')


def _text(raw):
    return raw.split(b'\0')[0].decode('cp1252', 'replace')


def _gap(tick, lost):
    """What is kept of a loss: the first tick seen again, and how many before it."""
    layout = tick.layout
    return {
        'tick': tick.number, 'lost': lost, 'time': tick.time,
        'session_tick': layout.value(tick.data, 'SessionTick')
        if 'SessionTick' in layout else None,
        'session': layout.value(tick.data, 'SessionNum')
        if 'SessionNum' in layout else None}


def _empty(layout, data):
    """Whether nothing is in the tick: SessionTick is zero in no tick of a
    session under way."""
    return 'SessionTick' in layout and not layout.value(data, 'SessionTick')


def moment(tick):
    return Moment(*(tick.layout.value(tick.data, name)
                    for name in ('SessionNum', 'SessionTick', 'SessionTime')))


def goes_on(last, now):
    """Whether `now` simply comes next: the sim counts its ticks through all
    sessions of a server, and up to a second of them may be lost."""
    return (last.session in (None, now.session)
            and (last.tick is None or 0 < now.tick - last.tick <= config.SAMPLE_HZ))


def how_far(last, ticks, more=True):
    """How many of the ticks go on from the moment `last`, and the moment reached.

    A single tick out of line is a slip and is counted along. The newest one may
    be the first of something else as long as there are `more` to come.
    """
    moments = [moment(tick) for tick in ticks]
    for n, now in enumerate(moments):
        if goes_on(last, now):
            last = now
        elif goes_on(now, moments[n + 1]) if n + 1 < len(moments) else more:
            return n, last
    return len(ticks), last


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
        self.gaps = []  # one entry per loss, until TickReader takes them over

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
        if self._last is not None and newest < self._last:
            self._last = None  # the sim restarted its counter for a new session
        # Without a tick read yet the newest one is the first. A sim that is just
        # starting has nothing in its memory, and nothing is lost before that.
        last = newest - 1 if self._last is None else self._last
        if newest == last:
            return []

        layout = self._current_layout(header)
        now = time.time()
        ticks = []
        for (number, offset, begin), i in sorted(table):
            if number <= last:
                continue
            data = bytes(self._memory[offset:offset + layout.row_size])
            after, _, begun = _BUFFER.unpack_from(
                self._memory, _BUFFER_TABLE + _BUFFER_SIZE * i)
            # Skip a buffer the sim is already overwriting: it sets "begun"
            # before a write and the number after it. When the table was read
            # that was not yet the newest one, but it can be by now if this
            # thread was held up. Older sim builds leave "begun" at zero.
            torn = begun != begin or number != newest and begun not in (0, number)
            if after != number or torn or _empty(layout, data):
                continue
            ticks.append(Tick(number, now - (newest - number) / config.SAMPLE_HZ,
                              layout, data))
        for tick in ticks:
            missing = tick.number - last - 1
            if missing:
                self.gaps.append(_gap(tick, missing))
                self.lost += missing
            self._last = last = tick.number
        return ticks


def come_first(level=2):  # THREAD_PRIORITY_HIGHEST
    """On a busy PC ticks would be gone before the turn of this thread comes."""
    kernel = ctypes.WinDLL('kernel32')
    kernel.GetCurrentThread.restype = ctypes.c_void_p
    kernel.SetThreadPriority(ctypes.c_void_p(kernel.GetCurrentThread()), level)


@contextmanager
def in_front():
    """For work that keeps the interpreter: the reader waits until this thread had its turn."""
    come_first()
    try:
        yield
    finally:
        come_first(0)  # THREAD_PRIORITY_NORMAL


class TickReader(threading.Thread):
    """Collects every sim tick in the background until it is drained."""

    def __init__(self):
        super().__init__(name='TickReader', daemon=True)
        self._stop_event = threading.Event()
        self._queue = deque(maxlen=config.SAMPLE_HZ * config.TICK_QUEUE_S)
        self._pushed_out = 0  # fell out of the full queue since the last drain
        self._gaps = []       # in the order of the ticks
        self._ring = None
        # Held for the fields above, never while the shared memory is read:
        # parsing a new layout takes over a millisecond, adding a batch about one
        # microsecond.
        self._lock = threading.Lock()

    @property
    def lost(self):
        """Ticks the sim published that drain() can no longer return."""
        with self._lock:
            return sum(gap['lost'] for gap in self._all_gaps()) + self._pushed_out

    @property
    def gaps(self):
        """Where the lost ticks were, earlier connections first. Ticks that fell
        out of the queue get their entry, with 'queue', at the next drain()."""
        with self._lock:
            return self._all_gaps()

    def _all_gaps(self):
        return self._gaps + (self._ring.gaps if self._ring else [])

    def drain(self):
        with self._lock:
            ticks = list(self._queue)
            self._queue.clear()
            if self._pushed_out:
                # Behind every loss up to the first tick left, before the later ones.
                self._gaps.insert(self._gaps_before(ticks[1:]),
                                  {**_gap(ticks[0], self._pushed_out), 'queue': True})
                self._pushed_out = 0
        return ticks

    def cut(self, ticks):
        """Hand over the losses before `ticks`, the drained ones that belong to
        another recording already. `lost` and `gaps` go on without them."""
        with self._lock:
            self._take_gaps()
            at = self._gaps_before([*ticks, *self._queue])
            before, self._gaps = self._gaps[:at], self._gaps[at:]
        return before

    def _gaps_before(self, ticks):
        """How many losses lie before the newest `ticks`. The number alone may
        repeat, the sim restarts its counter."""
        later = {(tick.number, tick.time) for tick in ticks}
        at = len(self._gaps)
        while at and (self._gaps[at - 1]['tick'], self._gaps[at - 1]['time']) in later:
            at -= 1
        return at

    def _add(self, ticks):
        with self._lock:
            self._take_gaps()
            self._pushed_out += max(0, len(self._queue) + len(ticks) - self._queue.maxlen)
            self._queue.extend(ticks)

    def _take_gaps(self):
        if self._ring:
            self._gaps += self._ring.gaps
            self._ring.gaps = []

    def stop(self):
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=2)

    def run(self):
        come_first()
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
                    self._add(self._ring.read_new())
            except Exception as e:
                print(f'[tick_source] {type(e).__name__}: {e}')
                self._drop_ring()
                ir.shutdown()
                self._stop_event.wait(0.5)
            self._stop_event.wait(config.TICK_POLL_S)
        self._drop_ring()
        ir.shutdown()

    def _drop_ring(self):
        with self._lock:
            self._take_gaps()
            self._ring = None
