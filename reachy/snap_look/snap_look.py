"""Snap your fingers and Reachy Mini turns to look at you.

How it works:
  1. Reachy's microphones stream audio here; SnapDetector spots the snap.
  2. Reachy's mic array (a ReSpeaker XVF3800) keeps estimating which
     direction sound is coming from (the "direction of arrival", DoA).
     We keep a short history of those readings and take the ones from
     the moment of the snap.
  3. That angle becomes a head yaw: the head turns quickly toward you, the
     body follows part of the way, the antennas perk up.
  4. After a few seconds without another snap, Reachy slowly looks back
     to the front.

Run it on the computer connected to Reachy (or on the Wireless robot itself):

    python snap_look.py            # normal
    python snap_look.py --debug    # also print sound levels and angles live

See README.md for setup and tuning.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import threading
import time
import urllib.request
from collections import deque

import numpy as np
from reachy_mini import ReachyMini
from reachy_mini.utils import create_head_pose

from snap_detector import SnapDetector, SnapDetectorConfig

# Antenna positions in radians, [right, left].
ANTENNAS_REST = [-0.17, 0.17]
ANTENNAS_PERK = [0.5, -0.5]

HEAD_PITCH_DEG = -8.0  # a little upward, toward a face rather than the table
BODY_SHARE = 0.6  # how much of the turn the body does (the head does the rest)
MAX_YAW_DEG = 90.0


class DoaHistory:
    """Polls the sound direction in the background and remembers recent readings."""

    def __init__(self, mini: ReachyMini, hosts: list[str], port: int = 8000) -> None:
        self.mini = mini
        self.urls = [f"http://{h}:{port}/api/state/doa" for h in hosts]
        self.url: str | None = None
        self.readings: deque[tuple[float, float]] = deque(maxlen=200)  # (time, angle_rad)
        self.source = "none"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _read_http(self) -> float | None:
        urls = [self.url] if self.url else self.urls
        for url in urls:
            try:
                with urllib.request.urlopen(url, timeout=0.3) as r:
                    data = json.loads(r.read() or b"null")
                self.url = url
                return None if data is None else float(data["angle"])
            except Exception:
                continue
        return None

    def _read_sdk(self) -> float | None:
        try:
            res = self.mini.media.get_DoA()
        except Exception:
            return None
        return None if res is None else float(res[0])

    def _run(self) -> None:
        while not self._stop.is_set():
            # The daemon's HTTP endpoint shares the mic array safely with other
            # apps, so prefer it. Fall back to reading through the SDK.
            angle = self._read_http()
            if angle is not None:
                self.source = "daemon"
            else:
                angle = self._read_sdk()
                if angle is not None:
                    self.source = "sdk"
            if angle is not None:
                self.readings.append((time.monotonic(), angle))
            time.sleep(0.05)

    def angle_around(self, t: float, before: float = 0.05, after: float = 0.35) -> float | None:
        """Median angle of the readings from just before to a bit after time t."""
        window = [a for (ts, a) in self.readings if t - before <= ts <= t + after]
        if not window:
            return None
        return statistics.median(window)


def doa_to_yaw_deg(angle_rad: float, flip: bool = False) -> float:
    """Mic-array angle -> head yaw.

    The array reports 0 = left, pi/2 = front, pi = right. Head yaw is positive
    to the left. It can't tell front from back, so we always assume front.
    """
    yaw = 90.0 - math.degrees(angle_rad)
    if flip:
        yaw = -yaw
    return max(-MAX_YAW_DEG, min(MAX_YAW_DEG, yaw))


def look(mini: ReachyMini, yaw_deg: float, duration: float, antennas, method: str = "minjerk") -> None:
    mini.goto_target(
        head=create_head_pose(yaw=yaw_deg, pitch=HEAD_PITCH_DEG, degrees=True),
        antennas=antennas,
        body_yaw=math.radians(BODY_SHARE * yaw_deg),
        duration=duration,
        method=method,
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--debug", action="store_true", help="print live sound levels and directions")
    p.add_argument("--flip", action="store_true", help="use if Reachy turns the wrong way")
    p.add_argument("--sensitivity", type=float, default=12.0,
                   help="how much louder than the room a snap must be (lower = more sensitive)")
    p.add_argument("--hold", type=float, default=4.0, help="seconds to keep looking before returning")
    p.add_argument("--host", default="reachy-mini.local", help="robot address, if not on this computer")
    args = p.parse_args()

    with ReachyMini(host=args.host) as mini:
        doa = DoaHistory(mini, hosts=["localhost", args.host])
        doa.start()

        mini.media.start_recording()
        sr = mini.media.get_input_audio_samplerate()
        detector = SnapDetector(SnapDetectorConfig(sample_rate=sr, min_ratio_to_background=args.sensitivity))

        look(mini, 0.0, 1.0, ANTENNAS_REST)
        print("Ready. Snap your fingers! (Ctrl+C to stop)")

        # Map audio time to wall-clock time, so we can match a snap with DoA readings.
        audio_start = time.monotonic()
        looking_since: float | None = None
        last_debug = 0.0

        try:
            while True:
                chunk = mini.media.get_audio_sample()
                if chunk is None:
                    time.sleep(0.005)
                    continue
                now = time.monotonic()
                # Re-anchor: the end of the audio processed so far corresponds to "now".
                audio_start = now - detector.now - len(chunk) / sr
                snaps = detector.process(chunk)

                if args.debug and now - last_debug > 0.25:
                    last_debug = now
                    latest = doa.readings[-1][1] if doa.readings else None
                    ang = f"{math.degrees(latest):5.0f}°" if latest is not None else "  n/a"
                    bar = "#" * min(40, int(detector.last_ratio))
                    print(f"level x{detector.last_ratio:5.1f} {bar:<40} direction {ang} ({doa.source})")

                for t_audio in snaps:
                    t_snap = audio_start + t_audio
                    # Give the mic array a moment to settle on the new direction.
                    time.sleep(max(0.0, t_snap + 0.25 - time.monotonic()))
                    angle = doa.angle_around(t_snap)
                    if angle is None:
                        print("Snap! …but I can't tell the direction (no DoA readings).")
                        continue
                    yaw = doa_to_yaw_deg(angle, args.flip)
                    print(f"Snap! sound from {math.degrees(angle):.0f}° -> turning to {yaw:+.0f}°")

                    # Quick, lively turn with perked antennas.
                    look(mini, yaw, 0.35, ANTENNAS_PERK, method="cartoon")
                    look(mini, yaw, 0.4, ANTENNAS_REST)
                    looking_since = time.monotonic()
                    # Our own motors make noise; don't mistake it for a snap.
                    detector.mute_for(0.3)
                    _drain(mini)

                if looking_since is not None and now - looking_since > args.hold:
                    look(mini, 0.0, 1.5, ANTENNAS_REST)
                    looking_since = None
                    detector.mute_for(0.3)
                    _drain(mini)
        except KeyboardInterrupt:
            print("\nBye!")
        finally:
            doa.stop()
            mini.media.stop_recording()
            look(mini, 0.0, 1.0, ANTENNAS_REST)


def _drain(mini: ReachyMini) -> None:
    """Throw away audio that piled up while the robot was moving."""
    while mini.media.get_audio_sample() is not None:
        pass


if __name__ == "__main__":
    main()
