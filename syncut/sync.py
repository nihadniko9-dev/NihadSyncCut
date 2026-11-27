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


def refinement(a, b, guess: float, slope: float = 0.0, longest: float = 1.45,
               margin: float | None = None) -> list[tuple[float, float, float]]:
    """Compare waveform windows spread over the overlap, around offset(tb) = guess + slope * tb.

    Windows of b are stretched by the expected clock speed so long windows stay
    sharp on drifting recordings. Returns (time in b, measured offset,
    correlation) for each window with a clear, unique peak.
    """
    low = max(0, -guess)
    high = min(len(b) / SR, len(a) / SR - guess)
    span = high - low
    width = min(longest, span * 0.28)
    if width < 0.32:
        return []
    found = []
    search = int((margin if margin is not None else min(8.0, 0.10 + MAX_DRIFT * span)) * SR)
    n = int(width * SR)
    count = int(np.clip(span / 15, 5, 12))
    for t in np.linspace(low + 0.14, high - width - 0.14, count):
        ib = max(0, int(t * SR))
        ia = int(round((ib / SR * (1 + slope) + guess) * SR))
        y = np.asarray(b[ib:ib + n], dtype='f8')
        if len(y) != n or np.std(y) < 10:
            continue  # silence: nothing to compare
        if slope:
            stretched = int(round(n * (1 + slope)))
            y = np.interp(np.arange(stretched) / (1 + slope), np.arange(n), y)
        m = len(y)
        lo, hi = max(0, ia - search), min(len(a), ia + m + search)
        x = np.asarray(a[lo:hi], dtype='f8')
        if len(x) < m:
            continue
        y -= y.mean()
        x -= x.mean()
        energy_y = np.dot(y, y)
        if energy_y < 1:
            continue
        cross = xcorr(x, y)[m - 1:len(x)]
        squares = np.r_[0.0, np.cumsum(x * x)]
        corr = np.abs(cross) / np.sqrt(np.maximum(1.0, (squares[m:] - squares[:-m]) * energy_y))
        peak = int(np.argmax(corr))
        rest = corr.copy()
        rest[max(0, peak - 40):peak + 41] = 0
        if corr[peak] > 0.12 and corr[peak] > max(0.04, np.quantile(rest, 0.95)) * 2:
            # offset expressed for the window start, in b time
            found.append((ib / SR, (lo + peak) / SR - ib / SR, float(corr[peak])))
    return found


def fit_line(checks):
    """Robust straight line through (time in b, offset) points.

    Every pair of points proposes a line; the one most other points agree with
    wins, then it is refit by least squares on those points. Returns
    (intercept at b time 0, slope, agreeing checks) or None.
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
    return float(intercept), float(slope), [c for c, keep in zip(checks, inliers) if keep]


def match(a, b):
    """Where b sits relative to a, or None.

    Returns (offset, score, slope, confidence): a_time = offset + b_time * (1 + slope).
    slope is 0 unless the two clocks measurably run at different speeds; confidence
    (0-1) says how strongly and consistently the waveform windows agree.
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

    # Pass 1: short windows, wide search -> offset and clock speed.
    checks = refinement(a.pcm, b.pcm, guess)
    if len(checks) < 2:
        return None
    line = fit_line(checks)
    if line is None or len(line[2]) < 2:
        return None
    intercept, slope, agreeing = line
    # Pass 2: long, drift-stretched windows around that line for precision.
    precise = refinement(a.pcm, b.pcm, intercept, slope, longest=4.0, margin=0.06)
    refit = fit_line(precise) if len(precise) >= 2 else None
    if refit and len(refit[2]) >= 2:
        checks, (intercept, slope, agreeing) = precise, refit
    confidence = float(np.mean([c[2] for c in agreeing])) * len(agreeing) / len(checks)
    times = [c[0] for c in agreeing]
    # Only trust a slope seen in 3+ windows that moves the picture by half a frame or more.
    if len(agreeing) < 3 or abs(slope) * (max(times) - min(times)) < 0.02:
        intercept, slope = float(np.median([c[1] for c in agreeing])), 0.0
    offset = intercept + a.audio_lead - b.audio_lead * (1 + slope)
    return offset, round(best, 3), slope, round(confidence, 4)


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

    def join(a, b, offset, why, factor=1.0) -> bool:
        """Link b to a where a_time = offset + b_time * factor."""
        if groups.root(a) is groups.root(b):
            return False
        groups.join(a, b)
        links[a].append((b, offset, factor, why))
        links[b].append((a, -offset / factor, 1 / factor, why))
        return True

    # The same file used twice (e.g. two channels of one recorder) is trivially in sync.
    by_path = {}
    for c in clips:
        if c.path in by_path:
            join(by_path[c.path], c, c.video_start - by_path[c.path].video_start, 'Same media')
        else:
            by_path[c.path] = c

    # The best sound comes first and becomes each group's reference clock.
    ordered = sorted((c for c in clips if not c.reference),
                     key=lambda c: (c.role != 'master', c.priority, c.role == 'insert', -round(c.quality / 6),
                                    -c.duration))
    # Measure every pair, then build a spanning tree that links each recording straight to
    # the best microphone it matches (the sound the edit will use), most confident first.
    # A distant, echoey microphone never becomes everyone's reference.
    candidates = []
    for idx, a in enumerate(ordered):
        progress('sync', idx + 1, len(ordered), a.path.name)
        for b in ordered[idx + 1:]:
            check()
            if (not automatic and a.group == b.group) or a.path == b.path:
                continue
            result = match(a, b)
            if result:
                candidates.append((result[3], a, b, result))
        log(f'Sync {idx + 1}/{len(ordered)} · {a.path.name}')
    def preference(edge):
        confidence, a, b, _ = edge
        best, worst = sorted((round(a.quality / 6), round(b.quality / 6)), reverse=True)
        return (-best, -worst, -confidence)

    for confidence, a, b, (delta, score, slope, _) in sorted(candidates, key=preference):
        if join(a, b, delta, 'Waveform', 1 + slope):
            matches.append((a.uid, b.uid, delta, score))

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
    linked_groups = sum(len(v) > 1 for v in members.values())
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
        # In a folder of linked recordings, a lone file that matched nothing (a test clip,
        # a clip from another day) belongs in the review area, not in front of the show.
        lone = automatic and len(items) == 1 and linked_groups > 0 and len(clips) > 1
        if inserts_only or no_camera or lone:
            for c in items:
                c.tail = True
                if lone and c.role in ('camera', 'wide'):
                    c.method = 'No sync match · review'
                elif c.role == 'insert':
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
    if automatic and body:  # camera clocks are often wrong: the largest linked group always leads
        main = max(body, key=lambda p: sum(c.duration for c in p[0]))
        body.remove(main)
        body.insert(0, main)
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
        snap(items, {c: base + local[c] for c in items}, ordered, frame)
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


def snap(items, exact: dict, ordered, frame: float) -> None:
    """Put clips on whole frames, keeping each within half a frame of its sound anchor.

    Rounding every clip on its own can leave two cameras a full frame apart. The
    best recordings are rounded first; every other clip is rounded relative to the
    best-sounding recording it overlaps most, so picture stays tight to the sound
    the edit uses.
    """
    rank = {c: i for i, c in enumerate(ordered)}

    def overlap(a, b):
        return min(exact[a] + a.duration * a.scale, exact[b] + b.duration * b.scale) - max(exact[a], exact[b])

    def anchor(c):
        better = [o for o in items if rank.get(o, 1e9) < rank.get(c, 1e9) and o.selected and overlap(o, c) > 0
                  and round(o.quality / 6) > round(c.quality / 6)]
        return max(better, key=lambda o: (round(o.quality / 6), overlap(o, c))) if better else None

    for c in sorted(items, key=lambda c: rank.get(c, 1e9)):  # anchors are always placed first
        a = anchor(c)
        if a is None:
            c.start = round(exact[c] * frame) / frame
        else:
            c.start = a.start + round((exact[c] - exact[a]) * frame) / frame
