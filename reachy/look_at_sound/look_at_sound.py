"""Say "Reachy" (or snap your fingers) and Reachy Mini turns to look at you.

    python look_at_sound.py --sim     # with the simulator + a page to place the sound
    python look_at_sound.py           # with the real robot

What happens:
  1. Listen: the microphone audio goes to two listeners at once:
     - voice.py finds pieces of talking and asks Whisper (offline speech
       recognition) whether "Reachy" was said;
     - snap_detector.py spots finger snaps.
  2. Where: we ask which direction the sound came from during exactly that
     moment. On the real robot, its 4-microphone array tells us. In the
     simulator, which has no microphones, you place the person on a web page.
  3. Look: the head turns toward the sound, the body follows part of the way,
     the antennas flick. After a few quiet seconds it looks back to the front.

See README.md for setup.
"""

from __future__ import annotations

import argparse
import math
import queue
import threading
import time
import webbrowser
from dataclasses import dataclass

import numpy as np

from directions import RobotDirections, SimRoom
from snap_detector import SnapDetector, SnapDetectorConfig
from voice import NameSpotter, VoiceSegmenter, VoiceSegmenterConfig

SR = 16000
ANTENNAS_REST = [-0.17, 0.17]  # radians, [right, left]
ANTENNAS_PERK = [0.5, -0.5]
HEAD_PITCH_DEG = -8.0  # slightly upward, toward a face
BODY_SHARE = 0.6  # the body does 60% of a turn, the head the rest


# ---------------------------------------------------------------- microphones

class RobotMic:
    """Reachy's own microphones (16 kHz)."""

    def __init__(self, mini) -> None:
        self.mini = mini
        mini.media.start_recording()
        self.sample_rate = mini.media.get_input_audio_samplerate()
        self.name = "Reachy's microphones"

    def read(self) -> np.ndarray | None:
        return self.mini.media.get_audio_sample()

    def close(self) -> None:
        self.mini.media.stop_recording()


class LaptopMic:
    """This computer's microphone (used with the simulator)."""

    def __init__(self) -> None:
        import sounddevice as sd

        self.sample_rate = SR
        self._q: queue.Queue[np.ndarray] = queue.Queue()
        self._stream = sd.InputStream(
            samplerate=SR, channels=1, dtype="float32", blocksize=512,
            callback=lambda data, frames, t, status: self._q.put(data[:, 0].copy()),
        )
        self._stream.start()
        self.name = "this computer's microphone"

    def read(self) -> np.ndarray | None:
        try:
            return self._q.get_nowait()
        except queue.Empty:
            return None

    def close(self) -> None:
        self._stream.stop()
        self._stream.close()


# ---------------------------------------------------------------- moving

def look(mini, yaw_deg: float, duration: float, antennas, method: str = "minjerk") -> None:
    from reachy_mini.utils import create_head_pose

    mini.goto_target(
        head=create_head_pose(yaw=yaw_deg, pitch=HEAD_PITCH_DEG, degrees=True),
        antennas=antennas,
        body_yaw=math.radians(BODY_SHARE * yaw_deg),
        duration=duration,
        method=method,
    )


# ---------------------------------------------------------------- main loop

@dataclass
class Heard:
    kind: str  # "name" or "snap"
    t0: float  # time.monotonic() when the sound started
    t1: float  # ...and ended
    text: str = ""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sim", action="store_true", help="use the simulator (opens the sound-room page)")
    p.add_argument("--listen", choices=["name", "snap", "both"], default="both", help="what to react to")
    p.add_argument("--whisper", default="base.en", help="speech model: tiny.en (fastest), base.en, small.en (best)")
    p.add_argument("--also-answer-to", nargs="*", default=[], metavar="WORD",
                   help="extra words that count as the name, e.g. robot")
    p.add_argument("--laptop-mic", action="store_true", help="use this computer's mic even with the real robot")
    p.add_argument("--flip", action="store_true", help="use if Reachy turns the wrong way")
    p.add_argument("--snap-sensitivity", type=float, default=12.0, help="lower = reacts to quieter snaps")
    p.add_argument("--hold", type=float, default=4.0, help="seconds to keep looking before looking back")
    p.add_argument("--host", default="reachy-mini.local", help="robot address, if not on this computer")
    p.add_argument("--debug", action="store_true", help="print live sound levels and everything heard")
    args = p.parse_args()

    from reachy_mini import ReachyMini

    want_name = args.listen in ("name", "both")
    want_snap = args.listen in ("snap", "both")

    # Load the speech model before connecting, since it can take a while.
    spotter = None
    if want_name:
        try:
            spotter = NameSpotter(args.whisper, args.also_answer_to)
        except ImportError:
            print("! Speech recognition isn't installed (pip install faster-whisper), so I can't hear my name.")

    if args.sim:
        mini = ReachyMini(media_backend="no_media")
    else:
        mini = ReachyMini(host=args.host)

    with mini:
        room: SimRoom | None = None
        if args.sim:
            room = SimRoom()
            directions = room
            print(f"Sound room page: {room.url}")
            webbrowser.open(room.url)
        else:
            directions = RobotDirections(mini, hosts=["localhost", args.host], flip=args.flip)

        mic = None
        try:
            mic = LaptopMic() if (args.sim or args.laptop_mic) else RobotMic(mini)
        except Exception as e:  # no mic, no permission, sounddevice missing…
            print(f"! Couldn't open a microphone ({e}).")
            if room:
                print("  You can still use the buttons on the page.")
        if room:
            room.listening = mic.name if mic else "off (use the buttons)"

        sr = mic.sample_rate if mic else SR
        snaps = SnapDetector(SnapDetectorConfig(sample_rate=sr, min_ratio_to_background=args.snap_sensitivity))
        voice = VoiceSegmenter(VoiceSegmenterConfig(sample_rate=sr))

        # Speech recognition runs in its own thread so listening never pauses.
        to_transcribe: queue.Queue = queue.Queue()
        heard_q: queue.Queue[Heard] = queue.Queue()

        def transcriber() -> None:
            while True:
                audio, t0, t1 = to_transcribe.get()
                if sr != SR:  # Whisper wants 16 kHz
                    audio = np.interp(np.arange(0, len(audio), sr / SR), np.arange(len(audio)), audio)
                text = spotter.transcribe(audio)
                if args.debug and text:
                    print(f'  heard: "{text}"')
                if text and spotter.heard_name(text):
                    heard_q.put(Heard("name", t0, t1, text))

        if spotter and mic:
            threading.Thread(target=transcriber, daemon=True).start()

        look(mini, 0.0, 1.0, ANTENNAS_REST)
        what = {"name": 'say "Reachy"', "snap": "snap your fingers", "both": 'say "Reachy" or snap your fingers'}
        print(f"Ready: {what[args.listen]}. Listening with {mic.name if mic else 'no microphone'}. Ctrl+C to stop.")

        fed = 0  # samples given to the listeners so far
        looking_since: float | None = None
        last_debug = 0.0

        def react(h: Heard) -> None:
            nonlocal looking_since
            if not args.sim:
                # Let the mic array's direction estimate catch up with the sound.
                time.sleep(max(0.0, h.t1 + 0.25 - time.monotonic()))
            yaw = directions.yaw_between(h.t0 - 0.1, h.t1 + 0.25)
            label = f'"{h.text}"' if h.text else ("my name" if h.kind == "name" else "a snap")
            if yaw is None:
                print(f"Heard {label}, but couldn't tell the direction.")
                return
            print(f"Heard {label} from {yaw:+.0f}° -> looking there")
            if room:
                room.log(f"heard {label} -> looking {yaw:+.0f}°")
            look(mini, yaw, 0.35, ANTENNAS_PERK, method="cartoon")
            look(mini, yaw, 0.4, ANTENNAS_REST)
            if room:
                room.head_yaw = yaw
            looking_since = time.monotonic()
            after_moving()

        def after_moving() -> None:
            """Our own motors are noisy: skip that audio so we don't hear ourselves."""
            snaps.mute_for(0.3)
            voice.reset()
            if mic:
                while mic.read() is not None:
                    pass

        try:
            while True:
                now = time.monotonic()
                chunk = mic.read() if mic else None
                if chunk is not None:
                    if chunk.ndim == 2:
                        chunk = chunk.mean(axis=1)
                    fed += len(chunk)
                    offset = now - fed / sr  # audio clock -> wall clock

                    if want_snap:
                        for t in snaps.process(chunk):
                            heard_q.put(Heard("snap", offset + t, offset + t + 0.05))
                    if spotter:
                        for seg in voice.process(chunk):
                            to_transcribe.put((seg.audio, offset + seg.start, offset + seg.end))

                    if args.debug and now - last_debug > 0.25:
                        last_debug = now
                        bar = "#" * min(30, int(voice.last_ratio * 3))
                        talk = "talking" if voice.talking else "       "
                        y = directions.latest_yaw()
                        ys = f"{y:+4.0f}°" if y is not None else " n/a"
                        print(f"  level {bar:<30} {talk}  direction {ys}")

                if room:
                    fake = room.pop_fake_trigger()
                    if fake:
                        heard_q.put(Heard(fake, now - 0.3, now, ""))

                try:
                    react(heard_q.get_nowait())
                except queue.Empty:
                    pass

                if looking_since is not None and now - looking_since > args.hold:
                    look(mini, 0.0, 1.5, ANTENNAS_REST)
                    if room:
                        room.head_yaw = 0.0
                    looking_since = None
                    after_moving()

                if chunk is None:
                    time.sleep(0.005)
        except KeyboardInterrupt:
            print("\nBye!")
        finally:
            if mic:
                mic.close()
            directions.stop()
            look(mini, 0.0, 1.0, ANTENNAS_REST)


if __name__ == "__main__":
    main()
