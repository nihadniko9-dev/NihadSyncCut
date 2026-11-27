"""Create a new DaVinci Resolve project from a finished Nihad SyncCut job.

Uses Resolve's local scripting API (Resolve Studio, External scripting = Local).
"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

_dll_handles = []  # keep add_dll_directory handles alive


def connect():
    modules = (Path(os.environ.get('PROGRAMDATA', 'C:/ProgramData'))
               / 'Blackmagic Design/DaVinci Resolve/Support/Developer/Scripting/Modules')
    sys.path.insert(0, str(modules))
    program = Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'Blackmagic Design/DaVinci Resolve'
    if program.is_dir():
        os.environ.setdefault('RESOLVE_SCRIPT_LIB', str(program / 'fusionscript.dll'))
        if hasattr(os, 'add_dll_directory'):
            _dll_handles.append(os.add_dll_directory(str(program)))
    try:
        import DaVinciResolveScript as api
        app = api.scriptapp('Resolve')
    except (ImportError, OSError) as error:
        raise RuntimeError('Resolve scripting is unavailable. Import each timeline XML from Resolve instead.') from error
    if not app:
        raise RuntimeError('Open DaVinci Resolve Studio, then enable Preferences > System > General > '
                           'External scripting using > Local. Retry, or use File > Import > Timeline with the XML files.')
    return app


def _unique_name(manager, name: str) -> str:
    existing = set(manager.GetProjectListInCurrentFolder() or [])
    candidate, number = name, 1
    while candidate in existing:
        number += 1
        candidate = f'{name} ({number})'
    return candidate


def _frame_rate_text(fps: Fraction) -> str:
    if fps.denominator == 1:
        return str(int(fps))
    return str(round(float(fps), 3)).rstrip('0').rstrip('.')


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def create_project(job, app=None) -> dict:
    job = Path(job)
    data = json.loads((job / 'Project.syncut.json').read_text(encoding='utf8'))
    app = app or connect()
    manager = app.GetProjectManager()
    name = _unique_name(manager, data['name'])
    project = manager.CreateProject(name)
    if not project:
        raise RuntimeError('Resolve could not create the new project. Check the current project library.')

    pool = project.GetMediaPool()
    root = pool.GetRootFolder()
    folders = {}
    notes = []
    for key, value in [('timelineFrameRate', _frame_rate_text(Fraction(data['fps']))),
                       ('timelineResolutionWidth', data['width']),
                       ('timelineResolutionHeight', data['height'])]:
        project.SetSetting(key, str(value))

    for media in data['media']:
        label = media['group']
        if label not in folders:
            folders[label] = pool.AddSubFolder(root, label)
        if folders[label]:
            pool.SetCurrentFolder(folders[label])
        items = pool.ImportMedia([media['path']]) or []
        if not items:
            notes.append('Check media import: ' + media['path'])
        for item in items:
            item.SetClipColor(media['color'])
    pool.SetCurrentFolder(root)

    by_id = {m['id']: m for m in data['media']}
    created = []
    for info in data['sequences']:
        timeline = pool.ImportTimelineFromFile(str(job / info['file']), {
            'timelineName': info['name'], 'importSourceClips': False,
            'sourceClipsFolders': [f for f in folders.values() if f]})
        if not timeline:
            manager.SaveProject()
            raise RuntimeError('Resolve could not import ' + info['file'] + '. The XML exports are in the result folder.')
        created.append(timeline)
        project.SetCurrentTimeline(timeline)
        first = timeline.GetStartFrame()

        for kind in ('video', 'audio'):
            for i, track in enumerate(info[kind], 1):
                if i > timeline.GetTrackCount(kind):
                    notes.append('Missing track: ' + track['name'])
                    continue
                timeline.SetTrackName(kind, i, track['name'])
                expected = {int(v['start']): v for v in track['items']}
                checked = set()
                for item in timeline.GetItemListInTrack(kind, i) or []:
                    frame = int(round(item.GetStart() - first))
                    entry = expected.get(frame)
                    if not entry:
                        continue
                    media = by_id[entry['id']]
                    item.SetClipColor(media['color'])
                    checked.add(frame)
                    pool_item = item.GetMediaPoolItem()
                    actual = pool_item.GetClipProperty('File Path') if pool_item else ''
                    if not actual or not _same_path(actual, media['path']):
                        notes.append(f'Check relink: {track["name"]} at {frame}')
                if len(checked) != len(expected):
                    notes.append(f'Check edit positions: {track["name"]} ({len(checked)}/{len(expected)})')

        by_frame = defaultdict(list)
        for m in info['marks']:
            by_frame[m['frame']].append(m)
        imported = timeline.GetMarkers() or {}
        for frame, marks in by_frame.items():
            # Resolve allows one marker per frame: keep every label in its note.
            if frame in imported:
                timeline.DeleteMarkerAtFrame(frame)
            main = next((m for m in marks if m['name'] == 'INSERTS · REVIEW'),
                        next((m for m in marks if m['color'] == 'Yellow'), marks[0]))
            note = '\n'.join((m['name'] + ' — ' + m['note']).strip(' —') for m in marks)
            color = 'Sand' if main['color'] == 'Orange' else main['color']
            if not timeline.AddMarker(frame, color, main['name'], note, 1, 'NihadSyncCut'):
                notes.append(f'Check marker at frame {frame}: ' + main['name'])

    if not manager.SaveProject():
        raise RuntimeError('Resolve assembled the timelines but could not save the project.')
    return {'project': name, 'timelines': len(created), 'notes': list(dict.fromkeys(notes))}
