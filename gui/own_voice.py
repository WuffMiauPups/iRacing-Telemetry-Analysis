"""A voice of one's own for the race engineer: his calls put together from recorded sentences and numbers.

SENTENCES and NUMBERS are read aloud once, in this order, into any recorder. `python -m gui.cut_voice` cuts the
recording into its pieces and puts them into a folder under voices/, from where the page offers them beside the voices
of Windows. A call with a piece that nobody recorded, such as a car number over 30, is left to a voice of Windows.
"""
from pathlib import Path
import re
import tempfile
import time
import wave

import numpy as np

FOLDER = Path(__file__).resolve().parents[1] / 'voices'
RATE = 48000                            # of every recorded piece, with 16 bit and one channel
PAUSES = {'.': .28, ',': .10, '': 0.}   # seconds after a piece, by the mark that follows it in the call
TAIL = .3                               # seconds of silence at the end, so that the last word is not cut off

# At the stroke the reader stops for a moment. The number there is only an example.
SENTENCES = (
    'Nächste Runde Box.',
    'Stell den Sprit im Boxenmenü ein.',
    'Box, Box. Letzte Runde mit Sprit.',
    'Im Boxenmenü fehlt der Sprit.',
    'Du kommst frei raus.',
    'Du kommst wahrscheinlich frei raus.',
    'Eins muss noch stoppen.',
    'Es wird eng.',
    'Kann eng werden.',
    'Viele kommen mit rein.',
    'Lücke unklar.',
    'Ein Auto sehe ich nicht.',
    'Bleib draußen.',
    'Bleib draußen und stopp nach ihm.',
    'Jetzt freie Fahrt.',
    'Sprit reicht nur knapp bis ins Ziel. Spar ein bisschen.',
    'Auto 12 / hält dich auf.',
    'Auto 12 / ist in der Box.',
    'Auto 12 / hinter dir ist in der Box.',
    'Auto 12 / kommt von hinten.',
    'Auto 12 / ist kurz vor dir.',
    'Dein Sprit reicht bis / Runde 13.',
    '11 / müssen noch stoppen.',
    '4 / Autos sehe ich nicht.',
)
NUMBERS = (*(f'Auto {n}' for n in range(1, 31)), *(f'Runde {n}' for n in range(1, 31)), *(f'{n}' for n in range(2, 31)))
NUMBER = re.compile(r'(Auto |Runde )?0*(\d+)\.?')


def script(only=()):
    """What is read aloud, in this order, as (piece, name it is kept under). An example has no name. `only` are the
    names of the sentences and numbers wanted, all of them if there are none."""
    out = []
    for i, sentence in enumerate(SENTENCES, 1):
        name = f'Satz {i:02}'
        if not only or name in only:
            out += [(piece, None if NUMBER.fullmatch(piece) else name) for piece in sentence.split(' / ')]
    return out + [(piece, called(piece)) for piece in NUMBERS if not only or called(piece) in only]


def called(number):
    """The name a number is kept under."""
    kind, n = NUMBER.fullmatch(number).groups()
    return f"{kind or 'Zahl '}{n}"


NAMES = {tuple(re.findall(r'\w+', piece.lower())): name for piece, name in script() if name and not NUMBER.fullmatch(piece)}
# The longest first: 'Bleib draußen' is also the beginning of another sentence.
PIECE = re.compile(r'\s*(' + '|'.join([*(r'\W+'.join(piece) for piece in sorted(NAMES, key=len, reverse=True)),
                                       r'(?:Auto |Runde )?\d+']) + r')\b([.,]?)', re.I)


def split(call):
    """The pieces a call is made of as (name, seconds of silence after it), None if it has words that are not among them."""
    out, at = [], 0
    while at < len(call):
        found = PIECE.match(call, at)
        if not found:
            return None
        piece, mark, at = found[1], found[2], found.end()
        number = NUMBER.fullmatch(piece)
        out.append((called(piece) if number else NAMES[tuple(re.findall(r'\w+', piece.lower()))], PAUSES[mark]))
    return out


def write(path, samples):
    with wave.open(str(path), 'wb') as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(np.asarray(samples, '<i2').tobytes())


class Voice:
    """The recorded pieces of a folder."""

    def __init__(self, folder):
        self.folder, self.pieces = Path(folder), {}
        for path in (self.folder / f'{name}.wav' for _, name in script() if name):
            try:
                with wave.open(str(path)) as file:
                    if (file.getframerate(), file.getnchannels(), file.getsampwidth()) == (RATE, 1, 2):
                        self.pieces[path.stem] = np.frombuffer(file.readframes(file.getnframes()), '<i2')
            except (OSError, EOFError, wave.Error):
                continue

    def sound(self, call):
        """The samples of a call, None if a piece of it is not there."""
        parts = split(call)
        if not parts or any(name not in self.pieces for name, _ in parts):
            return None
        silence = [np.zeros(round(seconds * RATE), '<i2') for _, seconds in parts]
        return np.concatenate([x for (name, _), after in zip(parts, silence) for x in (self.pieces[name], after)]
                              + [np.zeros(round(TAIL * RATE), '<i2')])


def voices():
    """The folders with a voice in them."""
    return sorted({path.parent for path in FOLDER.glob('*/Satz *.wav')})


class Player:
    """Plays one sound at a time on the device Windows uses. Qt could do it too, but before the first sound it needs four
    seconds, in which the window hangs."""

    def __init__(self):
        self.folder = None  # Windows wants to read the sound from a file
        self.until = 0.     # when the sound is over

    def busy(self):
        return time.monotonic() < self.until

    def play(self, samples, volume):
        """Whether the sound has begun."""
        try:
            import winsound
            if self.folder is None:
                self.folder = tempfile.TemporaryDirectory(prefix='engineer-', ignore_cleanup_errors=True)
            self.stop()
            path = Path(self.folder.name) / 'call.wav'
            write(path, samples * volume)
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except (ImportError, OSError, RuntimeError) as exc:
            print(f'[engineer] recorded voice: {exc}')
            return False
        self.until = time.monotonic() + len(samples) / RATE
        return True

    def stop(self):
        if self.until:
            import winsound
            winsound.PlaySound(None, 0)
        self.until = 0.
