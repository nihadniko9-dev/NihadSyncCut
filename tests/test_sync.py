from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import pytest

from syncut.media import Clip, source_timecode
from syncut.engine import safe_name, validate
from syncut.speech import merge
from syncut.sync import place


@pytest.mark.parametrize('automatic', [False, True])
def test_two_recordings_are_compared_and_synced(automatic):
    sound = Clip(Path('recorder.wav'), 0, 'Recorder', 'master', '', 0, '', 0, 1, duration=12)
    camera = Clip(Path('picture.mov'), int(not automatic), 'Camera', 'camera', '', 0, '', 1, 2, duration=8)
    with patch('syncut.sync.match', return_value=(1.8, .95, 0.0, .9)) as compare:
        edges = place([camera, sound], False, Fraction(25), lambda message: None, automatic=automatic)
    compare.assert_called_once_with(sound, camera)
    assert edges == [(1, 2, 1.8, .95)]
    assert camera.start == 1.8
    assert camera.method == 'Waveform'


@pytest.mark.parametrize('tc, fps, seconds', [
    ('00:00:01:00', Fraction(25), 1.0),
    ('01:00:00:00', Fraction(24), 3600.0),
    ('00:01:00;02', Fraction(30000, 1001), 1800 / (30000 / 1001)),
    ('00:01:00;00', Fraction(30000, 1001), None),   # dropped frame number
    ('25:00:00:00', Fraction(25), None),
    ('garbage', Fraction(25), None),
])
def test_source_timecode(tc, fps, seconds):
    value = source_timecode(tc, fps)
    if seconds is None:
        assert value is None
    else:
        assert value == pytest.approx(seconds)


def test_safe_name_is_always_a_valid_folder():
    assert safe_name('a/b:c') == 'a_b_c'
    assert safe_name('CON') == 'Project CON'
    assert safe_name('  ...  ') == 'Nihad Project'


def test_merge_joins_close_ranges():
    assert merge([(5, 6), (0, 1), (1.1, 2)], gap=0.2) == [(0, 2), (5, 6)]
    assert merge([(3, 2)]) == []


def test_validate_rejects_missing_folder(tmp_path):
    with pytest.raises(ValueError):
        validate({'media_root': str(tmp_path / 'nope')})
    cfg = validate({'media_root': str(tmp_path)})
    assert cfg['name'] == tmp_path.name and cfg['mode'] == 'auto'


def test_cameras_round_relative_to_the_best_sound():
    """Rounding each clip alone could leave a camera a whole frame off its sound."""
    from syncut.sync import snap
    fps = 25.0
    sound = Clip(Path('lav.wav'), 0, 'Lav', 'master', '', 0, '', 0, 1, duration=60, quality=-25, selected=[0])
    camera = Clip(Path('cam.mov'), 1, 'Cam', 'camera', '', 0, '', 1, 2, duration=50, quality=-50, selected=[0])
    exact = {sound: 10.019, camera: 13.739}   # alone: 10.000 and 13.760 -> 41 ms apart
    snap([sound, camera], exact, [sound, camera], fps)
    error = (camera.start - sound.start) - (exact[camera] - exact[sound])
    assert abs(error) <= 0.5 / fps + 1e-9


def test_voice_rows_compare_voices_not_microphones():
    import numpy as np
    from syncut.timeline import same_microphone
    lav = Clip(Path('lav.mov'), 0, 'Cam 01', 'wide', '', 0, '', 0, 1)
    scratch = Clip(Path('cam2.mov'), 1, 'Cam 02', 'camera', '', 0, '', 1, 2)
    vec = lambda shift: np.r_[np.full(13, shift), np.zeros(17)].astype('f4')
    rows = [(lav, i, i + 1, vec(0)) for i in range(20)] + [(scratch, 0, 1, vec(5))]
    kept = same_microphone(rows)
    assert all(r[0] is lav for r in kept) and len(kept) == 20      # a few seconds of another mic are dropped
    both = [(lav, i, i + 1, vec(0)) for i in range(10)] + [(scratch, i, i + 1, vec(5)) for i in range(10)]
    normalised = same_microphone(both)
    assert np.allclose([r[3][:13] for r in normalised], 0)         # each mic's colour removed


def test_close_microphone_beats_a_room_microphone_of_equal_loudness():
    import numpy as np
    import factory
    from syncut.media import sound_quality
    dry = factory.performance(40, seed=9)[::3]                      # 16 kHz
    rng = np.random.default_rng(1)
    tail = rng.normal(0, 1, 8000) * np.exp(-np.arange(8000) / 2400)  # ~0.5 s room reverb
    room = np.convolve(dry, tail)[:len(dry)]
    room *= np.sqrt(np.mean(dry ** 2) / np.mean(room ** 2))         # same loudness
    pcm = lambda x: (np.clip(x, -1, 1) * 32767).astype('<i2')
    assert sound_quality(pcm(dry)) > sound_quality(pcm(room)) + 6
