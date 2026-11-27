"""A fast first look at a shoot folder: sources, roles, thumbnails. No audio is decoded."""
from __future__ import annotations

import hashlib
import os
import re
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from .discover import RESULTS_FOLDER, discover
from .media import locate_tools, run

ACTION_CAM = r'(?:go ?pro|gpro|dji_|osmo|insta360|gh0|gx0|action)'
PICTURE_ROLES = ('wide', 'camera', 'insert', 'ignore')
SOUND_ROLES = ('master', 'mic', 'ignore')


def cache_dir() -> Path:
    base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local')
    folder = base / 'NihadSyncCut' / 'thumbs'
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def thumbnail(path: Path, duration: float, ffmpeg: str) -> str | None:
    """A small JPEG from a quarter of the way into a clip, cached by file identity."""
    stat = path.stat()
    key = hashlib.sha1(f'{path}|{stat.st_size}|{stat.st_mtime_ns}'.encode('utf8')).hexdigest()[:20]
    target = cache_dir() / f'{key}.jpg'
    if not target.is_file():
        at = min(max(0.0, duration * 0.25), 90.0)
        try:
            run([ffmpeg, '-nostdin', '-v', 'error', '-y', '-ss', f'{at:.2f}', '-i', path, '-frames:v', '1',
                 '-vf', 'scale=480:-2', '-q:v', '4', target])
        except (OSError, ValueError):
            return None
    return key if target.is_file() else None


def thumbnail_file(key: str) -> Path | None:
    if not key.isalnum():
        return None
    path = cache_dir() / f'{key}.jpg'
    return path if path.is_file() else None


def survey(root: str, check=lambda: None, progress=lambda *a: None) -> dict:
    """Describe every source in a folder so the user can confirm roles before the job."""
    folder = Path(root).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError('The media folder could not be found.')
    ffmpeg, probe = locate_tools()
    skipped: list = []
    clips, suggested = discover(folder, (folder / RESULTS_FOLDER).resolve(), probe, Fraction(25), skipped, check,
                                progress, lambda *_: None)

    sources: dict[str, dict] = {}
    for c in sorted(clips, key=lambda c: (c.group, str(c.path).casefold())):
        s = sources.setdefault(c.name, {
            'name': c.name, 'kind': 'picture' if c.width else 'sound', 'role': c.role, 'speaker': c.speaker,
            'files': [], 'duration': 0.0, 'channels': 0, 'fps': set(), 'size': '', 'thumb': None,
            'reason': c.classification, 'reference': c.reference, '_first': c})
        s['files'].append(c.path.name)
        s['duration'] += c.duration
        s['channels'] = max(s['channels'], len(c.channels))
        if c.width:
            s['fps'].add(float(c.fps))
            s['size'] = s['size'] or f'{c.width}×{c.height}'

    pictures = [s for s in sources.values() if s['kind'] == 'picture']
    with ThreadPoolExecutor(max_workers=4) as pool:
        keys = list(pool.map(lambda s: thumbnail(s['_first'].path, s['_first'].duration, ffmpeg), pictures))
    for s, key in zip(pictures, keys):
        s['thumb'] = key

    # Action cams in a multi-camera shoot are almost always behind-the-scenes coverage.
    if len(pictures) > 2:
        for s in pictures:
            if s['role'] == 'camera' and re.search(ACTION_CAM, ' '.join([s['name'], *s['files']]), re.I):
                s['role'] = 'insert'
                s['reason'] = 'Action camera'

    result = []
    for s in sources.values():
        s.pop('_first')
        s['fps'] = sorted(s['fps'])
        if s['reference']:
            s['role'] = 'ignore'  # music / effects: offered but not used for sync by default
        result.append(s)
    return {'root': str(folder), 'name': folder.name, 'mode': suggested, 'sources': result,
            'skipped': [{'file': Path(p).name, 'reason': r} for p, r in skipped]}
