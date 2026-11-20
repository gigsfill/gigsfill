#!/usr/bin/env python3
"""A music bed, synthesised here, owing nobody anything.

    venv/bin/python video/music.py 68.1 video/scripts/venue-post-a-gig-bed.wav

Google's Lyria is on this API key and would do this better, but the free
tier's quota for it is **limit: 0** -- not a daily cap, simply off until
billing is enabled on the project. A library track means a license to
read and honour, and most "royalty free" ones want an attribution card
that would be the only credit in a 68-second video.

So: four chords, a soft pulse, and a lot of filtering, written with the
standard library. It is deliberately plain. A bed under a voice should
be felt and not listened to -- no lead line, no drums, nothing that
resolves hard enough to pull an ear off the narration.

If billing ever goes on, replace this with Lyria and keep the call
signature; everything downstream takes a wav of a given length.
"""
import argparse
import math
import pathlib
import random
import struct
import sys
import wave

RATE = 48000

# Am7 - Fmaj7 - Cmaj7 - G6. Four bars, no leading tone pulling anywhere:
# a progression that can repeat under speech without announcing a start
# or an end. Frequencies in Hz, root first.
PROGRESSION = [
    [220.00, 261.63, 329.63, 392.00],   # A3 C4 E4 G4
    [174.61, 261.63, 349.23, 440.00],   # F3 C4 F4 A4
    [130.81, 261.63, 329.63, 392.00],   # C3 C4 E4 G4
    [196.00, 246.94, 293.66, 392.00],   # G3 B3 D4 G4
]
BAR = 4.0                                # seconds per chord


def soft(x):
    """A gentle saturation, so stacked sines never sound like a test tone."""
    return math.tanh(x * 1.4) / 1.4


def render(seconds, seed=7):
    rnd = random.Random(seed)
    n = int(seconds * RATE)
    out = [0.0] * n

    # Pads. Each note is two slightly detuned sines an octave apart, with
    # a long attack and release, so chords breathe into each other rather
    # than switching.
    bar_n = int(BAR * RATE)
    for b in range(int(seconds / BAR) + 2):
        chord = PROGRESSION[b % len(PROGRESSION)]
        start = b * bar_n
        length = int(bar_n * 1.6)              # overlap into the next bar
        for i, f in enumerate(chord):
            detune = 1.0 + (rnd.random() - 0.5) * 0.0018
            amp = 0.22 if i == 0 else 0.13
            phase = rnd.random() * math.tau
            for s in range(length):
                k = start + s
                if k >= n:
                    break
                t = s / RATE
                # attack 0.9s, release over the rest
                env = min(1.0, t / 0.9) * max(0.0, 1.0 - t / (length / RATE))
                env *= env
                v = math.sin(math.tau * f * detune * t + phase)
                v += 0.35 * math.sin(math.tau * f * 2 * detune * t + phase)
                out[k] += v * amp * env * 0.5

    # A pulse on the half-note: a short, soft blip an octave up from the
    # chord root. It gives the bed a heartbeat without being a drum.
    step = BAR / 2
    for p in range(int(seconds / step) + 1):
        chord = PROGRESSION[int(p * step / BAR) % len(PROGRESSION)]
        f = chord[0] * 4
        start = int(p * step * RATE)
        for s in range(int(0.5 * RATE)):
            k = start + s
            if k >= n:
                break
            t = s / RATE
            env = math.exp(-t * 7.0) * (1 - math.exp(-t * 300))
            out[k] += math.sin(math.tau * f * t) * 0.05 * env

    # One-pole low-pass, twice: takes the glassy top off the sines.
    a = 0.22
    for _ in range(2):
        prev = 0.0
        for i in range(n):
            prev += a * (out[i] - prev)
            out[i] = prev

    # Fade in and out, and a ceiling.
    fade = int(1.8 * RATE)
    for i in range(n):
        g = 1.0
        if i < fade:
            g *= i / fade
        if i > n - fade:
            g *= max(0.0, (n - i) / fade)
        out[i] = soft(out[i] * g)

    peak = max(0.0001, max(abs(v) for v in out))
    return [v / peak * 0.85 for v in out]


def write(samples, dest: pathlib.Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(dest), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(
            struct.pack("<h", int(max(-1.0, min(1.0, v)) * 32000)) for v in samples))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("seconds", type=float)
    ap.add_argument("dest")
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    dest = pathlib.Path(args.dest)
    write(render(args.seconds, args.seed), dest)
    print(f"bed: {dest} ({args.seconds:.1f}s)")


if __name__ == "__main__":
    sys.exit(main())
