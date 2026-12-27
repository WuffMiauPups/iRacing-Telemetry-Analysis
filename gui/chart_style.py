"""What the charts of all pages share: axes, captions, the buttons above them, and a canvas that never stops the window."""
from math import inf
from time import perf_counter

from matplotlib.axes import Axes
from matplotlib.axis import Axis
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.transforms import blended_transform_factory
from PySide6.QtCore import QSize, QTimer
from PySide6.QtGui import QColor, QImage, QPainter

from gui.style import icon
from telemetry import theme
from telemetry.tick_source import in_front

HELPING = .008  # s


def caption(ax,name,unit=""):
    """The name of a channel in a column of its own left of the axes."""
    name = {"Lenk-Torque":"Lenkmoment","Speed":"Tempo"}.get(name,name)
    title = name + ("\n"+unit if unit else "")
    ax.set_ylabel(title,rotation=0,va="center",ha="left",color=theme.TEXT,fontsize=9.5)
    ax.yaxis.set_label_coords(.014,.5,transform=blended_transform_factory(ax.figure.transFigure,ax.transAxes))
    ax.locator_params(axis="y",nbins=2)


def back_to_front(parent):
    """What there is to draw of a figure or of axes, their ground first."""
    children = [child for child in parent.get_children() if child is not parent.patch]
    return [parent.patch, *sorted(children, key=lambda child: child.get_zorder())]


def draw_in_parts(figure, renderer):
    """The same picture as figure.draw(renderer). A generator: each of its parts takes a few ms."""
    if figure.axes and figure.get_layout_engine():
        # The layout has to know the size of every text. Measured one by one before, they do not hold it up.
        for ax in figure.axes:
            for words in (*ax.get_xticklabels(), *ax.get_yticklabels(), *ax.texts):
                words.get_window_extent(renderer)
                yield
        figure.get_layout_engine().execute(figure)
        yield
    for artist in back_to_front(figure):
        if not isinstance(artist, Axes):
            artist.draw(renderer)
            yield
            continue
        artist.get_xlim()  # finds the limits if the data still has to set them
        locator = artist.get_axes_locator()
        artist.apply_aspect(locator(artist, renderer) if locator else None)
        for part in back_to_front(artist):
            if isinstance(part, Axis):
                part.get_tightbbox(renderer)  # places its ticks and labels
                yield
                low, high = sorted(part.get_view_interval())
                near = 1e-10 * (high - low)
                for tick in part.get_major_ticks():
                    if low - near <= tick.get_loc() <= high + near:
                        tick.draw(renderer)
                        yield
                part.label.draw(renderer)
                part.offsetText.draw(renderer)
            else:
                part.draw(renderer)
            yield


class Canvas(FigureCanvasQTAgg):
    """Builds and draws its chart in small helpings.

    In one go that takes 50 to 250 ms, and as long the window and the reader of the live data would stand still.
    Until the new picture is complete the old one stays. While the chart is hidden nothing is done.
    """
    def __init__(self, figure):
        self.picture = None
        self.building = iter(())  # what is left to do on the chart itself
        self.changes = {}         # {kind: what to change on it before it is drawn the next time}
        self.work = None          # the picture under way, None when there is nothing to do
        self.drawing = False      # whether a part of it is drawn already
        super().__init__(figure)
        self.timer = QTimer(self, singleShot=True, interval=0)
        self.timer.timeout.connect(self.go_on)

    def build(self, parts):
        """Build another chart. parts is a generator, between two of its parts the window gets its turn."""
        self.building = iter(parts)
        self.changes = {}
        self.work = None
        if not self.isVisible():
            self.picture = None  # that of the chart before
        self.draw_idle()

    def message(self, line, more=""):
        theme.message(self.figure, line, more)
        self.build(())

    def change(self, kind, what):
        """Call what() before the next picture. Those of the same kind come faster than pictures, only the last counts."""
        self.changes[kind] = what
        if self.work is None:
            self.draw_idle()

    def settle(self):
        changes, self.changes = self.changes, {}
        for what in changes.values():
            what()

    def draw_idle(self):
        """The chart is not as it was drawn any more."""
        if self.work is None or self.drawing:
            self.work, self.drawing = self.parts(), False
        self.wake()

    def draw(self):
        """All of it at once."""
        self.work = None
        self.draw_idle()
        self.go_on(inf)

    def wake(self):
        if self.isVisible() and not self.size().isEmpty():
            self.timer.start()

    def showEvent(self, event):
        super().showEvent(event)
        if self.work:
            self.wake()

    def parts(self):
        for _ in self.building:  # not yield from: when the picture begins anew, the chart is built on from here
            yield
        self.settle()
        yield
        self.drawing = True
        renderer = self.get_renderer()
        renderer.clear()
        yield from draw_in_parts(self.figure, renderer)
        height, width, _ = renderer.buffer_rgba().shape
        self.picture = QImage(renderer.buffer_rgba(), width, height, QImage.Format_RGBA8888).convertToFormat(
            QImage.Format_RGB32)
        self.picture.setDevicePixelRatio(self.device_pixel_ratio)
        self.update()

    def go_on(self, seconds=HELPING):
        end, more = perf_counter() + seconds, False
        try:
            with in_front():
                for _ in self.work:
                    if perf_counter() > end:
                        more = True
                        break
        finally:  # a chart that fails does not keep the next one from being drawn
            if more:
                self.wake()
            else:
                self.work = None
                self.timer.stop()
                if self.changes:
                    self.draw_idle()

    def print_figure(self, *args, **kwargs):
        super().print_figure(*args, **kwargs)
        self.draw_idle()  # it was drawn over what is under way

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(theme.PANEL))
            if self.picture and self.picture.deviceIndependentSize().toSize() == self.size():
                painter.drawImage(0, 0, self.picture)
            elif self.picture:  # until there is one in the new size
                painter.drawImage(self.rect(), self.picture)
            self._draw_rect_callback(painter)  # the frame of the zoom button


class Toolbar(NavigationToolbar2QT):
    """matplotlib's own buttons, but only those a driver needs and in the look of the app."""
    toolitems = [("Home","Ganzen Bereich zeigen","home","home"),
                 ("Pan","Verschieben: links ziehen, rechts zoomen","move","pan"),
                 ("Zoom","Bereich aufziehen und vergrößern","zoom_to_rect","zoom"),
                 ("Save","Als Bild speichern","filesave","save_figure")]
    ICONS = {"home":"home","pan":"move","zoom":"zoom","save_figure":"save"}

    def __init__(self,canvas,parent=None):
        super().__init__(canvas,parent,coordinates=False)
        self.setIconSize(QSize(18,18))
        self.setMovable(False)
        for name,action in self._actions.items():
            if name in self.ICONS:
                action.setIcon(icon(self.ICONS[name]))

    def drag_pan(self,event):
        move = super().drag_pan
        if isinstance(self.canvas,Canvas):
            self.canvas.change("pan",lambda: move(event))
        else:
            move(event)

    def release_pan(self,event):
        if isinstance(self.canvas,Canvas):
            self.canvas.settle()  # the last of the moves
        super().release_pan(event)
