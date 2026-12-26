"""MapWidget — QPainter-based track map with live car positions.

Ported from display/map_window.py (Tkinter Canvas) with the same drawing
math. Paints on demand: each new snapshot calls self.update() which
triggers paintEvent at Qt's next repaint.
"""

from PySide6.QtCore import QPointF, QRectF, Qt, Slot
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from gui.style import font
from telemetry.theme import FONT, INK, LINE, MUTED, OTHER, PANEL, TEXT, YOU

TRACK = '#454b52'
MARGIN = 44


class MapWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(300, 210)

        self._outline = None           # list of (nx, ny)
        self._cars = []
        self._map_status = ""
        self._mapping_progress = None
        self._outline_path = None
        self.factor = 1  # size of the writing and the cars, see gui.style.scale()

    def set_scale(self, factor):
        self.factor = factor
        self.update()

    def _font(self, size, *more):
        return font(round(size * self.factor), *more)

    @Slot(dict)
    def update_snapshot(self, snapshot):
        self._outline = snapshot.get('track_outline')
        self._cars = snapshot.get('cars') or []
        self._map_status = snapshot.get('map_status') or ""

        # Extract mapping progress from the status string ("Erfasse … NN%"),
        # used only for the progress bar when outline isn't ready yet.
        self._mapping_progress = None
        if self._outline is None and 'Erfasse' in self._map_status:
            try:
                pct_str = self._map_status.split('…')[-1].strip()
                pct = float(pct_str.split('%')[0].strip())
                self._mapping_progress = pct / 100.0
            except (ValueError, IndexError):
                pass

        # Invalidate cached path whenever outline changes.
        if self._outline is not None:
            self._outline_path = self._build_path(self._outline)
        else:
            self._outline_path = None

        self.update()

    def _build_path(self, outline):
        if not outline or len(outline) < 2:
            return None
        path = QPainterPath()
        # Build in NORMALIZED coordinates; scale+translate in paintEvent.
        path.moveTo(outline[0][0], outline[0][1])
        for nx, ny in outline[1:]:
            path.lineTo(nx, ny)
        path.closeSubpath()
        return path

    def _xform(self):
        """Return (offset_x, offset_y, scale) that fits the outline into the widget."""
        box = self._outline_path.boundingRect()
        scale = min(max(1, self.width() - 2 * MARGIN) / box.width(),
                    max(1, self.height() - 2 * MARGIN) / box.height())
        return (self.width() / 2 - box.center().x() * scale,
                self.height() / 2 - box.center().y() * scale, scale)

    def _to_screen(self, nx, ny):
        ox, oy, scale = self._xform()
        return ox + nx * scale, oy + ny * scale

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(PANEL))
        p.drawRoundedRect(self.rect(), 12, 12)
        p.setPen(QColor(MUTED))
        p.setFont(self._font(12, QFont.DemiBold, FONT))
        head = QRectF(18, 12, self.width() - 36, 20 * self.factor)
        p.drawText(head, Qt.AlignLeft, 'Strecke')

        if self._outline_path is None:
            if self._mapping_progress is not None:
                self._paint_progress(p)
            else:
                p.setFont(self._font(14, QFont.Normal, FONT))
                p.drawText(self.rect(), Qt.AlignCenter, self._map_status or 'Warte auf Streckendaten …')
            p.end()
            return

        # Track outline — scaled on the fly from normalized path.
        ox, oy, scale = self._xform()
        p.save()
        p.translate(ox, oy)
        p.scale(scale, scale)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(TRACK), 11 * self.factor / scale, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(self._outline_path)
        p.restore()

        # Cars (player drawn last so it's on top).
        for car in sorted(self._cars, key=lambda c: c.get('is_player', False)):
            self._paint_car(p, car)

        p.setPen(QColor(MUTED))
        p.setFont(self._font(12, QFont.Normal, FONT))
        p.drawText(head, Qt.AlignRight,
                   "1 Auto auf der Strecke" if len(self._cars) == 1 else f"{len(self._cars)} Autos auf der Strecke")
        p.end()

    def _paint_car(self, p, car):
        sx, sy = self._to_screen(car.get('x', 0), car.get('y', 0))
        own = car.get('is_player', False)
        radius = (9 if own else 5.5) * self.factor
        p.setPen(QPen(QColor(INK if own else PANEL), 2))
        p.setBrush(QColor(YOU if own else OTHER))
        p.drawEllipse(QPointF(sx, sy), radius, radius)
        p.setFont(self._font(14 if own else 12))
        p.setPen(QColor(INK if own else TEXT))
        height = 16 * self.factor
        p.drawText(QRectF(sx - 40, sy - radius - height - 3, 80, height), Qt.AlignCenter, str(car.get('car_number', '?')))

    def _paint_progress(self, p):
        share = self._mapping_progress
        p.setPen(QColor(TEXT))
        p.setFont(self._font(15, QFont.DemiBold, FONT))
        p.drawText(self.rect().adjusted(0, -40, 0, -40), Qt.AlignCenter,
                   f"Strecke wird erfasst, {int(share * 100)} %\nFahre die erste Runde weiter.")
        bar = QRectF(self.width() / 2 - 150, self.height() / 2 + 22, 300, 8)
        p.setPen(Qt.NoPen)
        for width, color in ((bar.width(), LINE), (bar.width() * share, YOU)):
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), width, bar.height()), 4, 4)
