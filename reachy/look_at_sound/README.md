# Reachy, look at me!

Say **"Reachy"** (or snap your fingers) and Reachy Mini turns to look at
where the sound came from. The head turns quickly, the body follows part of
the way, and the antennas flick. After a few quiet seconds it looks back to
the front.

## How it works

1. **Listening:** the microphone audio goes to two listeners at once.
   - `voice.py` cuts out pieces of talking and asks **Whisper** (speech
     recognition that runs on your computer, no internet needed after the
     first download) what was said. If the text has "Reachy" in it, that
     counts. Whisper doesn't know the name and often writes "Richie", so that
     counts too.
   - `snap_detector.py` listens for finger snaps.
2. **Where it came from:**
   - *Real robot:* Reachy's 4-microphone array works out the direction of
     sound. We use the direction measured *while the name was said*.
   - *Simulator:* it has no microphones, so a web page (`sim_room.html`)
     shows Reachy from above and you **drag a person** to where the sound
     comes from.
3. **Turning:** that direction becomes a head turn.

## Setup (once)

You need Python 3.11 or newer. In the `experiments` folder:

```bash
python3 -m venv .venv
```

```bash
source .venv/bin/activate
```

```bash
pip install -r reachy/look_at_sound/requirements.txt
```

## Try it in the simulator

**Terminal 1:** start the simulated robot. A 3D window opens with Reachy.

On a Mac:

```bash
mjpython -m reachy_mini.daemon.app.main --sim
```

On Windows or Linux:

```bash
reachy-mini-daemon --sim
```

**Terminal 2:** start the listening program:

```bash
source .venv/bin/activate
```

```bash
python reachy/look_at_sound/look_at_sound.py --sim --debug
```

A web page opens (http://localhost:8765). Put it next to the 3D window, then:

1. Drag the blue person somewhere around Reachy.
2. Say **"Reachy"** into your computer's mic, or click **Say "Reachy" (fake)**.
3. Watch Reachy turn in the 3D window.

The first run downloads the speech model (~150 MB). On a Mac, allow
microphone access for Terminal if asked.

## Run it on the real robot

- **Lite (USB):** plug it in and start `reachy-mini-daemon` in terminal 1.
- **Wireless:** turn it on, on the same Wi-Fi. Nothing to start.

Then:

```bash
python reachy/look_at_sound/look_at_sound.py --debug
```

Stand to one side and say "Reachy".

## Options

| Option | What it does |
|---|---|
| `--listen name` / `snap` / `both` | React to the name, snaps, or both (default) |
| `--whisper tiny.en` | Faster speech recognition, less accurate. `small.en` is slower and better |
| `--also-answer-to robot hey` | Extra words that count as the name |
| `--flip` | Use if the real robot turns the wrong way |
| `--snap-sensitivity 6` | React to quieter snaps (default 12) |
| `--hold 2` | Seconds to keep looking (default 4) |
| `--debug` | Show sound level, direction and everything it heard |

## Limits

- The mic array can't tell **front from back**. A voice from behind makes
  Reachy look to the front at the same angle. The simulator copies this.
- Whisper needs the word to finish, so Reachy turns about half a second to a
  second after you say its name.
- Over a few seconds of continuous talking, the speech is cut into pieces,
  and a name right on a cut could be missed.

## Tests (no robot needed)

```bash
python -m pytest reachy/look_at_sound
```
