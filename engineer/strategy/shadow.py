"""Opt-in LS-06 measurement only. Never publish driving advice."""
import json
import queue
import threading
import time
from pathlib import Path

from engineer.replay.ledger import evaluate
from engineer.strategy.traffic import CHANNELS
from engineer.strategy.live import LIMIT
from engineer.strategy.relative import record_relative

FIELDS = (*CHANNELS, 'SessionNum', 'SessionState', 'SessionFlags')
OPTIONAL = ('CarIdxLastLapTime', 'CarIdxPosition')


class Shadow:
    def __init__(self, directory, hz=60, capacity=180, clock=time.time):
        self.directory = Path(directory)
        self.hz, self.clock = hz, clock
        self.queue = queue.Queue(maxsize=capacity)
        self.done = threading.Event()
        self.drops = self.invalid = self.stale = self.count = 0
        self.error = None
        self.worker = threading.Thread(target=self._run, name='StrategyShadow', daemon=True)
        self.worker.start()

    def take(self, tick):
        if self.done.is_set() or self.error:
            return
        try:
            self.queue.put_nowait(tick)
        except queue.Full:
            self.drops += 1

    def _rows(self):
        while not self.done.is_set() or not self.queue.empty():
            try:
                tick = self.queue.get(timeout=.1)
            except queue.Empty:
                continue
            if any(k not in tick.layout for k in FIELDS):
                self.invalid += 1
                continue
            self.received = tick.time
            self.count += 1
            yield {k: tick.layout.value(tick.data, k) for k in (*FIELDS, *OPTIONAL) if k in tick.layout}

    def _run(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=False)
            with (self.directory/'forecast.jsonl').open('x', encoding='utf8') as forecasts, (
                    self.directory/'outcome.jsonl').open('x', encoding='utf8') as outcomes:
                def publish(row):
                    age = self.clock()-self.received
                    late = age < 0 or age > LIMIT
                    self.stale += int(late)
                    data = dict(row, processing_delay=age, stale=late)
                    forecasts.write(json.dumps(data, allow_nan=False)+'\n')

                def observe(row):
                    outcomes.write(json.dumps(row, ensure_ascii=False, allow_nan=False)+'\n')

                with (self.directory/'relative.jsonl').open('x', encoding='utf8') as stream:
                    rows = record_relative(self._rows(), stream, self.hz,
                                           delay=lambda: self.clock()-self.received)
                    evaluate(rows, publish, observe, hz=self.hz)
            stats = dict(ticks=self.count, queue_drops=self.drops, missing_fields=self.invalid,
                         stale_forecasts=self.stale, hz=self.hz)
            (self.directory/'health.json').write_text(json.dumps(stats), encoding='utf8')
        except Exception as exc:
            self.error = repr(exc)

    def close(self):
        self.done.set()
        self.worker.join(timeout=3)
        if self.worker.is_alive():
            self.error = 'unfinished shadow log'
        return self.error

