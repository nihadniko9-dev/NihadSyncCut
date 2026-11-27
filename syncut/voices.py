"""Who is speaking on a mixed track: neural speaker embeddings + clustering.

Uses an open WeSpeaker CAM++ model (VoxCeleb, Apache-2.0) through onnxruntime
when both are available; otherwise callers fall back to the simple voice
features in speech.py. Features are Kaldi-compatible 80-band log-mel fbank,
computed here with numpy exactly as WeSpeaker's training pipeline does.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np

SR = 16000
MODEL_NAME = 'wespeaker_en_voxceleb_CAM++_LM.onnx'
WINDOW = 1.5     # seconds of speech per embedding
HOP = 0.75       # seconds between embeddings


# --------------------------------------------------------------------------- Kaldi fbank

def _mel(f):
    return 1127.0 * np.log(1.0 + np.asarray(f, dtype=np.float64) / 700.0)


def _mel_bank(bins: int = 80, fft: int = 512, low: float = 20.0, high: float = SR / 2) -> np.ndarray:
    """Kaldi's triangular filters, defined on the mel scale over FFT bins 0..fft/2-1."""
    freqs = np.arange(fft // 2) * SR / fft
    mel = _mel(freqs)
    edges = np.linspace(_mel(low), _mel(high), bins + 2)
    left, center, right = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    up = (mel - left) / (center - left)
    down = (right - mel) / (right - center)
    return np.maximum(0.0, np.minimum(up, down)).astype(np.float32)  # (bins, fft/2)


MEL_BANK = _mel_bank()
HAMMING = (0.54 - 0.46 * np.cos(2 * np.pi * np.arange(400) / 399)).astype(np.float32)


def fbank(pcm: np.ndarray) -> np.ndarray:
    """80-band log-mel features (frames x 80) of int16-scale 16 kHz audio.

    Kaldi defaults as used by WeSpeaker: 25 ms frames every 10 ms, DC removal,
    pre-emphasis 0.97, Hamming window, 512-point power spectrum, no dither,
    then per-utterance mean normalisation.
    """
    x = np.asarray(pcm, dtype=np.float32)
    count = 1 + (len(x) - 400) // 160
    if count < 1:
        return np.zeros((0, 80), np.float32)
    frames = np.lib.stride_tricks.sliding_window_view(x, 400)[::160][:count].copy()
    frames -= frames.mean(axis=1, keepdims=True)
    frames[:, 1:] -= 0.97 * frames[:, :-1]
    frames[:, 0] -= 0.97 * frames[:, 0]
    frames *= HAMMING
    power = np.abs(np.fft.rfft(frames, n=512, axis=1)[:, :256]) ** 2
    feats = np.log(np.maximum(power @ MEL_BANK.T, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0, keepdims=True)).astype(np.float32)


# --------------------------------------------------------------------------- model

def _model_paths() -> list[Path]:
    here = Path(__file__).resolve().parent
    paths = [here / 'models' / MODEL_NAME, here.parent / 'models' / MODEL_NAME]
    if getattr(sys, 'frozen', False):
        paths.insert(0, Path(getattr(sys, '_MEIPASS', '.')) / 'models' / MODEL_NAME)
    if os.environ.get('SYNCUT_SPEAKER_MODEL'):
        paths.insert(0, Path(os.environ['SYNCUT_SPEAKER_MODEL']))
    return paths


class Embedder:
    """Speaker embeddings; `available` is False when the model or onnxruntime is missing."""

    def __init__(self):
        self.session = None
        self.name = ''
        for path in _model_paths():
            if not path.is_file():
                continue
            try:
                import onnxruntime as ort
                options = ort.SessionOptions()
                options.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2) - 1))
                self.session = ort.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])
                self.name = 'WeSpeaker CAM++ (local CPU)'
                break
            except Exception:
                continue

    @property
    def available(self) -> bool:
        return self.session is not None

    def embed(self, segments: list[np.ndarray], batch: int = 32) -> np.ndarray:
        """L2-normalised embeddings, one row per int16 audio segment (equal lengths batch fastest)."""
        out = []
        for i in range(0, len(segments), batch):
            feats = [fbank(s) for s in segments[i:i + batch]]
            frames = min(len(f) for f in feats)
            stack = np.stack([f[:frames] for f in feats])
            embs = self.session.run(None, {'feats': stack})[0]
            out.append(embs / np.maximum(np.linalg.norm(embs, axis=1, keepdims=True), 1e-9))
        return np.concatenate(out) if out else np.zeros((0, 512), np.float32)


# --------------------------------------------------------------------------- clustering

def cluster(embeddings: np.ndarray, k: int, restarts: int = 8, seed: int = 0):
    """Spherical k-means (cosine). Returns (labels, centroids, confidence per row 0-1)."""
    n = len(embeddings)
    k = max(1, min(k, n))
    rng = np.random.default_rng(seed)
    best = None
    for attempt in range(restarts):
        # k-means++ style seeding on cosine distance
        centers = [embeddings[rng.integers(n)]]
        for _ in range(1, k):
            distance = 1 - np.max(embeddings @ np.stack(centers).T, axis=1)
            p = np.maximum(distance, 0) ** 2
            centers.append(embeddings[rng.choice(n, p=p / p.sum()) if p.sum() > 0 else rng.integers(n)])
        centers = np.stack(centers)
        for _ in range(50):
            labels = np.argmax(embeddings @ centers.T, axis=1)
            update = np.stack([embeddings[labels == j].mean(0) if np.any(labels == j) else centers[j] for j in range(k)])
            update /= np.maximum(np.linalg.norm(update, axis=1, keepdims=True), 1e-9)
            if np.allclose(update, centers, atol=1e-5):
                break
            centers = update
        sims = embeddings @ centers.T
        score = np.take_along_axis(sims, labels[:, None], 1).sum()
        if best is None or score > best[0]:
            best = (score, labels, centers, sims)
    _, labels, centers, sims = best
    ordered = np.sort(sims, axis=1)
    confidence = np.ones(n) if k == 1 else np.clip((ordered[:, -1] - ordered[:, -2]) / 0.3, 0, 1)
    return labels, centers, confidence


def windows(lo: float, hi: float) -> list[tuple[float, float]]:
    """Embedding windows covering a speech region (short regions get one centred window)."""
    if hi - lo <= WINDOW:
        mid = (lo + hi) / 2
        return [(mid - WINDOW / 2, mid + WINDOW / 2)]
    starts = np.arange(lo, hi - WINDOW + 1e-6, HOP)
    return [(float(s), float(s) + WINDOW) for s in starts]
