"""Analyze tab — browse race_logs/ and compare laps interactively."""

import os

from PySide6.QtWidgets import (
    QFrame, QWidget, QHBoxLayout, QVBoxLayout, QTreeView, QListWidget,
    QListWidgetItem, QSplitter, QPushButton, QTabWidget, QFileDialog,
)
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QColor, QBrush, QIcon, QPixmap

import csv

from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas

from gui.chart_style import Toolbar
from gui.style import clock, dec, icon, picture, reading, text
from gui.ibt_picker import IbtPicker, combo, badges
from telemetry import theme
from telemetry.ibt_analysis import analysis_data
from telemetry.garage import detail
from telemetry.names import MODES, short
from gui.session_view import configure_tree, search_box, timestamp
from gui.lap_plot_widget import LapPlotWidget
from gui.report_panel import ReportPanel
from gui.log_browser_model import LogBrowserModel, parse_folder_name
from telemetry.lap_data import (
    drop_fragments,
    load_with_metadata, filter_laps, get_lap_times,
)
from telemetry.session_meta import load_session_meta
from telemetry.mini_sectors import (
    compute_lap_sectors, compute_theoretical_best, build_sector_figure,
)
from telemetry.variance_analysis import (
    detect_brake_points, detect_throttle_releases, detect_steering_events,
    cluster_events_across_laps, build_variance_figure,
)


def _resolve_session_type(session_dir):
    """session_meta.json first; fall back to parsing the folder name."""
    meta = load_session_meta(session_dir) or {}
    st = meta.get('session_type')
    if st:
        return st
    folder = os.path.basename(os.path.normpath(session_dir))
    for suffix in ('Race', 'Qualify', 'Lone_Qualify', 'Practice',
                   'Offline_Testing', 'Time_Attack'):
        if folder.endswith('_' + suffix):
            return suffix.replace('_', ' ')
    return None


BEST_LAP_BG = QColor(theme.mix(theme.YOU, theme.PANEL, .16))


class AnalyzeTab(QWidget):
    """Log-tree + lap checkbox list + interactive plots."""

    def __init__(self, race_logs_dir, parent=None):
        super().__init__(parent)
        self._race_logs_dir = race_logs_dir
        self._current_session_dir = None
        self.garage = None
        self.stale = False  # the list is older than the catalogue
        self._tb_total = None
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
        self.sector_fig, self.sector_canvas = self.chart_page("Abschnitte")
        self.variance_fig, self.variance_canvas = self.chart_page("Konstanz")
        self.progress_fig, self.progress_canvas = self.chart_page("Rundenzeiten")

        splitter.addWidget(right)
        splitter.setSizes([400,1000])
        splitter.setStretchFactor(1,1)
        self._show_figures()

    def chart_page(self, title, chart=None):
        """A tab with one chart on a card. Without a chart a new figure with the buttons for it."""
        card = QFrame(objectName="card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(4, 4, 4, 8)
        layout.setSpacing(0)
        self.right_tabs.addTab(card, title)
        if chart is not None:
            layout.addWidget(chart)
            return None
        figure = Figure()
        canvas = FigureCanvas(figure)
        theme.message(figure, "")
        layout.addWidget(Toolbar(canvas, card), 0, Qt.AlignRight)
        layout.addWidget(canvas, 1)
        return figure, canvas

    @Slot(float, float, str)
    def show_corner(self, start, end, name):
        self.right_tabs.setCurrentIndex(0)
        self.plot.show_corner(start, end, name)

    def _show_figures(self, best=None, total=None, possible=None):
        """The best lap by its name, its time, and what the best sectors add up to."""
        self.figures[0][0].setText("Beste Runde" + (f", {self.plot.labels[best]}" if best is not None else ""))
        for (_, value), shown in zip(self.figures, (
                clock(total), clock(possible),
                "—" if None in (total, possible) else dec(total-possible, ".3f")+" s")):
            value.setText(shown)
        self.export_btn.setEnabled(possible is not None)

    def _clear_charts(self, message=""):
        for figure in (self.sector_fig,self.variance_fig,self.progress_fig):
            theme.message(figure, message)
            figure.canvas.draw_idle()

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
        self._current_session_dir = None
        self._laps_sectors = self._tb_total = None
        self.report.clear()
        self._show_figures()
        self._populate_lap_list(None)
        self.plot.clear_laps("Wähle links eine Aufzeichnung.")
        self.title.setText("Keine Aufzeichnung gewählt")
        self.summary_label.setText("")
        self._clear_charts("Wähle links eine Aufzeichnung.")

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
            self._current_session_dir = self._race_logs_dir
            row = self.ibt.shown[self.ibt.list.currentRow()]
            self.title.setText("   /   ".join(part for part in self.ibt.names.track(row["track"]) if part))
            self.summary_label.setText("Lade …")
            self.summary_label.repaint()
            laps,times,skip = analysis_data(item)
            result = self.plot.load_laps(laps,times,skip)
            self._populate_lap_list(result)
            title = "   ·   ".join((self.ibt.names.car(row["car"]), badges(row), timestamp(row["date"])))
            valid = {n:t for n,t in laps.items() if n not in skip}
            if valid:
                self._render_analysis(valid,times,skip,title)
            else:
                self.summary_label.setText(title+"   ·   "+(
                    "keine gewertete Runde, die übrigen zeigt der Reiter Kurven" if laps else "keine Fahrdaten"))
                self._render_progress(times,{},skip,None,None,None)
        except (ValueError, KeyError, OSError, IndexError) as exc:
            self.reset_view()
            self.summary_label.setText(f"Die Aufzeichnung konnte nicht geladen werden: {exc}")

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
        self._current_session_dir = session_dir
        # Cached analysis state used by the export button.
        self._laps_sectors = None
        self._tb_total = None
        self._donors = None
        self._best_lap = None
        self._best_lap_total = None
        self.report.clear()
        self._show_figures()
        self._clear_charts()
        folder = parse_folder_name(os.path.basename(os.path.normpath(session_dir))) or {}
        track, _, layout = folder.get("track", "").partition(" - ")
        self.title.setText("   /   ".join(part for part in (short(track), layout) if part))
        try:
            result = self.plot.load_session(session_dir)
        except (ValueError,KeyError,OSError) as exc:
            self.plot.canvas.draw_idle()
            self.summary_label.setText(str(exc))
            self._populate_lap_list(None)
            return
        self._populate_lap_list(result)
        self._load_sector_and_variance(session_dir)

    def _load_sector_and_variance(self, session_dir):
        """Compute mini-sectors + variance for the session, refresh both
        figure canvases, and update the theoretical-best summary label."""
        csv_path = os.path.join(session_dir, 'telemetry_detailed.csv')
        if not os.path.exists(csv_path):
            self.summary_label.setText('Keine Telemetrie gefunden.')
            return

        try:
            laps, lap_meta, race_bounds = load_with_metadata(csv_path)
        except Exception as e:
            self.summary_label.setText(f'Fehler beim Laden: {e}')
            return

        session_type = _resolve_session_type(session_dir)
        sized = drop_fragments(laps, lap_meta)
        kept, skip_reasons = filter_laps(sized, lap_meta, race_bounds, session_type)
        lap_times = get_lap_times(session_dir)

        if not kept:
            self.summary_label.setText('Keine Runde, die zählt.')
            self._clear_charts("Keine Runde, die zählt.")
            return

        self._render_analysis(kept,lap_times,skip_reasons,session_type)

    def _render_analysis(self,kept,lap_times,skip_reasons,session_type):
        laps_sectors = {ln: compute_lap_sectors(kept[ln],
                                                 lap_time=lap_times.get(ln))
                        for ln in kept}
        tb_total, donors = compute_theoretical_best(laps_sectors)

        best_lap = None
        best_lap_total = None
        for ln, secs in laps_sectors.items():
            if any(s is None for s in secs):
                continue
            total = sum(secs)
            if best_lap_total is None or total < best_lap_total:
                best_lap_total = total
                best_lap = ln

        self._show_figures(best_lap, best_lap_total, tb_total)
        if session_type:
            self.summary_label.setText(f"{MODES.get(session_type, session_type)}   ·   {len(kept)} Runden gewertet")

        # Stash state for the CSV export button.
        self._laps_sectors = laps_sectors
        self._tb_total = tb_total
        self._donors = donors
        self._best_lap = best_lap
        self._best_lap_total = best_lap_total

        # Mini-sector heatmap
        build_sector_figure(laps_sectors, lap_times, best_lap,
                             tb_total, donors, self.plot.labels, figure=self.sector_fig)
        self.sector_canvas.draw_idle()

        # Brake / throttle / steering-based corner variance
        brake_events = {ln: detect_brake_points(kept[ln]) for ln in kept}
        throttle_events = {ln: detect_throttle_releases(kept[ln]) for ln in kept}
        steering_events = {ln: detect_steering_events(kept[ln]) for ln in kept}
        brake_clusters = cluster_events_across_laps(brake_events)
        throttle_clusters = cluster_events_across_laps(throttle_events)
        steering_clusters = cluster_events_across_laps(steering_events)
        built = build_variance_figure(brake_clusters, throttle_clusters,
                                       steering_clusters=steering_clusters,
                                       figure=self.variance_fig)
        if built is None:
            theme.message(self.variance_fig, "In keiner Kurve oft genug an derselben Stelle gebremst oder gelupft")
        self.variance_canvas.draw_idle()

        # Lap-time progression chart
        self._render_progress(lap_times, kept, skip_reasons, best_lap,
                               tb_total, best_lap_total)
        self.report.start(kept, lap_times, self.plot.labels, self.plot.zone_middles())

    def _render_progress(self, lap_times, kept_laps, skip_reasons, best_lap,
                           tb_total, best_lap_total):
        """Lap time over lap number. The best lap is orange, a lap that does not count an x,
        the theoretical best a dashed line."""
        fig = self.progress_fig
        fig.clear()
        ax = theme.axes(theme.figure(fig).add_subplot(111))
        timed = [(ln, lt) for ln, lt in sorted(lap_times.items()) if lt is not None]
        valid = [(ln, lt) for ln, lt in timed if ln in kept_laps]
        skipped = [(ln, lt) for ln, lt in timed if ln not in kept_laps and ln in skip_reasons]
        if valid:
            ax.plot(*zip(*valid), color='#6b7178', linewidth=1.5, zorder=2)
            ax.scatter(*zip(*valid), s=70, zorder=3, edgecolors=theme.PANEL, linewidths=1.5,
                       c=[theme.B if ln == best_lap else '#c3c8cd' for ln, _ in valid])
            if best_lap is not None and best_lap_total is not None:
                ax.annotate(f'{self.plot.labels[best_lap]}  {clock(best_lap_total)}', (best_lap, best_lap_total),
                            textcoords='offset points', xytext=(0, -20), ha='center', color=theme.INK, fontsize=10.5)
        if valid:
            # Laps through the pits would squeeze all others together: they stand at the edge.
            low = min([lt for _, lt in valid] + [tb_total or valid[0][1]])
            high = max(lt for _, lt in valid)
            room = max(.2, high - low) * .22
            ax.set_ylim(low - room, high + 2*room)
            for ln, lt in skipped:
                if lt > high + 1.5*room:
                    ax.annotate(clock(lt), (ln, high + 1.5*room), textcoords='offset points', xytext=(0, 9),
                                ha='center', color=theme.MUTED, fontsize=8.5)
            skipped = [(ln, min(lt, high + 1.5*room)) for ln, lt in skipped]
        if skipped:
            ax.scatter(*zip(*skipped), marker='x', c=theme.MUTED, s=42, linewidths=1.5, zorder=2, label='zählt nicht')
        if tb_total is not None:
            ax.axhline(tb_total, color=theme.B, linestyle=(0, (4, 4)), linewidth=1.3, zorder=1,
                       label=f'theoretisch möglich {clock(tb_total)}')

        labels = self.plot.labels
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        if any(label != f'R{ln}' for ln,label in labels.items()):
            # The points stay in the order of driving, the sim's numbers can repeat.
            ax.xaxis.set_major_formatter(lambda x,_: labels.get(x,'').removeprefix('R'))
        ax.yaxis.set_major_formatter(lambda y,_: clock(y)[:-1])
        ax.set_xlabel('Runde')
        if skipped or tb_total is not None:
            ax.legend(loc='upper left', facecolor=theme.PANEL, edgecolor='none', labelcolor=theme.TEXT, fontsize=9.5)
        fig.tight_layout(pad=1.6)
        self.progress_canvas.draw_idle()

    def _populate_lap_list(self, result):
        self.visible_best = (result or {}).get("best_lap")
        self.lap_list.blockSignals(True)
        self.lap_list.clear()
        if not result:
            self.lap_list.blockSignals(False)
            return

        best_lap = result['best_lap']
        # Laps without a valid time (out-lap, aborted, unfinished) start
        # unticked: their slow sections would otherwise set the scale of
        # every graph. Only when at least one lap is timed, so a session of
        # nothing but such laps still shows something.
        any_timed = any(result['lap_times'].get(ln) is not None
                        for ln in result['lap_nums'])
        for lap_num in result['lap_nums']:
            lt = result['lap_times'].get(lap_num)
            reason = result.get("skipped",{}).get(lap_num)
            label = "Teilrunde" if reason == "Teilrunde" else theme.lap(
                self.plot.labels[lap_num], lt, *filter(None, (reason, lap_num == best_lap and "beste Runde")))

            item = QListWidgetItem(label)
            swatch = QPixmap(12,4)
            swatch.fill(QColor(self.plot.lap_colors[lap_num]))
            item.setIcon(QIcon(swatch))
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setToolTip(label)
            visible = (lt is not None and not reason) or not any_timed or best_lap is None
            item.setCheckState(Qt.Checked if visible else Qt.Unchecked)
            if not visible:
                self.plot.set_lap_visible(lap_num, False)
            item.setData(Qt.UserRole, lap_num)
            if lap_num == best_lap:
                item.setBackground(QBrush(BEST_LAP_BG))
            self.lap_list.addItem(item)
        self.lap_list.blockSignals(False)

    def choose_laps(self,mode):
        for i in range(self.lap_list.count()):
            item = self.lap_list.item(i)
            visible = mode=="all" or (mode=="best" and item.data(Qt.UserRole)==self.visible_best)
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
        if self._laps_sectors is None or self._tb_total is None:
            return
        default_path = os.path.join(self._current_session_dir or '',
                                     'theoretical_best.csv')
        path, _ = QFileDialog.getSaveFileName(
            self, "Theoretische Bestzeit exportieren",
            default_path, "CSV (*.csv)")
        if not path:
            return

        # Per-sector best time + donor lap + delta vs best actual lap.
        n = len(next(iter(self._laps_sectors.values()))) if self._laps_sectors else 21
        best_sectors = [None] * n
        for i in range(n):
            vals = [self._laps_sectors[ln][i]
                    for ln in self._laps_sectors
                    if self._laps_sectors[ln][i] is not None]
            if vals:
                best_sectors[i] = min(vals)
        best_lap_sectors = (self._laps_sectors.get(self._best_lap)
                            if self._best_lap is not None else None)

        try:
            with open(path, 'w', encoding='utf-8', newline='') as f:
                w = csv.writer(f)
                w.writerow(['Sektor', 'Zeit_s', 'Spender_Runde',
                             'Bestrunde_Sektorzeit_s', 'Delta_zu_Bestrunde_s'])
                for i in range(n):
                    bt = best_sectors[i]
                    donor = self._donors[i] if i < len(self._donors) else None
                    bls = best_lap_sectors[i] if best_lap_sectors else None
                    delta = (bls - bt) if (bls is not None and bt is not None) else None
                    w.writerow([
                        i + 1,
                        f'{bt:.4f}' if bt is not None else '',
                        self.plot.labels[donor] if donor is not None else '',
                        f'{bls:.4f}' if bls is not None else '',
                        f'{delta:+.4f}' if delta is not None else '',
                    ])
                # Total row
                w.writerow([])
                w.writerow(['Summe', f'{self._tb_total:.4f}', '',
                             f'{self._best_lap_total:.4f}'
                             if self._best_lap_total is not None else '',
                             f'{(self._best_lap_total - self._tb_total):+.4f}'
                             if self._best_lap_total is not None else ''])
        except Exception as e:
            self.summary_label.setText(f'Export fehlgeschlagen: {e}')
            return
        print(f'[analyze_tab] Theoretische Bestzeit exportiert: {path}')
