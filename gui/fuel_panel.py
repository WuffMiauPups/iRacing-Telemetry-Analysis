"""FuelPanel — the fuel plan of the race strategy on the Live tab.

It shows what the worker puts into the snapshot as 'fuel_plan' and holds the
two settings the plan needs: the reserve and whether refuelling is allowed.
"""

from PySide6.QtCore import QLocale, QSettings, Signal
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel

from gui.style import dec

QSS = """
QFrame#FuelPanel {border:1px solid #2b3541;background:#151b23;border-radius:8px}
QLabel[role="caption"] {color:#a7b6c8;font-size:12px;font-weight:bold;letter-spacing:1.5px}
QLabel[role="value"] {color:#ffffff;font-size:20px;font-weight:bold;font-family:Consolas,monospace}
QLabel[role="value"][level="ok"] {color:#c0f55b}
QLabel[role="value"][level="warn"] {color:#f5d06a}
QLabel[role="value"][level="bad"] {color:#ff6b6b}
QLabel[role="value"][level="none"] {color:#8190a3}
QLabel[role="note"] {color:#a7b6c8;font-size:13px}
"""
LEVELS = {'reicht': 'ok', 'Reserve': 'warn', 'fehlt': 'bad', 'leer': 'bad'}
REFUEL = (('ungeklärt', None), ('erlaubt', True), ('verboten', False))
STORED = {None: '', True: 'yes', False: 'no'}
CAPTIONS = (('lap', 'STAND'), ('range', 'REICHWEITE'), ('rest', 'REST IM ZIEL'),
            ('extra', '+1 RUNDE'), ('stop', 'STOPP'))
NOTHING = '—'
LEADER = 'eine Runde mehr durch den Führenden eingerechnet'
UNTIMED = 'Boxenzeit nicht eingerechnet'
TIMED = 'Boxenzeit {} s eingerechnet, {}'
TYRES = {True: 'mit vier neuen Reifen', False: 'ohne Reifenwechsel', None: 'Zeit für die Reifen fehlt'}


def texts(advice):
    """The words and colours for one fuel plan of the strategy; None shows nothing."""
    out = {key: (NOTHING, 'none') for key, _ in CAPTIONS}
    out['note'] = 'Strategie nicht verfügbar' if advice is None else advice['note'] or ''
    if advice is None or advice['lap'] is None:
        return out
    out['lap'] = (f"Runde {advice['lap']} · {dec(advice['fuel'], '.1f')} l", 'none')
    first, extra = advice['plan'], advice['extra']
    if first is None:
        return out
    out['note'] = first['note'] or ''
    if first['state'] is None:
        return out
    if first['range'] is not None:
        out['range'] = (f"{dec(first['range'], '.1f')} R", 'none')
        out['rest'] = (f"{dec(first['rest'], '.1f')} l · {first['state']}", LEVELS[first['state']])
        out['extra'] = (f"{dec(extra['rest'], '.1f')} l · {extra['state']}", LEVELS[extra['state']])
    else:
        out['rest'] = (first['state'], LEVELS[first['state']])
    if advice['rule']:  # no word on stops, not even 'none', where filling up is not known to be allowed
        out['note'] = out['note'] or advice['rule']
    elif first['stops'] == 0:
        out['stop'] = ('keiner', 'ok')
    elif first['stops']:
        laps = (f"Runde {advice['stop_from']}" if advice['stop_from'] == advice['stop_to']
                else f"Runde {advice['stop_from']}–{advice['stop_to']}")
        out['stop'] = (f"{first['stops']} · {laps} · +{dec(first['add'], '.1f')} l", 'warn')
    if extra['state'] in ('Reserve', 'fehlt'):  # a stop may be needed: is its time in the laps to go?
        timed = UNTIMED if advice['stop_time'] is None else TIMED.format(
            dec(advice['stop_time'], '.0f'), TYRES[advice['tyres']])
        out['note'] = ' · '.join(filter(None, (out['note'], timed)))
    if advice['leader']:
        out['note'] = ' · '.join(filter(None, (out['note'], LEADER)))
    return out


class ReserveBox(QDoubleSpinBox):
    """Shows a decimal comma whatever the system language; a typed point counts as the comma."""

    def __init__(self):
        super().__init__()
        self.setLocale(QLocale(QLocale.German))

    def validate(self, text, pos):
        return super().validate(text.replace('.', ','), pos)


class FuelPanel(QFrame):
    changed = Signal(float, object)  # reserve in litres; refuelling allowed, None if not known

    def __init__(self, parent=None, store=None):
        super().__init__(parent)
        self.setObjectName("FuelPanel")
        self.setStyleSheet(QSS)
        self.store = store or QSettings("TelemetryLab", "Engineer")

        # Two columns, the stop across both: five values in one row need more width
        # than the left column of the Live tab has.
        grid = QGridLayout(self)
        grid.setContentsMargins(16, 10, 16, 12)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(2)
        self.values = {}
        for place, (key, caption) in enumerate(CAPTIONS):
            row, column = 2 * (place // 2), place % 2
            span = 2 if key == 'stop' else 1
            head = QLabel(caption)
            head.setProperty('role', 'caption')
            value = QLabel(NOTHING)
            value.setProperty('role', 'value')
            value.setProperty('level', 'none')
            grid.addWidget(head, row, column, 1, span)
            grid.addWidget(value, row + 1, column, 1, span)
            self.values[key] = value
        grid.setColumnStretch(1, 1)

        self.note = QLabel('')
        self.note.setProperty('role', 'note')
        self.note.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(self.note, 1)
        self.reserve = ReserveBox()
        self.reserve.setRange(0, 99)
        self.reserve.setSingleStep(.5)
        self.reserve.setDecimals(1)
        self.reserve.setSuffix(' l')
        self.refuel = QComboBox()
        for label, _ in REFUEL:
            self.refuel.addItem(label)
        for caption, field in (('Reserve', self.reserve), ('Betankung', self.refuel)):
            head = QLabel(caption)
            head.setProperty('role', 'note')
            row.addSpacing(12)
            row.addWidget(head)
            row.addWidget(field)
        grid.addLayout(row, 6, 0, 1, 2)

        try:
            self.reserve.setValue(float(self.store.value('reserve', 0.0)))
        except (TypeError, ValueError):
            pass
        stored = self.store.value('refuel', '')
        self.refuel.setCurrentIndex(next((i for i, (_, allowed) in enumerate(REFUEL)
                                          if STORED[allowed] == stored), 0))
        self.reserve.valueChanged.connect(self._changed)
        self.refuel.currentIndexChanged.connect(self._changed)

    def settings(self):
        return self.reserve.value(), REFUEL[self.refuel.currentIndex()][1]

    def bind(self, worker):
        """Hand the settings to the worker, now and on every change.

        The worker loops without an event loop, so they are set as one attribute.
        """
        worker.fuel_settings = self.settings()
        self.changed.connect(lambda reserve, refuel: setattr(worker, 'fuel_settings', (reserve, refuel)))

    def _changed(self, *_):
        reserve, refuel = self.settings()
        self.store.setValue('reserve', reserve)
        self.store.setValue('refuel', STORED[refuel])
        self.changed.emit(reserve, refuel)

    def update_snapshot(self, snapshot):
        shown = texts(snapshot.get('fuel_plan'))
        self.note.setText(shown.pop('note'))
        for key, (text, level) in shown.items():
            label = self.values[key]
            label.setText(text)
            if label.property('level') != level:
                label.setProperty('level', level)
                label.style().unpolish(label)
                label.style().polish(label)
