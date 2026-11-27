"""Build frame-based, editable timelines from placed clips.

* MASTER SYNC: every recording on its own track at its synced position.
* PROGRAMME:   speech-driven selects with handles (interviews, shows).
* PODCAST:     continuous programme switching angles to whoever is speaking.
"""
from __future__ import annotations

from bisect import bisect_right

import numpy as np

from . import voices
from .speech import SR, clusters, level, merge, sample_wave, voice_vector

# A route is (start, end, [clips providing sound]) on the shared clock.


def sound_routes(clips, automatic: bool = False):
    """Decide which recording(s) supply sound for each stretch of the shared clock."""
    sound = [c for c in clips if not c.tail and c.role != 'insert' and c.selected]
    edges = sorted({t for c in sound for t in (c.start, c.end)})
    routes = []
    for a, b in zip(edges, edges[1:]):
        active = [c for c in sound if c.start <= a + 1e-6 and c.end >= b - 1e-6]
        chosen = sorted((c for c in active if c.role == 'master'), key=lambda c: (c.priority, c.group, c.uid))[:1]
        microphones = [c for c in active if c.role == 'mic']
        # Individual mics beat a generic (unnamed) recorder in automatic mode.
        if not chosen or (automatic and chosen[0].priority and microphones):
            chosen = microphones
        if not chosen:  # fall back to the best camera sound (6 dB steps), then the wide angle
            chosen = sorted(active, key=lambda c: (c.role == 'insert', -round(c.quality / 6), c.role != 'wide',
                                                   c.group, c.uid))[:1]
        if not chosen:
            continue
        if routes and routes[-1][2] == chosen and abs(routes[-1][1] - a) < 1e-5:
            routes[-1] = (routes[-1][0], b, chosen)
        else:
            routes.append((a, b, chosen))
    return routes


def speech_ranges(routes):
    return merge((max(a, c.clock(lo)), min(b, c.clock(hi)))
                 for a, b, sources in routes for c in sources for lo, hi in c.speech)


CEPSTRUM = 13  # voice_vector: 13 cepstral means, 13 spreads, then pitch


def same_microphone(rows, minimum_share: float = 0.15, normalise: bool = True):
    """Keep voice rows comparable: voices must differ, not microphones.

    Sources supplying only a small share of the speech (a few seconds of another
    camera before the main one rolls) are dropped. If several sources remain,
    each one's average spectral colour is removed (cepstral mean normalisation).
    """
    if not rows:
        return rows
    by_source: dict = {}
    for row in rows:
        by_source.setdefault(row[0].group, []).append(row)
    keep = [g for g, items in by_source.items() if len(items) >= minimum_share * len(rows)]
    if len(keep) <= 1:
        main = keep[0] if keep else max(by_source, key=lambda g: len(by_source[g]))
        return by_source[main]
    if not normalise:
        return [row for g in keep for row in by_source[g]]
    result = []
    for g in keep:
        items = by_source[g]
        mean = np.mean([r[3][:CEPSTRUM] for r in items], axis=0)
        for clip, a, b, vector in items:
            vector = vector.copy()
            vector[:CEPSTRUM] -= mean
            result.append((clip, a, b, vector))
    return result


def speech_regions(routes, clips):
    """(clip, start, end) in clip time: speech each mixed source supplies to the programme."""
    mics = [c for c in clips if c.role == 'mic' and c.speaker and c.pcm is not None]
    regions = []
    for a, b, sources in routes:
        if any(c.role == 'mic' for c in sources):
            continue
        if any(c.start <= a + 0.1 and c.end >= b - 0.1 for c in mics):
            continue  # individual mics already tell us who speaks here
        clip = sources[0]
        if clip.pcm is None:
            continue
        window_lo, window_hi = clip.local(a), clip.local(b)
        for lo, hi in clip.speech:
            lo, hi = max(lo, window_lo), min(hi, window_hi)
            if hi - lo >= 0.42:
                regions.append((clip, lo, hi))
    return regions


def _neural_voices(regions, count, embedder):
    """Speaker-embedding clusters. One extra cluster catches laughter, cross-talk and off-camera voices."""
    windows = []
    for clip, lo, hi in regions:
        for a, b in voices.windows(lo, hi):
            first = int(round((a - clip.audio_lead) * SR))
            if first >= 0 and first + int(voices.WINDOW * SR) <= len(clip.pcm):
                windows.append((clip, a, b, first))
    if len(windows) < 4:
        return None
    rows = same_microphone([(c, a, b, None) for c, a, b, _ in windows], normalise=False)
    keep = {(id(c), a) for c, a, _, _ in rows}
    windows = [w for w in windows if (id(w[0]), w[1]) in keep]
    size = int(voices.WINDOW * SR)
    embeddings = embedder.embed([np.asarray(c.pcm[f:f + size]) for c, _, _, f in windows])
    labels, centers, confidence = voices.cluster(embeddings, count + 1)
    turns: dict = {}
    for (clip, a, b, _), label, conf in zip(windows, labels, confidence):
        turns.setdefault(clip.uid, []).append((a, b, int(label), float(conf)))
    for spans in turns.values():
        spans.sort()
    examples = []
    similarity = embeddings @ centers.T
    for j in range(len(centers)):
        members = np.flatnonzero(labels == j)
        if len(members):
            best = members[np.argmax(similarity[members, j])]
            clip, a, b, _ = windows[best]
            examples.append((j, clip, a, b))
    return turns, examples


def mixed_analysis(routes, clips, camera_names, temp, review, log, embedder=None):
    """Group voices on mixed (single-track) sound and ask the user who is who.

    Uses neural speaker embeddings when the model is available, else simple
    voice features. Returns (turns per clip, {cluster: camera speaker name}).
    """
    if not camera_names:
        return {}, {}
    regions = speech_regions(routes, clips)
    if not regions:
        return {}, {}
    count = len(camera_names)
    if count == 1 and any(c.role == 'wide' and not c.speaker for c in clips):
        count = 2

    result = None
    if embedder is not None and embedder.available:
        log('Recognising voices on the mixed track…')
        result = _neural_voices(regions, count, embedder)
    if result is None:
        rows = []
        for clip, lo, hi in regions:
            points = np.linspace(lo, hi, max(1, round((hi - lo) / 1.45)) + 1)
            for start, end in zip(points[:-1], points[1:]):
                vector = voice_vector(clip.pcm, start - clip.audio_lead, end - clip.audio_lead)
                if vector is not None:
                    rows.append((clip, float(start), float(end), vector))
        rows = same_microphone(rows)
        if not rows:
            return {}, {}
        log('Grouping voices from the mixed track…')
        turns, examples, _ = clusters(rows, count)
    else:
        turns, examples = result

    choices = []
    for i, clip, lo, hi in examples:
        file = temp / f'voice-{i}.wav'
        sample_wave(clip, lo, hi, file)
        choices.append({'id': str(i), 'file': str(file), 'clip': clip.path.name, 'at': round((lo + hi) / 2, 1)})
    mapping = review(choices, camera_names) if choices else {}
    return turns, {int(k): v for k, v in (mapping or {}).items() if v in camera_names}


class Sequence:
    """An in-memory timeline: tracks of items in sequence frames, plus markers."""

    def __init__(self, name, fps):
        self.name = name
        self.fps = fps
        self.video: dict = {}
        self.audio: dict = {}
        self.marks: list = []
        self.duration = 0
        self._seen = set()

    def frame(self, seconds: float) -> int:
        return int(round(seconds * float(self.fps)))

    def mark(self, position, name, note='', color='Blue'):
        key = (max(0, int(position)), name)
        if key not in self._seen:
            self._seen.add(key)
            self.marks.append({'frame': key[0], 'name': str(name), 'note': str(note), 'color': color})

    def add(self, clip, start, end, source, kind, key, name, channel=None, enabled=True):
        """Place a piece of `clip` at [start, end) frames, reading from frame `source` of the clip.

        Overlapping items on the same track key spill onto extra lanes.
        Adjacent continuous pieces of the same clip are merged into one item.
        """
        if end <= start:
            return
        tracks = self.video if kind == 'video' else self.audio
        base, lane = key, 1
        while key in tracks and tracks[key]['items'] and tracks[key]['items'][-1]['end'] > start:
            lane += 1
            key = base + (lane,)
        track = tracks.setdefault(key, {'name': name + (f' · {lane}' if lane > 1 else ''), 'items': [],
                                        'enabled': enabled})
        items = track['items']
        source = max(0, source)
        last = items[-1] if items else None
        if (last and last['clip'] is clip and last['ch'] == channel and last['end'] == start
                and last['src'] + last['end'] - last['start'] == source):
            last['end'] = end
        else:
            items.append({'clip': clip, 'start': start, 'end': end, 'src': source, 'ch': channel})
        self.duration = max(self.duration, end)


def resync_step(clip, fps) -> float | None:
    """Seconds between resync points that keep a drifting clip within half a frame, or None."""
    drift = abs(clip.scale - 1)
    if drift < 1e-7:
        return None
    return max(1.0, 0.5 / float(fps) / drift)


def resync_points(clips, lo: float, hi: float, fps) -> set[float]:
    """Clock times in (lo, hi) where drifting clips must be re-aligned."""
    points = set()
    for c in clips:
        step = resync_step(c, fps)
        if step:
            first, last = max(lo, c.start), min(hi, c.end)
            points.update(float(t) for t in np.arange(first + step, last, step) if lo < t < hi)
    return points


def add_sounds(seq: Sequence, routes, windows):
    """Lay the routed sound under each (clock start, clock end, sequence frame) window."""
    for lo, hi, dest in windows:
        for a, b, sources in routes:
            s, e = max(lo, a), min(hi, b)
            if e <= s:
                continue
            for c in sources:
                edges = sorted({s, e} | resync_points([c], s, e, seq.fps))
                for x, y in zip(edges, edges[1:]):
                    for ch in c.selected:
                        tag = c.name + (f' · Ch {ch + 1}' if len(c.channels) > 1 else '')
                        seq.add(c, dest + seq.frame(x) - seq.frame(lo), dest + seq.frame(y) - seq.frame(lo),
                                seq.frame(c.local(x)), 'audio', (c.group, ch), tag, ch)


def make_master(name, clips, fps, routes, automatic=False) -> Sequence:
    seq = Sequence(name + ' · MASTER SYNC', fps)
    for c in sorted(clips, key=lambda x: (x.start, x.uid)):
        f, e = seq.frame(c.start), seq.frame(c.end)
        if c.role not in ('master', 'mic'):
            seq.add(c, f, e, 0, 'video', (0 if c.role != 'insert' else 1, c.group), c.name)
        label = ('INSERT · ' if c.role == 'insert' else '') + c.name
        seq.mark(f, label + ' · ' + c.path.name, c.method, 'Cyan' if c.role == 'insert' else 'Blue')
        if c.warnings or 'review' in c.method.lower():
            seq.mark(f, 'REVIEW · ' + c.path.name, ' / '.join([c.method] + c.warnings), 'Yellow')
    tail = [c for c in clips if c.tail and c.role == 'insert']
    if tail:
        seq.mark(min(seq.frame(c.start) for c in tail), 'INSERTS · REVIEW', 'Unplaced inserts', 'Orange')
    lone = [c for c in clips if c.tail and c.role in ('camera', 'wide')]
    if lone:
        seq.mark(min(seq.frame(c.start) for c in lone), 'UNSYNCED · REVIEW',
                 'Camera files that matched nothing (tests, other days)', 'Orange')
    body_end = max((c.end for c in clips if not c.tail), default=0)
    add_sounds(seq, routes, [(0, body_end, 0)])

    if automatic:  # keep every other sound file too, muted unless it needs review
        used = {c for _, _, items in routes for c in items}
        offset = max(c.group for c in clips) + 1
        for c in sorted(clips, key=lambda x: (x.start, x.uid)):
            if c.width or c in used:
                continue
            label = 'Audio review' if c.tail else 'Alternate audio'
            for ch in c.selected:
                tag = f'{label} · {c.name}' + (f' · Ch {ch + 1}' if len(c.channels) > 1 else '')
                seq.add(c, seq.frame(c.start), seq.frame(c.end), 0, 'audio', (offset + c.group, ch), tag, ch,
                        enabled=c.tail)
    return seq


def is_active(time: float, clip) -> bool:
    t = clip.local(time)
    i = bisect_right(clip.speech, (t, float('inf'))) - 1
    return i >= 0 and clip.speech[i][1] >= t


def speaker_at(time, mics, routes, turns, mapping):
    """Who is speaking at `time`? Returns (speaker or None, review note)."""
    available = [c for c in mics if c.start <= time < c.end and c.speaker and c.pcm is not None]
    speaking = sorted(((level(c, time), c.speaker) for c in available if is_active(time, c)), reverse=True)
    if speaking:
        if len(speaking) > 1 and speaking[0][1] != speaking[1][1] and speaking[0][0] - speaking[1][0] < 5:
            return None, 'Overlap'
        return speaking[0][1], ''
    if available:
        return None, ''
    for a, b, sources in routes:
        if a <= time < b:
            clip = sources[0]
            t = clip.local(time)
            spans = turns.get(clip.uid, [])
            i = bisect_right(spans, (t, float('inf'), 10 ** 6, 2.0)) - 1
            if i >= 0 and t < spans[i][1]:
                _, _, who, confidence = spans[i]
                if confidence >= 0.14 and who in mapping:
                    return mapping[who], ''
                return None, 'Check speaker'
            if is_active(time, clip):
                return None, 'Check speaker'
            break
    return None, ''


def preserve_no_audio(ranges, routes):
    """Parts of `ranges` that have no audible sound source (keep them for review)."""
    audible = merge((a, b) for a, b, items in routes if any(c.pcm is not None for c in items))
    preserved = []
    for start, end in ranges:
        for a, b in audible:
            if b <= start:
                continue
            if a >= end:
                break
            if a > start:
                preserved.append((start, a))
            start = max(start, b)
        if start < end:
            preserved.append((start, end))
    return preserved


def programme_spans(cfg, cams, routes, automatic):
    """Clock ranges kept in the cut: speech plus handles, or all coverage."""
    camera_ranges = [(c.start, c.end) for c in cams]
    coverage = merge(camera_ranges if automatic else camera_ranges + [(a, b) for a, b, _ in routes])
    speech = speech_ranges(routes)
    if automatic:
        speech = merge((max(a, s), min(b, e)) for a, b in coverage for s, e in speech)
    if cfg['mode'] == 'podcast' or not speech:
        return coverage, not speech
    padded = merge(((a - cfg['pre'], b + cfg['post']) for a, b in speech), cfg['min_gap'])
    # Coverage with no usable audio evidence is preserved for editorial review.
    if automatic:
        unknown = preserve_no_audio(coverage, routes)
    else:
        unknown = [(c.start, c.end) for c in cams if not any(a < c.end and b > c.start for a, b, _ in routes)]
    spans = merge([(max(a, x), min(b, y)) for a, b in coverage for x, y in padded if b > x and y > a] + unknown)
    return spans, False


# --------------------------------------------------------------------------- podcast switching

SAMPLE = 0.1          # seconds between speaker decisions
HOLD_PAUSE = 3.0      # pauses shorter than this stay on the current speaker
SHORT_OVERLAP = 1.0   # brief cross-talk does not cut to the wide
LEAD = 0.16           # cut to a new speaker a few frames before they start


def podcast_turns(lo, hi, mics, routes, turns, mapping, min_hold):
    """Speaker turns for a clock span: [(start, end, label)].

    label is a speaker name, 'overlap', 'unsure' or 'silence'. Pauses and short
    interjections are folded into the surrounding turn so the edit only cuts
    when the conversation actually moves to someone else.
    """
    times = np.arange(lo, hi, SAMPLE)
    if not len(times):
        return []
    raw = []
    for t in times:
        who, note = speaker_at(min(hi, t + SAMPLE / 2), mics, routes, turns, mapping)
        raw.append(who or ('overlap' if note == 'Overlap' else 'unsure' if note else None))

    runs = []  # [label, start, end]
    for t, label in zip(times, raw):
        if runs and runs[-1][0] == label:
            runs[-1][2] = min(hi, t + SAMPLE)
        else:
            runs.append([label, t, min(hi, t + SAMPLE)])

    def fold(runs, should_fold):
        """Merge runs matching `should_fold` into the previous run (or the next, at the start)."""
        result = []
        for run in runs:
            if result and should_fold(run):
                result[-1][2] = run[2]
            elif result and result[-1][0] == run[0]:
                result[-1][2] = run[2]
            else:
                result.append(list(run))
        if len(result) > 1 and should_fold(result[0]):
            result[1][1] = result[0][1]
            result.pop(0)
        return result

    length = lambda r: r[2] - r[1]  # noqa: E731
    runs = [[('silence' if r[0] is None and length(r) >= HOLD_PAUSE else r[0]), r[1], r[2]] for r in runs]
    runs = fold(runs, lambda r: r[0] is None)
    runs = fold(runs, lambda r: r[0] == 'overlap' and length(r) < SHORT_OVERLAP)
    # A speaker change that does not last a minimum shot is an interjection, not a turn.
    runs = fold(runs, lambda r: length(r) < min_hold)
    for before, after in zip(runs, runs[1:]):
        lead = min(LEAD, (before[2] - before[1]) / 2)
        before[2] -= lead
        after[1] -= lead
    return [(a, b, label or 'silence') for label, a, b in runs]


def podcast_angle(t, runs, active, current):
    """Pick the camera for clock time t. Returns (camera, speaker or None, review note)."""
    label = next((lab for a, b, lab in runs if a <= t < b), 'silence')
    wide = next((c for c in active if c.role == 'wide'), None)
    fallback = wide or current or active[0]
    if label == 'overlap':
        return fallback, None, 'Overlap'
    if label == 'unsure':
        return fallback, None, 'Check speaker'
    if label == 'silence':
        return current or fallback, None, ''
    angle = next((c for c in active if c.speaker and c.speaker == label), None)
    if angle is None:
        return fallback, label, 'Angle unavailable · ' + label
    return angle, label, ''


def make_edit(cfg, clips, fps, routes, turns, mapping) -> Sequence:
    podcast = cfg['mode'] == 'podcast'
    seq = Sequence(cfg['name'] + (' · PODCAST' if podcast else ' · PROGRAMME'), fps)
    F = seq.frame
    rate = float(fps)
    automatic = bool(cfg.get('media_root'))
    cams = [c for c in clips if c.role in ('wide', 'camera') and not c.tail]
    inserts = [c for c in clips if c.role == 'insert']
    mics = [c for c in clips if c.role == 'mic' and not c.tail]

    spans, no_speech = programme_spans(cfg, cams, routes, automatic)
    if no_speech and not podcast:
        seq.mark(0, 'REVIEW · no speech confirmed', 'Full available coverage preserved.', 'Yellow')

    windows = []
    cursor = 0
    min_hold = cfg['min_shot']
    for lo, hi in spans:
        left, right = F(lo), F(hi)
        if right <= left:
            continue
        windows.append((lo, hi, cursor))
        previous = None
        last_switch = -1e12
        prior_note = ''

        # Camera start/end boundaries and drift resyncs are always cut points.
        cuts = {left, right}
        cuts.update(F(v) for c in cams for v in (c.start, c.end) if lo < v < hi)
        cuts.update(F(v) for v in resync_points(cams, lo, hi, fps))
        runs = podcast_turns(lo, hi, mics, routes, turns, mapping, min_hold) if podcast else []
        cuts.update(F(a) for a, _, _ in runs if lo < a < hi)
        cuts = sorted(cuts)

        for s, e in zip(cuts, cuts[1:]):
            t = (s + e) / (2 * rate)
            active = [c for c in cams if c.start <= t < c.end]
            if not active:
                previous = None
                continue
            current = previous if previous in active else None
            if podcast:
                preferred, who, note = podcast_angle(t, runs, active, current)
            else:
                who, note = None, ''
                wide = next((c for c in active if c.role == 'wide'), None)
                preferred = current or (wide if automatic else None) or active[0]
                if current and preferred is not current and (s / rate - last_switch) < min_hold:
                    preferred = current

            if preferred is not previous:
                seq.mark(cursor + s - left, preferred.name, who or preferred.role, 'Blue')
                previous = preferred
                last_switch = s / rate
            if note and note != prior_note:
                seq.mark(cursor + s - left, note, preferred.name, 'Yellow')
            prior_note = note
            seq.add(preferred, cursor + s - left, cursor + e - left, F(preferred.local(s / rate)), 'video', (0, 0),
                    'Programme')
        cursor += right - left

    add_sounds(seq, routes, windows)

    used = set()
    for lo, hi, dest in windows:
        for c in sorted((x for x in inserts if not x.tail), key=lambda x: (x.start, x.uid)):
            s, e = max(F(lo), F(c.start)), min(F(hi), F(c.end))
            if e <= s:
                continue
            used.add(c.uid)
            seq.add(c, dest + s - F(lo), dest + e - F(lo), F(c.local(s / rate)), 'video', (1, c.group), c.name)
            seq.mark(dest + s - F(lo), 'INSERT · ' + c.path.name, c.name, 'Cyan')

    extras = sorted((c for c in inserts if c.tail or c.uid not in used), key=lambda x: (x.start, x.uid))
    if extras:
        cursor += F(1)
        seq.mark(cursor, 'INSERTS · REVIEW', 'Unplaced inserts and inserts outside programme selections', 'Orange')
        for c in extras:
            n = F(c.duration)
            seq.add(c, cursor, cursor + n, 0, 'video', (1, c.group), c.name)
            seq.mark(cursor, 'INSERT · ' + c.path.name, c.method, 'Cyan')
            cursor += n
    return seq
