"""The race engineer on the strategy page: his voice, what he said last, and the record with what became of it."""
from collections import deque
import json
from pathlib import Path
import time

from PySide6.QtCore import QLocale, QObject, QSettings, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QHeaderView,
                               QPushButton, QSlider, QTableWidget, QTableWidgetItem, QVBoxLayout)

from engineer.strategy.calls import LOG
from gui import own_voice
from gui.own_voice import Player
from gui.session_view import timestamp
from gui.style import dec, text
from telemetry.theme import GAIN, INK, LOSS, MUTED, TEXT

FRESH = 5.                    # seconds after which a call comes too late to be spoken
ENGINES = 'winrt', 'sapi'     # the voices of Windows, the better ones first
BEGIN = .3                    # seconds after which a voice of Windows shows that it speaks
RECORDED = 'voices/'          # and the name of a folder: a voice of one's own, see gui/own_voice.py
TRIAL = 'Nächste Runde Box. Du kommst frei raus. 11 müssen noch stoppen.'
NOTHING = 'Noch keine Ansage in diesem Rennen'
SILENT = 'Verfügbar mit einer deutschen Stimme in Windows'
RETURN = dict(free='frei', likely='wahrscheinlich frei', open='kann eng werden', tight='eng')


def words(call):
    """What he said, or why he did not."""
    return call.get('text') or ('Sprit reicht bis ins Ziel, kein Stopp nötig' if call['kind'] == 'quiet' else '')


def rows(calls):
    """The record of a race, a line for every lap and call: the lap, what he said, the return forecast for a stop on
    that lap, what became of it, and whether the forecast was right."""
    out, returns, duels = [], {}, {}
    for call in calls:
        if call['kind'] == 'check':
            row = returns.get(call['lap'])
            if row:
                row['result'], row['right'] = came(call), call['right']
        elif call['kind'] == 'duel':
            row = duels.get(call['car'])
            if row:
                side = 'vor' if call['ahead'] else 'hinter'
                row['duel'] = f"Nach den Stopps {dec(call['seconds'], '.1f')} s {side} Auto {call['car']}"
        else:
            row = dict(lap=call['lap'], text=words(call), spoken=bool(call.get('text')), forecast='', result='', right=None, duel='')
            if 'chance' in call:
                hidden = call['hidden']
                row['forecast'] = (RETURN[call['said']] if call['said'] else
                                   'ein Auto nicht zu sehen' if hidden == 1 else f'{hidden} Autos nicht zu sehen')
                returns[call['lap']] = row
            if 'car' in call:
                duels[call['car']] = row
            out.append(row)
    return out


def came(check):
    """What became of a forecast, in words."""
    stopped, near = check['stopped'], check['near']
    if check['was'] is None:
        return 'Nicht prüfbar'
    if check['was'] == 'free':
        return 'Frei rausgekommen' if stopped else 'Wäre frei gewesen'
    where = f"{dec(abs(near[1]), '.1f')} s {'hinter' if near[1] > 0 else 'vor'} dir"
    return f'Auto {near[0]} war {where}' if stopped else f'Auto {near[0]} wäre {where} gewesen'


def score(calls):
    checks = [call['right'] for call in calls if call['kind'] == 'check']
    if not checks:
        return 'Noch keine Lücke geprüft'
    return (f'Lücke {checks.count(True)}-mal richtig, {checks.count(False)}-mal falsch vorhergesagt, '
            f'{checks.count(None)}-mal ohne Urteil')


def read(path):
    """The calls of a recorded race. A line that was cut off by a crash is left out."""
    out = []
    for line in Path(path).read_text(encoding='utf8').splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


class Speaker(QObject):
    """A German voice of the system or a recorded one. It is started when it is needed for the first time."""

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.tts = None
        self.own = None          # the recorded voice, if one is chosen
        self.player = Player()
        self.waiting = deque()   # calls that have to wait for the one before
        self.told = 0.           # when a voice of Windows was last told to speak
        self.clock = QTimer(self)
        self.clock.setInterval(50)
        self.clock.timeout.connect(self.next)
        self.on = store.value('voice', 'yes') != 'no'
        try:
            self.volume = min(max(int(store.value('voice_volume', 100)), 0), 100)
        except (TypeError, ValueError):
            self.volume = 100

    def start(self):
        """Whether there is a voice to speak with."""
        if self.tts is None:
            try:
                from PySide6.QtTextToSpeech import QTextToSpeech
            except ImportError:
                return False
            name = next((e for e in ENGINES if e in QTextToSpeech.availableEngines()), None)
            self.tts = QTextToSpeech(name, self) if name else QTextToSpeech(self)
            self.tts.setLocale(QLocale(QLocale.German, QLocale.Germany))
            self.tts.setVolume(self.volume / 100)
            self.choose(self.store.value('voice_name', ''))
        return bool(self.voices())

    def system(self):
        """The German voices of Windows."""
        return [v.name() for v in self.tts.availableVoices() if v.locale().language() == QLocale.German]

    def voices(self):
        """All that can be chosen, the recorded ones as RECORDED and the name of their folder."""
        return [RECORDED + folder.name for folder in own_voice.voices()] + self.system()

    def chosen(self):
        return RECORDED + self.own.folder.name if self.own else self.tts.voice().name()

    def choose(self, name):
        if name not in self.voices():
            return
        self.own = own_voice.Voice(own_voice.FOLDER / name[len(RECORDED):]) if name.startswith(RECORDED) else None
        for voice in self.tts.availableVoices():
            if voice.name() == name:
                self.tts.setVoice(voice)
        self.store.setValue('voice_name', name)

    def set_volume(self, percent):
        self.volume = percent
        self.store.setValue('voice_volume', percent)
        if self.tts is not None:
            self.tts.setVolume(percent / 100)

    def switch(self, on):
        self.on = on
        self.store.setValue('voice', 'yes' if on else 'no')
        if not on:
            self.stop()

    def say(self, line):
        """One call after the other, none cuts the one before it off."""
        if not self.start():
            return
        if self.own is None and not self.waiting and not self.player.busy():
            self.tts.enqueue(line)
        else:
            self.waiting.append(line)
            self.next()

    def next(self):
        """The next call that waits, as soon as nobody speaks. What was not recorded is left to a voice of Windows."""
        speaking = time.monotonic() < self.told + BEGIN or self.tts.state() in (self.tts.State.Speaking, self.tts.State.Synthesizing)
        if self.waiting and not self.player.busy() and not speaking:
            line = self.waiting.popleft()
            sound = self.own.sound(line) if self.own else None
            if (sound is None or not self.player.play(sound, self.volume / 100)) and self.system():
                self.tts.enqueue(line)
                self.told = time.monotonic()
        if self.waiting:
            self.clock.start()
        else:
            self.clock.stop()

    def stop(self):
        self.waiting.clear()
        self.clock.stop()
        self.player.stop()
        if self.tts is not None:
            self.tts.stop()


class Bar(QFrame):
    """One line under the board: voice on or off, the last call, the way to the record."""

    def __init__(self, store=None, logs=None):
        super().__init__()
        self.setObjectName('card')
        self.logs = logs
        self.speaker = Speaker(store or QSettings('TelemetryLab', 'Engineer'))
        self.race, self.heard = None, ()  # the race under way and all that was said in it
        self.calls = ()                   # those on the screen
        self.record = None
        line = QHBoxLayout(self)
        line.setContentsMargins(18, 8, 10, 8)
        line.setSpacing(14)
        self.on = QCheckBox('Sprachansagen')
        self.on.setChecked(self.speaker.on)
        self.on.toggled.connect(self.speaker.switch)
        line.addWidget(self.on)
        self.lap = text('', 'kicker')
        line.addWidget(self.lap)
        self.last = text(NOTHING, 'summary')
        self.last.setWordWrap(True)
        line.addWidget(self.last, 1)
        self.more = QPushButton('Mitschrift')
        self.more.clicked.connect(self.open)
        line.addWidget(self.more)

    def hear(self, race, calls):
        """All calls of the race under way so far. Those that are new are spoken, unless they come too late."""
        if race != self.race:
            self.race, self.heard = race, ()
        new, self.heard = calls[len(self.heard):], calls
        self.speak(call for call in new if time.time() - call['at'] < FRESH)

    def speak(self, calls):
        for call in calls:
            if self.speaker.on and call.get('text'):
                self.speaker.say(call['text'])

    def show_calls(self, calls):
        if calls == self.calls:
            return
        self.calls = calls
        call = next((c for c in reversed(calls) if words(c)), None)
        self.lap.setText(f"Runde {call['lap']}" if call else '')
        self.last.setText(words(call) if call else NOTHING)
        self.last.setStyleSheet('color:' + (INK if call and call.get('text') else MUTED))
        if self.record is not None and self.record.isVisible():
            self.record.refresh()

    def open(self):
        if self.record is None:
            self.record = Record(self)
        self.record.fill()
        self.record.show()
        self.record.raise_()


class Record(QDialog):
    """Everything he said in a race and what became of it, and the choice of his voice."""

    def __init__(self, bar):
        super().__init__(bar.window())
        self.bar, self.speaker = bar, bar.speaker
        self.setWindowTitle('Mitschrift des Renningenieurs')
        self.resize(980, 560)
        page = QVBoxLayout(self)
        page.setContentsMargins(18, 16, 18, 16)
        page.setSpacing(12)
        head = QHBoxLayout()
        head.addWidget(text('Mitschrift', 'heading'))
        head.addSpacing(10)
        self.score = text('', 'muted')
        head.addWidget(self.score, 1)
        self.source = QComboBox()
        self.source.setMinimumWidth(220)
        self.source.currentIndexChanged.connect(self.refresh)
        head.addWidget(self.source)
        page.addLayout(head)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['Runde', 'Ansage', 'Stopp in dieser Runde', 'So kam es'])
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        for column, width in ((0, 64), (2, 190), (3, 290)):
            self.table.setColumnWidth(column, width)
        page.addWidget(self.table, 1)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addWidget(text('Stimme', 'muted'))
        self.voice = QComboBox()
        self.voice.setMinimumWidth(130)
        foot.addWidget(self.voice)
        foot.addSpacing(12)
        foot.addWidget(text('Lautstärke', 'muted'))
        self.volume = QSlider(Qt.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(150)
        self.volume.setValue(self.speaker.volume)
        self.volume.valueChanged.connect(self.speaker.set_volume)
        foot.addWidget(self.volume)
        foot.addStretch()
        self.trial = QPushButton('Probe hören')
        self.trial.clicked.connect(lambda: self.speaker.say(TRIAL))
        foot.addWidget(self.trial)
        page.addLayout(foot)

        self.voice.currentIndexChanged.connect(lambda: self.speaker.choose(self.voice.currentData()))

    def fill(self):
        """The voices to choose from, and the races: the one on the page, then the recorded ones."""
        able = self.speaker.start()
        self.voice.blockSignals(True)
        self.voice.clear()
        for name in self.speaker.voices() if able else ():
            self.voice.addItem(name.replace('Microsoft ', '').replace(RECORDED, ''), name)
        if able:
            self.voice.setCurrentIndex(max(0, self.voice.findData(self.speaker.chosen())))
        self.voice.blockSignals(False)
        for part in (self.voice, self.volume, self.trial):
            part.setEnabled(able)
            part.setToolTip('' if able else SILENT)
        self.source.blockSignals(True)
        self.source.clear()
        if self.bar.calls:
            self.source.addItem('Dieses Rennen')
        for path in sorted(Path(self.bar.logs).glob('*/' + LOG), reverse=True) if self.bar.logs else ():
            self.source.addItem(timestamp(' '.join(path.parent.name.split('_')[:2])), str(path))
        self.source.blockSignals(False)
        self.source.setVisible(self.source.count() > 0)
        self.table.setFocus()
        self.refresh()

    def refresh(self):
        path = self.source.currentData()
        try:
            calls = read(path) if path else self.bar.calls
        except OSError:
            calls = ()
        self.score.setText(score(calls))
        found = rows(calls)
        self.table.setRowCount(len(found))
        for i, row in enumerate(found):
            sign = {True: 'Stimmt. ', False: 'Falsch. ', None: ''}[row['right']]
            result = '\n'.join(filter(None, (row['duel'], row['result'] and sign + row['result'])))
            color = {True: GAIN, False: LOSS, None: TEXT}[row['right']]
            for column, (value, ink) in enumerate(((str(row['lap']), MUTED), (row['text'] or '—', INK if row['spoken'] else MUTED),
                                                   (row['forecast'], TEXT), (result, color))):
                cell = QTableWidgetItem(value)
                cell.setForeground(QColor(ink))
                cell.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self.table.setItem(i, column, cell)
