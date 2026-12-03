"""Where did the sound come from?

Two sources, same interface: ``yaw_between(t_start, t_end)`` gives the head
yaw (degrees, + = Reachy's left) to look at the sound heard in that time
window (time.monotonic() clock), or None if unknown.

- RobotDirections: the real robot's mic array (ReSpeaker XVF3800).
- SimRoom: for the simulator, which has no microphones. A small web page
  shows Reachy from above; you drag a person around it to say where the
  sound comes from. It also has buttons to fake "Reachy!" or a snap, so
  you can try everything without a microphone.
"""

from __future__ import annotations

import json
import math
import statistics
import threading
import time
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_YAW_DEG = 90.0


def doa_to_yaw_deg(angle_rad: float, flip: bool = False) -> float:
    """Mic-array angle -> head yaw.

    The array reports 0 = left, pi/2 = front, pi = right. Head yaw is
    positive to the left. It can't tell front from back; we assume front.
    """
    yaw = 90.0 - math.degrees(angle_rad)
    if flip:
        yaw = -yaw
    return max(-MAX_YAW_DEG, min(MAX_YAW_DEG, yaw))


class RobotDirections:
    """Polls the mic array's direction in the background and keeps a short history."""

    def __init__(self, mini, hosts: list[str], port: int = 8000, flip: bool = False) -> None:
        self.mini = mini
        self.flip = flip
        self.urls = [f"http://{h}:{port}/api/state/doa" for h in hosts]
        self.url: str | None = None
        # (time, angle_rad, speech_detected)
        self.readings: deque[tuple[float, float, bool]] = deque(maxlen=400)
        self.source = "none"
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _read_http(self) -> tuple[float, bool] | None:
        for url in [self.url] if self.url else self.urls:
            try:
                with urllib.request.urlopen(url, timeout=0.3) as r:
                    data = json.loads(r.read() or b"null")
                self.url = url
                return None if data is None else (float(data["angle"]), bool(data["speech_detected"]))
            except Exception:
                continue
        return None

    def _read_sdk(self) -> tuple[float, bool] | None:
        try:
            res = self.mini.media.get_DoA()
        except Exception:
            return None
        return None if res is None else (float(res[0]), bool(res[1]))

    def _run(self) -> None:
        while not self._stop.is_set():
            # The daemon's endpoint shares the mic array safely, so prefer it.
            r = self._read_http()
            if r is not None:
                self.source = "mic array (daemon)"
            else:
                r = self._read_sdk()
                if r is not None:
                    self.source = "mic array (sdk)"
            if r is not None:
                self.readings.append((time.monotonic(), r[0], r[1]))
            time.sleep(0.05)

    def latest_yaw(self) -> float | None:
        return doa_to_yaw_deg(self.readings[-1][1], self.flip) if self.readings else None

    def yaw_between(self, t0: float, t1: float, prefer_speech: bool = True) -> float | None:
        window = [(a, s) for (t, a, s) in self.readings if t0 <= t <= t1]
        if prefer_speech and any(s for _, s in window):
            window = [(a, s) for a, s in window if s]
        if not window:
            return None
        return doa_to_yaw_deg(statistics.median(a for a, _ in window), self.flip)


class SimRoom:
    """A web page to play 'where is the sound' with the simulated robot."""

    def __init__(self, port: int = 8765) -> None:
        self.port = port
        self.person_yaw = 45.0  # degrees, + = Reachy's left
        self.head_yaw = 0.0  # where Reachy is looking now (for drawing)
        self.events: deque[str] = deque(maxlen=8)
        self.fake_triggers: deque[str] = deque()  # "name" / "snap" from the buttons
        self.listening = "…"
        self._lock = threading.Lock()
        html = (Path(__file__).parent / "sim_room.html").read_bytes()
        room = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep the terminal quiet
                pass

            def _json(self, obj):
                body = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/state"):
                    with room._lock:
                        self._json({
                            "person_yaw": room.person_yaw,
                            "head_yaw": room.head_yaw,
                            "events": list(room.events),
                            "listening": room.listening,
                        })
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                data = json.loads(self.rfile.read(n) or b"{}")
                with room._lock:
                    if "person_yaw" in data:
                        room.person_yaw = max(-180.0, min(180.0, float(data["person_yaw"])))
                    if data.get("fake") in ("name", "snap"):
                        room.fake_triggers.append(data["fake"])
                self._json({"ok": True})

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://localhost:{self.port}"

    def log(self, text: str) -> None:
        with self._lock:
            self.events.appendleft(f"{time.strftime('%H:%M:%S')}  {text}")

    def pop_fake_trigger(self) -> str | None:
        with self._lock:
            return self.fake_triggers.popleft() if self.fake_triggers else None

    def latest_yaw(self) -> float:
        return max(-MAX_YAW_DEG, min(MAX_YAW_DEG, self.person_yaw))

    def yaw_between(self, t0: float, t1: float, prefer_speech: bool = True) -> float:
        # The simulated "mic array" is perfect, except it also can't tell
        # front from back, like the real one: behind is folded to the front.
        y = self.person_yaw
        if y > 90:
            y = 180 - y
        elif y < -90:
            y = -180 - y
        return y

    def stop(self) -> None:
        self.server.shutdown()
