"""The car's own readings below the map: engine speed, oil, water and voltage.

They stay quiet as long as all is well. The limits are the same for every car:
  Drehzahl:  yellow above 85 % of the redline, red above 95 %
  Öl:        yellow above 110 °C, red above 130 °C
  Wasser:    yellow above 95 °C, red above 110 °C
  Spannung:  yellow below 12,5 V, red below 12,0 V
"""
from PySide6.QtCore import Slot
from PySide6.QtWidgets import QFrame, QHBoxLayout

from gui.style import dec, reading, restyle


def _rpm_level(rpm, redline):
    if rpm is None:
        return 'none'
    if redline and redline > 0:
        frac = rpm / redline
        if frac > 0.95:
            return 'bad'
        if frac > 0.85:
            return 'warn'
        return 'ok'
    # No redline info: treat >8000 as warn, >10000 as bad
    if rpm > 10000:
        return 'bad'
    if rpm > 8000:
        return 'warn'
    return 'ok'


def _temp_level(v, warn_above, bad_above):
    if v is None:
        return 'none'
    if v > bad_above:
        return 'bad'
    if v > warn_above:
        return 'warn'
    return 'ok'


def _voltage_level(v):
    if v is None:
        return 'none'
    if v < 12.0:
        return 'bad'
    if v < 12.5:
        return 'warn'
    return 'ok'


class CarStatusPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 10, 18, 12)
        self._value_labels = {}
        for key, title in (('rpm', 'Drehzahl'), ('oil', 'Öl in °C'), ('water', 'Wasser in °C'),
                           ('voltage', 'Spannung in V')):
            box, self._value_labels[key] = reading(title, 24)
            row.addLayout(box, 1)

    @Slot(dict)
    def update_snapshot(self, snapshot):
        cs = snapshot.get('car_status') or {}
        rpm, oil, water, volt = (cs.get(k) for k in ('rpm', 'oil_temp', 'water_temp', 'voltage'))
        for key, value, spec, level in (('rpm', rpm, '.0f', _rpm_level(rpm, cs.get('rpm_redline'))),
                                        ('oil', oil, '.0f', _temp_level(oil, 110, 130)),
                                        ('water', water, '.0f', _temp_level(water, 95, 110)),
                                        ('voltage', volt, '.1f', _voltage_level(volt))):
            label = self._value_labels[key]
            label.setText('—' if value is None else dec(value, spec))
            restyle(label, 'level', level)
