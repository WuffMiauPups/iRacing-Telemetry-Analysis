"""ComparePlotWidget — overlay two laps from two sessions on one matplotlib
figure. Blue = A, orange = B. One row per telemetry channel plus a bottom
delta panel showing `B - A` time delta (from the recorded lap clock), so the user
sees where B gained or lost time relative to A.
"""

import numpy as np

from matplotlib.figure import Figure

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from gui.chart_style import Canvas, Toolbar, caption
from telemetry import theme
from telemetry.session_compare import COMPARE_CHANNELS, PLACES


COLOR_A, COLOR_B = theme.A, theme.B
CHOOSE = "Zwei Fahrten vergleichen", "Wähle oben eine Fahrt für A und eine für B."


class ComparePlotWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.figure = Figure()
        self.canvas = Canvas(self.figure)
        self.toolbar = Toolbar(self.canvas, self)
        layout.addWidget(self.toolbar, 0, Qt.AlignRight)
        layout.addWidget(self.canvas, 1)

        self.clear()

    # ------------------------------------------------------------------
    def clear(self):
        self.canvas.message(*CHOOSE)

    def show_message(self, text):
        self.canvas.message(text)

    def set_sessions(self, a, lap_a, b, lap_b):
        """Render the overlay. `a`, `b` are CompareSession instances;
        `lap_a`, `lap_b` one of the laps of each."""
        self.canvas.build(self._build(a, lap_a, b, lap_b))

    # ------------------------------------------------------------------
    def _build(self, a, lap_a, b, lap_b):
        """The overlay in parts, see Canvas.build()."""
        theme.empty(self.figure)
        n = len(COMPARE_CHANNELS) + 1          # + delta panel
        gs = self.figure.add_gridspec(n, 1, hspace=.24,left=.145,right=.985,top=.985,bottom=.105)
        sides = ('A', a, lap_a, COLOR_A), ('B', b, lap_b, COLOR_B)

        first_ax = None
        for idx, (col, name, unit, inv) in enumerate(COMPARE_CHANNELS):
            ax = theme.axes(self.figure.add_subplot(gs[idx, 0], sharex=first_ax))
            first_ax = first_ax or ax
            yield
            for tag, session, lap, color in sides:
                places, values = session.curves[col][lap]
                if places is not None:
                    ax.plot(places, values, color=color, linewidth=1.5, label=f'{tag} · {session.labels[lap]}')
            if inv:
                ax.invert_yaxis()
            caption(ax,name,unit)
            ax.tick_params(labelbottom=False)
            ax.set_xlim(0,100)
            yield

        # Delta panel (B - A), measured elapsed times.
        ax = theme.axes(self.figure.add_subplot(gs[n - 1, 0], sharex=first_ax))
        caption(ax,"Δ B − A","s")
        ax.set_xlabel('Position auf der Strecke in %', color=theme.MUTED, fontsize=9)
        ax.axhline(0, color=theme.MUTED, linewidth=1)
        yield
        clock_a, clock_b = a.clocks[lap_a], b.clocks[lap_b]
        if clock_a is None or clock_b is None or not np.isfinite(clock_b - clock_a).any():
            ax.text(.5,.5,"Keine vergleichbaren Zeitdaten",transform=ax.transAxes,
                    ha="center",va="center",color=theme.MUTED)
            return
        delta = clock_b - clock_a
        # Fill above zero red (B slower), below zero green (B faster).
        for there, color in (delta >= 0, theme.LOSS), (delta < 0, theme.GAIN):
            ax.fill_between(PLACES, delta, 0, where=there, color=color, alpha=0.35, interpolate=True)
            yield
        ax.plot(PLACES, delta, color=theme.INK, linewidth=1.1)
