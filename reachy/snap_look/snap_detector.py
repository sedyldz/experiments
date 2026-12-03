"""Finger-snap detector.

A snap is a very short, sharp, high-pitched click: the sound jumps from
quiet to loud in a few milliseconds and dies away within ~50 ms. Speech and
music rise more slowly and keep going, so we look for exactly that shape:

1. sudden: the frame's energy is many times the background noise level
   and much louder than the frame just before it;
2. short: a few frames later the energy has already fallen away.

Energy is measured on the first difference of the signal (a cheap high-pass
filter), so low rumbles, footsteps and most of a voice count for little,
while the crack of a snap counts for a lot.

Pure numpy, no robot needed, so it can be tested on recorded or synthetic
audio (see test_snap_detector.py).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass
class SnapDetectorConfig:
    sample_rate: int = 16000
    frame_size: int = 256  # 16 ms at 16 kHz
    # How many times louder than the background a frame must be.
    min_ratio_to_background: float = 12.0
    # How many times louder than the previous frame (the "suddenness").
    min_ratio_to_previous: float = 4.0
    # Absolute floor, so a dead-silent room doesn't make every tick a snap.
    min_energy: float = 0.004
    # Frames after the peak to check that the sound has died away. The first
    # one is skipped: when a snap starts late in a frame, its tail spills over.
    decay_frames: int = 4
    # From the second frame on, energy must be below this fraction of the peak.
    max_decay_fraction: float = 0.35
    # Ignore everything for this long after a detected snap (seconds).
    refractory_s: float = 0.6
    # How quickly the background level follows the room (0..1, per frame).
    background_alpha: float = 0.02


class SnapDetector:
    """Feed it audio chunks; it returns the times (seconds) of snaps found."""

    def __init__(self, config: SnapDetectorConfig | None = None) -> None:
        self.cfg = config or SnapDetectorConfig()
        self._pending = np.zeros(0, dtype=np.float32)
        self._last_sample = 0.0
        self._background: float | None = None
        self._prev_energy = 0.0
        self._frames_seen = 0
        # A candidate snap waiting for its decay check: (peak_energy, frame_index).
        self._candidate: tuple[float, int] | None = None
        self._post_peak: deque[float] = deque(maxlen=self.cfg.decay_frames)
        self._muted_until_frame = -1
        # Latest numbers, handy for a live debug print.
        self.last_energy = 0.0
        self.last_ratio = 0.0

    @property
    def frame_seconds(self) -> float:
        return self.cfg.frame_size / self.cfg.sample_rate

    @property
    def now(self) -> float:
        """Audio time (seconds) of everything processed so far."""
        return self._frames_seen * self.frame_seconds

    def mute_for(self, seconds: float) -> None:
        """Ignore input for a while, e.g. while the robot's own motors are noisy."""
        frames = int(seconds / self.frame_seconds)
        self._muted_until_frame = max(self._muted_until_frame, self._frames_seen + frames)
        self._candidate = None

    def process(self, chunk: np.ndarray) -> list[float]:
        """Process an audio chunk (mono, or (n, channels)) and return snap times."""
        if chunk.ndim == 2:
            chunk = chunk.mean(axis=1)
        chunk = np.asarray(chunk, dtype=np.float32)
        self._pending = np.concatenate([self._pending, chunk])

        found: list[float] = []
        n = self.cfg.frame_size
        while len(self._pending) >= n:
            frame, self._pending = self._pending[:n], self._pending[n:]
            t = self._process_frame(frame)
            if t is not None:
                found.append(t)
        return found

    def _process_frame(self, frame: np.ndarray) -> float | None:
        cfg = self.cfg
        idx = self._frames_seen
        self._frames_seen += 1

        # High-passed energy (RMS of the sample-to-sample difference).
        diff = np.diff(frame, prepend=self._last_sample)
        self._last_sample = float(frame[-1])
        energy = float(np.sqrt(np.mean(diff * diff)))

        if self._background is None:
            self._background = energy
        background = max(self._background, 1e-6)
        ratio = energy / background
        self.last_energy, self.last_ratio = energy, ratio

        result: float | None = None
        muted = idx <= self._muted_until_frame

        if self._candidate is not None:
            peak, peak_idx = self._candidate
            if energy > peak:
                # Still rising: move the peak forward.
                self._candidate = (energy, idx)
                self._post_peak.clear()
            else:
                self._post_peak.append(energy)
                if len(self._post_peak) == cfg.decay_frames:
                    if max(list(self._post_peak)[1:]) < cfg.max_decay_fraction * peak:
                        result = peak_idx * self.frame_seconds
                        self._muted_until_frame = idx + int(cfg.refractory_s / self.frame_seconds)
                    self._candidate = None
                    self._post_peak.clear()
        elif not muted:
            sudden = energy > cfg.min_ratio_to_previous * max(self._prev_energy, 1e-6)
            loud = ratio > cfg.min_ratio_to_background and energy > cfg.min_energy
            if sudden and loud:
                self._candidate = (energy, idx)
                self._post_peak.clear()

        # Only learn the background from ordinary frames, not from snaps.
        if self._candidate is None and result is None and ratio < 3.0:
            a = cfg.background_alpha
            self._background = (1 - a) * self._background + a * energy

        self._prev_energy = energy
        return result
