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


def performance(seconds: float, seed: int = 7) -> np.ndarray:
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
        f0 = rng.uniform(95, 260)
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
    pcm = (np.clip(audio, -1, 1) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


def write_camera(path: Path, audio: np.ndarray, ffmpeg: str, fps: int = 25) -> None:
    """Wrap audio in a tiny video file, the way a camera card would hold it."""
    sound = path.with_suffix('.tmp.wav')
    write_wav(sound, audio)
    seconds = len(audio) / RATE
    subprocess.run(
        [ffmpeg, '-nostdin', '-v', 'error', '-y',
         '-f', 'lavfi', '-i', f'color=c=gray:s=160x90:r={fps}:d={seconds:.3f}',
         '-i', str(sound), '-map', '0:v', '-map', '1:a',
         '-c:v', 'mpeg4', '-q:v', '10', '-c:a', 'pcm_s16le', '-shortest', str(path)],
        check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    sound.unlink()


@dataclass
class Shoot:
    root: Path
    starts: dict[str, float]  # file name -> true start on the shared clock


def interview(root: Path, ffmpeg: str) -> Shoot:
    """A recorder running the whole time and two cameras that roll late."""
    root.mkdir(parents=True, exist_ok=True)
    full = performance(48)
    plan = {
        'Sound/Recorder Master.wav': (0.0, 48.0, None),
        'Cam A Wide/A001.mov': (4.2, 30.0, 11),
        'Cam B/B001.mov': (11.6, 28.0, 12),
    }
    starts = {}
    for name, (start, length, seed) in plan.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        piece = full[int(start * RATE):int((start + length) * RATE)]
        if seed is None:
            write_wav(path, piece)
        else:
            write_camera(path, colour(piece, seed), ffmpeg)
        starts[path.name] = start
    return Shoot(root, starts)
