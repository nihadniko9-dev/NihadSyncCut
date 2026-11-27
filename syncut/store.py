"""Small per-user state: interface preferences and recent projects (in %APPDATA%)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

LANGUAGES = ('ku', 'en')


def _folder() -> Path:
    base = Path(os.environ.get('APPDATA') or Path.home() / 'AppData/Roaming')
    folder = base / 'NihadSyncCut'
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _read(name: str, default):
    try:
        return json.loads((_folder() / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def _write(name: str, value) -> None:
    path = _folder() / name
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(temp, path)


def settings() -> dict:
    value = _read('settings.json', {})
    if value.get('lang') not in LANGUAGES:
        value['lang'] = 'ku'
    return value


def save_settings(changes: dict) -> dict:
    value = settings()
    if changes.get('lang') in LANGUAGES:
        value['lang'] = changes['lang']
    _write('settings.json', value)
    return value


def recent(limit: int = 8) -> list[dict]:
    items = [r for r in _read('recent.json', []) if isinstance(r, dict) and r.get('root')]
    return [dict(r, exists=Path(r['root']).is_dir(), result_exists=Path(r.get('result', '')).is_dir())
            for r in items[:limit]]


def remember(cfg: dict, result: dict) -> None:
    """Keep the last projects with the roles used, so a shoot can be re-run in one click."""
    root = cfg.get('media_root')
    if not root:
        return
    items = [r for r in _read('recent.json', []) if isinstance(r, dict) and r.get('root') != root]
    items.insert(0, {'root': root, 'name': cfg.get('name', ''), 'mode': result.get('mode'), 'roles': cfg.get('roles', {}),
                     'result': result.get('dir'), 'clips': result.get('clips'), 'time': int(time.time())})
    _write('recent.json', items[:20])
