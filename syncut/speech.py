"""Speech detection, microphone levels and voice grouping for mixed recordings.

Speech detection prefers a local Silero VAD model (ONNX, CPU only) and falls
back to an adaptive acoustic estimate. Voice grouping only *suggests* which
voice is which: the user always confirms the voice-to-camera mapping.
"""
from __future__ import annotations

import os
import wave
from pathlib import Path

import numpy as np

SR = 16000


def merge(ranges, gap: float = 0.0) -> list[tuple[float, float]]:
    """Union of (start, end) ranges; ranges closer than `gap` are joined."""
    result: list[tuple[float, float]] = []
    for start, end in sorted(ranges):
        if end <= start:
            continue
        if result and start <= result[-1][1] + gap:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def _model_paths() -> list[Path]:
    paths = [Path(__file__).resolve().parent / 'models/silero_vad.onnx',
             Path(__file__).resolve().parent.parent / 'models/silero_vad.onnx']
    if os.environ.get('SYNCUT_VAD_MODEL'):
        paths.insert(0, Path(os.environ['SYNCUT_VAD_MODEL']))
    program_files = Path(os.environ.get('ProgramFiles', 'C:/Program Files'))
    paths += sorted(program_files.glob('BorisFX/Sound Forge Plus/*/Models/Vad/silero_vad.onnx'), reverse=True)
    return paths


class Detector:
    """Finds speech intervals in 16 kHz int16 audio."""

    STEP = 512  # samples per decision (32 ms)

    def __init__(self):
        self.session = None
        self.name = 'Adaptive acoustic estimate'
        for path in _model_paths():
            if not path.is_file():
                continue
            try:
                import onnxruntime as ort
                options = ort.SessionOptions()
                options.intra_op_num_threads = 1
                options.inter_op_num_threads = 1
                session = ort.InferenceSession(str(path), options, providers=['CPUExecutionProvider'])
                session.run(None, {'input': np.zeros((1, 576), 'f4'), 'state': np.zeros((2, 1, 128), 'f4'),
                                   'sr': np.array(SR, 'i8')})
                self.session = session
                self.name = 'Silero VAD (local CPU)'
                break
            except Exception:
                continue

    def _silero(self, pcm) -> list[float]:
        step = self.STEP
        state = np.zeros((2, 1, 128), 'f4')
        context = np.zeros(64, 'f4')
        rate = np.array(SR, 'i8')
        probabilities = []
        for i in range(0, len(pcm), step):
            frame = np.asarray(pcm[i:i + step], dtype='f4') / 32768
            if len(frame) < step:
                frame = np.pad(frame, (0, step - len(frame)))
            result, state = self.session.run(None, {'input': np.r_[context, frame][None, :], 'state': state, 'sr': rate})
            probabilities.append(float(result.ravel()[0]))
            context = frame[-64:]
        return probabilities

    def _acoustic(self, pcm) -> list[float]:
        """Loudness x (1 - spectral flatness) x voice-band share, per frame."""
        step = self.STEP
        window = np.hanning(step)
        freq = np.fft.rfftfreq(step, 1 / SR)
        band = (freq >= 110) & (freq < 4200)
        values: list[float] = []
        block = step * 900
        for i in range(0, len(pcm) - step + 1, block):
            x = np.asarray(pcm[i:min(i + block, len(pcm))], dtype='f4')
            x = x[:len(x) // step * step].reshape(-1, step) / 32768
            power = np.abs(np.fft.rfft(x * window)) ** 2 + 1e-12
            voice = power[:, band]
            flatness = np.exp(np.log(voice).mean(1)) / voice.mean(1)
            db = 10 * np.log10(np.mean(x * x, axis=1) + 1e-12)
            activity = (np.clip((db + 57) / 24, 0, 1) * (1 - np.minimum(flatness, 1))
                        * np.minimum(1, 1.5 * voice.sum(1) / power.sum(1)))
            values.extend(activity.tolist())
        return values

    def intervals(self, pcm) -> list[tuple[float, float]]:
        if pcm is None or len(pcm) < 320:
            return []
        if self.session:
            probabilities, on, off = self._silero(pcm), 0.48, 0.29
        else:
            probabilities, on, off = self._acoustic(pcm), 0.42, 0.28
        step = self.STEP
        found = []
        start = None
        last = 0
        for i, p in enumerate(probabilities):
            if start is None and p >= on:
                start = last = i
            if start is not None:
                if p >= off:
                    last = i
                if i - last >= 7 or i == len(probabilities) - 1:  # ~220 ms of quiet closes a segment
                    if (last - start + 1) * step / SR >= 0.15:
                        found.append((max(0, (start - 1) * step / SR), min(len(pcm) / SR, (last + 2) * step / SR)))
                    start = None
        return merge(found, 0.16)


def local_speech(clip, detector: Detector) -> None:
    """Fill clip.speech with speech ranges in clip time."""
    clip.speech = merge((max(0, a + clip.audio_lead), min(clip.duration, b + clip.audio_lead))
                        for a, b in detector.intervals(clip.pcm))


def level(clip, time: float) -> float:
    """Loudness in dBFS of a clip around a timeline time (±190 ms)."""
    if clip.pcm is None:
        return -100.0
    i = round((time - clip.start - clip.audio_lead) * SR)
    n = int(0.19 * SR)
    x = np.asarray(clip.pcm[max(0, i - n):max(0, i + n)], dtype='f4') / 32768
    return 10 * np.log10(np.mean(x * x) + 1e-12) if len(x) else -100.0


def _mel_bank() -> np.ndarray:
    edges = 700 * (np.exp(np.linspace(np.log1p(70 / 700), np.log1p(7300 / 700), 28)) - 1)
    freq = np.fft.rfftfreq(512, 1 / SR)
    return np.array([np.maximum(0, np.minimum((freq - a) / (b - a), (c - freq) / (c - b)))
                     for a, b, c in zip(edges, edges[1:], edges[2:])])


MEL = _mel_bank()


def voice_vector(pcm, lo: float, hi: float) -> np.ndarray | None:
    """A compact voice description: cepstral mean/spread plus pitch."""
    x = np.asarray(pcm[max(0, int(lo * SR)):max(0, int(hi * SR))], dtype='f4') / 32768
    if len(x) < 6400:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(x, 480)[::240]
    energy = np.mean(frames ** 2, axis=1)
    keep = energy > max(1e-9, np.quantile(energy, 0.32), energy.max() * 0.009)
    if keep.sum() < 7:
        return None
    frames = frames[keep]
    power = np.abs(np.fft.rfft(frames * np.hanning(480), n=512)) ** 2 + 1e-10
    log_mel = np.log(np.maximum(1e-9, power @ MEL.T))
    axes = np.arange(1, 14)[:, None]
    cepstrum = log_mel @ np.cos(np.pi / 26 * (np.arange(26) + 0.5) * axes).T / np.sqrt(13)

    autocorr = np.fft.irfft(np.abs(np.fft.rfft(frames, n=1024)) ** 2, n=1024)[:, :241]
    autocorr /= np.maximum(1e-9, autocorr[:, :1])
    periods = []
    for row in autocorr[:, 40:230]:  # 70-400 Hz
        peaks = np.flatnonzero((row[1:-1] >= row[:-2]) & (row[1:-1] > row[2:])) + 1
        if len(peaks):
            best = max(row[peaks])
            valid = peaks[row[peaks] >= max(0.38, 0.9 * best)]
            if len(valid):
                periods.append(40 + valid[0])
    pitch = np.log2(SR / np.median(periods) / 150) if periods else 0.0
    return np.r_[np.median(cepstrum, axis=0), np.std(cepstrum, axis=0) * 0.42, pitch, pitch, pitch, pitch].astype('f4')


def clusters(rows, k: int):
    """k-means over voice vectors.

    rows: (clip, start, end, vector). Returns
      turns:    {clip uid: [(start, end, cluster, confidence)]}
      examples: [(cluster, clip, start, end)] most typical segment per cluster
      labels:   cluster per row
    """
    if not rows or k < 1:
        return {}, [], []
    x = np.stack([r[3] for r in rows])
    median = np.median(x, axis=0)
    scale = np.maximum(np.std(x, axis=0), 0.36)
    scale[-4:] = max(0.20, scale[-1])
    x = np.clip((x - median) / scale, -4, 4)
    x[:, -4:] *= 1.35  # pitch is weighted up: it separates voices well

    k = min(k, len(x))
    centers = [x[np.argmin(((x - x.mean(0)) ** 2).sum(1))]]
    for _ in range(1, k):  # farthest-point initialisation
        distance = np.min([((x - c) ** 2).sum(1) for c in centers], axis=0)
        if distance.max() < 1e-6:
            break
        centers.append(x[np.argmax(distance)])
    centers = np.array(centers)
    for _ in range(25):
        labels = ((x[:, None, :] - centers[None, :, :]) ** 2).mean(2).argmin(1)
        update = np.array([x[labels == i].mean(0) if np.any(labels == i) else c for i, c in enumerate(centers)])
        converged = np.allclose(update, centers, atol=0.002)
        centers = update
        if converged:
            break

    distance = ((x[:, None, :] - centers[None, :, :]) ** 2).mean(2)
    labels = distance.argmin(1)
    turns: dict = {}
    examples = []
    for i in range(len(centers)):
        members = np.flatnonzero(labels == i)
        if not len(members):
            continue
        best = members[np.argmin(distance[members, i])]
        examples.append((i, rows[best][0], rows[best][1], rows[best][2]))
    for j, (clip, a, b, _) in enumerate(rows):
        order = np.sort(distance[j])
        confidence = 1.0 if len(order) == 1 else (order[1] - order[0]) / max(0.001, order[1])
        turns.setdefault(clip.uid, []).append((a, b, int(labels[j]), float(confidence)))
    return turns, examples, labels.tolist()


def sample_wave(clip, a: float, b: float, dest: Path) -> None:
    """Write a 3.6 s listening sample around a segment."""
    start = max(0, (a + b) / 2 - 1.8 - clip.audio_lead)
    end = min(len(clip.pcm) / SR, start + 3.6)
    with wave.open(str(dest), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(clip.pcm[int(start * SR):int(end * SR)].tobytes())
