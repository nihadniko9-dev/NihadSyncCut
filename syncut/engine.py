"""The full job: validate settings, discover, analyse, sync, edit and export."""
from __future__ import annotations

import csv
from dataclasses import replace
import datetime as dt
import hashlib
import json
import os
import re
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
from pathlib import Path

from .discover import RESULTS_FOLDER, discover
from .export_fcp7 import write_xml
from .media import (FRAME_RATES, MEDIA_EXTENSIONS, PALETTE, Clip, decode, locate_tools, read_probe, release_maps,
                    sound_quality)
from .speech import Detector, local_speech
from .voices import Embedder
from .sync import fingerprint, place
from .timeline import make_edit, make_master, mixed_analysis, sound_routes

MODES = ('auto', 'programme', 'podcast', 'master')
ROLES = ('camera', 'wide', 'insert', 'master', 'mic')
LIMITS = [('pre', 5, (0, 30)), ('post', 1, (0, 20)), ('min_gap', 1, (0, 60)), ('min_shot', 2.5, (0.5, 30))]


def safe_name(value: str) -> str:
    """A string that is always a valid Windows folder name."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', value).strip(' .')[:74]
    if not s:
        return 'Nihad Project'
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)', s, re.I):
        s = 'Project ' + s
    return s


def _folder(raw, key) -> str:
    return str(raw.get(key) or '').strip().strip('"')


def validate(raw: dict) -> dict:
    """Normalise user settings; raise ValueError with a readable message."""
    cfg = dict(raw)
    folder = _folder(raw, 'media_root')
    root = None
    if folder:
        root = Path(folder).expanduser().resolve()
        if not root.is_dir():
            raise ValueError('The media folder could not be found.')
        cfg['media_root'] = str(root)

    output = _folder(raw, 'out')
    if output:
        out = Path(output).expanduser().resolve()
        if not out.is_dir():
            raise ValueError('Choose an existing output folder.')
        cfg['out'] = str(out)
    elif folder:
        cfg['out'] = ''
    else:
        raise ValueError('Choose an existing output folder.')

    cfg['name'] = str(raw.get('name') or '').strip() or ((root.name or 'Nihad Project') if root else '')
    if not cfg['name']:
        raise ValueError('Project name is required.')

    mode = cfg.get('mode', 'auto' if folder else 'programme')
    if mode not in (MODES if folder else MODES[1:]):
        raise ValueError('Invalid edit mode')
    cfg['mode'] = mode
    for key, default, (low, high) in LIMITS:
        value = float(cfg.get(key, default))
        if not low <= value <= high:
            raise ValueError('Invalid value for ' + key)
        cfg[key] = value

    fps = cfg.get('fps', 'auto')
    cfg['fps'] = str(fps)
    cfg['trust_tc'] = cfg.get('trust_tc') is True
    if fps != 'auto' and Fraction(str(fps)) not in FRAME_RATES:
        raise ValueError('Unsupported timeline frame rate')

    if folder:
        cfg.pop('sources', None)
        return cfg

    cfg.pop('media_root', None)
    cfg['sources'] = [dict(r) for r in cfg.get('sources', [])]
    names = set()
    for index, source in enumerate(cfg['sources']):
        source['name'] = str(source.get('name', '')).strip()
        source['path'] = str(source.get('path', '')).strip().strip('"')
        source['speaker'] = str(source.get('speaker', '')).strip()
        source['channel'] = int(source.get('channel', 0))
        source['color'] = int(source.get('color', index)) % len(PALETTE)
        if not source['name'] or source['name'].casefold() in names:
            raise ValueError('Give each source folder a distinct name.')
        names.add(source['name'].casefold())
        if source.get('role') not in ROLES or source['channel'] < 0:
            raise ValueError('Invalid source role/channel')
        if not source['path'] or not Path(source['path']).exists():
            raise ValueError('Source path not found: ' + source['name'])
        source['path'] = str(Path(source['path']).resolve())
    if not any(s['role'] in ('wide', 'camera') for s in cfg['sources']):
        raise ValueError('Add at least one main camera.')
    return cfg


def write_json(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def read_manual(sources, probe, rate, skipped, check, progress) -> list[Clip]:
    """Clips from user-defined sources (each a file or folder with a fixed role)."""
    inputs = []
    for index, source in enumerate(sources):
        check()
        root = Path(source['path'])
        if root.is_file():
            files = [root]
        else:
            files = sorted((p for p in root.rglob('*') if p.is_file() and p.suffix.lower() in MEDIA_EXTENSIONS),
                           key=lambda p: str(p).casefold())
        if not files:
            skipped.append((str(root), 'No supported media found'))
        inputs.extend((index, source, path) for path in files)

    camera_owner: dict[Path, str] = {}
    clips = []
    for uid, (index, source, path) in enumerate(inputs, 1):
        check()
        path = path.resolve()
        progress('scan', uid, len(inputs), path.name)
        picture = source['role'] in ('camera', 'wide', 'insert')
        if picture and path in camera_owner:
            raise ValueError(f'{path.name} appears in both {camera_owner[path]} and {source["name"]}. '
                             'Select non-overlapping camera folders.')
        clip = Clip(path, index, source['name'], source['role'], source['speaker'], source['channel'], '',
                    source['color'], uid)
        try:
            read_probe(clip, probe, rate, check=check)
        except InterruptedError:
            raise
        except (ValueError, OSError) as error:
            skipped.append((str(path), str(error)))
            continue
        if picture:
            camera_owner[path] = source['name']
        clips.append(clip)
    return clips


def analyse_audio(clips, ffmpeg, temp, check, progress, workers=None) -> None:
    """Decode and fingerprint every clip using a small pool of ffmpeg processes."""
    workers = workers or max(1, min(4, (os.cpu_count() or 2) - 1))
    done = 0
    lock = threading.Lock()

    def work(clip):
        nonlocal done
        check()
        try:
            decode(clip, ffmpeg, temp, check)
        except (OSError, ValueError) as error:
            clip.warnings.append('Audio decode: ' + str(error))
        if clip.pcm is not None:
            clip.feat = fingerprint(clip.pcm)
            clip.quality = sound_quality(clip.pcm)
        with lock:
            done += 1
            progress('audio', done, len(clips), clip.path.name)

    progress('audio', 0, len(clips), '')
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(work, c) for c in clips]
        try:
            for future in as_completed(futures):
                future.result()
        except BaseException:
            for future in futures:
                future.cancel()
            raise


ASSIGNABLE = ('wide', 'camera', 'insert', 'master', 'mic', 'ignore')


def apply_roles(clips, roles: dict, skipped: list) -> list[Clip]:
    """Apply the user's per-source roles to discovered clips.

    roles: {source name: {'role': ..., 'speaker': ..., 'channels': {'1': 'Host', '2': 'Guest'}}}
    'channels' turns individual audio channels of a source into speaker microphones,
    e.g. two lavaliers recorded split onto a camera's CH1 and CH2.
    """
    wanted = {str(k).casefold(): v for k, v in roles.items() if isinstance(v, dict)}
    kept = []
    next_group = max((c.group for c in clips), default=-1) + 1
    next_uid = max((c.uid for c in clips), default=0) + 1
    channel_groups: dict = {}
    for c in clips:
        choice = wanted.get(c.name.casefold())
        if not choice:
            kept.append(c)
            continue
        role = choice.get('role', c.role)
        if role not in ASSIGNABLE:
            raise ValueError(f'Unknown role for {c.name}: {role}')
        if role == 'ignore':
            skipped.append((str(c.path), 'Ignored by your source settings.'))
            continue
        if role in ('wide', 'camera', 'insert') and not c.width:
            raise ValueError(f'{c.name} has no picture, so it cannot be a camera.')
        c.role = role
        c.speaker = str(choice.get('speaker', c.speaker) or '').strip()
        c.reference = False
        c.classification = 'Set in source settings'
        kept.append(c)
        for number, speaker in (choice.get('channels') or {}).items():
            number, speaker = int(number), str(speaker).strip()
            if not speaker:
                continue
            if not 1 <= number <= len(c.channels):
                raise ValueError(f'{c.name} has no audio channel {number}.')
            key = (c.name.casefold(), number)
            if key not in channel_groups:
                channel_groups[key] = next_group
                next_group += 1
            mic = replace(c, role='mic', speaker=speaker, channel=number, selected=[number - 1],
                          name=f'{c.name} · Ch {number}', group=channel_groups[key], uid=next_uid,
                          color=(c.color + number) % len(PALETTE), warnings=[], speech=[],
                          classification=f'Channel {number} of {c.name}: {speaker} microphone')
            mic.audio_lead = mic.channels[number - 1][3] - mic.video_start
            next_uid += 1
            kept.append(mic)
    return kept


def _voice_chooser(cfg, clips, review):
    """Wrap the interactive voice review so a saved, unchanged assignment is reused."""
    def choose(samples, names):
        key = ([(str(c.path), c.path.stat().st_size, c.path.stat().st_mtime_ns, c.group, c.channel, c.role,
                 c.speaker) for c in clips],
               [(s['id'], s['clip'], s['at']) for s in samples], names)
        signature = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode('utf8')).hexdigest()
        saved = cfg.get('voice_assignment', {})
        if saved.get('signature') == signature and any(saved.get('mapping', {}).values()):
            return saved['mapping']
        chosen = review(samples, names) or {}
        if any(chosen.values()):
            cfg['voice_assignment'] = {'signature': signature, 'mapping': chosen}
        else:
            cfg.pop('voice_assignment', None)
        return chosen
    return choose


def _sequence_info(seq, file) -> dict:
    info = {'name': seq.name, 'file': file, 'frames': seq.duration, 'marks': seq.marks}
    for kind, tracks in (('video', seq.video), ('audio', seq.audio)):
        info[kind] = [{'name': tracks[k]['name'], 'enabled': tracks[k]['enabled'],
                       'items': [{'id': v['clip'].uid, 'start': v['start'], 'end': v['end'], 'src': v['src'],
                                  'channel': v['ch']} for v in tracks[k]['items']]}
                      for k in sorted(tracks)]
    return info


def _media_entry(c: Clip, rate) -> dict:
    return {'id': c.uid, 'path': str(c.path), 'group': c.name, 'role': c.role, 'speaker': c.speaker,
            'method': c.method, 'position': round(c.start * float(rate)), 'duration': c.duration, 'scale': c.scale,
            'source_fps': str(c.fps), 'timecode': c.tc, 'date': c.created, 'tail': c.tail,
            'color': PALETTE[c.color][0], 'label': PALETTE[c.color][1], 'warnings': c.warnings,
            'classification': c.classification, 'reference': c.reference}


def _write_report(path: Path, clips, skipped, rate) -> None:
    with path.open('w', newline='', encoding='utf-8-sig') as file:
        w = csv.writer(file)
        w.writerow(['Source', 'File', 'Timeline frame', 'Sync evidence', 'Notes', 'Role', 'Classification'])
        for c in sorted(clips, key=lambda x: x.start):
            w.writerow([c.name, str(c.path), round(c.start * float(rate)), c.method, ' | '.join(c.warnings),
                        c.role, c.classification])
        for p, reason in skipped:
            w.writerow(['Skipped', p, '', 'Review', reason, '', ''])


def clean_stale_temp(max_age_hours: float = 12) -> None:
    """Remove analysis folders left behind by runs that were killed (never touches media)."""
    import shutil
    import time
    limit = time.time() - max_age_hours * 3600
    for folder in Path(tempfile.gettempdir()).glob('NihadSyncCut-*'):
        try:
            if folder.is_dir() and folder.stat().st_mtime < limit:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass


def build(raw, log=print, review=lambda samples, names: {}, check=lambda: None, progress=lambda *a: None) -> dict:
    """Run a complete job and return a summary for the interface."""
    cfg = validate(raw)
    ffmpeg, probe = locate_tools()
    clean_stale_temp()
    rate = Fraction(cfg['fps']) if cfg['fps'] != 'auto' else Fraction(25)
    setup = dict(cfg)
    automatic = bool(cfg.get('media_root'))
    outroot = Path(cfg['out']) if cfg['out'] else Path(cfg['media_root']) / RESULTS_FOLDER
    skipped: list = []
    voice_map: dict = {}
    run_id = uuid.uuid4().hex[:6]
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')

    # 1. Find and describe every source.
    progress('scan', 0, 0, '')
    if automatic:
        clips, suggested = discover(Path(cfg['media_root']), outroot.resolve(), probe, rate, skipped, check,
                                    progress, log)
        clips = apply_roles(clips, cfg.get('roles') or {}, skipped)
        if cfg['mode'] == 'auto':
            cfg['mode'] = 'podcast' if sum(bool(c.speaker) for c in clips if c.role == 'camera') > 1 else suggested
    else:
        clips = read_manual(cfg['sources'], probe, rate, skipped, check, progress)
    cameras = [c for c in clips if c.role in ('wide', 'camera')]
    if not cameras:
        raise ValueError('No readable camera picture. ' + ' / '.join(reason for _, reason in skipped[:2]))
    hero = min(cameras, key=lambda c: (c.role != 'wide', -c.duration, c.uid)) if automatic else cameras[0]
    if cfg['fps'] == 'auto':
        rate = hero.fps
    check()

    if not cfg['out']:
        try:
            outroot.mkdir(exist_ok=True)
        except OSError as error:
            raise ValueError('Could not create SyncCut Results. Choose a writable output folder in settings.') from error
    detector = Detector() if cfg['mode'] != 'master' else None
    dest = outroot / f'{safe_name(cfg["name"])} - {stamp}-{run_id}'

    with tempfile.TemporaryDirectory(prefix='NihadSyncCut-') as tmp, \
            tempfile.TemporaryDirectory(prefix='.syncut-', dir=outroot) as stage:
        temp = Path(tmp)
        out = Path(stage) / 'job'
        out.mkdir()
        try:
            # 2. Decode analysis audio, several files at once.
            for c in clips:
                if not c.width:
                    c.fps = rate
            analyse_audio([c for c in clips if not c.reference], ffmpeg, temp, check, progress)

            def status(message):
                check()
                log(message)

            # 3. Sync.
            matches = place(clips, cfg['trust_tc'], rate, status, automatic=automatic, check=check, progress=progress)
            routes = sound_routes(clips, automatic)

            # 4. Edit.
            progress('edit', 0, 0, '')
            sequences = [make_master(cfg['name'], clips, rate, routes, automatic)]
            if cfg['mode'] != 'master':
                analyse = {c for _, _, sources in routes for c in sources} | {
                    c for c in clips if c.role == 'mic' and not c.tail}
                for index, c in enumerate(sorted(analyse, key=lambda x: x.uid), 1):
                    check()
                    progress('edit', index, len(analyse), c.path.name)
                    local_speech(c, detector)
                turns = {}
                if cfg['mode'] == 'podcast':
                    if not automatic:
                        # A named camera is a speaker angle. Wide angles remain a fallback.
                        for c in clips:
                            if c.role in ('camera', 'mic') and not c.speaker:
                                c.speaker = c.name
                    speakers = list(dict.fromkeys(c.speaker for c in clips if c.role in ('camera', 'wide') and c.speaker))
                    if speakers:  # voices on mixed sound still need telling apart
                        turns, voice_map = mixed_analysis(routes, clips, speakers, temp,
                                                          _voice_chooser(cfg, clips, review), status,
                                                          embedder=Embedder())
                sequences.append(make_edit(cfg, clips, rate, routes, turns, voice_map))

            # 5. Export.
            check()
            progress('export', 0, 0, '')
            log('Writing editable timelines…')
            files = write_xml(out, cfg, clips, sequences, hero.width, hero.height)
            vad = detector.name if detector else ''
            report = {'format': 1, 'name': cfg['name'], 'run': run_id, 'fps': str(rate), 'width': hero.width,
                      'height': hero.height, 'mode': cfg['mode'], 'media_root': cfg.get('media_root', ''),
                      'sequences': [_sequence_info(s, f) for s, f in zip(sequences, files)],
                      'media': [_media_entry(c, rate) for c in clips], 'audio_matches': matches,
                      'voice_map': voice_map, 'vad': vad, 'skipped': skipped}
            if automatic:
                setup['detected_mode'] = cfg['mode']
            else:
                setup = cfg
            write_json(out / 'Project.syncut.json', report)
            write_json(out / 'Setup.json', setup)
            _write_report(out / 'Sync_Report.csv', clips, skipped, rate)
            check()
            os.rename(out, dest)  # results appear all at once, never half-written
        finally:
            release_maps(clips)

    needs_review = [c for c in clips if c.warnings or 'review' in c.method.lower()]
    review_items = [{'file': c.path.name, 'note': ' / '.join([c.method, *c.warnings])} for c in needs_review]
    review_items.extend({'file': Path(path).name, 'note': reason} for path, reason in skipped)
    edit_checks = [m for m in sequences[1].marks if m['color'] == 'Yellow'] if len(sequences) > 1 else []
    return {'dir': str(dest), 'name': cfg['name'], 'run': run_id, 'clips': len(clips),
            'video': sum(bool(c.width) for c in clips), 'audio': sum(not c.width for c in clips),
            'matches': len(matches), 'inserts': sum(c.tail and c.role == 'insert' for c in clips),
            'skipped': len(skipped), 'reviews': len(needs_review), 'review_items': review_items[:16],
            'edit_checks': len(edit_checks), 'edit_review': edit_checks[:16],
            'vad': vad, 'mode': cfg['mode'], 'timelines': len(sequences), 'fps': float(rate),
            'synced': sum(not c.tail and c.method in ('Waveform', 'Reference', 'Same media', 'Shared timecode')
                          for c in clips)}
