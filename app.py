"""PySide6 unified GUI entry point.

Launches a QMainWindow with six pages:
  - Live: connects to iRacing via TelemetryWorker; shows timing, qualifying,
    fuel, the car's readings and the track map. Without iRacing the start page.
  - Strategie: read-only Monza race view and offline replay.
  - Analyse: plots the laps of one recording interactively.
  - Vergleich: puts two sessions from race_logs/ side by side.
  - Splitzeiten: lap times of five driver levels from downloaded race results,
    with the driver's own times beside them.
  - Aufzeichnungen: imports disk telemetry and compares laps and setups.

The existing terminal entry (`python main.py`) remains available unchanged
for users who prefer the CLI.
"""

import gc
import os
import sys

from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget
from PySide6.QtCore import Qt, QThread, QTimer

import config
from gui.style import apply_theme, Shell
from gui.live_tab import LiveTab
from gui.strategy_tab import StrategyTab
from gui.analyze_tab import AnalyzeTab
from gui.compare_tab import CompareTab
from gui.worker import TelemetryWorker
from gui.garage_tab import GarageTab
from gui.splits_tab import SplitsTab


RACE_LOGS_DIR = os.path.join(os.path.dirname(__file__), 'race_logs')


class MainWindow(QMainWindow):
    def __init__(self, offline=False):
        super().__init__()
        apply_theme()
        self.setWindowTitle("Telemetry 2.0")
        self.resize(config.GUI_WINDOW_W, config.GUI_WINDOW_H)

        self.tabs = QTabWidget()

        self.live_tab = LiveTab()
        self.analyze_tab = AnalyzeTab(RACE_LOGS_DIR)
        self.compare_tab = CompareTab(RACE_LOGS_DIR)
        self.garage_tab = GarageTab(RACE_LOGS_DIR)
        self.strategy_tab = StrategyTab(offline=offline, logs=RACE_LOGS_DIR)
        self.splits_tab = SplitsTab()
        if not offline:
            self.tabs.addTab(self.live_tab, "Live")
        self.tabs.addTab(self.strategy_tab, "Strategie")
        self.tabs.addTab(self.analyze_tab, "Analyse")
        self.tabs.addTab(self.compare_tab, "Vergleich")
        self.tabs.addTab(self.splits_tab, "Splitzeiten")
        self.tabs.addTab(self.garage_tab, "Aufzeichnungen")
        self.analyze_tab.bind_catalogue(self.garage_tab)
        self.splits_tab.bind_catalogue(self.garage_tab)

        self.shell = Shell(self,self.tabs,offline)
        self.setCentralWidget(self.shell)
        if not offline:
            self.garage_tab.reloaded.connect(self.refresh_recent)
            self.live_tab.standby.requested.connect(self.open_recording)
            self.refresh_recent()
        self.thread = None
        if offline:
            self.tabs.setCurrentWidget(self.garage_tab)
            return

        # Worker in its own thread
        self.thread = QThread()
        self.thread.setObjectName("TelemetryThread")
        self.worker = TelemetryWorker()
        self.worker.moveToThread(self.thread)
        self.live_tab.fuel_panel.bind(self.worker)
        self.thread.started.connect(self.worker.run)
        self.worker.snapshot.connect(self.live_tab.on_snapshot, Qt.QueuedConnection)
        self.worker.snapshot.connect(self.strategy_tab.on_snapshot, Qt.QueuedConnection)
        self.worker.snapshot.connect(self.shell.update_status, Qt.QueuedConnection)
        self.worker.recorded.connect(self.garage_tab.start, Qt.QueuedConnection)
        self.thread.start()

    def refresh_recent(self):
        self.live_tab.standby.populate(self.garage_tab.records, self.garage_tab.names)

    def open_recording(self,path):
        self.garage_tab.open_recording(path)
        self.tabs.setCurrentWidget(self.garage_tab)

    def closeEvent(self, event):
        self.hide()  # what is left to do needs no window
        if self.thread is not None:
            self.worker.stop()
        self.garage_tab.shutdown()
        self.splits_tab.shutdown()
        self.analyze_tab.shutdown()
        self.compare_tab.shutdown()
        if self.thread is None:
            super().closeEvent(event)
            return
        self.thread.quit()
        # Finalization (session_summary + lap_analysis + mini_sectors +
        # variance plots) can take 10–30s on a 30-lap session. 60s gives
        # it plenty of headroom; bail gracefully if it somehow exceeds that.
        # It runs in a process of its own, which comes to its end even then.
        if not self.thread.wait(60000):
            print("[app] Worker did not terminate within 60s — forcing close.",
                  flush=True)
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    win = MainWindow(offline="--offline" in sys.argv)
    win.show()
    # While Python looks for memory to clear away everything stands still. What is there by now
    # stays to the end, so it need not be looked through every time.
    gc.collect()
    gc.freeze()
    voice = win.strategy_tab.engineer.speaker
    if voice.on:  # loading it holds up the recording for a moment: now, not in the middle of a race
        QTimer.singleShot(0, voice.start)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
