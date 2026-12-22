"""Shared visual system for the desktop cockpit."""
from PySide6.QtCore import Qt, QSize, QByteArray
from PySide6.QtGui import QIcon, QPainter, QPixmap, QColor, QPalette, QShortcut, QKeySequence
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

LIME = "#c0f55b"
MUTED = "#9cabbc"
PATHS = {
    "live": "M2 12h5l3-9 4 18 3-9h5",
    "analyze": "M3 3v18h18M6 15l4-6 4 3 6-8",
    "compare": "M4 3h6v18H4zM14 3h6v18h-6z",
    "data": "M3 4h18v6H3zM3 14h18v6H3zM6 7h1M6 17h1",
    "expand": "M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6",
    "refresh": "M20 5v6h-6M20 11a8 8 0 1 0-1 5",
    "folder": "M3 5h7l2 3h9v12H3z",
    "export": "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0m-2 5 6 6",
    "sliders": "M3 6h4m4 0h10M3 18h10m4 0h4M7 3h4v6H7zM13 15h4v6h-4z",
    "levels": "M4 4h6M4 9.3h9M4 14.6h12M4 20h16",
}


def dec(value, spec):
    """A number for the screen with the decimal comma; only the display, never a stored value."""
    return format(value, spec).replace(".", ",")


def icon(key, color=MUTED):
    body = ('<path fill="'+LIME+'" d="M1 19 9 5h5L6 19zM9 19l8-14h6l-8 14z"/>'
            if key=="logo" else
            f'<path fill="none" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" d="{PATHS[key]}"/>')
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    pix = QPixmap(64,64)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    return QIcon(pix)


def text(value, role):
    w = QLabel(value)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(role)
    return w


def apply_theme():
    app = QApplication.instance()
    if app.property("telemetryTheme"):
        return
    app.setProperty("telemetryTheme",True)
    app.setStyle("Fusion")
    palette = QPalette()
    for role, color in (("Window","#0d1117"),("WindowText","#eff3f8"),("Base","#141a22"),
                        ("AlternateBase","#171e27"),("Text","#e5ebf3"),("Button","#202832"),
                        ("ButtonText","#e5ebf3"),("Highlight","#354739"),("HighlightedText","#f1ffdb"),
                        ("PlaceholderText","#8f9eae"),("ToolTipBase","#202832"),("ToolTipText","#eef3fa")):
        palette.setColor(getattr(QPalette,role),QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(QSS)


class Shell(QWidget):
    def __init__(self, window, tabs, offline):
        super().__init__()
        self.window_ref = window
        self.tabs = tabs
        window.setWindowIcon(icon("logo"))
        self.tabs.tabBar().hide()
        self.tabs.setObjectName("rootTabs")
        root = QVBoxLayout(self)
        root.setContentsMargins(0,0,0,0)
        root.setSpacing(0)
        bar = QFrame(objectName="top")
        header = QHBoxLayout(bar)
        header.setContentsMargins(20,0,16,0)
        header.setSpacing(5)
        mark = QLabel()
        mark.setPixmap(icon("logo").pixmap(34,34))
        header.addWidget(mark)
        header.addWidget(text("TELEMETRY","wordmark"))
        header.addSpacing(28)
        self.nav = []
        for i in range(tabs.count()):
            name = tabs.tabText(i)
            btn = QPushButton({"Analyze":"Analyse","Compare":"Vergleich"}.get(name,name),objectName="nav")
            key = {"Analyze":"analyze","Compare":"compare","Live":"live","Data Center":"data","Strategie":"sliders","Splitzeiten":"levels"}[name]
            btn.setIconSize(QSize(18,18))
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setShortcut(f"Ctrl+{i+1}")
            btn.setToolTip(f"{btn.text()}  ·  Strg+{i+1}")
            btn.clicked.connect(lambda _,k=i: tabs.setCurrentIndex(k))
            header.addWidget(btn)
            self.nav.append((btn,key))
        header.addStretch()
        self.status = text("●   Offline" if offline else "●   Warte auf iRacing","connection")
        header.addWidget(self.status)
        header.addSpacing(10)
        full = QPushButton(icon("expand"),"F11")
        full.setToolTip("Vollbild umschalten")
        full.clicked.connect(self.toggle)
        header.addWidget(full)
        self.full_key = QShortcut(QKeySequence("F11"),self,activated=self.toggle)
        self.exit_key = QShortcut(QKeySequence("Esc"),self,activated=self.leave)
        root.addWidget(bar)
        root.addWidget(tabs,1)
        tabs.currentChanged.connect(self.sync)
        self.sync()

    def sync(self):
        for i,(btn,key) in enumerate(self.nav):
            active = self.tabs.currentIndex()==i
            btn.setChecked(active)
            btn.setIcon(icon(key,LIME if active else MUTED))

    def leave(self):
        if self.window_ref.isFullScreen():
            self.toggle()

    def toggle(self):
        w = self.window_ref
        if w.isFullScreen():
            w.showMaximized() if getattr(self,"was_max",False) else w.showNormal()
        else:
            self.was_max = w.isMaximized()
            w.showFullScreen()

    def update_status(self,snapshot):
        value = ("Auf Strecke" if snapshot.get("on_track") else "Verbunden") if snapshot.get("connected") else "Warte auf iRacing"
        lost = snapshot.get("lost_ticks")
        if snapshot.get("connected") and lost:
            value += f" · {lost} Tick{'' if lost == 1 else 's'} verloren"
        if self.status.text() != "●   "+value:
            self.status.setText("●   "+value)
            self.status.setStyleSheet("color:"+ (LIME if snapshot.get("connected") else MUTED))


QSS = """
QWidget {font-family:'Segoe UI'; font-size:13px; color:#e4eaf2}
QMainWindow,QDialog {background:#0d1117}
QFrame#top {background:#12171f;border-bottom:1px solid #2a323e;min-height:60px;max-height:60px}
QLabel#wordmark {font-size:17px;font-weight:800;letter-spacing:1.6px}
QLabel#connection,QLabel#muted {color:#a1afc0;font-size:12px}
QLabel#kicker {color:#a5b3c5;font-size:11px;font-weight:700;letter-spacing:1.4px}
QLabel#title {font-size:21px;font-weight:650;color:#f3f6fa}
QLabel#summary {background:#19232a;border-left:3px solid #c0f55b;color:#e3edf6;padding:10px;font-size:13px}
QFrame#card,QFrame#picker {background:#151b23;border:1px solid #28313c;border-radius:9px}
QPushButton,QLineEdit,QComboBox,QSpinBox {border:1px solid #343f4e;background:#1c242f;border-radius:6px;padding:6px 10px;min-height:18px}
QLineEdit,QSpinBox,QComboBox {background:#131a23}
QPushButton:hover,QToolButton:hover {background:#2b3846}
QPushButton:pressed {background:#39495b}
QPushButton:focus,QLineEdit:focus,QSpinBox:focus,QComboBox:focus {border-color:#9fcb54}
QPushButton:disabled,QLabel:disabled {color:#7d8b9b}
QPushButton#primary {background:#c0f55b;color:#151c0e;font-weight:650;border-color:#c0f55b}
QPushButton#primary:hover {background:#d3fc8b}
QPushButton#primary:disabled {background:#242d37;color:#94a1b0;border-color:#303945}
QPushButton#nav {font-weight:600;font-size:14px;color:#a8b5c5;background:transparent;border:0;border-bottom:3px solid transparent;border-radius:0;padding:0 15px;min-height:56px}
QPushButton#nav:checked {color:#f5f8ee;border-bottom-color:#c0f55b;background:#1a2226}
QPushButton#nav:hover {background:#212935}
QTabWidget::pane {border:0;background:#10161e}
QTabWidget#rootTabs::pane {border:0;background:#0d1117}
QTabBar::tab {color:#aebccd;padding:9px 11px;background:#111720;border-bottom:2px solid #29313e;font-weight:600}
QTabBar::tab:selected {color:#c0f55b;border-bottom-color:#c0f55b}
QTabBar::tab:hover {background:#202a35}
QHeaderView::section {color:#aab8ca;background:#1a222d;border:0;border-bottom:1px solid #303a47;padding:7px 5px;font-weight:600;font-size:12px}
QTableView,QTreeView,QListWidget,QPlainTextEdit {background:#141a22;alternate-background-color:#171e27;border:1px solid #283342;border-radius:6px;gridline-color:#26303c;selection-background-color:#304333;selection-color:#f1ffdb;outline:none}
QTreeView::item,QListView::item {min-height:27px}
QTableView::item:hover,QTreeView::item:hover,QListView::item:hover {background:#232e39}
QTableView::item:selected,QTreeView::item:selected,QListView::item:selected {background:#304333;color:#e7ffba}
QSplitter::handle {background:#242d39}
QSplitter::handle:horizontal {width:2px}
QScrollBar {background:#10161e;border:0}
QScrollBar:vertical {width:11px}
QScrollBar:horizontal {height:11px}
QScrollBar::handle {background:#425064;min-height:26px;min-width:26px;border-radius:4px}
QScrollBar::handle:hover {background:#637993}
QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0}
QScrollBar::add-page,QScrollBar::sub-page {background:transparent}
QToolBar {background:#19212b;border:0;spacing:4px}
QToolButton {background:transparent;border:0;padding:4px}
QToolButton:checked {background:#374652}
QToolTip {color:#f2f6ff;background:#293544;border:1px solid #526375;padding:5px}
"""
