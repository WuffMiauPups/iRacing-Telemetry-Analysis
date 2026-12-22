"""Lossless recording of every live channel, including the per-car arrays.

A session folder gets `channels/part_00000.npz`, `part_00001.npz`, ... with
one minute of ticks each, plus `index.json` with units and descriptions.
Parts are complete once they exist, so a crash costs at most the last minute.
"""

import json
import os
import queue
import threading
from collections.abc import Mapping
from pathlib import Path

import numpy as np

import config

FOLDER = 'channels'
INDEX = 'index.json'
# Values computed by this tool, stored next to the sim's own channels.
COMPUTED = {
    'GapAhead_s': 'Estimated gap to the car ahead',
    'GapBehind_s': 'Estimated gap to the car behind',
}


class ChannelRecorder:
    def __init__(self, session_dir):
        self.folder = Path(session_dir) / FOLDER
        self.folder.mkdir(parents=True, exist_ok=True)
        self.error = None
        self._rows, self._gaps = [], []
        self._layout = None
        self._known = {name: {'unit': 's', 'desc': desc, 'type': 4, 'count': 1}
                       for name, desc in COMPUTED.items()}
        self._part = 0
        self._jobs = queue.Queue()
        self._writer = threading.Thread(target=self._write_parts,
                                        name='ChannelWriter', daemon=True)
        self._writer.start()

    def add(self, tick, gap_ahead=None, gap_behind=None):
        if tick.layout is not self._layout:
            self.flush()
            self._layout = tick.layout
        self._rows.append(tick.data)
        self._gaps.append((np.nan if gap_ahead is None else gap_ahead,
                           np.nan if gap_behind is None else gap_behind))
        if len(self._rows) >= config.ARCHIVE_PART_TICKS:
            self.flush()

    def flush(self):
        if self._rows:
            self._jobs.put((self._part, self._layout, self._rows, self._gaps))
            self._part += 1
            self._rows, self._gaps = [], []

    def close(self):
        self.flush()
        self._jobs.put(None)
        self._writer.join()

    def _write_parts(self):
        while (job := self._jobs.get()) is not None:
            try:
                self._write(*job)
            except Exception as e:
                if self.error is None:
                    print(f'[channel_archive] {type(e).__name__}: {e}')
                self.error = e

    def _write(self, part, layout, rows, gaps):
        if not layout.channels.keys() <= self._known.keys():
            self._known = {**layout.channels, **self._known}
            self._replace(INDEX, lambda f: f.write(
                json.dumps(self._known, indent=1, ensure_ascii=False).encode('utf-8')))
        table = np.frombuffer(b''.join(rows), dtype=layout.dtype)
        columns = {name: np.ascontiguousarray(table[name]) for name in layout.channels}
        columns.update(zip(COMPUTED, np.asarray(gaps, dtype='<f4').T))
        self._replace(f'part_{part:05d}.npz',
                      lambda f: np.savez_compressed(f, **columns))

    def _replace(self, name, write):
        temporary = self.folder / (name + '.tmp')
        with temporary.open('wb') as f:
            write(f)
        os.replace(temporary, self.folder / name)


class ChannelArchive(Mapping):
    """Read-only view of a recording. Channels are loaded when first used."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.channels = json.loads((self.folder / INDEX).read_text(encoding='utf-8'))
        self._parts, self._names, start = [], set(), 0
        for path in sorted(self.folder.glob('part_*.npz')):
            with np.load(path) as part:
                stop = start + len(part['SessionTime'])
                self._names.update(part.files)
            self._parts.append((path, start, stop))
            start = stop
        if not self._parts:
            raise ValueError('Leere Kanalaufzeichnung')
        self._cache = {}

    @classmethod
    def find(cls, session_dir):
        """The session's archive, or None for recordings without one."""
        folder = Path(session_dir) / FOLDER
        if (folder / INDEX).exists() and any(folder.glob('part_*.npz')):
            return cls(folder)
        return None

    def __iter__(self):
        return iter(sorted(self._names))

    def __len__(self):
        return len(self._names)

    def __contains__(self, name):
        return name in self._names

    def __getitem__(self, name):
        if name not in self._names:
            raise KeyError(name)
        if name not in self._cache:
            self._cache[name] = self._load([name], 0, self._parts[-1][2])[name]
        return self._cache[name]

    def window(self, start, stop, names=None):
        """Every channel, or those of `names`, for the samples [start, stop)."""
        return self._load(self if names is None else names, start, stop)

    def _load(self, names, start, stop):
        pieces = {name: [] for name in names}
        for path, first, last in self._parts:
            if last <= start or first >= stop:
                continue
            cut = slice(max(start - first, 0), stop - first)
            with np.load(path) as part:
                for name, found in pieces.items():
                    if name in part.files:
                        found.append(part[name][cut])
                    else:
                        # The channel set changes when the car changes.
                        count = self.channels[name]['count']
                        size = min(stop, last) - max(start, first)
                        found.append(np.full((size, count) if count > 1 else size, np.nan))
        return {name: np.concatenate(found) for name, found in pieces.items()}
