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


MAX_DRIFT = 0.0035     # largest clock-speed difference we search for (0.35 %)
LINE_TOLERANCE = 0.015  # seconds a check window may sit off the fitted line


def refinement(a, b, guess: float) -> list[tuple[float, float, float]]:
    """Check several waveform windows spread over the overlap around a coarse offset.

    Long overlaps get more windows and a wider search so drifting clocks are still
    found. Returns (time in b, refined offset, correlation) for each window with a
    clear, unique peak.
    """
    low = max(0, -guess)
    high = min(len(b) / SR, len(a) / SR - guess)
    span = high - low
    width = min(1.45, span * 0.28)
    if width < 0.32:
        return []
    found = []
    margin = int(min(8.0, 0.10 + MAX_DRIFT * span) * SR)
    n = int(width * SR)
    count = int(np.clip(span / 15, 5, 12))
    for t in np.linspace(low + 0.14, high - width - 0.14, count):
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


def fit_line(checks) -> tuple[float, float, int] | None:
    """Robust straight line through (time in b, offset) points.

    Every pair of points proposes a line; the one most other points agree with
    wins, then it is refit by least squares on those points. Returns
    (intercept at b time 0, slope, number of agreeing points).
    """
    points = np.array([(c[0], c[1]) for c in checks])
    best = None
    for i in range(len(points)):
        for j in range(i, len(points)):
            if i == j:
                slope, intercept = 0.0, points[i][1]
            else:
                dt = points[j][0] - points[i][0]
                if dt <= 0:
                    continue
                slope = (points[j][1] - points[i][1]) / dt
                if abs(slope) > MAX_DRIFT:
                    continue
                intercept = points[i][1] - slope * points[i][0]
            residual = np.abs(points[:, 1] - (intercept + slope * points[:, 0]))
            inliers = residual < LINE_TOLERANCE
            key = (inliers.sum(), -residual[inliers].sum())
            if best is None or key > best[0]:
                best = (key, inliers)
    if best is None:
        return None
    inliers = best[1]
    chosen = points[inliers]
    if len(chosen) >= 3 and np.ptp(chosen[:, 0]) > 0:
        slope, intercept = np.polyfit(chosen[:, 0], chosen[:, 1], 1)
    else:
        slope, intercept = 0.0, float(np.median(chosen[:, 1]))
    return float(intercept), float(slope), int(inliers.sum())


def match(a, b):
    """Where b sits relative to a, or None.

    Returns (offset, score, slope): a_time = offset + b_time * (1 + slope).
    slope is 0 unless the two clocks measurably run at different speeds.
    """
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
    line = fit_line(checks)
    if line is None or line[2] < 2:
        return None
    intercept, slope, agreeing = line
    times = [c[0] for c in checks]
    # Only trust a slope seen in 3+ windows that moves the picture by half a frame or more.
    if agreeing < 3 or abs(slope) * (max(times) - min(times)) < 0.02:
        values = np.array([c[1] for c in checks])
        values = values[np.abs(values - (intercept + slope * np.array(times))) < LINE_TOLERANCE]
        intercept, slope = float(np.median(values)), 0.0
    offset = intercept + a.audio_lead - b.audio_lead * (1 + slope)
    return offset, round(best, 3), slope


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

    def join(a, b, offset, why, factor=1.0):
        """Link b to a where a_time = offset + b_time * factor."""
        if groups.root(a) is groups.root(b):
            return
        groups.join(a, b)
        links[a].append((b, offset, factor, why))
        links[b].append((a, -offset / factor, 1 / factor, why))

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
                delta, score, slope = result
                join(a, b, delta, 'Waveform', 1 + slope)
                matches.append((a.uid, b.uid, delta, score))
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
        # clock = local[c] + clip_time * scale[c], with the group's first clip as the reference clock.
        local = {root: 0.0}
        scale = {root: 1.0}
        why = {root: 'Reference'}
        queue = deque([root])
        while queue:
            a = queue.popleft()
            for b, delta, factor, tag in links[a]:
                if b not in local:
                    local[b] = local[a] + scale[a] * delta
                    scale[b] = scale[a] * factor
                    why[b] = tag
                    queue.append(b)
        for c in items:
            c.scale = scale[c]
            drift = abs(c.scale - 1) * c.duration
            if drift >= 0.02:
                ppm = (c.scale - 1) * 1e6
                c.warnings.append(f'Clock drift {drift * 1000:.0f} ms over the take ({ppm:+.0f} ppm): corrected at '
                                  'every cut in the edit; the master sync timeline shows it uncorrected.')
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
