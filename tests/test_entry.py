"""The entry point and every module must import: the packaged EXE fails hard if one does not."""
import importlib
import json
import pkgutil

import syncut
from syncut.__main__ import main


def test_every_module_imports():
    names = [m.name for m in pkgutil.iter_modules(syncut.__path__, 'syncut.')]
    assert 'syncut.__main__' in names and 'syncut.desktop' in names
    for name in names:
        importlib.import_module(name)


def test_check_writes_tools_to_a_file(tmp_path):
    out = tmp_path / 'check.json'
    assert main(['--check', '--out', str(out)]) == 0
    tools = json.loads(out.read_text(encoding='utf-8'))['media']
    assert tools[0].lower().endswith('ffmpeg.exe') and tools[1].lower().endswith('ffprobe.exe')


def test_broken_setup_is_logged_not_crashed(tmp_path):
    setup = tmp_path / 'Setup.json'
    setup.write_text('{"media_root": "D:\\quick"}', encoding='utf-8')  # \q is not a JSON escape
    assert main([str(setup)]) == 1
    logs = list(tmp_path.glob('SyncCut-*.log'))
    assert logs and 'could not read Setup.json' in logs[0].read_text(encoding='utf-8')
