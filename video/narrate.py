#!/usr/bin/env python3
"""Turn a narration script into the voice track for a video.

    venv/bin/python video/narrate.py venue-post-a-gig
    venv/bin/python video/narrate.py venue-post-a-gig --voices      # auditions

Reads `scripts/<slug>.md` -- the table of spoken lines and the times
they start -- speaks each line with Google's TTS, and lays them onto one
silent bed at those times. The output is `scripts/<slug>.wav`, which
record.py muxes onto the finished cut.

Line by line, not one long take, for two reasons: a line can be placed
exactly where its picture is, and a rewrite of line 4 does not mean
re-speaking the other eight. Each clip is cached under
`scripts/_voice/<slug>/` by a hash of its text and voice, so a re-run
costs nothing for the lines that did not change.

The key lives in /opt/gigsfill/.env as GEMINI_API_KEY and is never
printed -- not in a command, not in an error. Errors from the API are
scrubbed of it before they are shown.
"""
import argparse
import base64
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import wave

ROOT = pathlib.Path(__file__).resolve().parent
SCRIPTS = ROOT / "scripts"
CACHE = SCRIPTS / "_voice"
# Two models, and the choice is a trade.
#
# gemini-2.5-flash-preview-tts takes a style prompt properly: measured on
# one line, 2.93s bare against 4.09s styled -- the same words, delivered
# slower. gemini-3.8-flash-tts does not; it SPEAKS the instruction
# ("Read calmly and plainly:" came back as 2.5 extra seconds of someone
# saying "read calmly and plainly").
#
# But the free tier gives 2.5 ten requests a DAY, which is not enough for
# one eight-line video, let alone a second take. 3.8 is the one with room
# to work, so it is the default and STYLE is empty -- a style prompt here
# would be read out loud. Set --model for the other one when the quota
# allows and the delivery matters more than the number of takes.
MODEL = "gemini-3.8-flash-tts"
STYLED_MODEL = "gemini-2.5-flash-preview-tts"

# Google's prebuilt voices worth auditioning for this. The default is a
# low, unhurried one: the videos are 60 seconds of somebody showing you
# their tool, not an advert.
VOICES = ["Charon", "Kore", "Puck", "Leda", "Orus"]
DEFAULT_VOICE = "Charon"

# Said before the line itself. The model reads instructions in the prompt
# rather than taking them as SSML, and left alone it performs; this asks
# it to stop performing.
STYLE = ("Say in a calm, plain, unhurried voice, like someone showing a "
         "colleague their tool rather than selling it: ")

# Named deliveries, so a take can be asked for by name rather than by a
# sentence retyped slightly differently each time -- the style text is
# part of a clip's cache key, and a stray comma in it re-speaks the whole
# script at ten requests a day.
#
# Accent lives here and not in the voice: Google's prebuilt voices are
# all the same General American, and the only lever on where the reader
# sounds like they are from is this instruction, which means only
# STYLED_MODEL can take one at all.
STYLES = {
    "plain": STYLE,
    "british": ("Say in a calm, plain, unhurried British accent -- "
                "southern English, educated, understated, not posh and "
                "not an impression -- like someone showing a colleague "
                "their tool rather than selling it: "),
}

# Set from --style; a one-element list so style_for can read it without
# being handed the whole argparse namespace.
STYLE_OVERRIDE = [None]


def style_for(model):
    """Only the model that applies the instruction gets one.

    The others SPEAK it: "Read calmly and plainly:" came back as 2.5
    extra seconds of someone saying "read calmly and plainly". So asking
    gemini-3.8-* for an accent does not get a quiet refusal, it gets the
    request itself read out at the top of the line.
    """
    if model != STYLED_MODEL:
        return ""
    return STYLE if STYLE_OVERRIDE[0] is None else STYLE_OVERRIDE[0]


def api_key():
    env = pathlib.Path("/opt/gigsfill/.env").read_text()
    m = re.search(r"^GEMINI_API_KEY=(.*)$", env, re.M)
    if not m:
        sys.exit("GEMINI_API_KEY is not in /opt/gigsfill/.env")
    return m.group(1).strip().strip("\"'")


# The free tier allows 3 TTS requests a minute. A nine-line script is
# therefore a three-minute job, and the limiter is not optional: without
# it the fourth line of every script fails with a 429 and the run dies
# holding three finished clips.
MIN_GAP = 21.0
_last_call = [0.0]


def _pace():
    wait = MIN_GAP - (time.monotonic() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.monotonic()


def speak(key, text, voice, dest: pathlib.Path, tries=4, model=MODEL):
    body = {
        "contents": [{"parts": [{"text": style_for(model) + text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {
                "prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": key})
    _pace()
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        msg = re.sub(re.escape(key), "<key>", e.read().decode()[:400])
        if e.code == 429 and tries > 1:
            # Per-minute quota. The daily one says so in the same shape,
            # and backing off a minute is cheap enough either way.
            delay = 62.0
            m = re.search(r'"retryDelay":\s*"(\d+)s"', msg)
            if m:
                delay = float(m.group(1)) + 2
            print(f"  (rate limited, waiting {delay:.0f}s)", file=sys.stderr)
            time.sleep(delay)
            _last_call[0] = 0.0
            return speak(key, text, voice, dest, tries - 1, model)
        sys.exit(f"TTS failed ({e.code}): {msg}")
    part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
    raw = base64.b64decode(part["data"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    if raw[:4] == b"RIFF":
        dest.write_bytes(raw)
    else:
        # audio/L16;codec=pcm;rate=24000 -- mono 16-bit, no container.
        rate = int(re.search(r"rate=(\d+)", part.get("mimeType", "")).group(1))
        with wave.open(str(dest), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(raw)
    return dest


def duration(path: pathlib.Path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True).stdout.strip()
    return float(out or 0)


# ── the script ────────────────────────────────────────────────────────────

def parse(slug):
    """Pull (start_seconds, line) out of the script's table.

    Rows whose narration is *(silence)* are the cards; they hold their
    place in the table but say nothing.
    """
    src = (SCRIPTS / f"{slug}.md").read_text()
    lines = []
    for row in re.findall(r"^\|(.+)\|\s*$", src, re.M):
        cells = [c.strip() for c in row.split("|")]
        # m:ss, and m:ss.s -- cues are set against measured clip lengths,
        # and a tenth of a second is the difference between a line that
        # leads its picture and one that labels it after the fact.
        if len(cells) < 4 or not re.match(r"^\d+:\d\d(\.\d+)?$", cells[1]):
            continue
        said = cells[2]
        if "*(silence)*" in said or not said.strip('"“” '):
            continue
        mm, ss = cells[1].split(":")
        text = said.strip().strip('"“”')
        # Markdown emphasis is for the reader of the script, not the voice.
        text = re.sub(r"[*_`]", "", text)
        lines.append((int(mm) * 60 + float(ss), text))
    if not lines:
        sys.exit(f"no narration rows found in scripts/{slug}.md")
    return lines


# ── assembly ──────────────────────────────────────────────────────────────

# One level for every line. The TTS returns each clip at whatever level it
# feels like -- the Payments track measured -15.2 to -21.2 LUFS across
# seven lines, a 6 dB spread, which is plainly audible as "some are louder
# and sound a bit different" (the owner, 2026-12-28).
#
# The target is the QUIETEST clip in the script, not a fixed number, and
# that is the whole correction of the first attempt. Balancing to a fixed
# -18 meant BOOSTING the quiet lines, which pushed them into a limiter --
# and `alimiter`'s 5 ms attack is faster than one cycle of a male voice's
# fundamental, so it modulates the waveform from inside and adds harmonic
# distortion. The owner heard it immediately: *"voiceover clipping a
# little"*, on a file whose numbers all looked fine. Bringing everything
# DOWN to the quietest line instead means every gain is negative or zero,
# so no limiter is needed anywhere and none is used. The overall level is
# restored once, linearly, by `record.master`.
TARGET_FLOOR = -24.0     # never aim lower than this, however quiet a clip is


def measure(path: pathlib.Path):
    """(integrated LUFS, true peak dBTP) for one clip."""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
         "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        capture_output=True, text=True)
    blob = r.stderr[r.stderr.rfind("{"):r.stderr.rfind("}") + 1]
    try:
        d = json.loads(blob)
        return float(d["input_i"]), float(d["input_tp"])
    except Exception:
        return None


def target_lufs(paths):
    """The level every clip comes down to: the quietest one present.

    Clamped by `TARGET_FLOOR` so a single broken clip cannot drag a whole
    script into a whisper, and an unmeasurable clip is simply not counted.
    """
    vals = [m[0] for m in (measure(p) for p in paths) if m]
    return max(TARGET_FLOOR, min(vals)) if vals else TARGET_FLOOR


def gain_db(path: pathlib.Path, target):
    """How much to drop this clip so every line sits together.

    PLAIN GAIN, deliberately, and never positive: no limiter, no
    compressor, nothing that reshapes the waveform. A single number per
    clip equalizes BETWEEN lines and leaves the delivery inside a line
    exactly as spoken.

    Unmeasurable means 0 dB -- a clip we cannot read is one to leave
    alone, never one to guess a correction for.
    """
    m = measure(path)
    if not m:
        return 0.0
    return round(min(0.0, target - m[0]), 2)


def mix(clips, dest: pathlib.Path, total):
    """One track: every clip laid at its own start time, at one level.

    `adelay` places each one and `amix` sums them. `normalize=0` on the
    mix, or ffmpeg divides every clip's level by the number of inputs and
    a nine-line script comes out nine times too quiet.
    """
    args = ["ffmpeg", "-y", "-loglevel", "error"]
    for _, path in clips:
        args += ["-i", str(path)]
    chains = []
    target = target_lufs([p for _, p in clips])
    for i, (start, path) in enumerate(clips):
        ms = int(start * 1000)
        g = gain_db(path, target)
        vol = f"volume={g}dB," if abs(g) >= 0.05 else ""
        # No limiter. Every gain above is <= 0, so there is nothing to
        # limit, and a limiter on a voice is what distorted the first
        # attempt at this.
        chains.append(f"[{i}:a]{vol}adelay={ms}|{ms},aresample=48000[a{i}]")
    mixed = "".join(f"[a{i}]" for i in range(len(clips)))
    chains.append(f"{mixed}amix=inputs={len(clips)}:normalize=0[mix]")
    chains.append(f"[mix]apad,atrim=0:{total:.3f}[out]")
    args += ["-filter_complex", ";".join(chains), "-map", "[out]",
             "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1", str(dest)]
    subprocess.run(args, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--voice", default=DEFAULT_VOICE)
    ap.add_argument("--model", default=MODEL,
                    help=f"{MODEL} (default) or {STYLED_MODEL}")
    ap.add_argument("--voices", action="store_true",
                    help="speak the first line in every voice and stop")
    ap.add_argument("--style", default=None,
                    help=f"delivery: {' | '.join(STYLES)}, or a literal "
                         f"instruction. Only {STYLED_MODEL} obeys it.")
    ap.add_argument("--length", type=float, default=None,
                    help="seconds of track to write (default: the video's)")
    args = ap.parse_args()

    if args.style:
        STYLE_OVERRIDE[0] = STYLES.get(args.style, args.style)
        if args.model != STYLED_MODEL:
            sys.exit(f"--style only works on {STYLED_MODEL}; every other "
                     f"model reads the instruction out loud")

    key = api_key()
    lines = parse(args.slug)

    if args.voices:
        out = CACHE / "auditions"
        for v in VOICES:
            dest = out / f"{v}.wav"
            speak(key, lines[0][1], v, dest, model=args.model)
            print(f"{v:10s} {duration(dest):4.1f}s  {dest}")
        return

    clips = []
    for start, text in lines:
        # The style is part of the key, but only when there IS one: an
        # empty field appended unconditionally would change every hash
        # and re-speak ten already-cached lines at ten requests a day.
        style = style_for(args.model)
        h = hashlib.sha1(
            f"{args.voice}|{args.model}{'|' + style if style else ''}|{text}"
            .encode()).hexdigest()[:12]
        dest = CACHE / args.slug / f"{h}.wav"
        if not dest.exists():
            speak(key, text, args.voice, dest, model=args.model)
        clips.append((start, dest))
        print(f"  {start:5.1f}s  {duration(dest):4.1f}s  {text[:58]}")

    # A line that runs past the next one's cue is the script's problem,
    # not the mix's: say so rather than quietly overlapping two voices.
    for (s1, p1), (s2, _) in zip(clips, clips[1:]):
        over = (s1 + duration(p1)) - s2
        if over > 0.25:
            print(f"  ! line at {s1:.0f}s runs {over:.1f}s into the next cue",
                  file=sys.stderr)

    # How long the track has to be. The PIECES, not the finished cut:
    # the cut on disk is the previous version until this track exists and
    # is joined into it, so reading its length mixes the voice to the
    # length of the video it is replacing -- which silently threw away a
    # closing line that started after the old ending (2026-11-12).
    out = ROOT / "out"
    open_card, close_card = (out / f"{args.slug}-open.mp4",
                             out / f"{args.slug}-close.mp4")
    # The sped-up body, whatever speed it was cut at. This used to name
    # `-body-1.5x.mp4` literally, so the day the speed became 1.6x it
    # silently fell through to the 1x take and would have mixed the voice
    # to a 174-second video. Newest wins, which is the one just rendered.
    fast = sorted(out.glob(f"{args.slug}-body-*x.mp4"),
                  key=lambda f: f.stat().st_mtime)
    plain = out / f"{args.slug}-body.mp4"
    body = fast[-1] if fast else plain
    # ...and at speed 1.0 there IS no sped-up body, because there is
    # nothing to speed up -- so the glob above finds only whatever a
    # PREVIOUS take at some other speed left behind, and "newest wins"
    # quietly means "a stale file from a different cut". That is how a
    # 51.1s video came to be measured as 32.8s (2026-12-28), which would
    # have truncated five of its ten lines. The plain body being newer
    # than every sped-up one is exactly the signal that this take did not
    # speed anything up.
    if body is not plain and plain.exists() and (
            plain.stat().st_mtime > body.stat().st_mtime):
        body = plain
    if open_card.exists() and close_card.exists() and body.exists():
        measured = duration(open_card) + duration(body) + duration(close_card)
    else:
        measured = duration(out / f"{args.slug}.mp4")
    total = args.length or measured or (
        clips[-1][0] + duration(clips[-1][1]) + 1)

    last_end = clips[-1][0] + duration(clips[-1][1])
    if last_end > total + 0.05:
        print(f"  ! the last line ends at {last_end:.1f}s but the video is "
              f"{total:.1f}s -- it would be cut off", file=sys.stderr)
    track = SCRIPTS / f"{args.slug}.wav"
    # Say what the balancing did. A level correction that happens silently
    # is one nobody checks: the 6 dB spread that prompted it had been in
    # three published cuts before anyone said so out loud.
    lv = [(i + 1, measure(p)) for i, (_, p) in enumerate(clips)]
    heard = [m[0] for _, m in lv if m]
    if heard:
        tgt = target_lufs([p for _, p in clips])
        print(f"  levels in : {min(heard):.1f} .. {max(heard):.1f} LUFS "
              f"(spread {max(heard) - min(heard):.1f} dB) -> all down to "
              f"{tgt:.1f}")
        worst = max((gain_db(p, tgt) for _, p in clips), default=0.0)
        if worst > 0:
            print(f"  ! a clip was BOOSTED by {worst:+.2f} dB -- the "
                  f"balancing must only ever attenuate", file=sys.stderr)
    mix(clips, track, total)

    # When the voice starts and stops, for the music envelope. The bed
    # should be up before anyone speaks and up again after the last line
    # -- which the mixer can only do if it knows where those edges are,
    # and silence-detecting a track that already has music under it is a
    # worse way to find out than writing them down here.
    cues = SCRIPTS / f"{args.slug}-cues.json"
    cues.write_text(json.dumps({
        "first": round(clips[0][0], 2),
        "last_end": round(clips[-1][0] + duration(clips[-1][1]), 2),
        "total": round(total, 2),
    }, indent=2))
    print(f"track: {track}  ({duration(track):.1f}s, voice "
          f"{clips[0][0]:.1f}-{clips[-1][0] + duration(clips[-1][1]):.1f}s)")


if __name__ == "__main__":
    sys.exit(main())
