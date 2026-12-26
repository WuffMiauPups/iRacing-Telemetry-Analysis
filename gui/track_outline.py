"""The shape of a track, from the layouts the live map has collected."""
import unicodedata

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from telemetry.track_db import load_track

SHAPES = {}


def outline(track):
    """The closed line around a track by its full name, None as long as there is no layout of it."""
    if track not in SHAPES:
        # Some older layouts are filed without the accents of the name.
        plain = "".join(c for c in unicodedata.normalize("NFD", track or "") if not unicodedata.combining(c))
        points = track and (load_track(track) or load_track(plain))
        if not points:
            return None
        path = QPainterPath(QPointF(*points[0][1:]))
        for _, x, y in points[1:]:
            path.lineTo(x, y)
        path.closeSubpath()
        SHAPES[track] = path
    return SHAPES[track]


def draw(p, box, path, color, width):
    """Paint the outline into the box, centred and in its true proportions."""
    bounds = path.boundingRect()
    scale = min((box.width() - width) / bounds.width(), (box.height() - width) / bounds.height())
    p.save()
    p.translate(box.center())
    p.scale(scale, scale)
    p.translate(-bounds.center())
    p.setPen(QPen(QColor(color), width / scale, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.restore()


class TrackOutline(QWidget):
    def __init__(self, color, width):
        super().__init__()
        self.color, self.width_, self.path = color, width, None

    def show_track(self, track):
        self.path = outline(track)
        self.update()

    def paintEvent(self, event):
        if self.path:
            with QPainter(self) as p:
                p.setRenderHint(QPainter.Antialiasing)
                draw(p, QRectF(self.rect()), self.path, self.color, self.width_)
