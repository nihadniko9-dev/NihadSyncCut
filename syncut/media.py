"""Read source metadata and decode small, disposable analysis tracks.

Nothing here ever re-encodes or modifies the original media. Analysis audio is
decoded to 16 kHz mono PCM in a temporary folder and memory-mapped.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np

MEDIA_EXTENSIONS = set(
    '.mp4 .mov .mxf .m4v .mkv .avi .m2ts .mts .ts .webm .mpg .mpeg .m2v .r3d .braw .wmv .flv .vob .3gp '
    '.wav .wave .bwf .aif .aiff .aifc .flac .m4a .mp3 .aac .ogg .opus .wma .caf .mka .ac3 .mp2 .w64 .rf64'.split())

FRAME_RATES = [Fraction(s) for s in (
    '24000/1001', '24', '25', '30000/1001', '30', '48', '50', '60000/1001', '60', '100', '120000/1001', '120')]

# (Resolve clip colour, Premiere label) pairs, used together so both editors agree.
PALETTE = [
    ('Blue', 'Iris'), ('Orange', 'Mango'), ('Teal', 'Caribbean'), ('Purple', 'Violet'),
    ('Green', 'Forest'), ('Yellow', 'Yellow'), ('Pink', 'Rose'), ('Navy', 'Blue'),
    ('Apricot', 'Lavender'), ('Brown', 'Brown'), ('Lime', 'Green'), ('Violet', 'Magenta'),
    ('Olive', 'Teal'), ('Tan', 'Tan'), ('Beige', 'Cerulean'), ('Chocolate', 'Purple'),
]

ANALYSIS_RATE = 16000
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

ROLES_PICTURE = ('camera', 'wide', 'insert')
ROLES_SOUND = ('master', 'mic')


# --------------------------------------------------------------------------- tools

def tool_folders() -> list[Path]:
    """Places to look for ffmpeg/ffprobe, best first."""
    here = Path(__file__).resolve().parent
    folders = [here / 'bin', here.parent / 'bin']
    if getattr(sys, 'frozen', False):  # packaged build ships its own copy next to the EXE
        folders[:0] = [Path(sys.executable).resolve().parent / 'bin', Path(getattr(sys, '_MEIPASS', '.')) / 'bin']
    program_files = Path(os.environ.get('ProgramFiles', 'C:/Program Files'))
    folders += [Path('C:/ffmpeg/bin'), program_files / 'ffmpeg/bin', program_files / 'Topaz Labs LLC/Topaz Video']
    return folders


def locate_tools() -> tuple[str, str]:
    """Return absolute paths to (ffmpeg, ffprobe) or raise a readable error."""
    found = []
    for name in ('ffmpeg', 'ffprobe'):
        candidates = [os.getenv('SYNCUT_' + name.upper()), *(str(p / f'{name}.exe') for p in tool_folders()),
                      shutil.which(name)]
        exe = next((str(Path(p).resolve()) for p in candidates if p and Path(p).is_file()), None)
        if not exe:
            raise ValueError('FFmpeg / FFprobe could not be found. Place both programs in the bin folder '
                             'next to NihadSyncCut.exe or add them to PATH.')
        found.append(exe)
    return found[0], found[1]


def run(args, check=None) -> bytes:
    """Run a tool without a console window. `check` is polled so jobs can be cancelled."""
    command = [str(x) for x in args]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, creationflags=NO_WINDOW) as process:
        try:
            while True:
                if check:
                    check()
                try:
                    output, errors = process.communicate(timeout=0.25 if check else None)
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            process.kill()
            process.communicate()
            raise
        if process.returncode:
            message = errors.decode('utf-8', 'replace')[-750:]
            raise ValueError(message or f'{Path(command[0]).name} exited with {process.returncode}')
        return output


# --------------------------------------------------------------------------- parsing helpers

def number(value, default: float = 0.0) -> float:
    try:
        x = float(value)
        return x if np.isfinite(x) else default
    except (ValueError, TypeError):
        return default


def source_timecode(tc: str, fps: Fraction) -> float | None:
    """Convert 'HH:MM:SS:FF' (or drop-frame 'HH:MM:SS;FF') to seconds."""
    m = re.fullmatch(r'(\d\d):(\d\d):(\d\d)([:;])(\d{2,3})', str(tc or ''))
    if not m:
        return None
    hours, minutes, seconds, separator, frame = m.groups()
    hours, minutes, seconds, frame = map(int, (hours, minutes, seconds, frame))
    base = round(fps)
    if hours > 23 or minutes > 59 or seconds > 59 or frame >= base:
        return None
    frames = ((hours * 60 + minutes) * 60 + seconds) * base + frame
    if separator == ';' and base in (30, 60, 120):
        drop = round(base / 15)
        total_minutes = hours * 60 + minutes
        if minutes % 10 and seconds == 0 and frame < drop:
            return None  # that frame number does not exist in drop-frame
        frames -= drop * (total_minutes - total_minutes // 10)
    return frames / float(fps)


def timestamp(text) -> float | None:
    """ISO date text from metadata -> POSIX seconds, ignoring placeholder dates."""
    if not text:
        return None
    try:
        date = dt.datetime.fromisoformat(str(text).replace('Z', '+00:00'))
        if date.year < 1971:
            return None
        if date.tzinfo is None:
            date = date.replace(tzinfo=dt.timezone.utc)
        return date.timestamp()
    except (OverflowError, ValueError, OSError):
        return None


# --------------------------------------------------------------------------- clip model

@dataclass(eq=False)
class Clip:
    """One source file (or one channel selection of it) and everything learnt about it."""
    path: Path
    group: int            # source/bin index; clips in one group share a name and colour
    name: str             # display name of the group
    role: str             # camera | wide | insert | master | mic
    speaker: str
    channel: int          # 0 = all channels of the first audio stream, else 1-based channel
    voice: str
    color: int
    uid: int
    duration: float = 0
    fps: Fraction = Fraction(25)
    width: int = 0
    height: int = 0
    channels: list = field(default_factory=list)   # (stream index, channel in stream, count, start, rate)
    created: float | None = None
    tc: str = ''
    tc_seconds: float | None = None
    video_start: float = 0
    audio_lead: float = 0   # audio stream start relative to the principal stream
    selected: list = field(default_factory=list)   # indices into `channels` used for sound
    pcm: object = None      # analysis audio (memory map of int16 @ 16 kHz)
    feat: object = None     # sync fingerprint
    speech: list = field(default_factory=list)     # (start, end) seconds within the clip
    start: float = 0        # position on the shared clock, seconds
    scale: float = 1.0      # shared-clock seconds per clip second (clock drift)
    method: str = ''        # how the position was established
    tail: bool = False      # placed in the review area after the programme
    warnings: list = field(default_factory=list)
    reference: bool = False  # music/SFX/VO: kept, never used as a sync anchor
    priority: int = 0       # 0 = named recorder/mix, 1 = generic external audio
    quality: float = -100.0  # how usable the sound is (dB-like, higher is better)
    classification: str = ''

    @property
    def end(self) -> float:
        return self.start + self.duration * self.scale

    def clock(self, clip_time: float) -> float:
        """Clip time -> shared clock."""
        return self.start + clip_time * self.scale

    def local(self, clock_time: float) -> float:
        """Shared clock -> clip time."""
        return (clock_time - self.start) / self.scale

    @property
    def is_picture(self) -> bool:
        return self.role in ROLES_PICTURE

    @property
    def is_sound(self) -> bool:
        return self.role in ROLES_SOUND


# --------------------------------------------------------------------------- probing

def probe_media(path, probe: str, check=None) -> dict:
    return json.loads(run([probe, '-v', 'error', '-show_streams', '-show_format', '-of', 'json', path], check))


def picture_stream(data: dict) -> dict | None:
    """The first real video stream (cover art does not count)."""
    return next((s for s in data.get('streams', [])
                 if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')), None)


def _frame_rate(clip: Clip, video: dict) -> None:
    for key in ('avg_frame_rate', 'r_frame_rate'):
        try:
            raw = Fraction(video.get(key, '0'))
        except (ValueError, ZeroDivisionError):
            continue
        if raw <= 0:
            continue
        nearest = min(FRAME_RATES, key=lambda v: abs(v - raw))
        if abs(float(raw - nearest)) < 0.13:
            clip.fps = nearest
            return
        if key == 'r_frame_rate':
            clip.fps = nearest
            clip.warnings.append('Variable/unusual picture rate; check conform')
            return


def read_probe(clip: Clip, probe: str, fallback_rate: Fraction, data: dict | None = None, check=None) -> None:
    """Fill a Clip from ffprobe output. Raises ValueError for unusable sources."""
    if data is None:
        data = probe_media(clip.path, probe, check)
    streams = data.get('streams', [])
    fmt = data.get('format', {})
    video = picture_stream(data)
    audio = [s for s in streams if s.get('codec_type') == 'audio' and int(s.get('channels', 0))]

    if clip.is_picture and video is None:
        raise ValueError('No picture in this camera/insert source')
    if clip.is_sound and not audio:
        raise ValueError('No audio stream in this sound source')

    clip.channels = [(int(s['index']), j, int(s['channels']), number(s.get('start_time')),
                      int(s.get('sample_rate', 48000)))
                     for s in audio for j in range(int(s['channels']))]
    if clip.channel > len(clip.channels):
        raise ValueError(f'Channel {clip.channel} requested, only {len(clip.channels)} available')
    if clip.channel and audio:
        clip.selected = [clip.channel - 1]
    elif audio:
        clip.selected = [i for i, ch in enumerate(clip.channels) if ch[0] == audio[0]['index']]

    principal = video if (not clip.is_sound and video) else (audio[0] if audio else video)
    if principal is None:
        raise ValueError('No readable streams')
    clip.video_start = number(principal.get('start_time'), number(fmt.get('start_time')))
    clip.duration = number(principal.get('duration'), number(fmt.get('duration')))
    if clip.duration <= 0:
        raise ValueError('Media duration missing')

    if video:
        clip.width, clip.height = int(video['width']), int(video['height'])
        _frame_rate(clip, video)
    else:
        clip.fps = fallback_rate
    if clip.selected:
        clip.audio_lead = clip.channels[clip.selected[0]][3] - clip.video_start

    tags = {}
    for t in [*(s.get('tags', {}) for s in streams), fmt.get('tags', {}), (video or {}).get('tags', {})]:
        tags.update({k.lower(): v for k, v in t.items()})
    clip.tc = tags.get('timecode', '')
    clip.tc_seconds = source_timecode(clip.tc, clip.fps)
    clip.created = timestamp(tags.get('com.apple.quicktime.creationdate')) or timestamp(tags.get('creation_time'))
    if audio and clip.created is None and tags.get('origination_date') and tags.get('origination_time'):
        clip.created = timestamp(f"{str(tags['origination_date']).strip()}T{str(tags['origination_time']).strip()}")
    if clip.tc_seconds is None and audio and str(tags.get('time_reference', '')).isdigit():
        clip.tc_seconds = int(tags['time_reference']) / int(audio[0]['sample_rate'])  # BWF sample clock


# --------------------------------------------------------------------------- analysis audio

def decode(clip: Clip, ffmpeg: str, temp: Path, check=None) -> None:
    """Decode the selected channel(s) to 16 kHz mono and memory-map it."""
    if not clip.selected:
        return
    stream, within, _, _, _ = clip.channels[clip.selected[0]]
    path = temp / f'{clip.uid}-analysis.s16'
    args = [ffmpeg, '-nostdin', '-v', 'error', '-y', '-i', clip.path, '-map', f'0:{stream}', '-vn', '-sn', '-dn']
    if clip.channel:
        args += ['-af', f'pan=mono|c0=c{within}']
    args += ['-ac', '1', '-ar', str(ANALYSIS_RATE), '-f', 's16le', path]
    run(args, check)
    if path.stat().st_size >= 640:
        clip.pcm = np.memmap(path, dtype='<i2', mode='r')


def sound_quality(pcm) -> float:
    """How close and clean a recording sounds, in dB-like units (higher is better).

    Speech level (95th percentile of 20 ms loudness) plus gap depth (how far the
    level falls between words: close microphones have deep gaps, distant or
    reverberant ones have gaps filled by the room). Tested on real podcasts: the
    clean lavalier feed scores 8-14 points above on-camera and room microphones,
    which neither loudness nor gap depth alone achieved.
    """
    if pcm is None:
        return -100.0
    frame = ANALYSIS_RATE // 50          # 20 ms
    chunk = ANALYSIS_RATE * 3            # sample up to 60 three-second stretches
    count = len(pcm) // chunk
    if count < 1:
        return -100.0
    picks = np.linspace(0, count - 1, min(60, count)).astype(int)
    blocks = np.concatenate([np.asarray(pcm[i * chunk:(i + 1) * chunk], dtype='f4') for i in picks]) / 32768
    energy = (blocks[:len(blocks) // frame * frame].reshape(-1, frame) ** 2).mean(1)
    level = 10 * np.log10(energy + 1e-10)
    loud, gaps = np.percentile(level, 95), np.percentile(level, 30)
    return float(loud + (loud - gaps))


def release_maps(clips) -> None:
    """Close memory maps so Windows can delete the temporary files."""
    for clip in clips:
        if isinstance(clip.pcm, np.memmap):
            clip.pcm._mmap.close()
        clip.pcm = None
