"""The race engineer on the strategy page: what is spoken, what is shown and what the record says. No sound is made."""
import json
import os
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from engineer.strategy.calls import LOG
from gui import own_voice, voice
from gui.strategy_tab import StrategyTab

BOX = dict(kind='box', lap=5, text='Box, Box. Letzte Runde mit Sprit. Du kommst frei raus.', last=5, said='free', chance=.93,
           hidden=0, due=0, near=[])
SILENT = dict(kind='forecast', lap=4, last=5, said='tight', chance=.1, hidden=0, due=3, near=[['12', False, -.6, .9]])
CHECK = dict(kind='check', lap=5, said='free', was='free', chance=.93, stopped=True, near=['7', -8.], right=True)
HOLD = dict(kind='hold', lap=3, text='Auto 24 hält dich auf.', car='24', last=5, said=None, chance=.8, hidden=6, due=9, near=[])


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    """No recorded voice of whoever runs the tests."""
    monkeypatch.setattr(own_voice, 'FOLDER', tmp_path / 'voices')
    return tmp_path / 'voices'


@pytest.fixture
def store(tmp_path):
    return QSettings(str(tmp_path / 'settings.ini'), QSettings.IniFormat)


@pytest.fixture
def bar(app, store, tmp_path):
    found = voice.Bar(store, tmp_path)
    found.spoken = []
    found.speaker.say = found.spoken.append
    return found


def live(*calls, ago=0.):
    return tuple(dict(call, at=time.time() - ago) for call in calls)


def test_a_new_call_is_spoken_once(bar):
    first = live(SILENT, BOX)
    bar.hear(1., first)
    bar.hear(1., first)  # the page is told ten times a second
    assert bar.spoken == [BOX['text']]
    bar.hear(1., first + live(CHECK, HOLD))
    assert bar.spoken == [BOX['text'], HOLD['text']] and len(bar.heard) == 4


def test_a_call_that_comes_too_late_is_not_spoken(bar):
    bar.hear(1., live(BOX, ago=voice.FRESH + 1) + live(HOLD))
    assert bar.spoken == [HOLD['text']]


def test_the_next_race_begins_with_an_empty_record(bar):
    bar.hear(1., live(BOX, HOLD))
    bar.hear(2., ())
    assert bar.heard == ()
    bar.hear(2., live(BOX))
    assert bar.spoken == [BOX['text'], HOLD['text'], BOX['text']]


def test_switched_off_he_is_silent_and_the_page_goes_on(bar, store, tmp_path):
    bar.on.setChecked(False)
    bar.hear(1., live(BOX))
    bar.show_calls(bar.heard)
    assert bar.spoken == [] and bar.last.text() == BOX['text'] and bar.lap.text() == 'Runde 5'
    again = voice.Bar(store, tmp_path)
    assert not again.on.isChecked() and not again.speaker.on
    again.on.setChecked(True)
    assert voice.Speaker(store).on


def test_the_page_shows_the_last_call_and_why_he_is_silent(bar):
    assert bar.last.text() == voice.NOTHING
    bar.show_calls((HOLD, SILENT))
    assert bar.last.text() == HOLD['text']
    bar.show_calls((HOLD, SILENT, dict(kind='quiet', lap=12, left=2.1)))
    assert (bar.lap.text(), bar.last.text()) == ('Runde 12', 'Sprit reicht bis ins Ziel, kein Stopp nötig')
    bar.show_calls(())
    assert (bar.lap.text(), bar.last.text()) == ('', voice.NOTHING)


class Tts:
    """In the place of QTextToSpeech."""

    class State:
        Ready, Speaking, Synthesizing = range(3)

    class Voice:
        def __init__(self, name, language):
            self._name, self._language = name, language

        def name(self):
            return self._name

        def locale(self):
            from PySide6.QtCore import QLocale
            return QLocale(self._language)

    def __init__(self, languages=('de_DE', 'de_DE', 'en_US')):
        self.voices = [self.Voice(name, language) for name, language in zip(('Stefan', 'Katja', 'Zira'), languages)]
        self.now, self.log = self.voices[0], []
        self.speaking = self.State.Ready

    def state(self):
        return self.speaking

    def availableVoices(self):
        return self.voices

    def voice(self):
        return self.now

    def setVoice(self, voice):
        self.now = voice

    def __getattr__(self, name):
        return lambda *args: self.log.append((name, *args))


def test_the_voice_is_german_and_the_choice_is_kept(app, store):
    speaker = voice.Speaker(store)
    assert speaker.tts is None  # nothing is started before it is needed
    speaker.tts = Tts()
    assert speaker.start() and speaker.voices() == ['Stefan', 'Katja']
    speaker.choose('Katja')
    speaker.set_volume(40)
    speaker.say('Box, Box.')
    speaker.switch(False)
    assert speaker.tts.now.name() == 'Katja'
    assert speaker.tts.log == [('setVolume', .4), ('enqueue', 'Box, Box.'), ('stop',)]
    again = voice.Speaker(store)
    assert (again.volume, again.on, store.value('voice_name')) == (40, False, 'Katja')


def test_without_a_german_voice_nothing_is_spoken(app, store):
    speaker = voice.Speaker(store)
    speaker.tts = Tts(languages=('en_US', 'en_GB', 'en_US'))
    speaker.say('Box, Box.')
    assert speaker.tts.log == []


@pytest.fixture
def max_(app, store, folder, monkeypatch):
    """A speaker with the recorded voice of Max, who said three things, and what is played and when."""
    (folder / 'Max').mkdir(parents=True)
    for i, name in enumerate(('Satz 01', 'Satz 13', 'Auto 7', 'Satz 18'), 1):
        own_voice.write(folder / 'Max' / f'{name}.wav', np.full(48 * i, i))
    speaker = voice.Speaker(store)
    speaker.tts, speaker.played = Tts(), []
    speaker.time = 100.
    monkeypatch.setattr(voice.time, 'monotonic', lambda: speaker.time)

    def play(sound, volume):
        speaker.played.append((int(sound[0]), volume))
        speaker.player.until = speaker.time + 2.
        return True
    monkeypatch.setattr(speaker.player, 'play', play)
    monkeypatch.setattr(speaker.player, 'stop', lambda: setattr(speaker.player, 'until', 0.))
    speaker.choose('voices/Max')
    return speaker


def test_a_recorded_voice_is_chosen_and_kept(max_, store, folder):
    assert max_.voices() == ['voices/Max', 'Stefan', 'Katja'] and max_.chosen() == 'voices/Max'
    max_.set_volume(50)
    max_.say('Nächste Runde Box.')
    assert max_.played == [(1, .5)] and ('enqueue', 'Nächste Runde Box.') not in max_.tts.log
    again = voice.Speaker(store)
    again.tts = Tts()
    again.choose(store.value('voice_name'))
    assert again.chosen() == 'voices/Max'
    max_.choose('Katja')
    assert max_.chosen() == 'Katja' and max_.own is None and store.value('voice_name') == 'Katja'
    # The folder is gone: a voice of Windows speaks.
    for path in (folder / 'Max').iterdir():
        path.unlink()
    last = voice.Speaker(store)
    last.tts = Tts()
    last.choose('voices/Max')
    assert last.chosen() == 'Stefan' and last.voices() == ['Stefan', 'Katja']


def test_what_was_not_recorded_is_left_to_windows_and_nobody_interrupts(max_):
    for line in ('Nächste Runde Box.', 'Auto 47 ist in der Box. Bleib draußen.', 'Auto 7 ist in der Box. Bleib draußen.'):
        max_.say(line)
    assert max_.played == [(1, 1.)] and max_.tts.log == []  # he still speaks
    max_.time += 2.1
    max_.next()
    assert max_.tts.log == [('enqueue', 'Auto 47 ist in der Box. Bleib draußen.')]
    max_.time += .1
    max_.next()  # the voice of Windows has not said yet that it speaks
    max_.time, max_.tts.speaking = max_.time + 1., Tts.State.Speaking
    max_.next()
    assert len(max_.played) == 1 and max_.clock.isActive()
    max_.tts.speaking = Tts.State.Ready
    max_.next()
    assert max_.played == [(1, 1.), (3, 1.)] and not max_.clock.isActive()


def test_a_recorded_voice_stops_when_it_is_switched_off(max_):
    max_.say('Nächste Runde Box.')
    max_.say('Bleib draußen.')
    max_.switch(False)
    assert not max_.waiting and not max_.player.busy() and not max_.clock.isActive()
    max_.next()
    assert max_.played == [(1, 1.)]


def test_windows_speaks_if_the_recording_cannot_be_played(max_, monkeypatch):
    monkeypatch.setattr(max_.player, 'play', lambda sound, volume: False)
    max_.say('Nächste Runde Box.')
    assert max_.tts.log == [('enqueue', 'Nächste Runde Box.')]


def test_the_player_gives_windows_a_file_with_the_right_loudness(monkeypatch):
    given = []
    monkeypatch.setitem(sys.modules, 'winsound', SimpleNamespace(
        SND_FILENAME=1, SND_ASYNC=2, SND_NODEFAULT=4,
        PlaySound=lambda path, flags: given.append((path and own_voice.wave.open(path).readframes(9), flags))))
    player = own_voice.Player()
    assert not player.busy()
    assert player.play(np.full(48000, 1000, '<i2'), .5) and player.busy()
    assert given == [(np.full(9, 500, '<i2').tobytes(), 7)]
    player.stop()
    assert not player.busy() and given[-1] == (None, 0)

    def broken(path, flags):
        raise RuntimeError('no device')
    monkeypatch.setattr(sys.modules['winsound'], 'PlaySound', broken)
    assert not player.play(np.zeros(9, '<i2'), 1.) and not player.busy()


def test_the_window_offers_recorded_voices_by_their_name(max_, app, store, folder, tmp_path):
    bar = voice.Bar(store, tmp_path)
    bar.speaker = max_
    bar.open()
    assert [bar.record.voice.itemText(i) for i in range(bar.record.voice.count())] == ['Max', 'Stefan', 'Katja']
    assert bar.record.voice.currentText() == 'Max'
    bar.record.voice.setCurrentIndex(2)
    assert max_.chosen() == 'Katja'
    # One that was cut while the app is running is there the next time the window is opened.
    (folder / 'Anna').mkdir()
    own_voice.write(folder / 'Anna' / 'Satz 01.wav', np.ones(9))
    bar.open()
    assert [bar.record.voice.itemText(i) for i in range(bar.record.voice.count())] == ['Anna', 'Max', 'Stefan', 'Katja']
    assert bar.record.voice.currentText() == 'Katja' and max_.chosen() == 'Katja'
    bar.record.close()


def test_a_broken_setting_does_not_stop_the_page(app, store):
    store.setValue('voice_volume', 'laut')
    assert voice.Speaker(store).volume == 100
    store.setValue('voice_volume', 900)
    assert voice.Speaker(store).volume == 100


def test_the_record_says_what_became_of_every_call():
    missed = dict(CHECK, lap=4, said='tight', was='free', stopped=False, right=False)
    rows = voice.rows([HOLD, dict(CHECK, lap=3, said=None, was=None, right=None), SILENT, missed, BOX, CHECK,
                       dict(kind='duel', lap=3, car='24', ahead=True, seconds=3.2), dict(kind='quiet', lap=6, left=1.2)])
    assert [(r['lap'], r['forecast'], r['result'], r['duel'], r['right'], r['spoken']) for r in rows] == [
        (3, '6 Autos nicht zu sehen', 'Nicht prüfbar', 'Nach den Stopps 3,2 s vor Auto 24', None, True),
        (4, 'eng', 'Wäre frei gewesen', '', False, False),
        (5, 'frei', 'Frei rausgekommen', '', True, True),
        (6, '', '', '', None, False)]
    assert voice.score([CHECK, missed, CHECK]) == 'Lücke 2-mal richtig, 1-mal falsch vorhergesagt, 0-mal ohne Urteil'
    assert voice.score([BOX]) == 'Noch keine Lücke geprüft'


@pytest.mark.parametrize('near, stopped, words', [
    (['12', -.62], True, 'Auto 12 war 0,6 s vor dir'), (['12', 1.4], True, 'Auto 12 war 1,4 s hinter dir'),
    (['12', 1.4], False, 'Auto 12 wäre 1,4 s hinter dir gewesen')])
def test_the_nearest_car_is_told_with_its_side(near, stopped, words):
    assert voice.came(dict(CHECK, was='tight', near=near, stopped=stopped)) == words


def test_older_races_are_read_from_their_recordings(bar, tmp_path, monkeypatch):
    monkeypatch.setattr(voice.Speaker, 'start', lambda self: False)
    for name, calls in (('2026-12-21_18-59_Monza_Race', [HOLD]), ('2026-12-26_19-30_Monza_Race', [BOX, CHECK])):
        (tmp_path / name).mkdir()
        lines = [json.dumps(call, ensure_ascii=False) for call in calls]
        (tmp_path / name / LOG).write_text('\n'.join([*lines, '{"kind": "bo']), encoding='utf8')  # cut off by a crash
    bar.open()
    record = bar.record
    assert [record.source.itemText(i) for i in range(record.source.count())] == ['26.12.26, 19:30', '21.12.26, 18:59']
    assert record.table.rowCount() == 1 and record.table.item(0, 3).text() == 'Stimmt. Frei rausgekommen'
    record.source.setCurrentIndex(1)
    assert record.table.item(0, 1).text() == HOLD['text']
    assert not record.voice.isEnabled() and record.trial.toolTip() == voice.SILENT
    # A race on the page comes first, and goes on in the open window.
    bar.show_calls((SILENT,))
    bar.open()
    assert record.source.itemText(0) == 'Dieses Rennen' and record.table.rowCount() == 1
    bar.show_calls((SILENT, BOX))
    assert record.table.rowCount() == 2
    record.close()


def test_the_live_race_is_heard_on_every_page(app, monkeypatch):
    tab = StrategyTab()
    spoken = []
    tab.engineer.speaker.on, tab.engineer.speaker.say = True, spoken.append
    frame = dict(status='running', plans=[], stamp=time.time(), tick=0, race=1., calls=live(BOX))
    tab.on_snapshot(dict(connected=True, strategy=frame))
    assert spoken == [BOX['text']] and tab.engineer.last.text() == BOX['text']
    # With the sample race on the page the live one is still heard, but not mixed into it.
    tab.source.setCurrentIndex(1)
    tab.engineer.show_calls(())
    tab.on_snapshot(dict(connected=True, strategy=dict(frame, calls=frame['calls'] + live(HOLD))))
    assert spoken == [BOX['text'], HOLD['text']] and tab.engineer.last.text() == voice.NOTHING
    tab.source.setCurrentIndex(0)
    assert tab.engineer.last.text() == HOLD['text']
    # A stop of the data takes nothing away.
    tab.on_snapshot(dict(connected=True, strategy=dict(status='stale', plans=[])))
    assert tab.engineer.last.text() == HOLD['text']


def test_the_sample_race_speaks_as_it_goes_by(app):
    tab = StrategyTab(offline=True)
    spoken = []
    tab.engineer.speaker.on, tab.engineer.speaker.say = True, spoken.append
    tab.frames = [dict(status='running', plans=[], tick=30 * i, **({'calls': [HOLD]} if i == 2 else {'calls': [BOX]} if i == 5 else {}))
                  for i in range(8)]
    tab.ticks = [frame['tick'] for frame in tab.frames]
    tab.calls = [(i, call) for i, frame in enumerate(tab.frames) for call in frame.get('calls', ())]
    tab.marks, tab.frame_data = {}, True
    tab.slider.setRange(0, 7)
    tab.slider.setValue(1)
    assert tab.engineer.last.text() == voice.NOTHING
    tab.cursor_tick, tab.last_time = 91., time.monotonic()
    tab.advance()
    assert spoken == [HOLD['text']] and tab.engineer.last.text() == HOLD['text']
    tab.slider.setValue(7)  # moved by hand: shown, not spoken
    assert spoken == [HOLD['text']] and tab.engineer.last.text() == BOX['text']
    tab.slider.setValue(1)
    tab.speed.setCurrentIndex(3)
    tab.cursor_tick, tab.last_time = 181., time.monotonic()
    tab.advance()
    assert spoken == [HOLD['text']]  # sixty times as fast there is no time to speak
