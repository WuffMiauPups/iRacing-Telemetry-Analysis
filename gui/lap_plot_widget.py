"""LapPlotWidget — matplotlib-in-Qt lap overlay plot with interactive toggling
and corner zoom.

Channels (Speed, Throttle, Brake, Gear, Steering, Delta-to-Best) share the
x-axis (track position 0-100%). Each lap gets one Line2D per channel; we
store them keyed by lap number so the checkbox list in AnalyzeTab can
toggle visibility without redrawing everything.

Zooming always acts on the shared x-axis, and every channel's y-axis is
then re-fitted to the data that is still visible, so a zoomed-in corner
fills each graph instead of staying squashed at its full-lap scale.
"""

import numpy as np
from matplotlib.figure import Figure

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QPushButton, QRubberBand,
)
from PySide6.QtCore import Signal, Qt, QRect, QPoint

from gui.chart_style import Canvas, Toolbar, caption
from gui.style import dec, icon, text
from telemetry import theme
from telemetry.drive import PLACES
from telemetry.lap_data import CHANNELS


BEST_COLOR = theme.B

X_FULL = (0.0, 100.0)     # track position in %
MIN_ZOOM_WIDTH = 0.3      # narrowest x-window in % of the lap
WHEEL_ZOOM_STEP = 0.8     # x-window shrinks to 80% per wheel notch
MIN_DRAG_PX = 8           # shorter mouse drags count as a click
Y_MARGIN = 0.08           # headroom above/below the visible data
ZONE_LEAD = 1.5           # % of lap shown before a braking point
ZONE_TAIL = 1.0           # % of lap shown after the corner exit

HINT_WIDTH = 880          # px; on a narrower page the hint would run over many lines at the charts' expense

FULL_LAP_LABEL = 'Ganze Runde'
ZOOM_HINT = ('Mausrad zoomt, Ziehen wählt einen Bereich, Rechtsziehen verschiebt, '
             'Doppelklick zeigt die ganze Runde')


class LapPlotWidget(QWidget):
    # Emitted when a user clicks on a lap's legend entry — argument is lap num.
    legend_lap_picked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.figure = Figure()
        self.canvas = Canvas(self.figure)
        self.toolbar = Toolbar(self.canvas, self)
        self.canvas.message("Runden vergleichen", "Wähle links eine Aufzeichnung mit Runden.")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Zoom bar: jump straight to a braking zone, or step through them.
        bar = QHBoxLayout()
        bar.setContentsMargins(14, 12, 10, 0)
        self.zone_combo = QComboBox()
        self.zone_combo.addItem(FULL_LAP_LABEL)
        self.zone_combo.setMinimumWidth(190)
        self.zone_combo.currentIndexChanged.connect(self._on_zone_selected)
        bar.addWidget(self.zone_combo)
        self.prev_btn = QPushButton(icon('back'), '')
        self.prev_btn.setToolTip('Vorherige Bremszone')
        self.prev_btn.setFixedWidth(38)
        self.prev_btn.clicked.connect(lambda: self.step_zone(-1))
        bar.addWidget(self.prev_btn)
        self.next_btn = QPushButton(icon('next'), '')
        self.next_btn.setToolTip('Nächste Bremszone')
        self.next_btn.setFixedWidth(38)
        self.next_btn.clicked.connect(lambda: self.step_zone(+1))
        bar.addWidget(self.next_btn)
        self.reset_btn = QPushButton(FULL_LAP_LABEL)
        self.reset_btn.clicked.connect(self.reset_zoom)
        bar.addWidget(self.reset_btn)
        self.hint = text(ZOOM_HINT, 'muted')
        self.zone_combo.setToolTip(ZOOM_HINT)
        self.hint.setWordWrap(True)
        self.hint.setMinimumWidth(60)
        bar.addSpacing(6)
        bar.addWidget(self.hint, 1)
        bar.addStretch()
        bar.addWidget(self.toolbar)
        layout.addLayout(bar)
        layout.addWidget(self.canvas, 1)

        # Drag-selection overlay. A Qt rubber band costs nothing to move,
        # unlike redrawing seven matplotlib axes on every mouse move.
        self._rubber = QRubberBand(QRubberBand.Rectangle, self.canvas)

        # lap_num -> list[Line2D] across all subplots
        self._lines_by_lap = {}
        # legend_artist -> lap_num (for pick events)
        self._legend_to_lap = {}
        # axes keyed by channel for re-use
        self._axes = {}
        # axes -> list of (Line2D, x array, y array), for y re-fitting
        self._plot_data = {}
        self._hidden = set()  # laps
        # The window asked for; the axes get it with the next picture.
        self._range = None
        self._first_ax = None  # None until all charts are built
        self._legend = None
        # braking zones of the reference lap: list of (x0, x1, brake_start) in %
        self._zones = []
        self._drag = None

        self.canvas.mpl_connect('pick_event', self._on_pick)
        self.canvas.mpl_connect('scroll_event', self._on_scroll)
        self.canvas.mpl_connect('button_press_event', self._on_press)
        self.canvas.mpl_connect('motion_notify_event', self._on_motion)
        self.canvas.mpl_connect('button_release_event', self._on_release)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.hint.setVisible(self.width() >= HINT_WIDTH)

    # ------------------------------------------------------------------
    def clear_laps(self, message=""):
        self._range = self._first_ax = self._legend = self._drag = None
        for kept in (self._lines_by_lap, self._legend_to_lap, self._axes, self._plot_data, self._hidden):
            kept.clear()
        self._set_zones([])
        self.canvas.message(message)

    def show_drive(self, drive):
        """Draw the laps of a telemetry.drive.Drive."""
        self.clear_laps("Keine darstellbaren Fahrdaten")
        if not drive.laps:
            return
        self.lap_colors = dict(zip(drive.laps, theme.laps(len(drive.laps)))) | {drive.best: BEST_COLOR}
        self._set_zones(drive.zones)
        self._range = X_FULL
        self.canvas.build(self._build(drive))

    def set_lap_visible(self, lap_num, visible):
        """Show or hide all lines belonging to the given lap across subplots."""
        (self._hidden.discard if visible else self._hidden.add)(lap_num)
        self.canvas.change('laps', self._show_laps)

    def _show_laps(self):
        for lap, lines in self._lines_by_lap.items():
            for line in lines:
                line.set_visible(lap not in self._hidden)
        # Hidden laps must not hold the y-axes open.
        self._fit_y_axes()

    # ------------------------------------------------------------------
    # Zoom
    # ------------------------------------------------------------------
    def x_range(self):
        """Currently visible track-position window in %, or None."""
        return self._range

    def set_x_range(self, x0, x1):
        """Show track positions x0..x1 (%) on every channel.

        The window is kept inside the lap and at least MIN_ZOOM_WIDTH wide;
        a window pushed past either end keeps its width (so panning stops
        at the edge instead of shrinking).
        """
        if self._range is None:
            return
        lo, hi = X_FULL
        x0, x1 = min(x0, x1), max(x0, x1)
        width = min(max(x1 - x0, MIN_ZOOM_WIDTH), hi - lo)
        centre = (x0 + x1) / 2.0
        x0 = centre - width / 2.0
        x0 = min(max(x0, lo), hi - width)
        self._range = (x0, x0 + width)
        self.canvas.change('range', self._show_range)

    def _show_range(self):
        self._first_ax.set_xlim(*self._range)  # fires _on_xlim_changed

    def reset_zoom(self):
        """Back to the whole lap."""
        self._select_combo(0)
        self.set_x_range(*X_FULL)

    def zoom_at(self, centre, factor):
        """Scale the visible window by `factor` (<1 zooms in), keeping the
        track position `centre` under the cursor where it is."""
        current = self.x_range()
        if current is None or centre is None:
            return
        x0, x1 = current
        self.set_x_range(centre - (centre - x0) * factor,
                         centre + (x1 - centre) * factor)

    def zone_count(self):
        return len(self._zones)

    def zone_middles(self):
        """The middle of each braking zone as a share of the lap, in the order of their numbers."""
        return [(start + x1 - ZONE_TAIL) / 200 for _, x1, start in self._zones]

    def show_corner(self, start, end, name):
        """Zoom to a stretch given as shares of the lap. The list then shows the braking zone
        in it, or this name if there is not exactly one."""
        inside = [i for i, middle in enumerate(self.zone_middles(), 1) if start <= middle <= end]
        self.zone_combo.setPlaceholderText(name)
        self._select_combo(inside[0] if len(inside) == 1 else -1)
        self.set_x_range(start * 100 - ZONE_LEAD, end * 100)

    def zoom_to_zone(self, index):
        """Zoom to braking zone `index` (0-based) of the reference lap."""
        if not 0 <= index < len(self._zones):
            return
        x0, x1, _ = self._zones[index]
        self._select_combo(index + 1)
        self.set_x_range(x0, x1)

    def step_zone(self, direction):
        """Jump to the next (+1) / previous (-1) braking zone relative to
        what is currently on screen."""
        if not self._zones:
            return
        current = self.x_range()
        if current is None:
            return
        x0, x1 = current
        if x1 - x0 >= (X_FULL[1] - X_FULL[0]) * 0.999:
            # Whole lap on screen: start at the first / last zone.
            self.zoom_to_zone(0 if direction > 0 else len(self._zones) - 1)
            return
        centre = (x0 + x1) / 2.0
        centres = [(z0 + z1) / 2.0 for z0, z1, _ in self._zones]
        chosen = self.zone_combo.currentIndex() - 1
        if chosen >= 0 and x0 <= self._zones[chosen][2] <= x1:
            centre = centres[chosen]
        if direction > 0:
            later = [i for i, c in enumerate(centres) if c > centre + 1e-6]
            self.zoom_to_zone(later[0] if later else 0)
        else:
            earlier = [i for i, c in enumerate(centres) if c < centre - 1e-6]
            self.zoom_to_zone(earlier[-1] if earlier else len(self._zones) - 1)

    def _set_zones(self, zones):
        """Derive the zoom targets from the braking zones of the best lap."""
        self._zones = []
        for zone in zones:
            start = zone['start'] * 100.0
            x0 = max(X_FULL[0], start - ZONE_LEAD)
            x1 = min(X_FULL[1], zone['exit'] * 100.0 + ZONE_TAIL)
            self._zones.append((x0, x1, start))

        self.zone_combo.blockSignals(True)
        self.zone_combo.clear()
        self.zone_combo.addItem(FULL_LAP_LABEL)
        for i, (_, _, start) in enumerate(self._zones):
            self.zone_combo.addItem(f"Bremszone {i + 1}, bei {dec(start, '.1f')} %")
        self.zone_combo.setCurrentIndex(0)
        self.zone_combo.blockSignals(False)
        has_zones = bool(self._zones)
        self.prev_btn.setEnabled(has_zones)
        self.next_btn.setEnabled(has_zones)

    def _select_combo(self, index):
        self.zone_combo.blockSignals(True)
        self.zone_combo.setCurrentIndex(index)
        self.zone_combo.blockSignals(False)

    def _on_zone_selected(self, index):
        if index <= 0:
            self.set_x_range(*X_FULL)
        else:
            self.zoom_to_zone(index - 1)

    def _on_xlim_changed(self, ax):
        self._range = ax.get_xlim()
        # In the toolbar's own zoom/pan modes the user controls y by hand.
        if not self._toolbar_busy():
            self._fit_y_axes()

    def _fit_y_axes(self):
        """Stretch every channel's y-axis to the data visible in the current
        x-window (visible laps only)."""
        current = self.x_range()
        if current is None:
            return
        x0, x1 = current
        for ax, entries in self._plot_data.items():
            lo = hi = None
            for line, xs, ys in entries:
                if not line.get_visible():
                    continue
                # One sample beyond each edge, so lines entering or leaving
                # the window are not clipped by the new limits.
                i0 = max(int(np.searchsorted(xs, x0, side='left')) - 1, 0)
                i1 = min(int(np.searchsorted(xs, x1, side='right')) + 1, len(xs))
                segment = ys[i0:i1]
                segment = segment[np.isfinite(segment)]
                if segment.size == 0:
                    continue
                seg_lo, seg_hi = float(segment.min()), float(segment.max())
                lo = seg_lo if lo is None else min(lo, seg_lo)
                hi = seg_hi if hi is None else max(hi, seg_hi)
            if lo is None:
                continue
            pad = (hi - lo) * Y_MARGIN
            if pad <= 0:
                pad = max(abs(hi) * 0.05, 0.5)  # flat line: keep it centred
            if ax.yaxis_inverted():
                ax.set_ylim(hi + pad, lo - pad)
            else:
                ax.set_ylim(lo - pad, hi + pad)

    def _toolbar_busy(self):
        """True while the matplotlib toolbar's zoom-rect / pan tool is armed."""
        mode = self.toolbar.mode
        return getattr(mode, 'value', mode) != ''

    # --- mouse ---------------------------------------------------------
    def _on_scroll(self, event):
        if event.inaxes is None or self._first_ax is None:
            return
        factor = WHEEL_ZOOM_STEP if event.button == 'up' else 1.0 / WHEEL_ZOOM_STEP
        self.zoom_at(self._px_to_x(event.x), factor)

    def _on_press(self, event):
        if self._first_ax is None or self._toolbar_busy():
            return
        if event.inaxes is None or event.xdata is None:
            return
        if self._legend is not None and self._legend.contains(event)[0]:
            return  # legend clicks toggle laps (see _on_pick)
        if event.button == 1 and event.dblclick:
            self._drag = None
            self.reset_zoom()
        elif event.button == 1:
            self._drag = {'mode': 'select', 'px0': event.x}
        elif event.button == 3:
            self._drag = {'mode': 'pan', 'px0': event.x, 'range': self.x_range()}

    def _on_motion(self, event):
        drag = self._drag
        if drag is None:
            return
        if drag['mode'] == 'select':
            self._show_rubber(drag['px0'], event.x)
        else:
            x0, x1 = drag['range']
            units_per_px = (x1 - x0) / max(self._first_ax.bbox.width, 1.0)
            shift = (event.x - drag['px0']) * units_per_px
            self.set_x_range(x0 - shift, x1 - shift)

    def _on_release(self, event):
        drag, self._drag = self._drag, None
        self._rubber.hide()
        if drag is None or drag['mode'] != 'select':
            return
        if abs(event.x - drag['px0']) < MIN_DRAG_PX:
            return  # a click, not a drag
        self.set_x_range(self._px_to_x(drag['px0']), self._px_to_x(event.x))

    def _px_to_x(self, px):
        """Figure pixel x -> track position (%) in the window asked for,
        clamped to the plot area."""
        bbox = self._first_ax.bbox
        x0, x1 = self._range
        return x0 + min(max((px - bbox.x0) / bbox.width, 0), 1) * (x1 - x0)

    def _show_rubber(self, px_a, px_b):
        """Draw the selection band over all channels, between two figure-pixel
        x positions."""
        axes = list(self._plot_data.keys()) or [self._first_ax]
        left, right = self._first_ax.bbox.x0, self._first_ax.bbox.x1
        top = max(ax.bbox.y1 for ax in axes)
        bottom = min(ax.bbox.y0 for ax in axes)
        px_a = min(max(px_a, left), right)
        px_b = min(max(px_b, left), right)
        # matplotlib: device pixels, origin bottom-left. Qt: logical pixels,
        # origin top-left.
        ratio = getattr(self.canvas, 'device_pixel_ratio', 1.0) or 1.0
        height = self.canvas.height()
        rect = QRect(
            QPoint(int(min(px_a, px_b) / ratio), int(height - top / ratio)),
            QPoint(int(max(px_a, px_b) / ratio), int(height - bottom / ratio)),
        )
        self._rubber.setGeometry(rect.normalized())
        self._rubber.show()

    # ------------------------------------------------------------------
    def _build(self, drive):
        """The charts in parts: one for every channel, then the time delta to
        the best lap, from the sim's lap clock."""
        theme.empty(self.figure)
        channels = [channel for channel in CHANNELS if channel[0] in drive.curves]
        gs = self.figure.add_gridspec(len(channels) + 1, 1, hspace=.22, left=.145,
                                      right=.985, top=.977, bottom=.105)
        first_ax = None
        for row, (col, name, unit, inv) in enumerate(channels):
            ax = self._axes[col] = theme.axes(self.figure.add_subplot(gs[row], sharex=first_ax))
            first_ax = first_ax or ax
            yield
            for lap, (xs, ys) in drive.curves[col].items():
                self._add_lap(ax, drive, lap, xs, ys)
                yield
            if inv:
                ax.invert_yaxis()
            caption(ax,name,unit)
            # Position labels live on the delta panel at the bottom only.
            ax.tick_params(labelbottom=False)
            # Legend on the first subplot only.
            if ax is first_ax and len(drive.laps) <= 3:
                self._legend = ax.legend(
                    loc='upper right', fontsize=8, ncol=len(drive.laps),
                    facecolor=theme.PANEL, edgecolor='none', labelcolor=theme.TEXT,
                )
                for leg_line, lap in zip(self._legend.get_lines(), drive.laps):
                    leg_line.set_picker(5)
                    self._legend_to_lap[leg_line] = lap
            if col == 'Brake':
                self._label_zones(ax)
            yield

        delta_ax = self._axes['_delta'] = theme.axes(self.figure.add_subplot(gs[-1], sharex=first_ax))
        caption(delta_ax,"Δ Bestzeit","s")
        delta_ax.set_xlabel('Position auf der Strecke in %', color=theme.MUTED, fontsize=9)
        delta_ax.axhline(0, color=BEST_COLOR, linewidth=1.65)
        if drive.delta is None:
            delta_ax.text(0.5, 0.5, 'Keine Zeitdaten für die beste Runde',
                          color=theme.MUTED, ha='center', va='center',
                          transform=delta_ax.transAxes, fontsize=9)
        yield
        for lap, delta in (drive.delta or {}).items():
            self._add_lap(delta_ax, drive, lap, PLACES, delta, alpha=.8)
            yield

        first_ax.set_xlim(*self._range)
        first_ax.callbacks.connect('xlim_changed', self._on_xlim_changed)
        self._first_ax = first_ax
        self._show_laps()

    def _add_lap(self, ax, drive, lap, xs, ys, alpha=.75):
        best = lap == drive.best
        line, = ax.plot(
            xs, ys, color=self.lap_colors[lap],
            linewidth=1.65 if best else 1.0,
            alpha=1.0 if best else alpha,
            zorder=10 if best else 2,
            label=theme.lap(drive.labels[lap], drive.times.get(lap), *['beste Runde'] * best),
        )
        self._lines_by_lap.setdefault(lap, []).append(line)
        self._plot_data.setdefault(ax, []).append((line, xs, ys))

    def _label_zones(self, ax):
        """Number the braking zones along the top of the brake channel."""
        for i, (_, _, start) in enumerate(self._zones):
            ax.text(start, 0.97, f'B{i + 1}', transform=ax.get_xaxis_transform(),
                    color=theme.MUTED, fontsize=7.5, ha='left', va='top',
                    clip_on=True, zorder=20)

    def _on_pick(self, event):
        lap = self._legend_to_lap.get(event.artist)
        if lap is not None:
            self.legend_lap_picked.emit(lap)

