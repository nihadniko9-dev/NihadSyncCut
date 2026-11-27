"""Build small, deterministic shoots on disk for end-to-end tests.

Every recording is cut from one long "speech-like" performance so the true
offsets between files are known exactly. Camera copies get their own gain,
tone and noise so the sync engine has to work the way it does on real sets.
"""
from __future__ import annotations

import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

RATE = 48000


def performance(seconds: float, seed: int = 7, pitch=(95, 260)) -> np.ndarray:
    """Return mono float audio made of voiced 'syllables', breaths and pauses."""
    rng = np.random.default_rng(seed)
    out = np.zeros(int(seconds * RATE), np.float32)
    t = 0.3
    while t < seconds - 0.5:
        length = rng.uniform(0.08, 0.32)
        n = int(length * RATE)
        start = int(t * RATE)
        if start + n >= len(out):
            break
        time = np.arange(n) / RATE
        f0 = rng.uniform(*pitch)
        voiced = sum(np.sin(2 * np.pi * f0 * k * time) / k for k in range(1, 9))
        breath = rng.normal(0, 0.35, n)
        envelope = np.sin(np.pi * np.arange(n) / n) ** 1.5
        out[start:start + n] += (0.6 * voiced + breath) * envelope * rng.uniform(0.2, 0.9)
        gap = rng.uniform(0.04, 0.45)
        if rng.random() < 0.08:
            gap += rng.uniform(0.8, 2.0)
        t += length + gap
    return out / max(1e-6, np.abs(out).max()) * 0.8


def colour(audio: np.ndarray, seed: int, gain: float = 0.5, noise_db: float = -38) -> np.ndarray:
    """Make a believable second-microphone copy of the same sound."""
    rng = np.random.default_rng(seed)
    kernel = np.ones(5, np.float32) / 5  # duller on-camera microphone
    tone = np.convolve(audio, kernel, mode='same')
    noise = rng.normal(0, 10 ** (noise_db / 20), len(audio))
    return (tone * gain + noise).astype(np.float32)


def write_wav(path: Path, audio: np.ndarray) -> None:
    """Mono (1-D) or multichannel (samples x channels) 16-bit WAV."""
    pcm = (np.clip(audio, -1, 1) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1 if pcm.ndim == 1 else pcm.shape[1])
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def write_camera(path: Path, audio: np.ndarray, ffmpeg: str, fps: int = 25) -> None:
    """Wrap audio in a tiny video file, the way a camera card would hold it."""
    sound = path.with_suffix('.tmp.wav')
    write_wav(sound, audio)
    seconds = audio.shape[0] / RATE
    subprocess.run(
        [ffmpeg, '-nostdin', '-v', 'error', '-y',
         '-f', 'lavfi', '-i', f'color=c=gray:s=160x90:r={fps}:d={seconds:.3f}',
         '-i', str(sound), '-map', '0:v', '-map', '1:a',
         '-c:v', 'mpeg4', '-q:v', '10', '-c:a', 'pcm_s16le', '-shortest', str(path)],
        check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    sound.unlink()


def recorded(full: np.ndarray, start: float, length: float, scale: float = 1.0) -> np.ndarray:
    """What a device whose clock runs `scale` x slower records from `start` on the master clock.

    Clip second tau holds master-clock time start + tau * scale.
    """
    tau = np.arange(int(length * RATE)) / RATE
    clock = (start + tau * scale) * RATE
    return np.interp(clock, np.arange(len(full)), full).astype(np.float32)


@dataclass
class Shoot:
    root: Path
    starts: dict[str, float]  # file name -> true start on the shared clock
    turns: list = None        # (start, end, speaker) for podcasts


def build(root: Path, ffmpeg: str, plan: dict, sound: dict) -> dict[str, float]:
    """plan: relative path -> (start, length, colour seed or None, source name, clock scale)."""
    root.mkdir(parents=True, exist_ok=True)
    starts = {}
    for name, (start, length, seed, source, scale) in plan.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        piece = recorded(sound[source], start, length, scale)
        if seed is None:
            write_wav(path, piece)
        else:
            write_camera(path, colour(piece, seed), ffmpeg)
        starts[path.name] = start
    return starts


def interview(root: Path, ffmpeg: str) -> Shoot:
    """A recorder running the whole time and two cameras that roll late."""
    plan = {
        'Sound/Recorder Master.wav': (0.0, 48.0, None, 'room', 1.0),
        'Cam A Wide/A001.mov': (4.2, 30.0, 11, 'room', 1.0),
        'Cam B/B001.mov': (11.6, 28.0, 12, 'room', 1.0),
    }
    return Shoot(root, build(root, ffmpeg, plan, {'room': performance(48)}))


def drifting(root: Path, ffmpeg: str, scale: float) -> Shoot:
    """A long take where the camera clock runs at a different speed from the recorder."""
    plan = {
        'Recorder/Master Mix.wav': (0.0, 100.0, None, 'room', 1.0),
        'Cam A/A001.mov': (3.0, 90.0, 21, 'room', scale),
    }
    return Shoot(root, build(root, ffmpeg, plan, {'room': performance(100, seed=3)}))


def unmatched(root: Path, ffmpeg: str) -> Shoot:
    """One camera recorded something else entirely (no shared sound)."""
    plan = {
        'Sound/Recorder Master.wav': (0.0, 30.0, None, 'room', 1.0),
        'Cam A/A001.mov': (2.0, 20.0, 31, 'room', 1.0),
        'Cam B/B001.mov': (0.0, 15.0, 32, 'elsewhere', 1.0),
    }
    sound = {'room': performance(30, seed=5), 'elsewhere': performance(20, seed=99)}
    return Shoot(root, build(root, ffmpeg, plan, sound))


def conversation(seconds: float, seed: int = 4):
    """Two speakers taking turns. Returns ({speaker: audio}, [(start, end, speaker)])."""
    rng = np.random.default_rng(seed)
    voices = {'Sara': performance(seconds, seed=41, pitch=(190, 280)),
              'Ali': performance(seconds, seed=42, pitch=(85, 130))}
    tracks = {name: np.zeros_like(audio) for name, audio in voices.items()}
    turns = []
    t, speaker = 0.5, 'Sara'
    while t < seconds - 2:
        length = min(rng.uniform(4, 8), seconds - 1 - t)
        a, b = int(t * RATE), int((t + length) * RATE)
        tracks[speaker][a:b] = voices[speaker][a:b]
        turns.append((t, t + length, speaker))
        t += length + rng.uniform(0.3, 0.8)
        speaker = 'Ali' if speaker == 'Sara' else 'Sara'
    return tracks, turns


def podcast(root: Path, ffmpeg: str) -> Shoot:
    """Two named mics, two named cameras and a wide, all rolling together."""
    seconds = 60
    tracks, turns = conversation(seconds)
    room = tracks['Sara'] + tracks['Ali']
    sound = {'room': room,
             'mic sara': tracks['Sara'] + 0.1 * tracks['Ali'],   # -20 dB bleed
             'mic ali': tracks['Ali'] + 0.1 * tracks['Sara']}
    plan = {
        'Mic Sara.wav': (0.0, seconds, None, 'mic sara', 1.0),
        'Mic Ali.wav': (0.0, seconds, None, 'mic ali', 1.0),
        'Cam Sara/S001.mov': (1.0, 57.0, 51, 'room', 1.0),
        'Cam Ali/L001.mov': (1.5, 57.0, 52, 'room', 1.0),
        'Wide/W001.mov': (0.5, 58.0, 53, 'room', 1.0),
    }
    return Shoot(root, build(root, ffmpeg, plan, sound), turns)


def split_lavs(root: Path, ffmpeg: str) -> Shoot:
    """A typical podcast shoot: wide camera records both lavs split on CH1/CH2, close-ups only scratch audio.

    Folder names say nothing about roles; they come from source settings.
    """
    seconds = 60
    tracks, turns = conversation(seconds)
    root.mkdir(parents=True, exist_ok=True)
    room = tracks['Sara'] + tracks['Ali']
    plan = {'Cam 01/W001.mov': 0.5, 'Cam 02/H001.mov': 1.0, 'Cam 03/G001.mov': 1.5}
    starts = {}
    for name, start in plan.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.startswith('Cam 01'):
            left = recorded(tracks['Sara'] + 0.1 * tracks['Ali'], start, 58)
            right = recorded(tracks['Ali'] + 0.1 * tracks['Sara'], start, 58)
            write_camera(path, np.stack([left, right], axis=1), ffmpeg)
        else:
            write_camera(path, colour(recorded(room, start, 57), seed=len(starts) + 70, gain=0.2), ffmpeg)
        starts[path.name] = start
    return Shoot(root, starts, turns)
