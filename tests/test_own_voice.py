"""A recorded voice for the race engineer: that it has a piece for all he can say, and that a recording is cut rightly.

The recordings here are tones as long as the words would take. No sound is made.
"""
import ast
from itertools import product
import os
from pathlib import Path
from types import SimpleNamespace
import wave

import numpy as np
import pytest

from engineer.strategy import calls
from gui import cut_voice, own_voice
from gui.own_voice import NUMBERS, RATE, SENTENCES, TAIL, Voice, script, split, write


def texts():
    """Everything the engineer can say, taken out of his code."""
    me = SimpleNamespace(name=lambda car: '12')
    near = [], [(.5, 1, True, .5)], [(.5, 1, False, .5)], [(.5, 1, False, -.5)]
    gaps = {calls.Engineer.gap(me, dict(hidden=hidden, said=said, close=close, due=range(due)))
            for hidden, said, close, due in product(([], [1], [1, 2, 3, 4]), ('free', 'likely', 'open', 'tight'), near, (0, 1, 11))}
    me.gap = lambda found: found
    for node in ast.walk(ast.parse(Path(calls.__file__).read_text(encoding='utf8'))):
        if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'say':
            text = compile(ast.Expression(node.args[1]), calls.__file__, 'eval')
            for added, found, clear in product((0, 5), (None, *gaps), (True, False)):
                yield eval(text, dict(self=me, d=SimpleNamespace(added=added), found=found, clear=clear, car=1, holding=1, last=13))


def test_there_is_a_piece_for_everything_he_says():
    names, used = {name for _, name in script() if name}, set()
    said = set(texts())
    assert len(said) == 25
    for text in said:
        parts = split(text)
        assert parts, text
        used |= {name for name, _ in parts}
    assert used <= names
    assert {name for name in names if name.startswith('Satz')} <= used  # and nobody reads anything for nothing


def test_the_pieces_of_a_call():
    assert split('Auto 15 hält dich auf. Bleib draußen und stopp nach ihm. Dein Sprit reicht bis Runde 13.') == [
        ('Auto 15', 0.), ('Satz 17', .28), ('Satz 14', .28), ('Satz 22', 0.), ('Runde 13', .28)]
    assert split('Auto 007 ist in der Box. Bleib draußen, jetzt freie Fahrt.') == [
        ('Auto 7', 0.), ('Satz 18', .28), ('Satz 13', .10), ('Satz 15', .28)]
    assert [name for name, _ in split('Lücke unklar, 4 Autos sehe ich nicht.')] == ['Satz 11', 'Zahl 4', 'Satz 24']
    assert split('Nächste Runde Boxengasse.') is None and split('Auto 12 hat dich.') is None


def test_a_call_is_put_together(tmp_path):
    for i, name in enumerate(('Auto 7', 'Satz 18', 'Satz 13'), 1):
        write(tmp_path / f'{name}.wav', np.full(100 * i, i))
    write(tmp_path / 'Alles anhören.wav', np.ones(5))
    with wave.open(str(tmp_path / 'Satz 01.wav'), 'wb') as file:  # of another kind: not to be used
        file.setparams((2, 2, 44100, 0, 'NONE', ''))
        file.writeframes(bytes(400))
    (tmp_path / 'Satz 02.wav').write_bytes(b'broken')
    voice = Voice(tmp_path)
    assert set(voice.pieces) == {'Auto 7', 'Satz 18', 'Satz 13'}
    sound = voice.sound('Auto 7 ist in der Box. Bleib draußen.')
    pause = round(.28 * RATE)
    assert sound.dtype == np.dtype('<i2') and len(sound) == 100 + 200 + pause + 300 + pause + round(TAIL * RATE)
    assert (sound[:100] == 1).all() and (sound[100:300] == 2).all() and not sound[300:300 + pause].any()
    assert voice.sound('Auto 8 ist in der Box. Bleib draußen.') is None  # nobody recorded this number
    assert voice.sound('Ganz was anderes.') is None and voice.sound('') is None


def test_the_voices_are_the_folders_with_sentences(tmp_path, monkeypatch):
    monkeypatch.setattr(own_voice, 'FOLDER', tmp_path / 'voices')
    assert own_voice.voices() == []
    for name in ('Max', 'Anna', 'leer'):
        (tmp_path / 'voices' / name).mkdir(parents=True)
    for name in ('Max', 'Anna'):
        write(tmp_path / 'voices' / name / 'Satz 01.wav', np.ones(5))
    assert [folder.name for folder in own_voice.voices()] == ['Anna', 'Max']


def test_recordings_stay_out_of_the_public_repository():
    assert 'voices/' in (Path(own_voice.__file__).parents[1] / '.gitignore').read_text(encoding='utf8').splitlines()


def test_the_sheet_holds_everything():
    sheet = cut_voice.sheet()
    assert all(f'{i}. {sentence}' in sheet for i, sentence in enumerate(SENTENCES, 1))
    assert all(number in sheet for number in NUMBERS)
    assert len(script()) == 16 + 2 * 8 + 89 and len({name for _, name in script() if name}) == 24 + 89
    assert script(('Satz 17', 'Auto 3')) == [('Auto 12', None), ('hält dich auf.', 'Satz 17'), ('Auto 3', 'Auto 3')]


def test_numbers_in_words():
    assert [cut_voice.spoken(piece) for piece in ('1', 'Auto 12', 'Runde 21.', '30', 'Box, Box. Letzte Runde mit Sprit.')] == [
        'eins', 'auto zwölf', 'runde ein und zwanzig', 'dreißig', 'box box letzte runde mit sprit']


class Reader:
    """Somebody who reads aloud: a tone for every piece, and what was said when."""

    def __init__(self, seed=0, noise=.0005):
        self.random, self.noise = np.random.default_rng(seed), noise
        self.parts, self.at, self.said = [], 0, []
        self.pause(1.)

    def pause(self, seconds):
        self.parts.append(np.zeros(round(seconds * RATE)))
        self.at += len(self.parts[-1])

    def say(self, piece, share=1.):
        seconds = cut_voice.usual(piece) * share * self.random.uniform(.92, 1.08)
        t = np.arange(round(seconds * RATE)) / RATE
        tone = sum(np.sin(2 * np.pi * 120 * k * t) / k for k in range(1, 20)) * .1 * self.random.uniform(.7, 1.3)
        tone *= np.minimum(1, np.minimum(t, t[::-1]) / .01)
        self.said.append((piece if share == 1. else '', self.at / RATE, (self.at + len(t)) / RATE))
        self.parts.append(tone)
        self.at += len(t)

    def cough(self):
        self.parts.append(self.random.normal(size=round(.25 * RATE)) * np.hanning(round(.25 * RATE)) * .1)
        self.at += len(self.parts[-1])

    def sound(self):
        sound = np.concatenate(self.parts)
        return (sound + self.random.normal(size=len(sound)) * self.noise).astype(np.float32)

    def hear(self, sound, spans):
        """In the place of the speech recognition: sure of the pieces it knows, and no idea of anything else."""
        found, known = [], {piece for piece, _ in script()}
        for begin, end in spans:
            piece = next((p for p, a, b in self.said if p in known and abs(a - begin) < .05 and abs(b - end) < .05), '')
            found.append((cut_voice.spoken(piece), .6 if piece else 0.))
        return found


def pauses(piece, name, random):
    """Seconds until the next piece: short at a stroke, long after a sentence."""
    return random.uniform(.2, .4) if not piece.endswith('.') and not (name and piece in NUMBERS) else (
        random.uniform(.5, .9) if name and piece in NUMBERS else random.uniform(1.2, 2.2))


SOME = tuple(f'Satz {i:02}' for i in range(1, 25)) + tuple(f'Auto {n}' for n in range(1, 13))


def test_a_clean_recording_is_cut_without_speech_recognition():
    reader, pieces = Reader(), script(SOME)
    for piece, name in pieces:
        reader.say(piece)
        reader.pause(pauses(piece, name, reader.random))
    found, left = cut_voice.cut(cut_voice.level(reader.sound()), pieces, lambda sound, spans: [])
    assert left == [] and [name for _, name, *_ in found] == [name for _, name in pieces]
    for (piece, _, begin, end, doubt), (said, a, b) in zip(found, reader.said):
        assert abs(begin - a) < .05 and abs(end - b) < .05 and doubt == '', piece


def test_slips_noises_and_a_missing_number():
    reader, pieces = Reader(seed=1, noise=.002), script(SOME)
    wanted = {}
    for i, (piece, name) in enumerate(pieces):
        if name == 'Auto 9':
            continue  # skipped by the reader
        if i in (4, 30, 38):  # said twice: the second time counts
            reader.say(piece)
            reader.pause(pauses(piece, name, reader.random))
        if i in (9, 35):  # stopped half way
            reader.say(piece, .45)
            reader.pause(pauses(piece, name, reader.random))
        if i in (2, 12, 36):
            reader.cough()
            reader.pause(.4)
        wanted[name or i] = (reader.at / RATE,)
        reader.say(piece)
        reader.pause(pauses(piece, name, reader.random))
    found, left = cut_voice.cut(cut_voice.level(reader.sound()), pieces, reader.hear)
    for i, (piece, name, begin, _, doubt) in enumerate(found):
        if name == 'Auto 9':
            assert begin is None and doubt.startswith('fehlt')
        else:
            assert abs(begin - wanted[name or i][0]) < .05, (piece, begin, wanted[name or i])
    assert len(left) == 5  # the slips, and no cough


def test_a_sentence_without_a_stop_at_the_stroke_is_not_used():
    names = 'Satz 17', 'Satz 19', 'Satz 22', 'Auto 1', 'Auto 2'
    reader, pieces = Reader(), script(names)
    for words in ('Auto 12', 'hält dich auf.', None, 'Auto 12 hinter dir ist in der Box.', None, 'Dein Sprit reicht bis Runde 13.', None,
                  'Auto 1', None, 'Auto 2', None):
        if words:
            reader.say(words)
        reader.pause(1.2 if words is None else .3)
    found, _ = cut_voice.cut(cut_voice.level(reader.sound()), pieces, reader.hear)
    assert {name: (begin is not None, doubt) for _, name, begin, _, doubt in found if name} == {
        'Satz 17': (True, ''), 'Auto 1': (True, ''), 'Auto 2': (True, ''),
        **dict.fromkeys(('Satz 19', 'Satz 22'), (False, 'ohne Pause beim Strich, bitte noch mal'))}


@pytest.mark.parametrize('noise', [0., 1e-5])
def test_a_recording_without_a_voice(noise):
    with pytest.raises(ValueError, match='keine Stimme'):
        cut_voice.level((np.random.default_rng(0).normal(size=5 * RATE) * noise).astype(np.float32))


def test_other_words_than_expected_are_told():
    reader, pieces = Reader(), script(('Satz 01', 'Satz 05', 'Auto 1', 'Auto 2'))
    for piece in ('Nächste Runde Box.', 'Bleib draußen.', 'Auto 1', 'Auto 2'):
        reader.say(piece)
        reader.pause(1.5)
    found, _ = cut_voice.cut(cut_voice.level(reader.sound()), pieces, reader.hear)
    assert [doubt for *_, doubt in found] == ['', 'klingt wie „bleib draußen“', '', '']


def test_a_quiet_recording_becomes_as_loud_as_the_voices_of_windows():
    reader = Reader(noise=0.)
    for _ in range(5):
        reader.say('Bleib draußen.')
        reader.pause(1.)
    for gain in (.05, 1.5):
        sound = cut_voice.level(reader.sound() * np.float32(gain))
        first, after = cut_voice.speech(sound)
        voice = np.concatenate([sound[a * 480:b * 480] for a, b in zip(first, after)])
        assert np.sqrt(np.square(voice).mean()) == pytest.approx(cut_voice.LOUD, rel=.1) and np.abs(sound).max() <= 1


def test_the_command_makes_a_voice_and_replaces_single_pieces(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cut_voice, 'FOLDER', tmp_path)
    monkeypatch.setattr(cut_voice, 'recognise', None)
    reader = Reader()
    for piece, name in script(SOME):
        reader.say(piece)
        reader.pause(pauses(piece, name, reader.random))
    cut = cut_voice.cut
    monkeypatch.setattr(cut_voice, 'cut', lambda sound, pieces: cut(sound, pieces, lambda *_: []))
    monkeypatch.setattr(cut_voice, 'read', lambda path: reader.sound())
    cut_voice.main(['handy.m4a', 'Max', *SOME])
    told = capsys.readouterr().out
    assert '36 Stücke' in told and 'Es fehlen noch: Auto 13, ' in told and 'Runde 1' in told and 'Weggelassen' not in told
    voice = Voice(tmp_path / 'Max')
    assert set(voice.pieces) == set(SOME) and voice.sound('Auto 12 ist in der Box. Bleib draußen.') is not None
    assert (tmp_path / 'Max' / cut_voice.LISTEN).stat().st_size > sum(p.nbytes for p in voice.pieces.values())
    before = {name: piece.copy() for name, piece in voice.pieces.items()}
    reader = Reader(seed=7)
    for piece, _ in script(('Satz 07', 'Auto 5')):
        reader.say(piece)
        reader.pause(1.)
    cut_voice.main(['neu.m4a', 'Max', 'Satz 07', 'Auto 5'])
    after = Voice(tmp_path / 'Max').pieces
    assert {name for name in SOME if not np.array_equal(before[name], after[name])} == {'Satz 07', 'Auto 5'}
    monkeypatch.setattr(cut_voice, 'read', lambda path: np.zeros(RATE, np.float32))
    for wrong in (['neu.m4a', 'Max', 'Satz 99'], ['neu.m4a', '../Max'], ['leer.m4a', 'Max']):
        with pytest.raises(SystemExit):
            cut_voice.main(wrong)


def test_a_recording_is_read(tmp_path):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    pytest.importorskip('PySide6.QtMultimedia')
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])  # not a smaller one, which would be in the way of other tests
    tone = np.sin(np.arange(44100) * 2 * np.pi * 440 / 44100) * 8000
    with wave.open(str(tmp_path / 'a.wav'), 'wb') as file:
        file.setparams((2, 2, 44100, 0, 'NONE', ''))
        file.writeframes(np.repeat(tone.astype('<i2'), 2).tobytes())
    sound = cut_voice.read(tmp_path / 'a.wav')
    assert abs(len(sound) - RATE) < 200 and np.abs(sound).max() == pytest.approx(8000 / 32768, rel=.05)
    (tmp_path / 'b.wav').write_bytes(b'no sound at all')
    with pytest.raises(ValueError):
        cut_voice.read(tmp_path / 'b.wav')
    del app
