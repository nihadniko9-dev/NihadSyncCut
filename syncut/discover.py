"""Inventory a shoot folder and infer each file's role from its streams and names."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .media import MEDIA_EXTENSIONS, PALETTE, Clip, picture_stream, probe_media, read_probe

RESULTS_FOLDER = 'SyncCut Results'
STILL_EXTENSIONS = set(
    '.jpg .jpeg .png .heic .heif .webp .tiff .tif .bmp .gif .dng .cr2 .cr3 .nef .arw .svg .psd .exr .avif'.split())

# Name hints in English, Sorani and Badini. Matched against lower-cased folder + file names.
INSERT = r'\b(?:b[ _.-]*roll|inserts?|cutaways?|ئینسێرت|ئینسەرت)\b'
WIDE = r'\b(?:wide|overview|گشتی|گشتى)\b'
MASTER = r'\b(?:master|mix(?:ed|down)?|recorder|production sound|دەنگی سەرەکی|دەنگێ سەرەکی)\b'
MIC = r'\b(?:mics?|microphones?|lavs?|lavaliers?|مایک|مایکرۆفۆن)\b'
CAMERA = r'\b(?:cams?|cameras?|کامێرا|کامیرا)\b'
REFERENCE = (r'\b(?:music|sound effects?|sfx|soundtracks?|مۆسیقا|میوزیک|score|ambience|room tone|'
             r'voice[ _-]*over|vox)\b')
PODCAST = r'\b(?:podcasts?|پۆدکاست|پادکاست)\b'
GENERIC_FOLDERS = {'media', 'footage', 'video', 'videos', 'audio', 'sound', 'assets', 'dcim', 'private',
                   'clips', 'card', 'contents', 'stream', 'm4root', '100media'}


def words(name: str) -> str:
    return re.sub(r'[_.-]+', ' ', name.casefold()).strip()


def inventory(root: Path, output: Path, skipped: list, check):
    """Yield every media file under root, skipping our own result folders."""
    def scan_error(error):
        skipped.append((str(error.filename or root), str(error)))

    visited = set()
    for directory, folders, files in os.walk(root, onerror=scan_error):
        check()
        folder = Path(directory)
        resolved = folder.resolve()
        generated = 'Project.syncut.json' in files and 'Premiere_Project.xml' in files
        if (resolved in visited or not resolved.is_relative_to(root)
                or (folder != root and (resolved == output or generated))):
            folders.clear()
            continue
        visited.add(resolved)
        folders[:] = sorted((f for f in folders if not f.startswith('.')), key=str.casefold)
        for name in sorted(files, key=str.casefold):
            check()
            path = folder / name
            ext = path.suffix.lower()
            if ext in MEDIA_EXTENSIONS:
                yield path
            elif ext in STILL_EXTENSIONS:
                skipped.append((str(path), 'Still image or graphic; import in the editor to place it.'))


def source_label(parts, stem: str, picture: bool) -> str:
    """A human name for the source a file belongs to (usually its camera/mic folder)."""
    parents = [p for p in parts if words(p) not in GENERIC_FOLDERS]
    prefix = re.sub(r'[\s_.-]*\d+$', '', stem).strip(' _.-')
    pattern = CAMERA if picture else MIC
    if any(re.search(pattern, words(p)) for p in parents):
        return ' / '.join(parents)
    tagged = re.match(r'(?i)^((?:cam(?:era)?|mic|lav)[ _.-]+[^\W_]+)', stem)
    if tagged and re.search(pattern, words(tagged[1])):
        return tagged[1]
    if parents:
        return ' / '.join(parents)
    if picture and prefix.casefold() in ('dsc', 'dscf', 'img', 'mvi', 'gx', 'gh', 'dji', 'c', 'clip', 'video', ''):
        return 'Camera footage'
    if not picture and prefix.casefold() in ('audio', 'sound', 'rec', 'track', 'zoom', 'take', ''):
        return 'External audio'
    return prefix or stem


def speaker_key(label: str, pattern: str) -> str:
    """'Cam Sara' -> 'sara', so it can be paired with 'Mic Sara'."""
    for part in reversed(label.split(' / ')):
        name = words(part)
        if re.search(pattern, name):
            return ' '.join(re.sub(pattern, ' ', name).split())
    return ''


def classify(text: str, picture: bool) -> tuple[str, bool, int, str]:
    """Return (role, is_reference, priority, reason) for one file."""
    if picture:
        role = 'insert' if re.search(INSERT, text) else 'wide' if re.search(WIDE, text) else 'camera'
        reason = {'insert': 'Picture stream and B-roll name', 'wide': 'Picture stream and wide-angle name',
                  'camera': 'Picture stream'}[role]
        return role, False, 0, reason
    reference = bool(re.search(REFERENCE, text))
    role = 'mic' if not reference and re.search(MIC, text) else 'master'
    priority = 0 if re.search(MASTER, text) else 1
    if reference:
        reason = 'Supplemental audio name'
    elif role == 'mic':
        reason = 'Audio stream and microphone name'
    elif priority == 0:
        reason = 'Audio stream and recorder/mix name'
    else:
        reason = 'External audio stream'
    return role, reference, priority, reason


def discover(root: Path, output: Path, probe: str, rate, skipped: list, check, progress, log):
    """Probe every file and build Clips. Returns (clips, suggested edit mode)."""
    paths = list(inventory(root, output, skipped, check))
    layout: dict[tuple, tuple[int, str]] = {}
    used_labels: set[str] = set()
    seen: set[Path] = set()
    clips: list[Clip] = []
    podcast = bool(re.search(PODCAST, words(root.name)))

    for index, path in enumerate(paths, 1):
        check()
        progress('scan', index, len(paths), path.name)
        try:
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            if not resolved.is_relative_to(root):
                skipped.append((str(path), 'Linked media points outside the selected folder.'))
                continue
            data = probe_media(resolved, probe, check)
            picture = picture_stream(data) is not None
            parts = path.relative_to(root).parts[:-1]
            text = words(' / '.join((*parts, path.stem)))
            podcast |= bool(re.search(PODCAST, text))
            role, reference, priority, reason = classify(text, picture)

            label = source_label(parts, path.stem, picture)
            key = (label.casefold(), role, reference)
            if key not in layout:
                unique, count = label, 1
                while unique.casefold() in used_labels:
                    count += 1
                    unique = f'{label} ({count})'
                used_labels.add(unique.casefold())
                layout[key] = (len(layout), unique)
            group, name = layout[key]

            clip = Clip(resolved, group, name, role, '', 0, '', group % len(PALETTE), index,
                        reference=reference, priority=priority, classification=reason)
            read_probe(clip, probe, rate, data)
            if role in ('mic', 'camera'):
                clip.speaker = speaker_key(label, MIC if role == 'mic' else CAMERA)
        except InterruptedError:
            raise
        except (ValueError, OSError) as error:
            skipped.append((str(path), str(error)))
            continue
        clips.append(clip)

    if clips and not any(c.role in ('wide', 'camera') for c in clips):
        for c in clips:
            if c.role == 'insert':
                c.role = 'camera'
                c.classification = 'B-roll picture used for primary coverage'
    if not any(c.width for c in clips):
        reason = ' / '.join(message for _, message in skipped[:2])
        raise ValueError('No readable video was found in the selected folder.' + (' ' + reason if reason else ''))

    # Connect named microphones to named angles only when both sides agree.
    camera_keys = {c.speaker for c in clips if c.role == 'camera' and c.speaker}
    mic_keys = {c.speaker for c in clips if c.role == 'mic' and c.speaker}
    pairs = camera_keys & mic_keys
    for c in clips:
        if c.speaker not in pairs:
            c.speaker = ''
    log(f'Found {sum(bool(c.width) for c in clips)} video and {sum(not c.width for c in clips)} audio files.')
    return clips, ('podcast' if podcast or len(pairs) > 1 else 'programme')
