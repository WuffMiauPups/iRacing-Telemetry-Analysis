"""Tools that need local files say which one is missing. Each runs in a
folder of its own with made-up stand-ins, so no local data is involved."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
CATALOG = 'docs/auto/evidence/run36_katalog.jsonl'
LOGS = 'Documents/iRacing/telemetry/*.ibt'
MODELS = ('cuda_results/scaling.npz', 'cuda_results/2_42.pt')


def run(cwd, code, path):
    env = dict(os.environ, PYTHONPATH=str(path), HOME=str(cwd), USERPROFILE=str(cwd),
               PYTHONDONTWRITEBYTECODE='1')
    return subprocess.run([sys.executable, '-c', code], cwd=cwd, env=env,
                          capture_output=True, text=True, timeout=60)


def put(path, text=''):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def transfer_check(tmp_path, *present):
    if CATALOG in present:
        put(tmp_path / CATALOG)
    if LOGS in present:
        put(tmp_path / 'Documents/iRacing/telemetry/made_up.ibt')
    if 'race_logs' in present:
        (tmp_path / 'race_logs').mkdir()
    return run(tmp_path, 'from engineer.replay.transfer_check import main; main()', REPO)


@pytest.mark.parametrize('absent', [CATALOG, LOGS, 'race_logs'])
def test_transfer_check_names_the_missing_input(tmp_path, absent):
    result = transfer_check(tmp_path, *({CATALOG, LOGS, 'race_logs'} - {absent}))
    assert result.returncode == 1
    assert result.stderr.strip() == f'Lokal fehlt: {absent}.'
    assert not (tmp_path / 'AI_Development').exists()


def test_transfer_check_names_all_missing_inputs_at_once(tmp_path):
    result = transfer_check(tmp_path)
    assert result.returncode == 1
    assert result.stderr.strip() == f'Lokal fehlt: {CATALOG}, {LOGS}, race_logs.'


def test_transfer_check_creates_its_output_folder(tmp_path):
    put(tmp_path / CATALOG)
    put(tmp_path / 'Documents/iRacing/telemetry/made_up.ibt')
    (tmp_path / 'race_logs').mkdir()
    # The unreadable stand-in yields no laps, so the fit is replaced.
    result = run(tmp_path, 'from engineer.replay import transfer_check as t\n'
                           't.validate = lambda items: len(items)\nt.main()', REPO)
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / 'AI_Development/LS07/transfer.json').read_text(encoding='utf-8'))
    assert (report['ibt'], report['counts'], report['result']) == (1, {'unreadable': 1}, 0)


def monza(tmp_path, torch=True, models=MODELS):
    script = tmp_path / 'engineer/replay/monza_fuel_live.py'
    script.parent.mkdir(parents=True)
    shutil.copy(REPO / 'engineer/replay/monza_fuel_live.py', script)
    root = tmp_path / 'AI_Development'
    for name in models:
        put(root / name)
    if 'cuda_results/scaling.npz' in models:
        import numpy as np
        np.savez(root / 'cuda_results/scaling.npz', mu=0)
    if torch:
        put(root / 'Benchmark/packages/torch/__init__.py',
            'from unittest.mock import MagicMock\n'
            'nn, load, set_num_threads = MagicMock(), MagicMock(), MagicMock()\n')
    stubs = tmp_path / 'stubs'
    put(stubs / 'irsdk.py', 'class IRSDK:\n'
                            '    def startup(self): return False\n'
                            '    def shutdown(self): pass\n')
    put(stubs / 'telemetry/__init__.py')
    put(stubs / 'telemetry/tick_source.py', 'class TickReader:\n'
                                            '    def stop(self): pass\n')
    # An installed torch must not stand in for the one in the test folder.
    code = ('import sys, runpy, numpy\nfrom pathlib import Path\n'
            "sys.path[:] = [p for p in sys.path if not (Path(p) / 'torch').is_dir()]\n"
            f"sys.argv = ['monza_fuel_live', 'new_run']\nrunpy.run_path({str(script)!r})")
    return run(tmp_path, code, stubs), root


@pytest.mark.parametrize('torch, models, named', [
    (False, MODELS, 'Benchmark/packages (torch)'),
    (True, MODELS[1:], 'cuda_results/scaling.npz'),
    (True, MODELS[:1], 'cuda_results/2_42.pt'),
    (False, (), 'Benchmark/packages (torch), cuda_results/scaling.npz, cuda_results/2_42.pt'),
])
def test_monza_tool_names_the_missing_file(tmp_path, torch, models, named):
    result, root = monza(tmp_path, torch, models)
    assert result.returncode == 1
    assert result.stderr.strip() == f'Lokal fehlt in AI_Development: {named}.'
    assert not (root / 'LS06').exists()


def test_monza_tool_creates_its_output_folder(tmp_path):
    result, root = monza(tmp_path)
    assert result.returncode == 0, result.stderr
    health = json.loads((root / 'LS06/new_run/fuel_health.json').read_text(encoding='utf-8'))
    # No sim is connected, so the tool records that and ends as before.
    assert health['phase'] == 'error'
    assert 'ir.startup()' in health['error']
