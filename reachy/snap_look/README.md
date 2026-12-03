# Snap → Reachy looks at you

Snap your fingers and Reachy Mini quickly turns its head toward you. Its body
follows part of the way and its antennas give a little flick. After a few
seconds it slowly looks back to the front.

## How it works

1. **Hearing the snap:** `snap_detector.py` listens to Reachy's microphones and
   looks for a sound that is *sudden* (from quiet to loud in a few ms) and
   *short* (gone within ~50 ms). Snaps and claps match that shape. Speech
   doesn't.
2. **Where it came from:** Reachy's 4-mic array works out which direction
   sound is coming from. We read the direction from the moment of the snap.
3. **Turning:** the direction becomes a head turn, with the body doing 60% of
   it so it looks natural.

## Run it

On the computer Reachy is plugged into (Lite), or on the Wireless robot:

```bash
pip install reachy-mini
```

```bash
python snap_look.py --debug
```

`--debug` prints a live sound meter and the direction Reachy hears. Watch it
while you snap to tune things.

## If it doesn't work right

| Problem | Try |
|---|---|
| Ignores your snaps | `--sensitivity 6` (lower = more sensitive) |
| Reacts to talking or noise | `--sensitivity 20` |
| Turns the **wrong way** (left ↔ right) | `--flip` |
| Says "can't tell the direction" | Mic array firmware must be ≥ 2.1.0 (see Reachy docs) |
| Looks too long / too short | `--hold 2` (seconds) |

## Limits

- The mic array can't tell **front from back**, so a snap behind Reachy makes
  it look to the front at the same angle.
- The mic array's direction estimate is tuned for **voices**, so for a very
  short snap it may lag or be a bit off. Watch `--debug` to see how well it
  follows. If it's unreliable, the next step is to turn roughly toward the
  sound, then use the camera to find your face and look right at you.

## Tests (no robot needed)

```bash
python -m pytest
```
