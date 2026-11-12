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


def style_for(model):
    """Only the model that applies the instruction gets one."""
    return STYLE if model == STYLED_MODEL else ""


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
        if len(cells) < 4 or not re.match(r"^\d+:\d\d$", cells[1]):
            continue
        said = cells[2]
        if "*(silence)*" in said or not said.strip('"“” '):
            continue
        m, s = cells[1].split(":")
        text = said.strip().strip('"“”')
        # Markdown emphasis is for the reader of the script, not the voice.
        text = re.sub(r"[*_`]", "", text)
        lines.append((int(m) * 60 + int(s), text))
    if not lines:
        sys.exit(f"no narration rows found in scripts/{slug}.md")
    return lines


# ── assembly ──────────────────────────────────────────────────────────────

def mix(clips, dest: pathlib.Path, total):
    """One track: every clip laid at its own start time.

    `adelay` places each one and `amix` sums them. `normalize=0` on the
    mix, or ffmpeg divides every clip's level by the number of inputs and
    a nine-line script comes out nine times too quiet.
    """
    args = ["ffmpeg", "-y", "-loglevel", "error"]
    for _, path in clips:
        args += ["-i", str(path)]
    chains = []
    for i, (start, _) in enumerate(clips):
        ms = int(start * 1000)
        chains.append(f"[{i}:a]adelay={ms}|{ms},aresample=48000[a{i}]")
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
    ap.add_argument("--length", type=float, default=None,
                    help="seconds of track to write (default: the video's)")
    args = ap.parse_args()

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
        h = hashlib.sha1(f"{args.voice}|{args.model}|{text}".encode()).hexdigest()[:12]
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

    video = ROOT / "out" / f"{args.slug}.mp4"
    total = args.length or (duration(video) if video.exists()
                            else clips[-1][0] + duration(clips[-1][1]) + 1)
    track = SCRIPTS / f"{args.slug}.wav"
    mix(clips, track, total)
    print(f"track: {track}  ({duration(track):.1f}s)")


if __name__ == "__main__":
    sys.exit(main())
