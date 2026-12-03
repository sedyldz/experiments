"""Hearing Reachy's name.

Two steps:

1. VoiceSegmenter cuts the audio stream into short "someone is talking"
   pieces, using loudness compared to the room's background level.
2. NameSpotter runs each piece through Whisper (an offline speech
   recognizer, via faster-whisper) and checks whether the text contains
   "Reachy". Whisper doesn't know the name, so it often writes it as
   "Richie" or "Ritchie"; those count too.

Each piece keeps its start and end time, so we can later ask the mic array
which direction the sound came from *while the name was being said*.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass

import numpy as np

# Ways Whisper tends to spell "Reachy".
NAME_SPELLINGS = [
    "reachy", "reachie", "reechy", "reachee",
    "richie", "ritchie", "ritchy", "richy", "ritchey", "richey",
    "retchy", "reach e", "reach me",
]


def contains_name(text: str, extra_words: list[str] | None = None) -> bool:
    """True if the transcript contains Reachy's name (or a common misspelling)."""
    words = NAME_SPELLINGS + [w.lower() for w in (extra_words or [])]
    clean = " " + re.sub(r"[^a-z ]+", " ", text.lower()) + " "
    clean = re.sub(r"\s+", " ", clean)
    return any(f" {w} " in clean for w in words)


@dataclass
class VoiceSegment:
    audio: np.ndarray  # mono float32
    start: float  # seconds, audio clock
    end: float


@dataclass
class VoiceSegmenterConfig:
    sample_rate: int = 16000
    frame_s: float = 0.03
    start_ratio: float = 3.5  # this many times the background to count as talking
    start_frames: int = 3  # ...for this many frames in a row (~90 ms)
    stop_ratio: float = 2.0  # below this...
    stop_s: float = 0.4  # ...for this long ends the piece
    min_energy: float = 0.003
    min_len_s: float = 0.25  # shorter than this is a click, not a word
    max_len_s: float = 4.0  # longer talking is cut into pieces
    preroll_s: float = 0.2  # keep a bit before the start, so the first sound isn't cut
    background_alpha: float = 0.03


class VoiceSegmenter:
    """Feed audio chunks; returns finished VoiceSegments."""

    def __init__(self, config: VoiceSegmenterConfig | None = None) -> None:
        self.cfg = config or VoiceSegmenterConfig()
        self.frame = int(self.cfg.sample_rate * self.cfg.frame_s)
        self._pending = np.zeros(0, dtype=np.float32)
        self._frames_seen = 0
        self._background: float | None = None
        self._preroll: deque[np.ndarray] = deque(maxlen=max(1, int(self.cfg.preroll_s / self.cfg.frame_s)))
        self._loud_run: list[np.ndarray] = []
        self._current: list[np.ndarray] | None = None
        self._current_start = 0.0
        self._quiet_frames = 0
        self.talking = False
        self.last_ratio = 0.0

    def reset(self) -> None:
        """Forget any half-heard piece (e.g. after throwing away audio)."""
        self._current = None
        self._loud_run = []
        self._preroll.clear()
        self.talking = False

    def skip(self, seconds: float) -> None:
        """Account for audio that was thrown away, keeping the clock right."""
        self._frames_seen += int(seconds / self.cfg.frame_s)
        self.reset()

    def process(self, chunk: np.ndarray) -> list[VoiceSegment]:
        if chunk.ndim == 2:
            chunk = chunk.mean(axis=1)
        self._pending = np.concatenate([self._pending, np.asarray(chunk, dtype=np.float32)])
        out: list[VoiceSegment] = []
        while len(self._pending) >= self.frame:
            f, self._pending = self._pending[: self.frame], self._pending[self.frame :]
            seg = self._process_frame(f)
            if seg is not None:
                out.append(seg)
        return out

    def _t(self, frame_idx: int) -> float:
        return frame_idx * self.cfg.frame_s

    def _process_frame(self, f: np.ndarray) -> VoiceSegment | None:
        cfg = self.cfg
        idx = self._frames_seen
        self._frames_seen += 1
        energy = float(np.sqrt(np.mean((f - f.mean()) ** 2)))
        if self._background is None:
            self._background = max(energy, 1e-5)
        ratio = energy / max(self._background, 1e-5)
        self.last_ratio = ratio
        out: VoiceSegment | None = None

        if self._current is None:
            if ratio > cfg.start_ratio and energy > cfg.min_energy:
                self._loud_run.append(f)
                if len(self._loud_run) >= cfg.start_frames:
                    pre = list(self._preroll)
                    self._current = pre + self._loud_run
                    self._current_start = self._t(idx + 1 - len(self._current))
                    self._loud_run = []
                    self._quiet_frames = 0
                    self.talking = True
            else:
                # Not talking: these frames become pre-roll; learn the background.
                self._preroll.extend(self._loud_run)
                self._loud_run = []
                self._preroll.append(f)
                a = cfg.background_alpha
                self._background = (1 - a) * self._background + a * energy
        else:
            self._current.append(f)
            self._quiet_frames = self._quiet_frames + 1 if ratio < cfg.stop_ratio else 0
            length = len(self._current) * cfg.frame_s
            ended = self._quiet_frames * cfg.frame_s >= cfg.stop_s
            if ended or length >= cfg.max_len_s:
                frames = self._current
                if ended:  # drop the trailing silence
                    frames = frames[: len(frames) - self._quiet_frames + 2]
                dur = len(frames) * cfg.frame_s
                if dur >= cfg.min_len_s:
                    out = VoiceSegment(np.concatenate(frames), self._current_start, self._current_start + dur)
                self._current = None
                self._preroll.clear()
                self.talking = False
        return out


class NameSpotter:
    """Turns a voice segment into text with Whisper and checks for the name."""

    def __init__(self, model: str = "base.en", extra_words: list[str] | None = None) -> None:
        from faster_whisper import WhisperModel  # imported here: it's slow and optional

        print(f"Loading speech recognizer ({model}); the first time this downloads it…")
        self.model = WhisperModel(model, device="cpu", compute_type="int8")
        self.extra_words = extra_words

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.model.transcribe(
            audio.astype(np.float32),
            language="en",
            beam_size=1,
            # Mentioning the name nudges Whisper to spell it this way.
            initial_prompt="Hey Reachy.",
            condition_on_previous_text=False,
            vad_filter=False,
        )
        texts = [s.text for s in segments if s.no_speech_prob < 0.6]
        return " ".join(texts).strip()

    def heard_name(self, text: str) -> bool:
        return contains_name(text, self.extra_words)
