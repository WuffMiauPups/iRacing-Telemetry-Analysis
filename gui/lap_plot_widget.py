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

import os

import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QPushButton, QRubberBand,
)
from PySide6.QtCore import Signal, Qt, QRect, QPoint

from telemetry.lap_data import (
    CHANNELS,
    drop_fragments,
    lap_labels,
    load_with_metadata,
    resample_lap,
    find_best_lap,
    get_lap_times,
)
from gui.chart_style import Toolbar, caption, position_times
from gui.style import dec, icon, text
from telemetry import theme
from telemetry.variance_analysis import detect_brake_zones


BEST_COLOR = theme.B

# Points per lap and channel. At 60 Hz a lap has roughly 6000 samples; this
# keeps about one point per metre without making zooming sluggish.
PLOT_POINTS = 4000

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
        self.canvas = FigureCanvas(self.figure)
        self.toolbar = Toolbar(self.canvas, self)
        theme.message(self.figure, "Runden vergleichen", "Wähle links eine Aufzeichnung mit Runden.")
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
        self._delta_axes = {}
        # axes -> list of (Line2D, x array, y array), for y re-fitting
        self._plot_data = {}
        self._first_ax = None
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
    def load_session(self, session_dir):
        """Load a session directory and render all laps.

        Returns a dict describing what was loaded:
            {'lap_nums': [...sorted...], 'lap_times': {...}, 'best_lap': int|None}
        or None if there was nothing plottable.
        """
        laps_raw, lap_meta, _ = load_with_metadata(_csv_path(session_dir))
        valid = drop_fragments(laps_raw, lap_meta)
        return self.load_laps(valid,get_lap_times(session_dir),labels=lap_labels(valid,lap_meta))

    def clear_laps(self,message=""):
        theme.message(self.figure, message)
        self._legend = None
        self._legend_to_lap.clear()
        self._axes.clear()
        self._first_ax = None
        self._plot_data.clear()
        self._lines_by_lap.clear()
        self._set_zones(None)
        self.canvas.draw_idle()

    def load_laps(self,valid,lap_times,skipped=None,labels=None):
        self.clear_laps()
        self.labels = labels or {n:f"R{n}" for n in valid}
        if not valid:
            theme.message(self.figure, "Keine darstellbaren Fahrdaten")
            self.canvas.draw_idle()
            return None

        lap_nums = sorted(valid.keys())
        best_lap = find_best_lap({k:v for k,v in lap_times.items()
                                  if k in valid and k not in (skipped or {})})
        if best_lap is None and lap_nums and skipped is None:
            best_lap = lap_nums[0]

        colors = self._assign_colors(lap_nums, best_lap)
        self.lap_colors = colors
        self._set_zones(valid.get(best_lap) or valid[lap_nums[0]])
        self._render(valid, lap_nums, lap_times, best_lap, colors)

        return {
            'lap_nums': lap_nums,
            'lap_times': lap_times,
            'best_lap': best_lap,
            'skipped': skipped or {},
        }

    def set_lap_visible(self, lap_num, visible):
        """Show or hide all lines belonging to the given lap across subplots."""
        lines = self._lines_by_lap.get(lap_num, [])
        for ln in lines:
            ln.set_visible(visible)
        # Hidden laps must not hold the y-axes open.
        self._fit_y_axes()
        self.canvas.draw_idle()

    # ------------------------------------------------------------------
    # Zoom
    # ------------------------------------------------------------------
    def x_range(self):
        """Currently visible track-position window in %, or None."""
        if self._first_ax is None:
            return None
        lo, hi = self._first_ax.get_xlim()
        return (min(lo, hi), max(lo, hi))

    def set_x_range(self, x0, x1):
        """Show track positions x0..x1 (%) on every channel.

        The window is kept inside the lap and at least MIN_ZOOM_WIDTH wide;
        a window pushed past either end keeps its width (so panning stops
        at the edge instead of shrinking).
        """
        if self._first_ax is None:
            return
        lo, hi = X_FULL
        x0, x1 = min(x0, x1), max(x0, x1)
        width = min(max(x1 - x0, MIN_ZOOM_WIDTH), hi - lo)
        centre = (x0 + x1) / 2.0
        x0 = centre - width / 2.0
        x0 = min(max(x0, lo), hi - width)
        self._first_ax.set_xlim(x0, x0 + width)  # fires _on_xlim_changed
        self.canvas.draw_idle()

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

    def _set_zones(self, reference_lap_ticks):
        """Derive the zoom targets from the reference (best) lap."""
        self._zones = []
        for zone in detect_brake_zones(reference_lap_ticks or []):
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

    def _on_xlim_changed(self, _ax):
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
        if event.inaxes is None or event.xdata is None:
            return
        factor = WHEEL_ZOOM_STEP if event.button == 'up' else 1.0 / WHEEL_ZOOM_STEP
        self.zoom_at(event.xdata, factor)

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
        """Figure pixel x -> track position (%), clamped to the plot area."""
        bbox = self._first_ax.bbox
        px = min(max(px, bbox.x0), bbox.x1)
        return float(self._first_ax.transData.inverted().transform((px, bbox.y0))[0])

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
    def _assign_colors(self, lap_nums, best_lap):
        return dict(zip(lap_nums, theme.laps(len(lap_nums)))) | {best_lap: BEST_COLOR}

    def _render(self, laps_data, lap_nums, lap_times, best_lap, colors):
        self.figure.clear()
        self._lines_by_lap.clear()
        self._legend_to_lap.clear()
        self._axes.clear()
        self._delta_axes.clear()
        self._plot_data = {}
        self._first_ax = None
        self._legend = None
        self._drag = None

        # Channel subplots, then one delta subplot at the bottom.
        # Filter out channels that are LapDeltaToBestLap — we'll render our
        # own delta panel from the lap clock.
        main_channels = [c for c in CHANNELS if c[0] != 'LapDeltaToBestLap']
        n = len(main_channels) + 1  # + delta panel

        gs = self.figure.add_gridspec(n, 1, hspace=.22, left=.145,
                                      right=.985, top=.977, bottom=.105)

        first_ax = None
        for idx, (col, name, unit, inv) in enumerate(main_channels):
            ax = self.figure.add_subplot(gs[idx, 0], sharex=first_ax) if first_ax else self.figure.add_subplot(gs[idx, 0])
            first_ax = first_ax or ax
            self._style_axes(ax)
            self._axes[col] = ax

            for lap in lap_nums:
                pcts, vals = resample_lap(laps_data[lap], col, num_points=PLOT_POINTS)
                if pcts is None:
                    continue
                is_best = (lap == best_lap)
                line, = ax.plot(
                    pcts, vals,
                    color=colors[lap],
                    linewidth=1.65 if is_best else 1.0,
                    alpha=1.0 if is_best else 0.75,
                    zorder=10 if is_best else 2,
                    label=theme.lap(self.labels[lap], lap_times.get(lap), *['beste Runde'] * is_best),
                )
                self._register_line(ax, lap, line, pcts, vals)

            if inv:
                ax.invert_yaxis()
            caption(ax,name,unit)
            # Position labels live on the delta panel at the bottom only.
            ax.tick_params(labelbottom=False)

            # Legend on the first subplot only.
            if idx == 0 and len(lap_nums)<=3:
                leg = ax.legend(
                    loc='upper right', fontsize=8, ncol=len(lap_nums),
                    facecolor=theme.PANEL, edgecolor='none', labelcolor=theme.TEXT,
                )
                if leg is not None:
                    self._legend = leg
                    for leg_line, lap in zip(leg.get_lines(), lap_nums):
                        leg_line.set_picker(5)
                        self._legend_to_lap[leg_line] = lap

            if col == 'Brake':
                self._label_zones(ax)

        # Delta panel — time delta to best lap, from the sim's lap clock.
        delta_ax = self.figure.add_subplot(gs[n - 1, 0], sharex=first_ax)
        self._style_axes(delta_ax)
        caption(delta_ax,"Δ Bestzeit","s")
        delta_ax.set_xlabel('Position auf der Strecke in %', color=theme.MUTED, fontsize=9)
        delta_ax.axhline(0, color=BEST_COLOR, linewidth=1.65)
        self._axes['_delta'] = delta_ax

        self._render_delta(delta_ax, laps_data, lap_nums, lap_times, best_lap, colors)

        self._first_ax = first_ax
        first_ax.set_xlim(*X_FULL)
        first_ax.callbacks.connect('xlim_changed', self._on_xlim_changed)
        self._fit_y_axes()
        self._select_combo(0)

        self.canvas.draw_idle()

    def _register_line(self, ax, lap, line, xs, ys):
        self._lines_by_lap.setdefault(lap, []).append(line)
        self._plot_data.setdefault(ax, []).append(
            (line, np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)))

    def _label_zones(self, ax):
        """Number the braking zones along the top of the brake channel."""
        for i, (_, _, start) in enumerate(self._zones):
            ax.text(start, 0.97, f'B{i + 1}', transform=ax.get_xaxis_transform(),
                    color=theme.MUTED, fontsize=7.5, ha='left', va='top',
                    clip_on=True, zorder=20)

    def _render_delta(self, ax, laps_data, lap_nums, lap_times, best_lap, colors):
        """Time delta to the best lap, in real seconds.

        Each lap's elapsed time is read off the sim's lap clock at the same
        track positions as the best lap; the difference is how far behind
        (positive) or ahead (negative) the lap was at that point.
        """
        if best_lap is None or best_lap not in laps_data:
            return
        grid = np.linspace(X_FULL[0], X_FULL[1], PLOT_POINTS)
        best_time = self._time_on_grid(laps_data[best_lap], lap_times.get(best_lap), grid)
        if best_time is None:
            ax.text(0.5, 0.5, 'Keine Zeitdaten für die beste Runde',
                    color=theme.MUTED, ha='center', va='center',
                    transform=ax.transAxes, fontsize=9)
            return

        for lap in lap_nums:
            if lap == best_lap:
                continue
            lap_time = self._time_on_grid(laps_data[lap], lap_times.get(lap), grid)
            if lap_time is None:
                continue
            delta = lap_time - best_time
            if not np.isfinite(delta).any():
                continue
            line, = ax.plot(
                grid, delta,
                color=colors[lap], linewidth=1.0, alpha=0.8,
                label=theme.lap(self.labels[lap], lap_times.get(lap)),
            )
            self._register_line(ax, lap, line, grid, delta)

    _time_on_grid = staticmethod(position_times)
    _style_axes = staticmethod(theme.axes)

    def _on_pick(self, event):
        lap = self._legend_to_lap.get(event.artist)
        if lap is not None:
            self.legend_lap_picked.emit(lap)


def _csv_path(session_dir):
    return os.path.join(session_dir, 'telemetry_detailed.csv')
