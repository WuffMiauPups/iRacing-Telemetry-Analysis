"""PySide6 unified GUI entry point.

Launches a QMainWindow with six tabs:
  - Strategy: read-only Monza race view and offline replay.
  - Live: connects to iRacing via TelemetryWorker; shows timing, qualifying,
    pit, tyres, and the live track map (previously a separate Tk window).
  - Data Center: imports disk telemetry and compares setups.
  - Compare: compares CSV sessions.
  - Analyze: browses race_logs/ and plots lap comparisons interactively.
  - Splitzeiten: lap times of five driver levels from downloaded race results.

The existing terminal entry (`python main.py`) remains available unchanged
for users who prefer the CLI.
"""

import os
import sys

from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget
from PySide6.QtCore import Qt, QThread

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
        self.setWindowTitle("iRacing Telemetry 2.0")
        self.resize(config.GUI_WINDOW_W, config.GUI_WINDOW_H)

        self.tabs = QTabWidget()


        self.live_tab = LiveTab()
        self.analyze_tab = AnalyzeTab(RACE_LOGS_DIR)
        self.compare_tab = CompareTab(RACE_LOGS_DIR)
        if not offline:
            self.tabs.addTab(self.live_tab, "Live")
        self.tabs.addTab(self.analyze_tab, "Analyze")
        self.tabs.addTab(self.compare_tab, "Compare")
        self.garage_tab = GarageTab(RACE_LOGS_DIR)
        self.tabs.addTab(self.garage_tab, "Data Center")
        self.strategy_tab = StrategyTab(offline=offline)
        self.tabs.addTab(self.strategy_tab, "Strategie")
        self.splits_tab = SplitsTab()
        self.tabs.addTab(self.splits_tab, "Splitzeiten")
        self.analyze_tab.bind_catalogue(self.garage_tab)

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
        self.live_tab.standby.populate(self.garage_tab.records)

    def open_recording(self,path):
        self.garage_tab.open_recording(path)
        self.tabs.setCurrentWidget(self.garage_tab)

    def closeEvent(self, event):
        self.hide()  # what is left to do needs no window
        if self.thread is not None:
            self.worker.stop()
        self.garage_tab.shutdown()
        self.splits_tab.shutdown()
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
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
