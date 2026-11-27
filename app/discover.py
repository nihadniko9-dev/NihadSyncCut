"""Inventory a shoot and infer source roles from streams and explicit names."""
import os
from pathlib import Path
import re

from media import Clip, EXTS, PALETTE, picture_stream, probe_media, read_probe


RESULTS_FOLDER = 'SyncCut Results'
STILLS = set('.jpg .jpeg .png .heic .heif .webp .tiff .tif .bmp .gif .dng .cr2 .cr3 .nef .arw .svg .psd .exr .avif'.split())
INSERT = r'\b(?:b[ _.-]*roll|inserts?|cutaways?|ئینسێرت)\b'
WIDE = r'\b(?:wide|overview|گشتی)\b'
MASTER = r'\b(?:master|mix(?:ed|down)?|recorder|production sound|دەنگی سەرەکی)\b'
MIC = r'\b(?:mics?|microphones?|lavs?|lavaliers?|مایک)\b'
CAMERA = r'\b(?:cams?|cameras?|کامێرا)\b'
REFERENCE = r'\b(?:music|sound effects?|sfx|soundtracks?|مۆسیقا|score|ambience|room tone|voice[ _-]*over|vox)\b'
PODCAST = r'\b(?:podcasts?|پۆدکاست)\b'
GENERIC = {'media','footage','video','videos','audio','sound','assets','dcim','private','clips','card','contents','stream','m4root','100media'}


def words(name):
    return re.sub(r'[_.-]+',' ',name.casefold()).strip()


def inventory(root, output, skipped, check):
    def scan_error(error):
        skipped.append((str(error.filename or root),str(error)))

    visited = set()
    for directory, folders, files in os.walk(root, onerror=scan_error):
        check()
        folder = Path(directory)
        resolved = folder.resolve()
        generated = 'Project.syncut.json' in files and 'Premiere_Project.xml' in files
        if (resolved in visited or not resolved.is_relative_to(root) or
                (folder != root and (resolved == output or generated))):
            folders.clear()
            continue
        visited.add(resolved)
        folders[:] = sorted((name for name in folders if not name.startswith('.')),key=str.casefold)
        for name in sorted(files,key=str.casefold):
            check()
            path = folder/name
            ext = path.suffix.lower()
            if ext in EXTS:
                yield path
            elif ext in STILLS:
                skipped.append((str(path),'Still image or graphic; import in the editor to place it.'))


def source_label(parts, stem, picture):
    parents = [part for part in parts if words(part) not in GENERIC]
    prefix = re.sub(r'[\s_.-]*\d+$','',stem).strip(' _.-')
    pattern = CAMERA if picture else MIC
    if any(re.search(pattern,words(part)) for part in parents):
        return ' / '.join(parents)
    tagged = re.match(r'(?i)^((?:cam(?:era)?|mic|lav)[ _.-]+[^\W_]+)',stem)
    if tagged and re.search(pattern,words(tagged[1])):
        return tagged[1]
    if parents:
        return ' / '.join(parents)
    if picture and prefix.casefold() in ('dsc','dscf','img','mvi','gx','gh','dji','c','clip','video',''):
        return 'Camera footage'
    if not picture and prefix.casefold() in ('audio','sound','rec','track','zoom','take',''):
        return 'External audio'
    return prefix or stem


def speaker_key(label, pattern):
    for part in reversed(label.split(' / ')):
        name = words(part)
        if re.search(pattern,name):
            return ' '.join(re.sub(pattern,' ',name).split())
    return ''


def discover(root, output, probe, rate, skipped, check, progress, log):
    paths = list(inventory(root,output,skipped,check))
    layout = {}
    labels = set()
    seen = set()
    clips = []
    podcast = bool(re.search(PODCAST,words(root.name)))
    for index,path in enumerate(paths,1):
        check()
        progress('scan',index,len(paths),path.name)
        try:
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            if not resolved.is_relative_to(root):
                skipped.append((str(path),'Linked media points outside the selected folder.'))
                continue
            data = probe_media(resolved,probe,check)
            picture = picture_stream(data) is not None
            parts = path.relative_to(root).parts[:-1]
            text = words(' / '.join((*parts,path.stem)))
            podcast |= bool(re.search(PODCAST,text))
            reference = False
            priority = 0
            if picture:
                role = 'insert' if re.search(INSERT,text) else 'wide' if re.search(WIDE,text) else 'camera'
                reason = {'insert':'Picture stream and B-roll name','wide':'Picture stream and wide-angle name','camera':'Picture stream'}[role]
            else:
                reference = bool(re.search(REFERENCE,text))
                role = 'mic' if not reference and re.search(MIC,text) else 'master'
                priority = 0 if re.search(MASTER,text) else 1
                reason = ('Supplemental audio name' if reference else 'Audio stream and microphone name' if role=='mic' else
                          'Audio stream and recorder/mix name' if not priority else 'External audio stream')
            label = source_label(parts,path.stem,picture)
            key = (label.casefold(),role,reference)
            if key not in layout:
                group = len(layout)
                unique = label
                count = 1
                while unique.casefold() in labels:
                    count += 1
                    unique = f'{label} ({count})'
                labels.add(unique.casefold())
                layout[key] = (group,unique)
            group,name = layout[key]
            c = Clip(resolved,group,name,role,'',0,'',group%len(PALETTE),index,
                     reference=reference,priority=priority,classification=reason)
            read_probe(c,probe,rate,data)
            if role in ('mic','camera'):
                c.speaker = speaker_key(label,MIC if role=='mic' else CAMERA)
        except InterruptedError:
            raise
        except (ValueError,OSError) as error:
            skipped.append((str(path),str(error)))
            continue
        clips.append(c)

    if clips and not any(c.role in ('wide','camera') for c in clips):
        for c in clips:
            if c.role == 'insert':
                c.role = 'camera'
                c.classification = 'B-roll picture used for primary coverage'
    if not any(c.width for c in clips):
        reason = ' / '.join(message for _,message in skipped[:2])
        raise ValueError('No readable video was found in the selected folder.'+(' '+reason if reason else ''))

    # Connect named microphones to named angles only when both sides agree.
    camera_keys = {c.speaker for c in clips if c.role=='camera' and c.speaker}
    mic_keys = {c.speaker for c in clips if c.role=='mic' and c.speaker}
    named_pairs = camera_keys & mic_keys
    for c in clips:
        if c.speaker not in named_pairs:
            c.speaker = ''
    log(f'Found {sum(bool(c.width) for c in clips)} video and {sum(not c.width for c in clips)} audio files.')
    return clips, 'podcast' if podcast or len(named_pairs)>1 else 'programme'
