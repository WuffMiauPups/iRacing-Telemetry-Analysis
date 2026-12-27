"""Cut a recording of everything the race engineer says into the pieces his calls are put together from.

    python -m gui.cut_voice                                  what has to be read aloud
    python -m gui.cut_voice <recording> <name>               a new voice
    python -m gui.cut_voice <recording> <name> <piece> ...   only these again, such as "Satz 07" "Auto 17"

The recording can be of any usual format. It is cut where the reader stops. Which piece is which follows from the
order, from the time each one takes, and from what the German speech recognition of Windows makes of it, where that is
installed. So a sentence may be said again after a slip, the last attempt counts. What stays doubtful is told, but
only somebody who listens can tell whether it sounds right: the folder gets a file with everything in it for that.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import numpy as np

from gui.own_voice import FOLDER, NUMBER, NUMBERS, RATE, SENTENCES, Voice, script, write

FRAME = .01                 # seconds: the step in which the loudness is looked at
GAP, SHORT = .05, .03       # seconds: a silence shorter than this is no gap, a sound shorter than this no speech
DEPTH = 50.                 # dB below the voice that count as silence, however silent the recording is
FOUND, EDGE = .35, .15      # share of the way from silence to voice: where speech is found, where it begins and ends
REACH = .25                 # seconds that soft consonants reach beyond the place where speech is found, at most
PARTS, LONGEST = 18, 9.     # bits of speech in one piece, and its seconds, at most
INNER = .12                 # seconds: a longer gap within a piece tells against it
TONE = .6                   # a vowel has more of a tone than this, a noise less
FIRST, LETTER = .13, .06    # seconds a piece takes, and for every letter of it: measured with the voices of Windows
MISSING, SLIP = 6., 2.5     # the price of a piece that is not there and of an attempt left out
HOLD, EDGE_PRICE = 10., 8.  # the price of a second of silence within a piece, and of an end without silence behind it
STOPS = {'.': .6, ',': .3}  # seconds of silence that are usual at a mark within a piece
LOUD = .12                  # how loud the voices of Windows are, and this one will be
MARGIN, FADE = .02, .008    # seconds around a piece, and of its fading in and out
HUSH = 150                  # the faint noise for the speech recognition, of 32768
LISTEN = 'Alles anhören.wav'
ONES = ('null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn '
        'siebzehn achtzehn neunzehn').split()
TENS = {2: 'zwanzig', 3: 'dreißig'}

RECOGNISE = r'''param([string]$Folder)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$culture = [Globalization.CultureInfo]'de-DE'
$engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine($culture)
$engine.UpdateRecognizerSetting('CFGConfidenceRejectionThreshold', 0)
$utf8 = New-Object Text.UTF8Encoding($false)
$choices = New-Object System.Speech.Recognition.Choices
$choices.Add([string[]][IO.File]::ReadAllLines("$Folder\phrases.txt", $utf8))
$builder = New-Object System.Speech.Recognition.GrammarBuilder
$builder.Culture = $culture
$builder.Append($choices)
$engine.LoadGrammar((New-Object System.Speech.Recognition.Grammar($builder)))
$format = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, 'Sixteen', 'Mono')
$sound = [IO.File]::ReadAllBytes("$Folder\sound.raw")
$hush = [IO.File]::ReadAllBytes("$Folder\hush.raw")
$found = New-Object Collections.Generic.List[string]
foreach ($line in [IO.File]::ReadAllLines("$Folder\spans.txt")) {
    $from, $to = $line.Split(' ') | ForEach-Object { 2 * [int]$_ }
    $part = New-Object byte[] ($to - $from + 2 * $hush.Length)
    $hush.CopyTo($part, 0)
    [Array]::Copy($sound, $from, $part, $hush.Length, $to - $from)
    $hush.CopyTo($part, $hush.Length + $to - $from)
    $engine.SetInputToAudioStream((New-Object IO.MemoryStream(,$part)), $format)
    $result = $engine.Recognize()
    if ($result) { $found.Add($result.Text + "`t" + $result.Confidence.ToString([Globalization.CultureInfo]::InvariantCulture)) }
    else { $found.Add("`t0") }
}
[IO.File]::WriteAllLines("$Folder\found.txt", $found, $utf8)
'''


def spoken(piece):
    """A piece the way it is said: numbers as words, no marks."""
    def number(found):
        n = int(found[0])
        one = {0: '', 1: 'ein und '}.get(n % 10, ONES[n % 10] + ' und ')  # in one word they are not recognised
        return ONES[n] if n < 20 else one + TENS[n // 10]
    return re.sub(r'\d+', number, re.sub(r'[.,]', '', piece)).lower()


def usual(piece):
    """Seconds it takes to say a piece."""
    return FIRST + LETTER * len(spoken(piece).replace(' ', ''))


def read(path):
    """The sound of a recording at RATE, from -1 to 1."""
    from PySide6.QtCore import QCoreApplication, QEventLoop, QLoggingCategory, QTimer, QUrl
    from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat
    QLoggingCategory.setFilterRules('qt.multimedia.*=false')
    app = QCoreApplication.instance() or QCoreApplication([])
    kind = QAudioFormat()
    kind.setSampleRate(RATE)
    kind.setChannelCount(1)
    kind.setSampleFormat(QAudioFormat.Int16)
    decoder, loop, parts, over = QAudioDecoder(app), QEventLoop(), [], []

    def take():
        while decoder.bufferAvailable():
            parts.append(bytes(decoder.read().constData()))
        stuck.start(20000)

    def end(*_):  # with a broken file this comes before the loop has begun
        over.append(True)
        loop.quit()
    stuck = QTimer()
    stuck.timeout.connect(end)
    decoder.setAudioFormat(kind)
    decoder.setSource(QUrl.fromLocalFile(str(Path(path).resolve())))
    decoder.bufferReady.connect(take)
    decoder.finished.connect(end)
    decoder.error.connect(end)
    decoder.start()
    stuck.start(20000)
    if not over:
        loop.exec()
    stuck.stop()
    if not parts:
        raise ValueError(decoder.errorString() or 'kein Ton in der Datei')
    return np.frombuffer(b''.join(parts), '<i2').astype(np.float32) / 32768


def speech(sound):
    """The bits of speech between the gaps: the first FRAME of each and the one after its last."""
    step = round(RATE * FRAME)
    # The change from sample to sample: rumble does not count then, and soft consonants do.
    change = np.diff(sound, prepend=sound[:1])[:len(sound) // step * step].reshape(-1, step)
    level = 10 * np.log10(np.square(change).mean(axis=1) + 1e-12)
    voice = np.percentile(level, 95)
    silence = max(np.percentile(level, 10), voice - DEPTH)
    loud = np.concatenate([[False], level > silence + FOUND * (voice - silence), [False]])
    first, after = np.flatnonzero(~loud[:-1] & loud[1:]), np.flatnonzero(loud[:-1] & ~loud[1:])
    keep = after - first >= SHORT / FRAME
    first, after = first[keep], after[keep]
    if not len(first) or voice < -80:
        raise ValueError('keine Stimme in der Aufnahme')
    soft, reach = level > silence + EDGE * (voice - silence), round(REACH / FRAME)
    for i in range(len(first)):  # half of the gap at most
        least = max(first[i] - reach, (after[i - 1] + first[i] + 1) // 2 if i else 0)
        while first[i] > least and soft[first[i] - 1]:
            first[i] -= 1
        most = min(after[i] + reach, (after[i] + first[i + 1]) // 2 if i + 1 < len(first) else len(level))
        while after[i] < most and soft[after[i]]:
            after[i] += 1
    gap = first[1:] - after[:-1] >= GAP / FRAME
    first, after = first[np.append(True, gap)], after[np.append(gap, True)]
    # What stands alone and has no vowel in it is a breath, a cough or a click.
    gap = (first[1:] - after[:-1]) * FRAME >= INNER
    alone = np.append(True, gap) & np.append(gap, True)
    keep = np.array([not only or tone(sound[a * step:b * step]) > TONE for a, b, only in zip(first, after, alone)], bool)
    return first[keep], after[keep]


def tone(part):
    """How much of a tone there is in a sound, from 0 to 1: how well it repeats itself as often as a voice swings."""
    low = part[:len(part) // 6 * 6].reshape(-1, 6).mean(axis=1)
    best, long, lags = 0., 240, slice(20, 115)  # 30 ms, compared with what comes 1/400 to 1/70 of a second later
    for at in range(0, len(low) - long - lags.stop, 160):
        later = np.lib.stride_tricks.sliding_window_view(low[at:at + long + lags.stop], long)[lags]
        size = np.sqrt(np.square(low[at:at + long]).sum() * np.square(later).sum(axis=1))
        best = max(best, float((later @ low[at:at + long] / np.maximum(size, 1e-9)).max()))
    return best


def attempts(first, after):
    """All that could be one piece, from which bit of speech to which."""
    out = []
    for a in range(len(first)):
        for b in range(a, min(a + PARTS, len(first))):
            if b > a and (after[b] - first[a]) * FRAME > LONGEST:
                break
            out.append((a, b))
    return np.array(out)


def recognise(sound, spans):
    """What Windows understands in each span of seconds as (piece as it is spoken, how sure), nothing where it cannot."""
    low = np.sinc(np.arange(-24, 25) / 3) * np.hanning(49)
    sound = np.convolve(sound, low / low.sum(), 'same')[::3]  # it wants a third of RATE
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        (folder / 'sound.raw').write_bytes((np.clip(sound, -1, 1) * 32767).astype('<i2').tobytes())
        # Around each span it hears a faint noise. With real silence there it mistakes one piece in fifty for another.
        (folder / 'hush.raw').write_bytes(np.random.default_rng(0).normal(0, HUSH, 6400).astype('<i2').tobytes())
        (folder / 'phrases.txt').write_text('\n'.join(sorted({spoken(piece) for piece, _ in script()})), encoding='utf8')
        (folder / 'spans.txt').write_text('\n'.join(f'{int(a * 16000)} {min(int(b * 16000), len(sound))}' for a, b in spans))
        (folder / 'recognise.ps1').write_text(RECOGNISE, encoding='ascii')
        try:
            subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File',
                            str(folder / 'recognise.ps1'), name], capture_output=True, check=True)
            lines = (folder / 'found.txt').read_text(encoding='utf8').splitlines()
        except (OSError, subprocess.CalledProcessError):
            return []
    return [(phrase.lower(), float(sure)) for phrase, sure in (line.split('\t') for line in lines)]


def likeness(piece, name, said):
    """How well each of the phrases `said` fits the piece, from 0 to 1. A number is still the right one if Windows takes
    'Runde 7' for 'Auto 7', which it does with some voices. For an example any number will do."""
    number = NUMBER.fullmatch(piece)
    if not number:
        return (said == spoken(piece)) * 1.
    alike = [spoken(other) for other in NUMBERS if not name or NUMBER.fullmatch(other)[2] == number[2]]
    same = [spoken(other) for other in NUMBERS if not name and NUMBER.fullmatch(other)[1] == number[1]] or [spoken(piece)]
    return np.where(np.isin(said, same), 1., np.where(np.isin(said, alike), .75, 0.))


def align(pieces, rests, lasts, gaps, tries, said, sure, pace):
    """The attempt that belongs to each piece, -1 where there is none. Everything odd has its price: another length than
    usual, silence within a piece, too little of it at the end, other words, something left out. The cheapest way
    through the recording is taken. `rests` are the usual seconds of silence after every piece, `lasts` the seconds of
    the bits of speech, `gaps` those of the silence after each."""
    size, (a, b) = len(lasts), tries.T
    sums = [np.append(0., np.cumsum(x)) for x in (lasts + np.minimum(gaps, INNER), np.maximum(gaps - INNER, 0.))]
    voiced, silent = sums[0][b + 1] - sums[0][a] - np.minimum(gaps[b], INNER), sums[1][b] - sums[1][a]
    ending = [np.flatnonzero(b == j) for j in range(size)]
    aside = np.minimum(.5 + 4 * voiced, SLIP) + HOLD / 2 * silent

    def edge(rest):
        return EDGE_PRICE * np.maximum(1 - gaps[b] / (rest / 2), 0.)

    def leave_out(best, again, rest):
        """The prices with attempts left out behind the last piece, and where that one ended. What sounds like that
        piece `again` had better be used: the last attempt counts."""
        best, origin = best.copy(), np.arange(size + 1)
        price = aside + edge(rest) + 2. * again
        for j, group in enumerate(ending, 1):
            reached = best[a[group]] + price[group]
            k = int(np.argmin(reached))
            if reached[k] < best[j]:
                best[j], origin[j] = reached[k], origin[a[group[k]]]
        return best, origin

    best, again, back = np.append(0., np.full(size, np.inf)), np.zeros(len(tries)), []
    for (piece, name), rest in zip(pieces, rests):
        clear, origin = leave_out(best, again, rest)
        price = 6 * np.log(voiced / (pace * usual(piece))) ** 2
        price += HOLD * np.maximum(silent - sum(STOPS[mark] for mark in re.findall(r'([.,]) ', piece)), 0.)
        price = np.minimum(price, 14.) + edge(rest)
        like = again = likeness(piece, name, said)
        price += np.where(said == '', 0., np.where(like, like * (-1 - 4 * sure), .5 + 5 * sure))
        reached = clear[a] + price
        best, pick = clear + MISSING, np.full(size + 1, -1)
        for j, group in enumerate(ending, 1):
            k = group[np.argmin(reached[group])]
            if reached[k] < best[j]:
                best[j], pick[j] = reached[k], k
        back.append((origin, pick))
    j, out = leave_out(best, again, rests[-1])[1][size], []
    for origin, pick in reversed(back):
        out.append(int(pick[j]))
        j = origin[a[pick[j]] if pick[j] >= 0 else j]
    return out[::-1]


def cut(sound, pieces, hear=recognise):
    """Where every piece is in the recording: (piece, name, first second, last second, doubt), without seconds if it is
    not there. And the seconds of all speech that was left out."""
    first, after = speech(sound)
    lasts, gaps = (after - first) * FRAME, np.append((first[1:] - after[:-1]) * FRAME, 9.)
    tries = attempts(first, after)
    spans = np.column_stack([first[tries[:, 0]], after[tries[:, 1]]]) * FRAME
    # Nobody stops within a word: what has no silence around it need not be listened to.
    alone = np.flatnonzero((np.append(9., gaps[:-1])[tries[:, 0]] >= .1) & (gaps[tries[:, 1]] >= .1))
    said, sure = np.full(len(tries), '', object), np.zeros(len(tries))
    for i, (phrase, chance) in zip(alone, hear(sound, spans[alone])):
        said[i], sure[i] = phrase, chance
    expected = np.array([usual(piece) for piece, _ in pieces])
    pace = float(np.clip(lasts.sum() / expected.sum(), .6, 1.8))  # how slowly the reader speaks
    # The reader stops for a moment at a stroke, longer between sentences, and in his own way in the list of numbers.
    kinds = np.array([2 if name and NUMBER.fullmatch(piece) else 1 if piece.endswith('.') else 0 for piece, name in pieces])
    rests = np.where(kinds, .4, .15)
    for _ in range(2):
        chosen = np.array(align(pieces, rests, lasts, gaps, tries, said, sure, pace))
        there = chosen >= 0
        length = np.where(there, spans[chosen, 1] - spans[chosen, 0], np.nan) / expected
        pace = float(np.nanmedian(length)) if there.any() else pace
        for kind in (1, 2):
            behind = gaps[tries[chosen[there & (kinds == kind)], 1]]
            if len(behind):
                rests[kinds == kind] = np.clip(np.median(behind), .15, 2.)
    out = []
    for (piece, name), i, long in zip(pieces, chosen, length / pace):
        if i < 0:
            out.append((piece, name, None, None, 'fehlt, bitte auch die Zahlen davor und danach prüfen' if name and piece in NUMBERS else
                        'fehlt'))
            continue
        other = said[i] and sure[i] > .5 and not likeness(piece, name, said[i:i + 1])[0]
        out.append((piece, name, *map(float, spans[i]), f'klingt wie „{said[i]}“' if other else
                    'dauert lange' if long > 1.8 + .4 * len(re.findall(r'[.,] ', piece)) else 'ist kurz' if long < .55 else ''))
    for i in np.flatnonzero(~there):
        other = i - 1 if pieces[i][0].endswith('.') else i + 1  # the other half of the sentence
        if not pieces[i][1] and there[other] and length[other] / pace > 1.35:  # it holds the example too
            out[other] = (*pieces[other], None, None, 'ohne Pause beim Strich, bitte noch mal')
    used = {j for i in chosen if i >= 0 for j in range(tries[i][0], tries[i][1] + 1)}
    left = [j for j in range(len(first)) if j not in used]
    starts = [j for j in left if j - 1 not in left]
    return out, [(first[a] * FRAME, after[next(j for j in range(a, len(first)) if j + 1 not in left)] * FRAME) for a in starts]


def level(sound):
    """The recording made as loud as the voices of Windows, with the peaks rounded off."""
    first, after = speech(sound)
    step = round(RATE * FRAME)
    voice = np.concatenate([sound[a * step:b * step] for a, b in zip(first, after)])
    sound = sound * (LOUD / max(float(np.sqrt(np.square(voice).mean())), 1e-6))
    over = np.abs(sound) > .7
    sound[over] = np.sign(sound[over]) * (.7 + .3 * np.tanh((np.abs(sound[over]) - .7) / .3))
    return sound


def piece_of(sound, begin, end):
    """The samples between two seconds, faded in and out."""
    part = sound[max(0, round((begin - MARGIN) * RATE)):round((end + MARGIN) * RATE)].copy()
    ramp = np.linspace(0, 1, min(round(FADE * RATE), len(part) // 2), dtype=np.float32)
    part[:len(ramp)] *= ramp
    part[len(part) - len(ramp):] *= ramp[::-1]
    return np.round(part * 32767).astype('<i2')


def everything(voice):
    """All sentences and numbers of a voice in the order they were read, to listen to."""
    parts = [voice.sound(line) for line in (*(sentence.replace(' / ', ' ') for sentence in SENTENCES), *NUMBERS)]
    rest = np.zeros(round(.5 * RATE), '<i2')
    return np.concatenate([x for part in parts if part is not None for x in (part, rest)] or [rest])


def sheet():
    """What has to be read aloud, and how."""
    def numbers(kind):
        return ', '.join(number for number in NUMBERS if (NUMBER.fullmatch(number)[1] or '') == kind)
    sentences = '\n'.join(f'{i:2}. {sentence}' for i, sentence in enumerate(SENTENCES, 1))
    return f"""Zum Einsprechen für den Renningenieur

- Eine einzige Aufnahme genügt, zum Beispiel mit dem Handy, in einem ruhigen Raum.
- Ruhig mit Schwung, wie am Funk.
- Alles der Reihe nach, nach jedem Satz zwei Sekunden Pause.
- Beim Strich ( / ) kurz absetzen. Die Zahl dort ist nur ein Beispiel.
- Versprochen? Kurz warten, dann den ganzen Satz noch mal. Es zählt das letzte Mal.
- Eigene Worte sind erlaubt. Der Sinn muss bleiben, und beim Strich muss die Zahl stehen.

{sentences}

Zahlen, dazwischen jeweils kurz Pause

So, als ginge der Satz weiter („Auto 7 hält dich auf“):
{numbers('Auto ')}

So, als wäre der Satz zu Ende („Dein Sprit reicht bis Runde 7“):
{numbers('Runde ')}

So, als ginge der Satz weiter („7 müssen noch stoppen“):
{numbers('')}
"""


def main(argv):
    if len(argv) < 2:
        print(sheet())
        return
    path, name, *only = argv
    pieces = script(only)
    if re.search(r'[\\/:*?"<>|]', name) or set(only) - {name for _, name in pieces}:
        sys.exit(__doc__)
    try:
        sound = level(read(path))
    except ValueError as exc:
        sys.exit(f'{path}: {exc}')
    found, left = cut(sound, pieces)
    folder = FOLDER / name
    folder.mkdir(parents=True, exist_ok=True)
    kept = [(called, begin, end) for _, called, begin, end, _ in found if called and begin is not None]
    for called, begin, end in kept:
        write(folder / f'{called}.wav', piece_of(sound, begin, end))
    for piece, called, begin, _, doubt in found:
        if called and doubt:
            print(f'{called:9} „{piece}“ {doubt}' + ('' if begin is None else f' (bei {begin:.1f} s)'))
    voice = Voice(folder)
    write(folder / LISTEN, everything(voice))
    for begin, end in left:
        print(f'Weggelassen: {begin:.1f} bis {end:.1f} s')
    missing = [called for _, called in script() if called and called not in voice.pieces]
    print(f"{len(kept)} Stücke in {folder}. " + (f"Es fehlen noch: {', '.join(missing)}." if missing else 'Alles da.')
          + f' Zum Prüfen: {LISTEN}')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    main(sys.argv[1:])
