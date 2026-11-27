"""Speaker recognition pieces: Kaldi-style features, clustering, windows and the model."""
import numpy as np
import pytest

from syncut import voices


def test_fbank_matches_kaldi_framing_and_is_mean_normalised():
    rng = np.random.default_rng(0)
    pcm = (rng.normal(0, 3000, 16000 * 2)).astype(np.float32)   # 2 s, int16 scale
    feats = voices.fbank(pcm)
    assert feats.shape == (1 + (len(pcm) - 400) // 160, 80)      # 25 ms frames, 10 ms hop, snip edges
    assert np.allclose(feats.mean(axis=0), 0, atol=1e-4)
    assert np.isfinite(feats).all()
    assert voices.fbank(np.zeros(100, np.float32)).shape == (0, 80)


def test_mel_bank_covers_20hz_to_nyquist():
    bank = voices.MEL_BANK
    assert bank.shape == (80, 256)
    assert bank[:, 0].max() == 0                 # DC (0 Hz) is below the 20 Hz floor
    assert (bank.max(axis=1) > 0).all()          # every filter sees some FFT bins (low ones are narrow, as in Kaldi)
    assert (bank[20:].max(axis=1) > 0.5).all()   # wider filters peak properly


def test_cluster_separates_speakers_and_reports_confidence():
    rng = np.random.default_rng(1)
    a, b = rng.normal(size=512), rng.normal(size=512)
    rows = np.vstack([a + rng.normal(0, 0.3, 512) for _ in range(40)] + [b + rng.normal(0, 0.3, 512) for _ in range(25)])
    rows /= np.linalg.norm(rows, axis=1, keepdims=True)
    labels, centers, confidence = voices.cluster(rows, 2)
    assert len(set(labels[:40])) == 1 and len(set(labels[40:])) == 1 and labels[0] != labels[40]
    assert confidence.min() > 0.5 and centers.shape == (2, 512)


def test_windows_cover_long_regions_and_centre_short_ones():
    assert voices.windows(10.0, 10.8) == [(9.65, 11.15)]
    spans = voices.windows(0.0, 6.0)
    assert spans[0] == (0.0, 1.5) and spans[-1][1] <= 6.0
    assert all(abs((b - a) - voices.WINDOW) < 1e-9 for a, b in spans)
    assert all(abs(spans[i + 1][0] - spans[i][0] - voices.HOP) < 1e-9 for i in range(len(spans) - 1))


@pytest.mark.skipif(not voices.Embedder().available, reason='speaker model not installed (models/)')
def test_model_gives_stable_unit_embeddings():
    rng = np.random.default_rng(2)
    segment = rng.normal(0, 2000, int(voices.WINDOW * voices.SR)).astype(np.float32)
    first, second = voices.Embedder().embed([segment, segment])
    assert first.shape == (512,)
    assert abs(np.linalg.norm(first) - 1) < 1e-4
    assert np.allclose(first, second, atol=1e-5)
