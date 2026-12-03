"""Tests for voice segmenting and name matching (no robot, no Whisper needed)."""

import numpy as np

from voice import VoiceSegmenter, contains_name

SR = 16000
rng = np.random.default_rng(1)


def room(seconds, level=0.002):
    return (rng.standard_normal(int(SR * seconds)) * level).astype(np.float32)


def word(seconds, level=0.2):
    t = np.arange(int(SR * seconds)) / SR
    sig = sum(np.sin(2 * np.pi * 160 * k * t) / k for k in range(1, 8))
    env = np.minimum(1, np.minimum(t, t[-1] - t) / 0.03)
    return (sig * env * level / 3).astype(np.float32)


def segments(audio, chunk=800):
    seg = VoiceSegmenter()
    out = []
    for i in range(0, len(audio), chunk):
        out += seg.process(audio[i : i + chunk])
    return out


def test_one_word_gives_one_segment_with_right_timing():
    out = segments(np.concatenate([room(1.0), word(0.5), room(1.0)]))
    assert len(out) == 1
    assert abs(out[0].start - 1.0) < 0.25
    assert abs(out[0].end - 1.5) < 0.15


def test_two_words_with_a_pause_give_two_segments():
    out = segments(np.concatenate([room(1.0), word(0.4), room(0.8), word(0.4), room(1.0)]))
    assert len(out) == 2


def test_quiet_room_gives_nothing():
    assert segments(room(3.0)) == []


def test_short_click_is_not_a_word():
    click = (rng.standard_normal(160) * 0.3).astype(np.float32)
    assert segments(np.concatenate([room(1.0), click, room(1.0)])) == []


def test_long_talking_is_cut_into_pieces():
    out = segments(np.concatenate([room(1.0), word(9.0), room(1.0)]))
    assert len(out) >= 2
    assert all(s.end - s.start <= 4.05 for s in out)


def test_name_matching():
    assert contains_name("Hey Reachy!")
    assert contains_name("Richie, look here.")
    assert contains_name("ritchie")
    assert contains_name("Hey, Reachy, come on")
    assert not contains_name("I'm reaching for the cup")
    assert not contains_name("That's rich")
    assert not contains_name("")
    assert contains_name("hey robot", extra_words=["robot"])
