"""Harder shoots: clock drift, podcasts and recordings with no shared sound."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import factory
from conftest import engine_build, find_tools

FPS = 25


def run(shoot_builder, tmp_path_factory, name, mode='auto', **kwargs):
    ffmpeg, _ = find_tools()
    shoot = shoot_builder(tmp_path_factory.mktemp(name) / name, ffmpeg, **kwargs)
    summary = engine_build({'media_root': str(shoot.root), 'mode': mode, 'fps': str(FPS)})
    project = json.loads((Path(summary['dir']) / 'Project.syncut.json').read_text(encoding='utf-8'))
    media = {m['id']: m for m in project['media']}
    return shoot, summary, project, media


def item_at(items, frame):
    return next((i for i in items if i['start'] <= frame < i['end']), None)


def clock_at(project, media, frame):
    """Shared-clock seconds at a cut frame, read from whichever sound item plays there."""
    cut = project['sequences'][1]
    for track in cut['audio']:
        item = item_at(track['items'], frame)
        if item:
            m = media[item['id']]
            return (m['position'] + item['src'] + frame - item['start']) / FPS
    return None


# ----------------------------------------------------------------------------- drift

SCALE = 1.002  # camera clock 2000 ppm slow: 180 ms (4.5 frames) apart after 90 s


@pytest.fixture(scope='module')
def drift(tmp_path_factory):
    return run(factory.drifting, tmp_path_factory, 'Drift', mode='programme', scale=SCALE)


def test_drift_is_measured(drift):
    _, _, project, media = drift
    camera = next(m for m in media.values() if Path(m['path']).name == 'A001.mov')
    assert camera['scale'] == pytest.approx(SCALE, abs=0.0004)
    assert any('drift' in w.lower() for w in camera['warnings'])


def test_drift_is_corrected_in_the_cut(drift):
    _, _, project, media = drift
    camera = next(m for m in media.values() if Path(m['path']).name == 'A001.mov')
    start = 3.0
    picture = project['sequences'][1]['video'][0]['items']
    checked = 0
    for item in picture:
        for frame in (item['start'], item['end'] - 1):
            clock = clock_at(project, media, frame)
            if clock is None:
                continue
            clip_frame = item['src'] + frame - item['start']
            expected = (clock - start) / SCALE * FPS
            assert abs(clip_frame - expected) <= 1.01, f'frame {frame}: picture {clip_frame} vs sound {expected:.1f}'
            checked += 1
    assert checked >= 2


# ----------------------------------------------------------------------------- unmatched

@pytest.fixture(scope='module')
def lonely(tmp_path_factory):
    return run(factory.unmatched, tmp_path_factory, 'Unmatched', mode='programme')


def test_unmatched_camera_is_flagged_for_review(lonely):
    _, summary, _, media = lonely
    by_name = {Path(m['path']).name: m for m in media.values()}
    assert by_name['A001.mov']['method'] == 'Waveform'
    assert 'review' in by_name['B001.mov']['method'].lower() or by_name['B001.mov']['warnings']
    assert summary['reviews'] >= 1
    assert summary['matches'] == 1


# ----------------------------------------------------------------------------- podcast

@pytest.fixture(scope='module')
def talk(tmp_path_factory):
    return run(factory.podcast, tmp_path_factory, 'Podcast')


def test_podcast_is_detected_and_synced(talk):
    shoot, summary, _, media = talk
    assert summary['mode'] == 'podcast'
    assert summary['matches'] == 4
    frames = {Path(m['path']).name: m['position'] for m in media.values()}
    for name, start in shoot.starts.items():
        assert abs(frames[name] - round(start * FPS)) <= 1, name


def test_podcast_follows_the_speaker(talk):
    shoot, _, project, media = talk
    cut = project['sequences'][1]
    picture = cut['video'][0]['items']
    good = total = 0
    for frame in range(0, cut['frames'], FPS // 2):
        clock = clock_at(project, media, frame)
        item = item_at(picture, frame)
        if clock is None or item is None:
            continue
        speaker = next((who for a, b, who in shoot.turns if a + 1.2 <= clock < b), None)
        if speaker is None:
            continue  # turn changes and pauses: any angle is acceptable
        total += 1
        good += media[item['id']]['group'] == f'Cam {speaker}'
    assert total > 40
    assert good / total >= 0.85, f'right angle {good}/{total}'


# ----------------------------------------------------------------------------- split lavs on a camera

@pytest.fixture(scope='module')
def split(tmp_path_factory):
    ffmpeg, _ = find_tools()
    shoot = factory.split_lavs(tmp_path_factory.mktemp('Split') / 'Episode', ffmpeg)
    roles = {'Cam 01': {'role': 'wide', 'channels': {'1': 'Sara', '2': 'Ali'}},
             'Cam 02': {'role': 'camera', 'speaker': 'Sara'},
             'Cam 03': {'role': 'camera', 'speaker': 'Ali'}}
    summary = engine_build({'media_root': str(shoot.root), 'mode': 'auto', 'fps': str(FPS), 'roles': roles})
    project = json.loads((Path(summary['dir']) / 'Project.syncut.json').read_text(encoding='utf-8'))
    return shoot, summary, project, {m['id']: m for m in project['media']}


def test_split_channels_become_speaker_mics(split):
    _, summary, project, media = split
    assert summary['mode'] == 'podcast'
    mics = sorted((m['group'], m['speaker']) for m in media.values() if m['role'] == 'mic')
    assert mics == [('Cam 01 · Ch 1', 'Sara'), ('Cam 01 · Ch 2', 'Ali')]


def test_split_channels_drive_the_angles(split):
    shoot, _, project, media = split
    cut = project['sequences'][1]
    picture = cut['video'][0]['items']
    names = {'Sara': 'Cam 02', 'Ali': 'Cam 03'}
    good = total = 0
    for frame in range(0, cut['frames'], FPS // 2):
        clock = clock_at(project, media, frame)
        item = item_at(picture, frame)
        if clock is None or item is None:
            continue
        speaker = next((who for a, b, who in shoot.turns if a + 1.2 <= clock < b), None)
        if speaker is None:
            continue
        total += 1
        good += media[item['id']]['group'] == names[speaker]
    assert total > 40
    assert good / total >= 0.85, f'right angle {good}/{total}'
