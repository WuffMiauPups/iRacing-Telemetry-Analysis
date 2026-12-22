"""Setups of made-up recordings; every expected line is written out by hand."""
import hashlib
import json

import pytest

import tests.test_continuity as recordings
from engineer.aero.setups import assignment, differences, main, setup_hash
from tests.test_aero_windows import KINDS, lap, numbered
from tests.test_continuity import write_ibt

TEXT = """---
WeekendInfo:
 TrackName: {track}
DriverInfo:
 DriverCarIdx: 0
 DriverSetupName: {name}
 Drivers:
 - CarIdx: 0
   CarPath: {car}
CarSetup:
 UpdateCount: {count}
 Chassis:
  Front:
   ArbBlades: 3
  Rear:
   WingAngle: 10 deg
   ArbBlades: {blades}
{extra} Tires:
  LeftFront:
   LastHotPressure: {count} kPa
"""


@pytest.fixture
def save(monkeypatch):
    def write(path, rows=None, track='testring', car='testcar', name='base.sto', blades=4,
              extra='', count=1):
        rows = rows or numbered(lap(0), lap(1), lap(2))     # only lap 1 has both lines
        monkeypatch.setattr(recordings, 'drive', lambda i: rows[i])
        write_ibt(path, range(len(rows)), channels={k: (v, 1) for k, v in KINDS.items()},
                  info=TEXT.format(track=track, car=car, name=name, blades=blades, extra=extra,
                                   count=count).encode())
    return write


def test_only_what_differs_is_listed():
    first = {'A / Wing': '10', 'A / Blades': '3', 'B / Gap': '14 mm', 'C / Only': 'x'}
    second = {'D / New': 'y', 'B / Gap': '15 mm', 'A / Blades': '3', 'A / Wing': '10'}
    assert differences(first, second) == [('B / Gap', '14 mm', '15 mm'), ('C / Only', 'x', None),
                                          ('D / New', None, 'y')]
    assert differences(first, dict(first)) == []


def test_command_line_compares_two_recordings(tmp_path, save, capsys):
    one, two, bare = (tmp_path / f'{name}.ibt' for name in ('one', 'two', 'bare'))
    # Count and hot pressure differ as well, but they are readings, not settings.
    save(one, count=1)
    save(two, blades=6, count=2, extra='   Spring: 190 N/mm\n')
    assert main([str(one), str(two)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        '[1] one.ibt', '[2] two.ibt', 'Verschiedene Einstellungen: 2',
        '  Chassis / Rear / ArbBlades: [1] 4 · [2] 6',
        '  Chassis / Rear / Spring: [1] fehlt · [2] 190 N/mm']
    assert main([str(one), str(one)]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == 'Verschiedene Einstellungen: 0'

    write_ibt(bare, range(3))
    assert main([str(one), str(bare)]) == 1
    assert 'Keine Einstellungen in bare.ibt' in capsys.readouterr().out


def test_assignment_of_a_folder(tmp_path, save, capsys):
    save(tmp_path / 'b.ibt')
    (tmp_path / 'sub').mkdir()
    save(tmp_path / 'sub' / 'c.ibt', name='wet.sto', blades=6,
         # Laps 1 and 2 lie between lines, lap 2 through the pit lane.
         rows=numbered(lap(0), lap(1), lap(2, {5: {'OnPitRoad': True}}), lap(3), lap(4)))
    save(tmp_path / 'a.ibt', track='elsewhere')
    save(tmp_path / 'd.ibt', car='othercar')
    (tmp_path / 'e.ibt').write_bytes(b'cut off')

    def digest(blades):
        settings = [['Chassis / Front / ArbBlades', '3'], ['Chassis / Rear / ArbBlades', blades],
                    ['Chassis / Rear / WingAngle', '10 deg']]
        return hashlib.sha256(json.dumps(settings).encode()).hexdigest()[:12]

    # Third recording: laps 1 and 3, because lap 4 has no line behind it.
    found = assignment(tmp_path, 'testcar', 'testring')
    assert found == [
        {'name': 'b.ibt', 'setup': 'base.sto', 'hash': digest('4'), 'laps': 1, 'error': ''},
        {'name': 'e.ibt', 'setup': '', 'hash': None, 'laps': None,
         'error': 'IBT-Kopf unvollständig'},
        {'name': 'sub/c.ibt', 'setup': 'wet.sto', 'hash': digest('6'), 'laps': 2, 'error': ''}]
    assert setup_hash({}) is None

    assert main([str(tmp_path), '--auto', 'testcar', '--strecke', 'testring']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].split() == [digest('4'), '1', 'base.sto', '·', 'b.ibt']
    assert lines[2] == 'nicht lesbar: e.ibt: IBT-Kopf unvollständig'
    assert lines[3].split() == [digest('6'), '2', 'wet.sto', '·', 'sub/c.ibt']
    assert lines[4] == 'Aufzeichnungen: 2 · verschiedene Setups: 2 · volle Runden: 3'


def test_command_line_needs_two_files_or_a_folder_with_filters(tmp_path, save):
    save(tmp_path / 'a.ibt')
    for argv in ([str(tmp_path)], [str(tmp_path), '--auto', 'testcar'], [str(tmp_path / 'a.ibt')]):
        with pytest.raises(SystemExit):
            main(argv)
    assert main([str(tmp_path), str(tmp_path / 'a.ibt'),
                 '--auto', 'testcar', '--strecke', 'testring']) == 1
