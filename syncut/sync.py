"""Place original recordings on a shared clock using verified audio matches.

Two stages per pair of recordings:
  1. a coarse match of 25 Hz band-energy fingerprints over the whole overlap;
  2. sample-accurate refinement in several independent regions, which must
     agree before the match is accepted (one repeated sound can't lock it).
Matched recordings are joined into groups; each group is laid out on one clock.
"""
from __future__ import annotations

import math
from collections import defaultdict, deque

import numpy as np

FEATURE_RATE = 25      # fingerprint frames per second
SR = 16000             # analysis sample rate
HOP = SR // FEATURE_RATE
BANDS = (2, 6, 12, 24, 45, 82, 138, 240)   # FFT bins (25 Hz each) -> 7 bands, ~50 Hz to 6 kHz


def fingerprint(pcm) -> np.ndarray | None:
    """Per-frame log band energies, locally normalised to ignore room tone and mic colour."""
    frames_total = len(pcm) // HOP
    if frames_total < 8:
        return None
    bands = len(BANDS) - 1
    features = np.empty((frames_total, bands), np.float32)
    window = np.hanning(HOP).astype('f4')
    chunk = 1800  # frames per FFT batch keeps memory flat on long takes
    for i in range(0, frames_total, chunk):
        end = min(i + chunk, frames_total)
        frames = np.asarray(pcm[i * HOP:end * HOP], dtype='f4').reshape(-1, HOP) / 32768
        power = np.abs(np.fft.rfft(frames * window)) ** 2
        features[i:end] = np.column_stack([np.log1p(power[:, a:b].sum(1) * 50) for a, b in zip(BANDS, BANDS[1:])])

    # Subtract a 17-frame moving average: keeps changes, removes constant colouration.
    padded = np.pad(features, ((8, 8), (0, 0)), mode='edge')
    sums = np.vstack((np.zeros((1, bands)), padded.cumsum(0, dtype='f8')))
    features -= ((sums[17:] - sums[:-17]) / 17).astype('f4')
    scale = np.sqrt((features ** 2).mean(0))
    features /= np.maximum(scale, 0.24)
    return np.clip(features, -4, 4)


def xcorr(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Full cross-correlation via FFT (works along axis 0)."""
    length = len(a) + len(b) - 1
    size = 1 << (length - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(a, size, axis=0) * np.fft.rfft(b[::-1], size, axis=0), n=size, axis=0)[:length]


def refinement(a, b, guess: float) -> list[tuple[float, float, float]]:
    """Check up to five waveform windows around a coarse offset.

    Returns (time in b, refined offset, correlation) for each window that has a
    clear, unique peak.
    """
    low = max(0, -guess)
    high = min(len(b) / SR, len(a) / SR - guess)
    width = min(1.45, (high - low) * 0.28)
    if width < 0.32:
        return []
    found = []
    margin = int(0.10 * SR)
    n = int(width * SR)
    for t in np.linspace(low + 0.14, high - width - 0.14, 5):
        ib = max(0, int(t * SR))
        ia = int(round((ib / SR + guess) * SR))
        lo, hi = max(0, ia - margin), min(len(a), ia + n + margin)
        y = np.asarray(b[ib:ib + n], dtype='f8')
        x = np.asarray(a[lo:hi], dtype='f8')
        if len(y) != n or len(x) < n or np.std(y) < 10:
            continue  # silence: nothing to compare
        y -= y.mean()
        x -= x.mean()
        energy_y = np.dot(y, y)
        if energy_y < 1:
            continue
        cross = xcorr(x, y)[n - 1:len(x)]
        squares = np.r_[0.0, np.cumsum(x * x)]
        corr = np.abs(cross) / np.sqrt(np.maximum(1.0, (squares[n:] - squares[:-n]) * energy_y))
        peak = int(np.argmax(corr))
        rest = corr.copy()
        rest[max(0, peak - 40):peak + 41] = 0
        if corr[peak] > 0.12 and corr[peak] > max(0.04, np.quantile(rest, 0.95)) * 2:
            found.append((ib / SR, (lo + peak - ib) / SR, float(corr[peak])))
    return found


def match(a, b):
    """Offset of b relative to a in seconds, or None. Returns (offset, score, drift or None)."""
    fa, fb = a.feat, b.feat
    if fa is None or fb is None or min(len(fa), len(fb)) < FEATURE_RATE * 2:
        return None
    n, m = len(fa), len(fb)
    lags = np.arange(1 - m, n)
    ia = np.maximum(lags, 0)
    ib = np.maximum(-lags, 0)
    overlap = np.minimum(n - ia, m - ib)
    minimum = min(8 * FEATURE_RATE, max(2 * FEATURE_RATE, round(min(n, m) * 0.4)))
    if not np.any(overlap >= minimum):
        return None

    # Normalised correlation; one band at a time to bound memory on long recordings.
    cross = sum(xcorr(fa[:, k], fb[:, k]) for k in range(fa.shape[1]))
    energy_a = np.r_[0.0, np.cumsum((fa * fa).sum(1), dtype='f8')]
    energy_b = np.r_[0.0, np.cumsum((fb * fb).sum(1), dtype='f8')]
    score = cross / np.sqrt(np.maximum(1.0, (energy_a[ia + overlap] - energy_a[ia]) *
                                            (energy_b[ib + overlap] - energy_b[ib])))
    score[overlap < minimum] = -1
    peak = int(np.argmax(score))
    best = float(score[peak])
    guess = lags[peak] / FEATURE_RATE
    runner_up = score.copy()
    runner_up[max(0, peak - FEATURE_RATE // 2):peak + FEATURE_RATE // 2 + 1] = -1
    if best < 0.25 or best - float(runner_up.max()) < 0.065:
        return None  # weak or ambiguous

    checks = refinement(a.pcm, b.pcm, guess)
    if len(checks) < 2:
        return None
    values = np.array([c[1] for c in checks])
    center = float(np.median(values))
    agree = np.abs(values - center) < 0.026
    if agree.sum() < 2:
        return None

    drift = None
    span = values.max() - values.min()
    if len(checks) >= 3 and span > 0.034:
        times = [c[0] for c in checks]
        slope = np.polyfit(times, values, 1)[0]
        if abs(slope) * (max(times) - min(times)) > 0.03:
            drift = span
    offset = float(np.median(values[agree])) + a.audio_lead - b.audio_lead
    return offset, round(best, 3), drift


class Groups:
    """Union-find over clips."""

    def __init__(self, items):
        self.parents = {c: c for c in items}

    def root(self, c):
        while self.parents[c] is not c:
            self.parents[c] = self.parents[self.parents[c]]
            c = self.parents[c]
        return c

    def join(self, a, b):
        self.parents[self.root(b)] = self.root(a)


def place(clips, trust_tc: bool, fps, log, *, automatic=False, check=lambda: None, progress=lambda *a: None):
    """Set clip.start / clip.method for every clip. Returns accepted audio matches."""
    groups = Groups(clips)
    links = defaultdict(list)
    matches = []

    def join(a, b, offset, why):
        if groups.root(a) is groups.root(b):
            return
        groups.join(a, b)
        links[a].append((b, offset, why))
        links[b].append((a, -offset, why))

    # The same file used twice (e.g. two channels of one recorder) is trivially in sync.
    by_path = {}
    for c in clips:
        if c.path in by_path:
            join(by_path[c.path], c, c.video_start - by_path[c.path].video_start, 'Same media')
        else:
            by_path[c.path] = c

    # Recorders first: they are the most reliable anchors.
    ordered = sorted((c for c in clips if not c.reference),
                     key=lambda c: (c.role != 'master', c.priority, c.role == 'insert', -c.duration))
    for idx, a in enumerate(ordered):
        progress('sync', idx + 1, len(ordered), a.path.name)
        for b in ordered[idx + 1:]:
            check()
            if (not automatic and a.group == b.group) or groups.root(a) is groups.root(b):
                continue
            result = match(a, b)
            if result:
                delta, score, drift = result
                join(a, b, delta, 'Waveform')
                matches.append((a.uid, b.uid, delta, score))
                if drift:
                    b.warnings.append(f'Possible audio clock drift ({drift * 1000:.0f} ms). Check the ends.')
        log(f'Sync {idx + 1}/{len(ordered)} · {a.path.name}')

    timed = [c for c in ordered if c.tc_seconds is not None]
    if trust_tc and len(timed) > 1:
        base = timed[0]
        for c in timed[1:]:
            delta = c.tc_seconds - base.tc_seconds
            if c.created is not None and base.created is not None:
                days = round(((c.created - base.created) - delta) / 86400)
            else:
                days = round(-delta / 86400)
            join(base, c, delta + days * 86400, 'Shared timecode')

    members = defaultdict(list)
    for c in ordered + [c for c in clips if c.reference]:
        members[groups.root(c)].append(c)

    parts = []  # (clips, local offsets, wall-clock epoch, goes to review tail)
    for items in members.values():
        root = items[0]
        local = {root: 0.0}
        why = {root: 'Reference'}
        queue = deque([root])
        while queue:
            a = queue.popleft()
            for b, delta, tag in links[a]:
                if b not in local:
                    local[b] = local[a] + delta
                    why[b] = tag
                    queue.append(b)
        dates = [c.created - local[c] for c in items if c.created is not None]
        anchors = [c.created - local[c] for c in items if c.created is not None and c.role == 'master']
        epoch = float(np.median(anchors or dates)) if dates else None
        if len(dates) > 1 and max(dates) - min(dates) > 3:
            root.warnings.append('Camera metadata clocks disagree; relative placement follows the sync evidence.')

        inserts_only = all(c.role == 'insert' for c in items)
        no_camera = automatic and all(c.role not in ('camera', 'wide') for c in items)
        if inserts_only or no_camera:
            for c in items:
                c.tail = True
                if c.role == 'insert':
                    c.method = 'Insert review'
                elif c.reference:
                    c.method = 'Supplemental audio · review'
                else:
                    c.method = 'No camera sync evidence · audio review'
            parts.append((items, local, epoch, True))
            continue
        for c in items:
            c.method = why[c]
        if len(items) == 1 and len(clips) > 1:
            root.method = 'Recording date · review' if dates else 'No sync reference · review'
        parts.append((items, local, epoch, False))

    # Recording dates order disconnected sessions; undated groups follow the dated ones.
    body = sorted((p for p in parts if not p[3]), key=lambda p: (p[2] is None, p[2] or 0, -len(p[0])))
    known = [p[2] + min(p[1].values()) for p in body if p[2] is not None]
    zero = min(known) if known else 0.0
    end = 0.0
    frame = float(fps)
    for count, (items, local, epoch, _) in enumerate(body):
        if automatic:
            base = end + (1 if count else 0) - min(local.values())
            if count:
                items[0].warnings.append('Separate recording group. Check its timing against the other cameras.')
        elif epoch is not None:
            base = epoch - zero
        else:
            base = end + (1 if count else 0) - min(local.values())
        for c in items:
            c.start = round((base + local[c]) * frame) / frame
        if not automatic and epoch is None and count:
            items[0].warnings.append('No clock relates this recording group to earlier groups; placed after them.')
        end = max(end, max(c.end for c in items))

    tail = sorted((p for p in parts if p[3]),
                  key=lambda p: min((c.created for c in p[0] if c.created is not None), default=math.inf))
    for items, local, _, _ in tail:
        base = end + 1 - min(local.values())
        for c in items:
            c.start = round((base + local[c]) * frame) / frame
        end = max(c.end for c in items)
    return matches
