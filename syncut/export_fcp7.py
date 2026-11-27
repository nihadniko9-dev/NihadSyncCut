"""Final Cut Pro 7 XML (xmeml v5) for Premiere Pro and DaVinci Resolve.

Clips reference the original files in place; nothing is re-encoded.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict

from .media import PALETTE, source_timecode

MASTER_FILE = '01_Master_Sync.xml'
CUT_FILE = '02_Editable_Cut.xml'
PROJECT_FILE = 'Premiere_Project.xml'


def put(node, key, value):
    tag = ET.SubElement(node, key)
    tag.text = str(value)
    return tag


def rate(node, fps):
    r = ET.SubElement(node, 'rate')
    put(r, 'timebase', round(fps))
    put(r, 'ntsc', 'TRUE' if fps.denominator == 1001 else 'FALSE')


def timecode(node, fps, tc=''):
    tag = ET.SubElement(node, 'timecode')
    rate(tag, fps)
    seconds = source_timecode(tc, fps)
    put(tag, 'string', tc if seconds is not None else '00:00:00:00')
    put(tag, 'frame', round((seconds or 0) * float(fps)))
    put(tag, 'displayformat', 'DF' if ';' in tc else 'NDF')


def video_format(node, width, height, fps):
    sample = ET.SubElement(node, 'samplecharacteristics')
    rate(sample, fps)
    put(sample, 'width', width)
    put(sample, 'height', height)
    put(sample, 'anamorphic', 'FALSE')
    put(sample, 'pixelaspectratio', 'square')
    put(sample, 'fielddominance', 'none')


def audio_format(node, hz=48000):
    sample = ET.SubElement(node, 'samplecharacteristics')
    put(sample, 'depth', 24)
    put(sample, 'samplerate', hz)


def labels(node, clip):
    put(ET.SubElement(node, 'labels'), 'label2', PALETTE[clip.color % len(PALETTE)][1])


def path_url(path) -> str:
    uri = path.resolve().as_uri()
    return 'file://localhost/' + uri[8:] if uri.startswith('file:///') else uri


class Writer:
    def __init__(self, fps, width, height):
        self.fps = fps
        self.width = width
        self.height = height
        self.defined: set[int] = set()
        self.serial = 0

    def file(self, node, clip):
        """A <file> element; full description the first time, a reference afterwards."""
        tag = ET.SubElement(node, 'file', id=f'file-{clip.uid}')
        if clip.uid in self.defined:
            return
        self.defined.add(clip.uid)
        put(tag, 'name', clip.path.name)
        put(tag, 'pathurl', path_url(clip.path))
        rate(tag, clip.fps)
        put(tag, 'duration', round(clip.duration * float(clip.fps)))
        timecode(tag, clip.fps, clip.tc)
        media = ET.SubElement(tag, 'media')
        if clip.width:
            video_format(ET.SubElement(media, 'video'), clip.width, clip.height, clip.fps)
        if clip.channels:
            audio = ET.SubElement(media, 'audio')
            audio_format(audio, clip.channels[0][4])
            put(audio, 'channelcount', len(clip.channels))

    def clipitem(self, track, entry, kind, master=False):
        clip = entry['clip']
        self.serial += 1
        tag = ET.SubElement(track, 'clipitem', id=f'item-{self.serial}')
        put(tag, 'masterclipid', f'master-{clip.uid}')
        put(tag, 'name', clip.path.name)
        put(tag, 'enabled', 'TRUE')
        rate(tag, clip.fps)
        length = round(clip.duration * float(clip.fps))
        put(tag, 'duration', length)
        start, end = entry['start'], entry['end']
        if master:
            start, end, source_in, source_out = 0, length, 0, length
        else:  # sequence frames -> source frames
            source_in = round(entry['src'] * clip.fps / self.fps)
            source_out = round((entry['src'] + end - start) * clip.fps / self.fps)
        put(tag, 'start', start)
        put(tag, 'end', end)
        put(tag, 'in', max(0, min(source_in, max(0, length - 1))))
        put(tag, 'out', max(1, min(source_out, length)))
        self.file(tag, clip)
        if kind == 'audio':
            source = ET.SubElement(tag, 'sourcetrack')
            put(source, 'mediatype', 'audio')
            put(source, 'trackindex', entry['ch'] + 1)
        labels(tag, clip)

    def master_clip(self, parent, clip):
        tag = ET.SubElement(parent, 'clip', id=f'master-{clip.uid}')
        put(tag, 'masterclipid', f'master-{clip.uid}')
        put(tag, 'ismasterclip', 'TRUE')
        put(tag, 'name', clip.path.name)
        put(tag, 'duration', round(clip.duration * float(clip.fps)))
        rate(tag, clip.fps)
        media = ET.SubElement(tag, 'media')
        span = round(clip.duration * float(self.fps))
        if clip.width:
            track = ET.SubElement(ET.SubElement(media, 'video'), 'track')
            self.clipitem(track, {'clip': clip, 'start': 0, 'end': span, 'src': 0, 'ch': None}, 'video', True)
        if clip.channels:
            audio = ET.SubElement(media, 'audio')
            for j in range(len(clip.channels)):
                self.clipitem(ET.SubElement(audio, 'track'),
                              {'clip': clip, 'start': 0, 'end': span, 'src': 0, 'ch': j}, 'audio', True)
        labels(tag, clip)

    def sequence(self, parent, seq, index):
        tag = ET.SubElement(parent, 'sequence', id=f'sequence-{index}')
        put(tag, 'name', seq.name)
        put(tag, 'duration', seq.duration)
        rate(tag, self.fps)
        timecode(tag, self.fps)
        media = ET.SubElement(tag, 'media')
        for kind, tracks in (('video', seq.video), ('audio', seq.audio)):
            outer = ET.SubElement(media, kind)
            fmt = ET.SubElement(outer, 'format')
            if kind == 'video':
                video_format(fmt, self.width, self.height, self.fps)
            else:
                audio_format(fmt)
                put(outer, 'numOutputChannels', 2)
            for key in sorted(tracks):
                t = tracks[key]
                track = ET.SubElement(outer, 'track', {'MZ.TrackName': t['name']})
                put(track, 'name', t['name'])
                for item in t['items']:
                    self.clipitem(track, item, kind)
                put(track, 'enabled', 'TRUE' if t['enabled'] else 'FALSE')
                put(track, 'locked', 'FALSE')
        for m in sorted(seq.marks, key=lambda v: v['frame']):
            marker = ET.SubElement(tag, 'marker')
            put(marker, 'name', m['name'])
            put(marker, 'comment', m['note'])
            put(marker, 'in', m['frame'])
            put(marker, 'out', -1)
        return tag


def write(path, root):
    ET.indent(root, space='  ')
    with path.open('wb') as f:
        f.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n')
        f.write(ET.tostring(root, encoding='utf-8'))


def write_xml(out, cfg, clips, sequences, width, height) -> list[str]:
    """Write one XML per sequence plus a Premiere project with bins. Returns sequence file names."""
    fps = sequences[0].fps
    names = []
    for i, seq in enumerate(sequences):
        root = ET.Element('xmeml', version='5')
        Writer(fps, width, height).sequence(root, seq, i + 1)
        name = MASTER_FILE if i == 0 else CUT_FILE
        write(out / name, root)
        names.append(name)

    root = ET.Element('xmeml', version='5')
    project = ET.SubElement(root, 'project')
    put(project, 'name', cfg['name'])
    children = ET.SubElement(project, 'children')
    writer = Writer(fps, width, height)
    grouped = defaultdict(list)
    for c in clips:
        grouped[c.group].append(c)
    for items in grouped.values():
        folder = ET.SubElement(children, 'bin')
        put(folder, 'name', items[0].name)
        nested = ET.SubElement(folder, 'children')
        for c in items:
            writer.master_clip(nested, c)
    for i, seq in enumerate(sequences):
        writer.sequence(children, seq, i + 1)
    write(out / PROJECT_FILE, root)
    return names
