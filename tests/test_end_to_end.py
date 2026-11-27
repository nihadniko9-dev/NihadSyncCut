"""Run the whole pipeline on a synthetic shoot and check what editors receive."""
from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import pytest

from conftest import engine_build, find_tools
from factory import interview

FPS = 25


@pytest.fixture(scope='module')
def result(tmp_path_factory):
    ffmpeg, _ = find_tools()
    shoot = interview(tmp_path_factory.mktemp('shoot') / 'Episode 01', ffmpeg)
    summary = engine_build({'media_root': str(shoot.root), 'mode': 'programme', 'fps': '25'})
    folder = Path(summary['dir'])
    project = json.loads((folder / 'Project.syncut.json').read_text(encoding='utf-8'))
    return shoot, summary, folder, project


def test_every_file_is_found(result):
    _, summary, _, project = result
    assert summary['clips'] == 3
    assert summary['video'] == 2 and summary['audio'] == 1
    assert summary['skipped'] == 0
    assert {Path(m['path']).name for m in project['media']} == {'Recorder Master.wav', 'A001.mov', 'B001.mov'}


def test_offsets_match_the_real_shoot(result):
    shoot, _, _, project = result
    frames = {Path(m['path']).name: m['position'] for m in project['media']}
    origin = min(frames.values())
    for name, start in shoot.starts.items():
        expected = round(start * FPS)
        assert abs((frames[name] - origin) - expected) <= 1, f'{name}: {frames[name] - origin} != {expected}'


def test_sync_is_from_audio_and_needs_no_review(result):
    _, summary, _, project = result
    assert summary['matches'] == 2
    for m in project['media']:
        if Path(m['path']).name != 'Recorder Master.wav':
            assert m['method'] == 'Waveform'


def test_outputs_are_written_and_valid(result):
    _, summary, folder, project = result
    for name in ('01_Master_Sync.xml', '02_Editable_Cut.xml', 'Premiere_Project.xml',
                 'Sync_Report.csv', 'Setup.json', 'Project.syncut.json'):
        assert (folder / name).is_file(), name
    for name in ('01_Master_Sync.xml', '02_Editable_Cut.xml', 'Premiere_Project.xml'):
        root = ET.parse(folder / name).getroot()
        assert root.tag == 'xmeml'
    assert Fraction(project['fps']) == FPS
    assert summary['timelines'] == 2


def test_programme_cut_is_shorter_than_master(result):
    _, _, _, project = result
    master, cut = project['sequences']
    assert 0 < cut['frames'] <= master['frames']
    assert cut['video'][0]['items'], 'the programme cut has picture'
