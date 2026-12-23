"""ComparePlotWidget — overlay two laps from two sessions on one matplotlib
figure. Cyan = A, orange = B. One row per telemetry channel plus a bottom
delta panel showing `B - A` time delta (from the recorded lap clock), so the user
sees where B gained or lost time relative to A.

Uses the OO matplotlib API so it works regardless of which backend is
active — no `import matplotlib.pyplot` here.
"""

import numpy as np

from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT as NavigationToolbar

from PySide6.QtWidgets import QWidget, QVBoxLayout

from gui.chart_style import caption, position_times
from telemetry.lap_data import CHANNELS, resample_lap


COLOR_A = '#63dccc'     # cyan
COLOR_B = '#ffac75'     # orange
COLOR_ZERO = '#c0f55b'  # delta = 0 reference line (matches app-wide "best" green)
BG_FIG = '#10161e'
BG_AX = '#151d27'


# Channels to overlay, in plot order. We deliberately drop
# `LapDeltaToBestLap` because we compute our own A-vs-B delta panel below.
_COMPARE_CHANNELS = [c for c in CHANNELS if c[0] != 'LapDeltaToBestLap']


class ComparePlotWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.figure = Figure(facecolor=BG_FIG)
        self.canvas = FigureCanvas(self.figure)
        self.toolbar = NavigationToolbar(self.canvas, self)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.canvas, 1)

        self._show_placeholder("Zwei Sessions und Runden wählen …")

    # ------------------------------------------------------------------
    def clear(self):
        self._show_placeholder("Zwei Sessions und Runden wählen …")

    def show_message(self, text):
        self._show_placeholder(text)

    def set_sessions(self, a, lap_a, b, lap_b):
        """Render the overlay. `a`, `b` are CompareSession instances;
        `lap_a`, `lap_b` are 0-based keys into their respective `laps` dicts.

        If either lap is missing, clears the figure with a message.
        """
        if a is None or b is None or lap_a is None or lap_b is None:
            self._show_placeholder("Zwei Sessions und Runden wählen …")
            return
        if lap_a not in a.laps or lap_b not in b.laps:
            self._show_placeholder("Runde nicht gefunden.")
            return

        a_ticks = a.laps[lap_a]
        b_ticks = b.laps[lap_b]

        self.figure.clear()
        self.figure.patch.set_facecolor(BG_FIG)

        n = len(_COMPARE_CHANNELS) + 1          # + delta panel
        gs = self.figure.add_gridspec(n, 1, hspace=.24,left=.165,right=.985,top=.975,bottom=.115)

        first_ax = None
        for idx, (col, name, unit, inv) in enumerate(_COMPARE_CHANNELS):
            ax = (self.figure.add_subplot(gs[idx, 0], sharex=first_ax)
                  if first_ax else self.figure.add_subplot(gs[idx, 0]))
            first_ax = first_ax or ax
            self._style_axes(ax)

            a_pcts, a_vals = resample_lap(a_ticks, col)
            b_pcts, b_vals = resample_lap(b_ticks, col)

            if a_pcts is not None:
                ax.plot(a_pcts, a_vals, color=COLOR_A, linewidth=1.6,
                        alpha=0.95, label=f'A · {a.labels[lap_a]}')
            if b_pcts is not None:
                ax.plot(b_pcts, b_vals, color=COLOR_B, linewidth=1.6,
                        alpha=0.95, label=f'B · {b.labels[lap_b]}')

            if inv:
                ax.invert_yaxis()
            caption(ax,name,unit)
            ax.tick_params(labelbottom=False)
            ax.set_xlim(0,100)

        # Delta panel (B - A), measured elapsed times.
        delta_ax = self.figure.add_subplot(gs[n - 1, 0], sharex=first_ax)
        self._style_axes(delta_ax)
        caption(delta_ax,"Δ B − A","s")
        delta_ax.set_xlabel('Streckenposition [%]', color='white', fontsize=10)
        delta_ax.axhline(0, color=COLOR_ZERO, linewidth=1.2,
                         linestyle='--', alpha=0.7)
        self._render_delta_panel(delta_ax, a_ticks, b_ticks, a.lap_times.get(lap_a),b.lap_times.get(lap_b))
        self.canvas.draw_idle()

    # ------------------------------------------------------------------
    def _render_delta_panel(self, ax, a_ticks, b_ticks, time_a, time_b):
        a_pcts = np.linspace(0,100,2001)
        a_time = position_times(a_ticks,time_a,a_pcts)
        b_time = position_times(b_ticks,time_b,a_pcts)
        if a_time is None or b_time is None or not np.isfinite(a_time-b_time).any():
            ax.text(.5,.5,"Keine vergleichbaren Zeitdaten",transform=ax.transAxes,
                    ha="center",va="center",color="#a2b1c4")
            return
        delta = b_time-a_time

        # Fill above zero red (B slower), below zero green (B faster).
        ax.fill_between(a_pcts, delta, 0, where=(delta >= 0),
                        color='#ff816f', alpha=0.3, interpolate=True)
        ax.fill_between(a_pcts, delta, 0, where=(delta < 0),
                        color=COLOR_ZERO, alpha=0.3, interpolate=True)
        ax.plot(a_pcts, delta, color='white', linewidth=1.0, alpha=0.8)

    @staticmethod
    def _style_axes(ax):
        ax.set_facecolor(BG_AX)
        ax.tick_params(colors='white', labelsize=8)
        ax.grid(True, alpha=0.15, color='white')
        for spine in ax.spines.values():
            spine.set_color('#344252')

    def _show_placeholder(self, text):
        self.figure.clear()
        self.figure.patch.set_facecolor(BG_FIG)
        ax = self.figure.add_subplot(111)
        ax.set_facecolor(BG_AX)
        ax.text(0.5, 0.5, text, color='#a2b1c4', ha='center', va='center',
                transform=ax.transAxes, fontsize=13)
        ax.set_xticks([])
        ax.set_yticks([])
        for spine in ax.spines.values():
            spine.set_color('#344252')
        self.canvas.draw_idle()
