"""Tests for the snap detector on synthetic audio. Run: python -m pytest reachy/snap_look"""

import numpy as np

from snap_detector import SnapDetector

SR = 16000
rng = np.random.default_rng(0)


def room(seconds: float, level: float = 0.002) -> np.ndarray:
    return (rng.standard_normal(int(SR * seconds)) * level).astype(np.float32)


def snap(level: float = 0.5) -> np.ndarray:
    """A snap: broadband click with a ~8 ms exponential decay."""
    n = int(SR * 0.04)
    env = np.exp(-np.arange(n) / (SR * 0.008))
    return (rng.standard_normal(n) * env * level).astype(np.float32)


def vowel(seconds: float, level: float = 0.3) -> np.ndarray:
    """Speech-like: harmonics of 180 Hz with a slow 60 ms attack."""
    t = np.arange(int(SR * seconds)) / SR
    sig = sum(np.sin(2 * np.pi * 180 * k * t) / k for k in range(1, 8))
    env = np.minimum(1, t / 0.06)
    return (sig * env * level / 3).astype(np.float32)


def run(audio: np.ndarray, chunk: int = 1000) -> list[float]:
    det = SnapDetector()
    times: list[float] = []
    for i in range(0, len(audio), chunk):
        times += det.process(audio[i : i + chunk])
    return times


def test_detects_single_snap_at_the_right_time():
    audio = np.concatenate([room(1.0), snap(), room(1.0)])
    times = run(audio)
    assert len(times) == 1
    assert abs(times[0] - 1.0) < 0.05


def test_detects_two_snaps_far_apart():
    audio = np.concatenate([room(1.0), snap(), room(1.5), snap(0.3), room(0.5)])
    assert len(run(audio)) == 2


def test_ignores_speech():
    audio = np.concatenate([room(1.0), vowel(0.6), room(0.3), vowel(0.4), room(0.5)])
    assert run(audio) == []


def test_ignores_quiet_room():
    assert run(room(3.0)) == []


def test_stereo_input():
    mono = np.concatenate([room(1.0), snap(), room(1.0)])
    assert len(run(np.stack([mono, mono], axis=1))) == 1


def test_mute_suppresses_snaps():
    det = SnapDetector()
    det.mute_for(3.0)
    audio = np.concatenate([room(1.0), snap(), room(1.0)])
    assert det.process(audio) == []
