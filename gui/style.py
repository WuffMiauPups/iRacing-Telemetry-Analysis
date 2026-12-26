"""The window's look: fonts, icons, controls and the navigation. The colours are in telemetry/theme.py."""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QByteArray
from PySide6.QtGui import QColor, QFont, QIcon, QKeySequence, QPainter, QPalette, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QToolButton,
                               QVBoxLayout, QWidget)

from telemetry import theme
from telemetry.theme import FIGURES, FONT, GAIN, INK, MUTED, YOU, clock

SELECTED, HOVER = "#30343a", "#24272b"  # rows of a list
ASSETS = (Path(__file__).parent/"assets").as_posix()
PATHS = {
    "live": "M3 12h4l3-8 4 16 3-8h4",
    "strategy": "M5 21V4M5 4.5h13.5L15 9l3.5 4.5H5",
    "analyze": "M4 4v16h16M8 15l3.5-5 3.5 3 5-7.5",
    "compare": "M3 17c5 0 5-10 9-10s4 5 9 5M3 10c5 0 5 7 9 7s4-10 9-10",
    "levels": "M4 20v-6h5v6M9 20V5h6v15M15 20v-9h5v9M3 20h18",
    "data": "M3 6h6l2 2.5h10V19H3z",
    "expand": "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
    "refresh": "M20 5v5h-5M19.5 10a8 8 0 1 0 .5 5",
    "folder": "M3 6h6l2 2.5h10V19H3z",
    "export": "M12 4v11m-4.5-4.5L12 15l4.5-4.5M4 17v3h16v-3",
    "search": "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0M15.5 15.5 20 20",
    "back": "M15 5l-7 7 7 7",
    "next": "M9 5l7 7-7 7",
    "move": "M12 3v18M3 12h18M9.5 5.5 12 3l2.5 2.5M9.5 18.5 12 21l2.5-2.5M5.5 9.5 3 12l2.5 2.5M18.5 9.5 21 12l-2.5 2.5",
    "fold": "M5 15l7-7 7 7",
    "unfold": "M5 9l7 7 7-7",
    "home": "M4 11.5 12 5l8 6.5M6.5 10v9.5h11V10",
    "zoom": "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0M15.5 15.5 20 20M10.5 8v5M8 10.5h5",
    "save": "M12 4v11m-4.5-4.5L12 15l4.5-4.5M4 17v3h16v-3",
}
PAGES = {"Live": "live", "Strategie": "strategy", "Analyse": "analyze", "Vergleich": "compare",
         "Splitzeiten": "levels", "Aufzeichnungen": "data"}


def dec(value, spec):
    """A number for the screen with the decimal comma; only the display, never a stored value."""
    return format(value, spec).replace(".", ",")


@lru_cache(None)
def icon(key, color=MUTED):
    body = (f'<path fill="{YOU}" d="M1.5 19 9 5h5.5L7 19zM10 19l7.5-14H23l-7.5 14z"/>' if key == "logo" else
            f'<path fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
            f'd="{PATHS[key]}"/>')
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    pix = QPixmap(96, 96)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return QIcon(pix)


def picture(btn, key, color=MUTED):
    """Put an icon on a button, with some room before its words."""
    btn.setIcon(icon(key, color))
    btn.setIconSize(QSize(17, 17))
    btn.setText(" "+btn.text())
    return btn


def text(value, role):
    w = QLabel(value)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(role)
    return w


def reading(title, size=22):
    """A caption with its value below. Returns both, the value to be filled in; see also scale()."""
    box = QVBoxLayout()
    box.setSpacing(1)
    box.addWidget(text(title, "kicker"))
    value = sized(text("—", "figure"), size)
    box.addWidget(value)
    return box, value


def sized(label, size):
    """Give a label a size in pixels that grows with the page."""
    label.setProperty("px", size)
    label.setStyleSheet(f"font-size:{size}px")
    return label


def scale(page, factor):
    """Make the writing on a page larger or smaller, for a page read from far away."""
    page.setStyleSheet("".join(f"{part} {{font-size:{round(size*factor)}px}}" for part, size in (
        ("QLabel#kicker", 12), ("QLabel#muted", 12), ("QLabel#summary", 13), ("QComboBox,QDoubleSpinBox", 13))))
    for label in page.findChildren(QLabel):
        size = label.property("px")
        if size:
            label.setStyleSheet(f"font-size:{round(size*factor)}px")


def font(size, weight=QFont.DemiBold, family=FIGURES):
    """For what is painted by hand. All digits are equally wide, so times stand in line."""
    f = QFont(family)
    f.setPixelSize(size)
    f.setWeight(weight)
    f.setFeature(QFont.Tag("tnum"), 1)
    return f


def restyle(widget, name, value):
    """Set a property the style sheet looks at."""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def apply_theme():
    app = QApplication.instance()
    if app.property("telemetryTheme"):
        return
    app.setProperty("telemetryTheme", True)
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in (("Window", theme.BG), ("WindowText", theme.TEXT), ("Base", theme.PANEL),
                        ("AlternateBase", theme.PANEL), ("Text", theme.TEXT), ("Button", theme.RAISED),
                        ("ButtonText", theme.TEXT), ("Highlight", SELECTED), ("HighlightedText", INK),
                        ("PlaceholderText", "#7f868e"), ("ToolTipBase", theme.RAISED), ("ToolTipText", INK)):
        palette.setColor(getattr(QPalette, role), QColor(color))
    app.setPalette(palette)
    app.setFont(font(13, QFont.Normal, FONT))
    app.setStyleSheet(QSS)


class Shell(QWidget):
    """The navigation on the left, the open page beside it."""
    def __init__(self, window, tabs, offline):
        super().__init__()
        self.window_ref = window
        self.tabs = tabs
        window.setWindowIcon(icon("logo"))
        self.tabs.tabBar().hide()
        self.tabs.setObjectName("rootTabs")
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        rail = QFrame(objectName="rail")
        rail.setFixedWidth(112)
        column = QVBoxLayout(rail)
        column.setContentsMargins(8, 18, 8, 12)
        column.setSpacing(4)
        mark = QLabel()
        mark.setPixmap(icon("logo").pixmap(38, 38))
        mark.setAlignment(Qt.AlignCenter)
        column.addWidget(mark)
        column.addSpacing(18)
        self.nav = []
        for i in range(tabs.count()):
            name = tabs.tabText(i)
            btn = QToolButton(objectName="nav")
            btn.setText(name)
            btn.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            btn.setIconSize(QSize(24, 24))
            btn.setFixedSize(96, 62)
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setShortcut(f"Ctrl+{i+1}")
            btn.setToolTip(f"{name}, Strg+{i+1}")
            btn.clicked.connect(lambda _, k=i: tabs.setCurrentIndex(k))
            column.addWidget(btn)
            self.nav.append((btn, PAGES[name]))
        column.addStretch()
        self.status = text("●   Ohne iRacing" if offline else "●   Warte auf iRacing", "connection")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignCenter)
        column.addWidget(self.status)
        full = QToolButton(objectName="quiet")
        full.setIcon(icon("expand"))
        full.setIconSize(QSize(18, 18))
        full.setToolTip("Vollbild, F11")
        full.clicked.connect(self.toggle)
        column.addWidget(full, 0, Qt.AlignCenter)
        self.full_key = QShortcut(QKeySequence("F11"), self, activated=self.toggle)
        self.exit_key = QShortcut(QKeySequence("Esc"), self, activated=self.leave)
        root.addWidget(rail)
        root.addWidget(tabs, 1)
        tabs.currentChanged.connect(self.sync)
        self.sync()

    def sync(self):
        for i, (btn, key) in enumerate(self.nav):
            active = self.tabs.currentIndex() == i
            btn.setChecked(active)
            btn.setIcon(icon(key, YOU if active else MUTED))

    def leave(self):
        if self.window_ref.isFullScreen():
            self.toggle()

    def toggle(self):
        w = self.window_ref
        if w.isFullScreen():
            w.showMaximized() if getattr(self, "was_max", False) else w.showNormal()
        else:
            self.was_max = w.isMaximized()
            w.showFullScreen()

    def update_status(self, snapshot):
        value = ("Auf Strecke" if snapshot.get("on_track") else "Verbunden") if snapshot.get("connected") else "Warte auf iRacing"
        lost = snapshot.get("lost_ticks")
        if snapshot.get("connected") and lost:
            value += f" · {lost} Tick{'' if lost == 1 else 's'} verloren"
        if self.status.text() != "●   "+value:
            self.status.setText("●   "+value)
            self.status.setStyleSheet("color:" + (GAIN if snapshot.get("connected") else MUTED))


QSS = """
QWidget {font-family:'%(FONT)s'; font-size:13px; color:%(TEXT)s}
QMainWindow,QDialog {background:%(BG)s}
QFrame#rail {background:%(RAIL)s}
QToolButton#nav {border:0; border-radius:10px; color:%(MUTED)s; font-size:12px; font-weight:600; padding:7px 0 5px}
QToolButton#nav:hover {background:#1a1c1f; color:%(TEXT)s}
QToolButton#nav:checked {background:%(PANEL)s; color:%(INK)s}
QToolButton#quiet {border:0; border-radius:8px; padding:8px}
QToolButton#quiet:hover {background:%(PANEL)s}

QLabel#title {font-family:'%(FIGURES)s'; font-size:26px; font-weight:600; color:%(INK)s}
QLabel#heading {font-family:'%(FIGURES)s'; font-size:18px; font-weight:600; color:%(INK)s}
QLabel#kicker {color:%(MUTED)s; font-size:12px; font-weight:600}
QLabel#muted {color:%(MUTED)s; font-size:12px}
QLabel#connection {color:%(MUTED)s; font-size:12px}
QLabel#figure {font-family:'%(FIGURES)s'; font-size:22px; font-weight:600; color:%(INK)s}
QLabel#summary {color:%(TEXT)s; font-size:13px}
QLabel#warning {color:%(WARN)s; font-size:12px}
QLabel#figure[level="good"],QLabel#summary[level="good"] {color:%(GAIN)s}
QLabel#figure[level="warn"],QLabel#summary[level="warn"] {color:%(WARN)s}
QLabel#figure[level="bad"],QLabel#summary[level="bad"] {color:%(LOSS)s}
QLabel#figure[level="best"],QLabel#summary[level="best"] {color:%(BEST)s}
QFrame#card,QFrame#picker {background:%(PANEL)s; border:0; border-radius:12px}

QPushButton {background:%(RAISED)s; border:1px solid %(RAISED)s; border-radius:8px; padding:7px 14px; min-height:18px; font-weight:600; color:%(TEXT)s}
QPushButton:hover {background:#33373c; border-color:#33373c; color:%(INK)s}
QPushButton:pressed {background:#3d4248}
QPushButton:focus {border-color:#5d646c}
QPushButton:checked {background:#3d4248; color:%(INK)s}
QPushButton:disabled {background:#1f2124; border-color:#1f2124; color:#6d747b}
QPushButton#primary {background:%(YOU)s; border-color:%(YOU)s; color:%(ON_YOU)s}
QPushButton#primary:hover {background:#ff9150; border-color:#ff9150}
QPushButton#primary:disabled {background:#1f2124; border-color:#1f2124; color:#6d747b}
QLabel:disabled {color:#6d747b}

QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QPlainTextEdit {background:%(FIELD)s; border:1px solid %(LINE)s; border-radius:8px; padding:6px 10px; min-height:18px; selection-background-color:#4a4f56}
QLineEdit:hover,QComboBox:hover,QSpinBox:hover,QDoubleSpinBox:hover {border-color:#4a5057}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus,QDoubleSpinBox:focus,QPlainTextEdit:focus {border-color:%(YOU)s}
QComboBox {padding-right:2px}
QComboBox::drop-down {border:0; width:26px}
QComboBox::down-arrow {image:url("%(ASSETS)s/down.svg"); width:12px; height:12px}
QComboBox QAbstractItemView {background:#212427; border:1px solid #3b4046; border-radius:0; padding:4px; outline:none; selection-background-color:#3a3f45; selection-color:%(INK)s}
QComboBox QAbstractItemView::item {min-height:28px; padding:0 8px}
QSpinBox::up-button,QSpinBox::down-button,QDoubleSpinBox::up-button,QDoubleSpinBox::down-button {border:0; background:transparent; width:20px}
QSpinBox::up-arrow,QDoubleSpinBox::up-arrow {image:url("%(ASSETS)s/up.svg"); width:10px; height:10px}
QSpinBox::down-arrow,QDoubleSpinBox::down-arrow {image:url("%(ASSETS)s/down.svg"); width:10px; height:10px}
QCheckBox {spacing:8px}
QCheckBox:disabled {color:#6d747b}
QCheckBox::indicator {width:34px; height:20px; image:url("%(ASSETS)s/off.svg")}
QCheckBox::indicator:checked {image:url("%(ASSETS)s/on.svg")}
QListView::indicator,QTreeView::indicator {width:17px; height:17px; image:url("%(ASSETS)s/box.svg")}
QListView::indicator:checked,QTreeView::indicator:checked {image:url("%(ASSETS)s/check.svg")}

QTabWidget::pane {border:0; background:transparent}
QTabWidget#rootTabs::pane {background:%(BG)s}
QTabBar {qproperty-drawBase:0; background:transparent}
QTabBar::tab {color:%(MUTED)s; background:transparent; border-radius:8px; padding:8px 11px; margin-right:2px; font-weight:600}
QTabBar::tab:hover {color:%(INK)s}
QTabBar::tab:selected {background:%(RAISED)s; color:%(INK)s}
QTabBar QToolButton {background:%(RAISED)s; border:0; border-radius:6px}

QTableView,QTreeView,QListView {background:%(PANEL)s; alternate-background-color:%(PANEL)s; border:0; border-radius:12px; padding:6px; gridline-color:%(LINE)s; selection-background-color:%(SELECTED)s; selection-color:%(INK)s; outline:none}
QTreeView::item,QListView::item {min-height:30px}
QTreeView::item:hover,QListView::item:hover {background:%(HOVER)s}
QTableView::item:selected,QTreeView::item:selected,QListView::item:selected {background:%(SELECTED)s; color:%(INK)s}
QTreeView::branch {background:transparent}
QTreeView::branch:has-children:closed {image:url("%(ASSETS)s/right.svg")}
QTreeView::branch:has-children:open {image:url("%(ASSETS)s/down.svg")}
QHeaderView {background:%(PANEL)s}
QHeaderView::section {color:%(MUTED)s; background:%(PANEL)s; border:0; border-bottom:1px solid %(LINE)s; padding:7px 6px; font-weight:600; font-size:12px}
QTableCornerButton::section {background:%(PANEL)s; border:0}

QSplitter::handle {background:transparent}
QSplitter::handle:horizontal {width:14px}
QSplitter::handle:vertical {height:14px}
QScrollArea {background:transparent; border:0}
QScrollBar {background:transparent; border:0}
QScrollBar:vertical {width:10px; margin:2px}
QScrollBar:horizontal {height:10px; margin:2px}
QScrollBar::handle {background:#3d4248; border-radius:3px}
QScrollBar::handle:vertical {min-height:32px}
QScrollBar::handle:horizontal {min-width:32px}
QScrollBar::handle:hover {background:#59606a}
QScrollBar::add-line,QScrollBar::sub-line {width:0; height:0}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent}
QProgressBar {background:%(LINE)s; border:0; border-radius:4px}
QProgressBar::chunk {background:%(YOU)s; border-radius:4px}
QSlider::groove:horizontal {height:4px; border-radius:2px; background:%(LINE)s}
QSlider::sub-page:horizontal {height:4px; border-radius:2px; background:%(YOU)s}
QSlider::handle:horizontal {width:16px; height:16px; margin:-6px 0; image:url("%(ASSETS)s/handle.svg")}
QToolBar {background:transparent; border:0; spacing:2px}
QToolButton {background:transparent; border:0; border-radius:6px; padding:5px}
QToolButton:hover {background:%(RAISED)s}
QToolButton:checked {background:#3d4248}
QToolTip {color:%(INK)s; background:#2b2e33; border:1px solid #454b52; padding:6px 8px}
""" % dict(vars(theme), ASSETS=ASSETS, SELECTED=SELECTED, HOVER=HOVER)
