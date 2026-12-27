"""Analyze tab — browse race_logs/ and compare laps interactively."""

import csv
import json
import os
import pickle
import subprocess
import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QFrame, QWidget, QHBoxLayout, QVBoxLayout, QTreeView, QListWidget,
    QListWidgetItem, QSplitter, QPushButton, QTabWidget, QFileDialog,
)
from PySide6.QtCore import QProcess, Qt, Slot
from PySide6.QtGui import QColor, QBrush, QIcon, QPixmap

from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator

from gui.chart_style import Canvas, Toolbar
from gui.style import clock, dec, icon, picture, reading, text
from gui.ibt_picker import IbtPicker, combo, badges
from telemetry import theme
from telemetry.garage import detail, set_priority
from telemetry.names import MODES, short
from gui.session_view import configure_tree, search_box, timestamp
from gui.lap_plot_widget import LapPlotWidget
from gui.report_panel import ReportPanel
from gui.log_browser_model import LogBrowserModel, parse_folder_name
from telemetry.mini_sectors import sector_chart
from telemetry.tick_source import in_front
from telemetry.variance_analysis import variance_chart


BEST_LAP_BG = QColor(theme.mix(theme.YOU, theme.PANEL, .16))
CHOOSE, LOADING, NO_LAP = "Wähle links eine Aufzeichnung.", "Fahrt wird geladen …", "Keine Runde, die zählt."


def progress_chart(figure, drive):
    """Lap time over lap number, built in parts. The best lap is orange, a lap that does not count an x,
    the theoretical best a dashed line."""
    theme.empty(figure)
    ax = theme.axes(figure.add_subplot(111))
    yield
    timed = [(ln, lt) for ln, lt in sorted(drive.times.items()) if lt is not None]
    valid = [(ln, lt) for ln, lt in timed if ln in drive.sectors]
    skipped = [(ln, lt) for ln, lt in timed if ln in drive.skipped]
    if valid:
        ax.plot(*zip(*valid), color='#6b7178', linewidth=1.5, zorder=2)
        ax.scatter(*zip(*valid), s=70, zorder=3, edgecolors=theme.PANEL, linewidths=1.5,
                   c=[theme.B if ln == drive.fastest else '#c3c8cd' for ln, _ in valid])
        if drive.fastest is not None:
            ax.annotate(f'{drive.labels[drive.fastest]}  {clock(drive.total)}', (drive.fastest, drive.total),
                        textcoords='offset points', xytext=(0, -20), ha='center', color=theme.INK, fontsize=10.5)
        yield
        # Laps through the pits would squeeze all others together: they stand at the edge.
        low = min([lt for _, lt in valid] + [drive.possible or valid[0][1]])
        high = max(lt for _, lt in valid)
        room = max(.2, high - low) * .22
        ax.set_ylim(low - room, high + 2*room)
        for ln, lt in skipped:
            if lt > high + 1.5*room:
                ax.annotate(clock(lt), (ln, high + 1.5*room), textcoords='offset points', xytext=(0, 9),
                            ha='center', color=theme.MUTED, fontsize=8.5)
        skipped = [(ln, min(lt, high + 1.5*room)) for ln, lt in skipped]
        yield
    if skipped:
        ax.scatter(*zip(*skipped), marker='x', c=theme.MUTED, s=42, linewidths=1.5, zorder=2, label='zählt nicht')
    if drive.possible is not None:
        ax.axhline(drive.possible, color=theme.B, linestyle=(0, (4, 4)), linewidth=1.3, zorder=1,
                   label=f'theoretisch möglich {clock(drive.possible)}')
    yield

    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    if any(label != f'R{ln}' for ln,label in drive.labels.items()):
        # The points stay in the order of driving, the sim's numbers can repeat.
        ax.xaxis.set_major_formatter(lambda x,_: drive.labels.get(x,'').removeprefix('R'))
    ax.yaxis.set_major_formatter(lambda y,_: clock(y)[:-1])
    ax.set_xlabel('Runde')
    if skipped or drive.possible is not None:
        ax.legend(loc='upper left', facecolor=theme.PANEL, edgecolor='none', labelcolor=theme.TEXT, fontsize=9.5)
    figure.set_layout_engine('tight', pad=1.6)


class AnalyzeTab(QWidget):
    """Log-tree + lap checkbox list + interactive plots."""

    def __init__(self, race_logs_dir, parent=None):
        super().__init__(parent)
        self._race_logs_dir = race_logs_dir
        self._current_session_dir = None
        self.garage = None
        self.stale = False  # the list is older than the catalogue
        self.drive = None   # the telemetry.drive.Drive on the page
        self.about = ""     # an iRacing file in a few words
        self.reader = None  # the process that reads the drive chosen
        self._build_ui()
        self.refresh_logs()

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 18)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)

        # Left: the recordings, and below them the laps of the one chosen.
        library = QSplitter(Qt.Vertical)
        library.setChildrenCollapsible(False)
        splitter.addWidget(library)
        left_wrap = QWidget()
        left_layout = QVBoxLayout(left_wrap)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(12)

        head = QHBoxLayout()
        head.addWidget(text("Analyse","title"))
        head.addStretch()
        self.source = combo("iRacing-Dateien","Eigene Aufzeichnungen")
        self.source.setMinimumWidth(170)
        self.source.setCurrentIndex(1)
        head.addWidget(self.source)
        refresh_btn = QPushButton(icon("refresh"),"")
        refresh_btn.setFixedWidth(38)
        refresh_btn.setToolTip("Aufzeichnungen neu einlesen")
        refresh_btn.clicked.connect(self.refresh_logs)
        head.addWidget(refresh_btn)
        left_layout.addLayout(head)

        self.ibt = IbtPicker()
        self.ibt.hide()
        self.ibt.chosen.connect(self.load_ibt)
        left_layout.addWidget(self.ibt,1)
        self.tree = QTreeView()
        self.tree.setHeaderHidden(False)
        self.tree.setSelectionMode(QTreeView.SingleSelection)
        self.model = LogBrowserModel(self._race_logs_dir)
        self.tree.setModel(self.model)
        self.tree.selectionModel().currentChanged.connect(self._on_tree_selection)
        self.search = search_box(self.tree)
        left_layout.addWidget(self.search)
        left_layout.addWidget(self.tree, 1)

        self.source.currentIndexChanged.connect(self.switch_source)
        library.addWidget(left_wrap)

        mid_wrap = QWidget()
        mid_layout = QVBoxLayout(mid_wrap)
        mid_layout.setContentsMargins(0, 0, 0, 0)
        mid_layout.setSpacing(8)
        choices = QHBoxLayout()
        choices.setSpacing(6)
        choices.addWidget(text("Runden","heading"))
        choices.addStretch()
        for title,mode in [("Alle","all"),("Beste","best"),("Keine","none")]:
            btn = QPushButton(title)
            btn.clicked.connect(lambda _,m=mode:self.choose_laps(m))
            choices.addWidget(btn)
        mid_layout.addLayout(choices)

        self.lap_list = QListWidget()
        self.lap_list.itemChanged.connect(self._on_lap_item_changed)
        mid_layout.addWidget(self.lap_list, 1)

        library.addWidget(mid_wrap)
        library.setSizes([440,320])

        # Right: what was driven and how fast, where the time lies, and below it the charts.
        right = QWidget()
        work = QVBoxLayout(right)
        work.setContentsMargins(0, 0, 0, 0)
        work.setSpacing(12)
        facts = QHBoxLayout()
        facts.setSpacing(30)
        names = QVBoxLayout()
        names.setSpacing(3)
        self.title = text("", "heading")
        names.addWidget(self.title)
        self.summary_label = text("", "muted")
        self.summary_label.setWordWrap(True)
        names.addWidget(self.summary_label)
        names.addStretch()
        facts.addLayout(names, 1)
        self.figures = []
        for title in ("Beste Runde", "Theoretisch möglich", "Reserve"):
            box, value = reading(title)
            facts.addLayout(box)
            self.figures.append((box.itemAt(0).widget(), value))
        self.figures[0][1].setStyleSheet("color:"+theme.YOU)
        self.figures[1][0].setToolTip("Die schnellsten Zeiten der 21 gleich langen Abschnitte zusammengezählt")
        self.export_btn = picture(QPushButton("Bestsektoren"), "export")
        self.export_btn.setToolTip("Die schnellsten Abschnitte als CSV-Datei speichern")
        self.export_btn.clicked.connect(self._on_export_theoretical)
        facts.addWidget(self.export_btn, 0, Qt.AlignTop)
        work.addLayout(facts)
        self.report = ReportPanel()
        self.report.chosen.connect(self.show_corner)
        work.addWidget(self.report)

        self.right_tabs = QTabWidget()
        work.addWidget(self.right_tabs, 1)
        self.plot = LapPlotWidget()
        self.plot.legend_lap_picked.connect(self._on_legend_pick)
        self.chart_page("Kurven", self.plot)
        self.sector_canvas = self.chart_page("Abschnitte")
        self.variance_canvas = self.chart_page("Konstanz")
        self.progress_canvas = self.chart_page("Rundenzeiten")

        splitter.addWidget(right)
        splitter.setSizes([400,1000])
        splitter.setStretchFactor(1,1)
        self._show_figures()

    def chart_page(self, title, chart=None):
        """A tab with one chart on a card. Without a chart a new canvas with the buttons for it."""
        card = QFrame(objectName="card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(4, 4, 4, 8)
        layout.setSpacing(0)
        self.right_tabs.addTab(card, title)
        if chart is not None:
            layout.addWidget(chart)
            return None
        canvas = Canvas(Figure())
        canvas.message("")
        layout.addWidget(Toolbar(canvas, card), 0, Qt.AlignRight)
        layout.addWidget(canvas, 1)
        return canvas

    @Slot(float, float, str)
    def show_corner(self, start, end, name):
        self.right_tabs.setCurrentIndex(0)
        self.plot.show_corner(start, end, name)

    def _show_figures(self):
        """The best lap by its name, its time, and what the best sectors add up to."""
        drive = self.drive
        best, total, possible = (drive.fastest, drive.total, drive.possible) if drive else (None, None, None)
        self.figures[0][0].setText("Beste Runde" + (f", {drive.labels[best]}" if best is not None else ""))
        for (_, value), shown in zip(self.figures, (
                clock(total), clock(possible),
                "—" if None in (total, possible) else dec(total-possible, ".3f")+" s")):
            value.setText(shown)
        self.export_btn.setEnabled(possible is not None)

    def _clear_charts(self, message):
        for canvas in (self.sector_canvas,self.variance_canvas,self.progress_canvas):
            canvas.message(message)

    def bind_catalogue(self,garage):
        self.garage = garage
        garage.index_ready.connect(self.update_catalogue)
        self.update_catalogue()
        self.source.setCurrentIndex(0)

    def update_catalogue(self):
        self.stale = self.window().isVisible() and not self.isVisible()
        if not self.stale:  # else another tab is open, and showEvent makes up for it
            self.ibt.reload(self.garage.db)

    def showEvent(self,event):
        super().showEvent(event)
        if self.stale:
            self.update_catalogue()

    def reset_view(self):
        self._stop_reading()
        self._current_session_dir = self.drive = None
        self.about = ""
        self.report.clear()
        self._show_figures()
        self._populate_lap_list()
        self.plot.clear_laps(CHOOSE)
        self.title.setText("Keine Aufzeichnung gewählt")
        self.summary_label.setText("")
        self._clear_charts(CHOOSE)

    def switch_source(self,index):
        self.ibt.setVisible(index==0)
        self.search.setVisible(index!=0)
        self.tree.setVisible(index!=0)
        self.reset_view()
        self.ibt.list.setCurrentRow(-1)
        self.tree.setCurrentIndex(self.model.index(-1,0))

    def load_ibt(self,path):
        if self.source.currentIndex()!=0:
            return
        self.reset_view()
        if not path:
            return
        try:
            item = detail(self.garage.db,path)
            if not item or "meta" not in item:
                raise ValueError("IBT nicht mehr verfügbar")
            row = self.ibt.shown[self.ibt.list.currentRow()]
        except (ValueError, KeyError, IndexError) as exc:
            self._not_loaded(exc)
            return
        self._current_session_dir = self._race_logs_dir
        self.title.setText("   /   ".join(part for part in self.ibt.names.track(row["track"]) if part))
        self.about = "   ·   ".join((self.ibt.names.car(row["car"]), badges(row), timestamp(row["date"])))
        self._read({key:item[key] for key in ("path","stamp","laps")})

    @Slot()
    def refresh_logs(self):
        if self.garage and self.source.currentIndex()==0:
            self.garage.start()
            return
        self.model.rescan()
        configure_tree(self.tree,self.search)

    @Slot()
    def _on_tree_selection(self, current, _previous):
        session_dir = self.model.session_path(current)
        if not session_dir:
            return
        self._load_session(session_dir)

    def _load_session(self, session_dir):
        self.reset_view()
        self._current_session_dir = session_dir
        folder = parse_folder_name(os.path.basename(os.path.normpath(session_dir))) or {}
        track, _, layout = folder.get("track", "").partition(" - ")
        self.title.setText("   /   ".join(part for part in (short(track), layout) if part))
        self._read({"folder": os.path.abspath(session_dir)})

    # ------------------------------------------------------------------
    # Reading, see telemetry.drive
    # ------------------------------------------------------------------
    def _read(self, job):
        """Have a process of its own read and work out this drive."""
        self.summary_label.setText("Wird geladen …")
        self.report.wait()
        self.plot.clear_laps(LOADING)
        self._clear_charts(LOADING)
        reader = self.reader = QProcess(self)
        reader.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        reader.finished.connect(lambda code, _: self._read_done(reader, code))
        reader.errorOccurred.connect(lambda error: self._read_failed(reader, error))
        with in_front():
            reader.start(sys.executable, ["-m", "telemetry.drive"])
        if self.reader:  # else it did not start
            # The sim and the live view come first.
            set_priority(reader.processId(), subprocess.BELOW_NORMAL_PRIORITY_CLASS)
            reader.write(json.dumps(job).encode())
            reader.closeWriteChannel()

    def _read_failed(self, reader, error):
        if error == QProcess.FailedToStart:  # finished does not come then
            self._read_done(reader, -1)

    def _read_done(self, reader, code):
        reader.deleteLater()
        if reader is not self.reader:
            return  # stopped, only the drive chosen last counts
        self.reader = None
        if code:
            why = bytes(reader.readAllStandardError()).decode("utf-8", "replace").strip()
            self._not_loaded(why.rpartition("\n")[2] or reader.errorString())
            return
        with in_front():
            drive = pickle.loads(reader.readAllStandardOutput().data())
        self._show_drive(drive)

    def _not_loaded(self, why):
        self.reset_view()
        self.summary_label.setText(f"Die Aufzeichnung konnte nicht geladen werden: {why}")

    def _stop_reading(self):
        if self.reader:
            self.reader.kill()
            self.reader = None

    def shutdown(self):
        self.reader = None
        for reader in self.findChildren(QProcess):
            # It cannot end before it gets its turn: with low priority that takes
            # seconds on a busy PC.
            set_priority(reader.processId(), subprocess.NORMAL_PRIORITY_CLASS)
            reader.kill()
            reader.waitForFinished(3000)

    # ------------------------------------------------------------------
    def _show_drive(self, drive):
        self.drive = drive
        self._show_figures()
        self.plot.show_drive(drive)
        self._populate_lap_list()
        if drive.sectors:
            about = self.about or MODES.get(drive.session, drive.session)
            self.summary_label.setText("   ·   ".join(filter(None, (about, f"{len(drive.sectors)} Runden gewertet"))))
            self.report.tell(drive.report, drive.labels, self.plot.zone_middles())
            self.sector_canvas.build(sector_chart(self.sector_canvas.figure, drive.sectors, drive.times, drive.fastest,
                                                  drive.possible, drive.donors, drive.labels))
        else:
            self.summary_label.setText(self.about + "   ·   " + (
                "keine gewertete Runde, die übrigen zeigt der Reiter Kurven" if drive.laps else "keine Fahrdaten")
                if self.about else NO_LAP)
            self.report.clear()
            self._clear_charts(NO_LAP)
        if any(drive.spread):
            self.variance_canvas.build(variance_chart(self.variance_canvas.figure, *drive.spread))
        elif drive.sectors:
            self.variance_canvas.message("In keiner Kurve oft genug an derselben Stelle gebremst oder gelupft")
        if drive.sectors or self.about:
            self.progress_canvas.build(progress_chart(self.progress_canvas.figure, drive))

    def _populate_lap_list(self):
        """The laps of the drive with their colours, None without one."""
        drive = self.drive
        self.lap_list.blockSignals(True)
        self.lap_list.clear()
        # Laps without a valid time (out-lap, aborted, unfinished) start
        # unticked: their slow sections would otherwise set the scale of
        # every graph. Only when at least one lap is timed, so a session of
        # nothing but such laps still shows something.
        any_timed = drive and any(drive.times.get(ln) is not None for ln in drive.laps)
        for lap_num in drive.laps if drive else ():
            lt = drive.times.get(lap_num)
            reason = drive.skipped.get(lap_num)
            label = "Teilrunde" if reason == "Teilrunde" else theme.lap(
                drive.labels[lap_num], lt, *filter(None, (reason, lap_num == drive.best and "beste Runde")))

            item = QListWidgetItem(label)
            swatch = QPixmap(12,4)
            swatch.fill(QColor(self.plot.lap_colors[lap_num]))
            item.setIcon(QIcon(swatch))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setToolTip(label)
            visible = (lt is not None and not reason) or not any_timed or drive.best is None
            item.setCheckState(Qt.Checked if visible else Qt.Unchecked)
            if not visible:
                self.plot.set_lap_visible(lap_num, False)
            item.setData(Qt.UserRole, lap_num)
            if lap_num == drive.best:
                item.setBackground(QBrush(BEST_LAP_BG))
            self.lap_list.addItem(item)
        self.lap_list.blockSignals(False)

    def choose_laps(self,mode):
        for i in range(self.lap_list.count()):
            item = self.lap_list.item(i)
            visible = mode=="all" or (mode=="best" and item.data(Qt.UserRole)==self.drive.best)
            item.setCheckState(Qt.Checked if visible else Qt.Unchecked)

    @Slot(QListWidgetItem)
    def _on_lap_item_changed(self, item):
        lap_num = item.data(Qt.UserRole)
        visible = item.checkState() == Qt.Checked
        self.plot.set_lap_visible(lap_num, visible)

    @Slot(int)
    def _on_legend_pick(self, lap_num):
        """Legend click came from the plot — flip the matching checkbox.
        The itemChanged handler will flip the plot visibility."""
        for i in range(self.lap_list.count()):
            it = self.lap_list.item(i)
            if it.data(Qt.UserRole) == lap_num:
                new_state = Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked
                it.setCheckState(new_state)
                break

    @Slot()
    def _on_export_theoretical(self):
        """Export 21 mini-sectors + donors + per-sector delta to CSV."""
        drive = self.drive
        if drive is None or drive.possible is None:
            return
        default_path = os.path.join(self._current_session_dir or '',
                                     'theoretical_best.csv')
        path, _ = QFileDialog.getSaveFileName(
            self, "Theoretische Bestzeit exportieren",
            default_path, "CSV (*.csv)")
        if not path:
            return

        # Per-sector best time + donor lap + delta vs best actual lap.
        best_sectors = [min(t for t in times if t is not None) for times in zip(*drive.sectors.values())]
        best_lap_sectors = drive.sectors.get(drive.fastest)

        try:
            with open(path, 'w', encoding='utf-8', newline='') as f:
                w = csv.writer(f)
                w.writerow(['Sektor', 'Zeit_s', 'Spender_Runde',
                             'Bestrunde_Sektorzeit_s', 'Delta_zu_Bestrunde_s'])
                for i, bt in enumerate(best_sectors):
                    w.writerow([i + 1, f'{bt:.4f}', drive.labels[drive.donors[i]], *(
                        [f'{best_lap_sectors[i]:.4f}', f'{best_lap_sectors[i] - bt:+.4f}'] if best_lap_sectors else ['', ''])])
                # Total row
                w.writerow([])
                w.writerow(['Summe', f'{drive.possible:.4f}', '', *(
                    [f'{drive.total:.4f}', f'{drive.total - drive.possible:+.4f}'] if best_lap_sectors else ['', ''])])
        except Exception as e:
            self.summary_label.setText(f'Export fehlgeschlagen: {e}')
            return
        print(f'[analyze_tab] Theoretische Bestzeit exportiert: {path}')
