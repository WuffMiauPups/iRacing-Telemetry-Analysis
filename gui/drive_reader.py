"""Has a drive read for a page. That happens in a process of its own, see telemetry.drive."""
import json
import pickle
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal

from telemetry.garage import set_priority
from telemetry.tick_source import in_front

LOADING = "Fahrt wird geladen …"  # what stands in the place of a drive meanwhile


class DriveReader(QObject):
    """Reads one drive at a time: when another one is asked for, only that one counts."""
    ready = Signal(object)  # what the process worked out
    failed = Signal(str)    # why there is nothing

    def __init__(self, parent):
        super().__init__(parent)
        self.process = None  # the one that counts, None when nothing is being read

    def read(self, job):
        """What a job looks like: see telemetry.drive."""
        self.stop()
        process = self.process = QProcess(self)
        process.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        process.finished.connect(lambda code, _: self._finished(process, code))
        process.errorOccurred.connect(lambda error: self._error(process, error))
        with in_front():
            process.start(sys.executable, ["-m", "telemetry.drive"])
        if self.process:  # else it did not start
            # The sim and the live view come first.
            set_priority(process.processId(), subprocess.BELOW_NORMAL_PRIORITY_CLASS)
            process.write(json.dumps(job).encode())
            process.closeWriteChannel()

    def _error(self, process, error):
        if error == QProcess.FailedToStart:  # finished does not come then
            self._finished(process, -1)

    def _finished(self, process, code):
        process.deleteLater()
        if process is not self.process:
            return  # stopped
        self.process = None
        if code:
            why = bytes(process.readAllStandardError()).decode("utf-8", "replace").strip()
            self.failed.emit(why.rpartition("\n")[2] or process.errorString())
            return
        with in_front():
            drive = pickle.loads(process.readAllStandardOutput().data())
        self.ready.emit(drive)

    def stop(self):
        if self.process:
            self.process.kill()
            self.process = None

    def shutdown(self):
        self.process = None
        for process in self.findChildren(QProcess):
            # It cannot end before it gets its turn: with low priority that takes
            # seconds on a busy PC.
            set_priority(process.processId(), subprocess.NORMAL_PRIORITY_CLASS)
            process.kill()
            process.waitForFinished(3000)
