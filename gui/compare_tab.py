"""CompareTab — side-by-side session comparison.

Layout (top to bottom):
  - Two QTreeViews (Session A left, Session B right), each with its own
    LogBrowserModel, for picking race_logs/ folders.
  - Two lap dropdowns (A and B), defaulting to each session's best lap.
  - Summary header (two labels + soft warnings for car/track mismatch).
  - Horizontal splitter: ComparePlotWidget on the left, sector-delta
    QTableView on the right.

All data logic lives in `telemetry.session_compare`; this module only wires
Qt widgets together.
"""

import os

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QSplitter, QTableView, QTreeView, QVBoxLayout, QWidget,
)

from gui.style import icon
from gui.session_view import configure_tree, search_box
from gui.compare_plot_widget import COLOR_A, COLOR_B, ComparePlotWidget
from gui.log_browser_model import LogBrowserModel
from telemetry.session_compare import (
    build_sector_comparison, load_compare_session, sessions_are_compatible,
)


def _fmt_time(seconds):
    if seconds is None:
        return '—'
    m = int(seconds // 60)
    s = seconds - m * 60
    return f'{m}:{s:05.2f}'


def _fmt_delta(seconds):
    if seconds is None:
        return '—'
    return f'{seconds:+.3f}'


SECTOR_HEADERS = ['Sektor', 'A [s]', 'B [s]', 'Δ (B−A)', 'schneller']

GREEN_BG = QColor(43, 73, 52)
RED_BG = QColor(96, 48, 47)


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
        root.setContentsMargins(16, 14, 16, 14)

        # Top row — two session pickers side by side.
        pickers_row = QHBoxLayout()
        pickers_row.addWidget(self._build_picker('A'), 1)
        pickers_row.addWidget(self._build_picker('B'), 1)
        self.pickers = QWidget()
        pickers_row.setContentsMargins(0,0,0,0)
        self.pickers.setLayout(pickers_row)
        root.addWidget(self.pickers, 2)

        # Lap dropdowns + summary header.
        header_row = QHBoxLayout()

        self.lap_a_combo = QComboBox()
        self.lap_a_combo.setMinimumWidth(200)
        self.lap_a_combo.currentIndexChanged.connect(self._on_lap_a_changed)
        header_row.addWidget(QLabel("Runde A:"))
        header_row.addWidget(self.lap_a_combo)

        self.lap_b_combo = QComboBox()
        self.lap_b_combo.setMinimumWidth(200)
        self.lap_b_combo.currentIndexChanged.connect(self._on_lap_b_changed)
        header_row.addWidget(QLabel("Runde B:"))
        header_row.addWidget(self.lap_b_combo)
        header_row.addStretch(1)
        self.collapse = QPushButton("Auswahl ausblenden")
        self.collapse.setCheckable(True)
        self.collapse.toggled.connect(self.toggle_pickers)
        header_row.addWidget(self.collapse)
        root.addLayout(header_row)

        self.summary_label = QLabel('Zwei Sessions wählen …')
        self.summary_label.setObjectName("summary")
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)

        self.warning_label = QLabel('')
        self.warning_label.setStyleSheet(
            'color: #ffaa33; font-family: Consolas; font-size: 11px;'
            ' padding: 4px;'
        )
        self.warning_label.setWordWrap(True)
        self.warning_label.hide()
        root.addWidget(self.warning_label)

        # Bottom row — plot + table.
        bottom = QSplitter(Qt.Horizontal)
        self.plot_widget = ComparePlotWidget()
        bottom.addWidget(self.plot_widget)

        self.table = QTableView()
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(False)  # numeric cols stored as text
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.setMinimumWidth(355)
        self.table_model = QStandardItemModel()
        self.table.setModel(self.table_model)
        self._reset_table_headers()
        bottom.addWidget(self.table)
        bottom.setSizes([930,385])
        bottom.setStretchFactor(0,1)
        root.addWidget(bottom, 5)

    def toggle_pickers(self,hidden):
        self.pickers.setVisible(not hidden)
        self.collapse.setText("Auswahl zeigen" if hidden else "Auswahl ausblenden")

    def _build_picker(self, side):
        """Build one of the two session picker columns. `side` is 'A' or 'B'."""
        wrap = QFrame()
        wrap.setObjectName("picker")
        layout = QVBoxLayout(wrap)
        layout.setContentsMargins(8, 6, 8, 8)

        hdr = QHBoxLayout()
        color = COLOR_A if side == 'A' else COLOR_B
        label = QLabel(f"Session {side}")
        label.setStyleSheet(f'color: {color}; font-weight: bold; font-size: 12px;')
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
        self.summary_label.setText(f'Lade Session {side} …')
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
                f'Session {side} enthält keine gültige Telemetrie.')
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
            lt = cs.lap_times.get(ln)
            label = f'{cs.labels[ln]}   {_fmt_time(lt)}'
            if ln == cs.best_lap:
                label += '   ★'
                default_index = i
            combo.addItem(label, userData=ln)
        combo.setCurrentIndex(default_index)
        combo.blockSignals(False)

    # ----------------------------------------------------------- Render
    def _render(self):
        a = self._session_a
        b = self._session_b
        if a is None or b is None:
            self.summary_label.setText('Zwei Sessions wählen …')
            self.warning_label.hide()
            self.plot_widget.clear()
            self._reset_table_headers()
            return

        ok, reason = sessions_are_compatible(a, b)
        if not ok:
            self.summary_label.setText(reason)
            self.warning_label.hide()
            self.plot_widget.show_message(reason)
            self._reset_table_headers()
            return

        lap_a = self.lap_a_combo.currentData()
        lap_b = self.lap_b_combo.currentData()

        # Summary text — two lines, one per session.
        lines = []
        for tag, cs, lap in (('A', a, lap_a), ('B', b, lap_b)):
            parts = [
                cs.track_name or '?',
                cs.session_type or '',
                cs.car_name or '',
            ]
            parts = [p for p in parts if p]
            lap_txt = f'{cs.labels.get(lap, "R—")} {_fmt_time(cs.lap_times.get(lap))}'
            theo_txt = (f'Theo {_fmt_time(cs.theoretical_best)}'
                        if cs.theoretical_best is not None else 'Theo —')
            color = COLOR_A if tag == 'A' else COLOR_B
            lines.append(
                f'<span style="color:{color}">{tag}:</span> '
                f'{" · ".join(parts)} · {lap_txt} · {theo_txt}'
            )
        self.summary_label.setText('<br>'.join(lines))

        # Car mismatch notice (soft).
        if a.car_name and b.car_name and a.car_name != b.car_name:
            self.warning_label.setText(
                f'⚠ Verschiedene Autos: {a.car_name} vs {b.car_name} — '
                f'Bremswege und Speeds sind nicht direkt vergleichbar.')
            self.warning_label.show()
        else:
            self.warning_label.hide()

        self.plot_widget.set_sessions(a, lap_a, b, lap_b)
        self._render_sector_table(a, lap_a, b, lap_b)

    def _render_sector_table(self, a, lap_a, b, lap_b):
        rows = build_sector_comparison(a, lap_a, b, lap_b)
        self.table_model.clear()
        self.table_model.setHorizontalHeaderLabels(SECTOR_HEADERS)

        for r in rows:
            sector_item = QStandardItem(r['sector'])
            a_item = QStandardItem('—' if r['a_time'] is None
                                   else f"{r['a_time']:.3f}")
            b_item = QStandardItem('—' if r['b_time'] is None
                                   else f"{r['b_time']:.3f}")
            delta_item = QStandardItem(_fmt_delta(r['delta']))
            faster_item = QStandardItem(r['faster'] or '—')

            for it in (sector_item, a_item, b_item, delta_item, faster_item):
                it.setEditable(False)
                it.setTextAlignment(Qt.AlignCenter)

            # Bold the main-sector + total summary rows.
            if r['sector'] in ('M1', 'M2', 'M3', 'Total'):
                f = sector_item.font()
                f.setBold(True)
                for it in (sector_item, a_item, b_item, delta_item, faster_item):
                    it.setFont(f)

            # Color the delta cell by sign — green = B faster, red = A faster.
            if r['faster'] == 'B':
                delta_item.setBackground(QBrush(GREEN_BG))
                delta_item.setForeground(QBrush(QColor('#ffffff')))
            elif r['faster'] == 'A':
                delta_item.setBackground(QBrush(RED_BG))
                delta_item.setForeground(QBrush(QColor('#ffffff')))

            self.table_model.appendRow(
                [sector_item, a_item, b_item, delta_item, faster_item])

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.Stretch)
