"""CompareTab — side-by-side session comparison.

Layout (top to bottom):
  - Title, what the comparison comes to, and a notice when the cars differ.
  - Two QTreeViews (A left, B right), each with its own LogBrowserModel,
    for picking race_logs/ folders.
  - Below each the drive chosen, its lap times and a lap dropdown that
    starts at the best lap.
  - Horizontal splitter: ComparePlotWidget on the left, sector-delta
    QTableView on the right.

All data logic lives in `telemetry.session_compare`; this module only wires
Qt widgets together.
"""

import os

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor, QFont, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QHeaderView, QPushButton,
    QSplitter, QTableView, QTreeView, QVBoxLayout, QWidget,
)

from gui.style import clock, dec, font, icon, reading, restyle, text
from gui.session_view import configure_tree, search_box
from gui.compare_plot_widget import COLOR_A, COLOR_B, ComparePlotWidget
from gui.log_browser_model import LogBrowserModel
from telemetry.names import MODES, short
from telemetry.theme import GAIN, INK, LOSS, MUTED, PANEL, TEXT, lap, mix
from telemetry.session_compare import (
    build_sector_comparison, load_compare_session, sessions_are_compatible,
)


SECTOR_HEADERS = ['Abschnitt', 'A', 'B', 'B − A', 'Schneller']
PARTS = {'Total': 'Runde', 'M1': 'Sektor 1', 'M2': 'Sektor 2', 'M3': 'Sektor 3'}


class Side(QFrame):
    """What is compared on one side: the drive, the lap chosen and its time."""
    def __init__(self, tag, color):
        super().__init__(objectName="card")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 12, 18, 12)
        row.setSpacing(14)
        bar = QFrame()
        bar.setFixedWidth(4)
        bar.setStyleSheet(f"background:{color};border-radius:2px")
        row.addWidget(bar)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.name = text(f"Fahrt {tag}", "heading")
        self.name.setWordWrap(True)
        names.addWidget(self.name)
        self.about = text("noch nicht gewählt", "muted")
        self.about.setWordWrap(True)
        names.addWidget(self.about)
        self.lap = QComboBox()
        self.lap.setMinimumWidth(235)
        names.addSpacing(4)
        names.addWidget(self.lap, 0, Qt.AlignLeft)
        row.addLayout(names, 1)
        self.tag = tag
        for title, attribute in (("Rundenzeit", "time"), ("Theoretisch möglich", "possible")):
            box, value = reading(title)
            box.addStretch()
            setattr(self, attribute, value)
            row.addLayout(box)

    def show_session(self, cs, lap):
        """cs None: nothing chosen on this side yet."""
        track, _, layout = (cs.track_name or "?").partition(" - ") if cs else ("", "", "")
        self.name.setText("   /   ".join(p for p in (short(track), layout) if p) if cs else f"Fahrt {self.tag}")
        self.about.setText("   ·   ".join(p for p in (
            cs.car_name, MODES.get(cs.session_type, cs.session_type)) if p) if cs else "noch nicht gewählt")
        self.time.setText(clock(cs.lap_times.get(lap)) if cs else "—")
        self.possible.setText(clock(cs.theoretical_best) if cs else "—")


class CompareTab(QWidget):
    """Two-session comparison view."""

    def __init__(self, race_logs_dir, parent=None):
        super().__init__(parent)
        self._race_logs_dir = race_logs_dir
        self._session_a = None
        self._session_b = None
        self._build_ui()
        self.refresh_logs()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(text("Vergleich", "title"))
        head.addSpacing(16)
        self.summary_label = text("", "summary")
        self.summary_label.setWordWrap(True)
        head.addWidget(self.summary_label, 1)
        self.collapse = QPushButton("Auswahl ausblenden")
        self.collapse.setCheckable(True)
        self.collapse.toggled.connect(self.toggle_pickers)
        head.addWidget(self.collapse)
        root.addLayout(head)

        # Two session pickers side by side, below each what is chosen there.
        pickers_row = QHBoxLayout()
        pickers_row.setSpacing(12)
        pickers_row.addWidget(self._build_picker('A'), 1)
        pickers_row.addWidget(self._build_picker('B'), 1)
        self.pickers = QWidget()
        pickers_row.setContentsMargins(0,0,0,0)
        self.pickers.setLayout(pickers_row)
        root.addWidget(self.pickers, 2)
        sides = QHBoxLayout()
        sides.setSpacing(12)
        self.side_a, self.side_b = Side('A', COLOR_A), Side('B', COLOR_B)
        sides.addWidget(self.side_a, 1)
        sides.addWidget(self.side_b, 1)
        root.addLayout(sides)
        self.lap_a_combo, self.lap_b_combo = self.side_a.lap, self.side_b.lap
        self.lap_a_combo.currentIndexChanged.connect(self._on_lap_a_changed)
        self.lap_b_combo.currentIndexChanged.connect(self._on_lap_b_changed)

        # Bottom row — plot + table.
        bottom = QSplitter(Qt.Horizontal)
        bottom.setChildrenCollapsible(False)
        card = QFrame(objectName="card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(4, 4, 4, 8)
        self.plot_widget = ComparePlotWidget()
        layout.addWidget(self.plot_widget)
        bottom.addWidget(card)

        self.table = QTableView()
        self.table.setSortingEnabled(False)  # numeric cols stored as text
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setSelectionMode(QTableView.NoSelection)
        self.table.setMinimumWidth(355)
        self.table_model = QStandardItemModel()
        self.table.setModel(self.table_model)
        self._reset_table_headers()
        bottom.addWidget(self.table)
        bottom.setSizes([930,385])
        bottom.setStretchFactor(0,1)
        root.addWidget(bottom, 5)
        self._render()

    def toggle_pickers(self,hidden):
        self.pickers.setVisible(not hidden)
        self.collapse.setText("Auswahl zeigen" if hidden else "Auswahl ausblenden")

    def _build_picker(self, side):
        """Build one of the two session picker columns. `side` is 'A' or 'B'."""
        wrap = QWidget()
        layout = QVBoxLayout(wrap)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        hdr = QHBoxLayout()
        label = text(f"Fahrt {side}", "heading")
        label.setStyleSheet(f"color:{COLOR_A if side == 'A' else COLOR_B}")
        hdr.addWidget(label)

        refresh_btn = QPushButton(icon("refresh"),"")
        refresh_btn.setFixedWidth(38)
        refresh_btn.setToolTip("Liste neu einlesen")
        refresh_btn.clicked.connect(self.refresh_logs)
        hdr.addSpacing(8)
        hdr.addWidget(refresh_btn)
        layout.addLayout(hdr)

        tree = QTreeView()
        tree.setHeaderHidden(False)
        tree.setSelectionMode(QTreeView.SingleSelection)
        model = LogBrowserModel(self._race_logs_dir)
        tree.setModel(model)
        search = search_box(tree)
        hdr.insertWidget(1,search,1)
        tree.search = search

        if side == 'A':
            self.tree_a = tree
            self.model_a = model
            tree.selectionModel().currentChanged.connect(self._on_tree_a)
        else:
            self.tree_b = tree
            self.model_b = model
            tree.selectionModel().currentChanged.connect(self._on_tree_b)

        layout.addWidget(tree, 1)
        return wrap

    def _reset_table_headers(self):
        self.table_model.clear()
        self.table_model.setHorizontalHeaderLabels(SECTOR_HEADERS)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.Stretch)

    # ----------------------------------------------------------- Actions
    @Slot()
    def refresh_logs(self):
        self.model_a.rescan()
        self.model_b.rescan()
        for tree in (self.tree_a,self.tree_b):
            configure_tree(tree,tree.search)

    # ------------------------------------------------------------ Slots
    @Slot()
    def _on_tree_a(self, current, _prev):
        path = self.model_a.session_path(current)
        if path:
            self._load_side('A', path)

    @Slot()
    def _on_tree_b(self, current, _prev):
        path = self.model_b.session_path(current)
        if path:
            self._load_side('B', path)

    @Slot(int)
    def _on_lap_a_changed(self, _idx):
        self._render()

    @Slot(int)
    def _on_lap_b_changed(self, _idx):
        self._render()

    # ----------------------------------------------------------- Loading
    def _load_side(self, side, session_dir):
        self.summary_label.setText(f'Lade Fahrt {side} …')
        # Force a paint before the (potentially) multi-second load.
        self.summary_label.repaint()
        try:
            cs = load_compare_session(session_dir)
        except Exception as e:
            cs = None
            self.summary_label.setText(f'Fehler beim Laden von {side}: {e}')

        if cs is None:
            if side=="A":
                self._session_a = None
                self.lap_a_combo.clear()
            else:
                self._session_b = None
                self.lap_b_combo.clear()
            self._render()
            self.summary_label.setText(
                f'Fahrt {side} enthält keine auswertbare Telemetrie.')
            return

        if side == 'A':
            self._session_a = cs
            self._populate_lap_combo(self.lap_a_combo, cs)
        else:
            self._session_b = cs
            self._populate_lap_combo(self.lap_b_combo, cs)

        self._render()

    def _populate_lap_combo(self, combo, cs):
        """Fill a lap dropdown with this session's valid laps, pre-select best."""
        combo.blockSignals(True)
        combo.clear()
        default_index = 0
        for i, ln in enumerate(cs.valid_laps):
            best = ln == cs.best_lap
            if best:
                default_index = i
            combo.addItem(lap(cs.labels[ln], cs.lap_times.get(ln), *['beste Runde'] * best), userData=ln)
        combo.setCurrentIndex(default_index)
        combo.blockSignals(False)

    # ----------------------------------------------------------- Render
    def _render(self):
        a = self._session_a
        b = self._session_b
        lap_a = self.lap_a_combo.currentData()
        lap_b = self.lap_b_combo.currentData()
        self.side_a.show_session(a, lap_a)
        self.side_b.show_session(b, lap_b)
        restyle(self.summary_label, "level", "none")
        if a is None or b is None:
            self.summary_label.setText('')
            self.plot_widget.clear()
            self._reset_table_headers()
            return

        ok, reason = sessions_are_compatible(a, b)
        if not ok:
            self.summary_label.setText(reason)
            self.plot_widget.show_message(reason)
            self._reset_table_headers()
            return

        times = a.lap_times.get(lap_a), b.lap_times.get(lap_b)
        gap = None if None in times else times[1] - times[0]
        self.summary_label.setText('' if gap is None else 'Beide Runden sind gleich schnell' if not round(gap, 3) else
                                   f"B ist {dec(abs(gap), '.3f')} s {'langsamer' if gap > 0 else 'schneller'} als A")
        if a.car_name and b.car_name and a.car_name != b.car_name:
            self.summary_label.setText(self.summary_label.text() + '   ·   Verschiedene Autos: Bremswege und Tempo '
                                       'sind nicht direkt vergleichbar')
            restyle(self.summary_label, "level", "warn")

        self.plot_widget.set_sessions(a, lap_a, b, lap_b)
        self._render_sector_table(a, lap_a, b, lap_b)

    def _render_sector_table(self, a, lap_a, b, lap_b):
        self._reset_table_headers()
        # The lap and its three sectors first, then the 21 parts.
        rows = build_sector_comparison(a, lap_a, b, lap_b)
        for r in sorted(rows, key=lambda r: [*PARTS, r['sector']].index(r['sector'])):
            total = r['sector'] in PARTS
            times = [None if v is None else dec(v, spec) for v, spec in (
                (r['a_time'], '.3f'), (r['b_time'], '.3f'), (r['delta'], '+.3f'))]
            row = [QStandardItem(v or '—') for v in (PARTS.get(r['sector'], r['sector']), *times, r['faster'])]
            for i, item in enumerate(row):
                item.setEditable(False)
                item.setTextAlignment(Qt.AlignCenter)
                item.setFont(font(13, QFont.DemiBold if total else QFont.Normal, *([] if 0 < i < 4 else ["Segoe UI"])))
                item.setForeground(QColor(INK if total else MUTED if i in (0, 4) else TEXT))
            if r['faster'] in ('A', 'B'):  # green where B gained time, red where it lost some
                color = GAIN if r['faster'] == 'B' else LOSS
                row[3].setForeground(QColor(color))
                if total:
                    row[3].setBackground(QColor(mix(color, PANEL, .18)))
            self.table_model.appendRow(row)
