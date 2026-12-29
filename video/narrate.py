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
import array
import base64
import hashlib
import json
import pathlib
import re
import statistics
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


# ── how a word is SAID, which is not how it is written ───────────────────
#
# 2026-12-28, the owner on the Getting Paid video: *":07 and :09,
# voiceover sounds like its saying "Gigs Fuel", needs to be "GigsFill"."*
# A camel-cased coinage has no pronunciation the model can look up, so it
# guesses, and it guessed differently in different clips -- the same line
# was fine in four other videos.
#
# Re-rolling is the wrong tool: it is a dice roll, and there is no way to
# CHECK the result here short of asking the owner to listen again. A
# substitution is deterministic.
#
# Declared PER SCRIPT, in the .md, not globally -- because the key of a
# cached clip includes the substitution, so turning one on re-speaks every
# line that contains the word. Five of the six videos are on the styled
# model, which allows about ten requests a day, and a global switch would
# have made all of them unbuildable at once while fixing one.
#
#     **Say:** GigsFill -> Gigs Fill
#
# in the script, one per line, before the cue table.
_SAY_RE = re.compile(r"^\*\*Say:\*\*\s*(.+?)\s*->\s*(.+?)\s*$", re.M)


def pronunciations(slug):
    """The script's own `**Say:** x -> y` lines, in order."""
    src = (SCRIPTS / f"{slug}.md").read_text()
    return _SAY_RE.findall(src)


def say_as(text, rules):
    """`text` as it should be SPOKEN. The script keeps the real spelling."""
    for a, b in rules:
        text = text.replace(a, b)
    return text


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


# ── is this the same person speaking? ─────────────────────────────────────
#
# 2026-12-28, the owner, on the Showcases video: *"the last line of video
# uses female voice, i'd like to use the same voice throughout the video"*.
# He was right, and the cause is not a wrong `--voice`: every clip in that
# script was spoken as Charon by one model, and line 8 still came back at
# 178 Hz against 84-129 Hz for the other seven. The model simply rendered
# one line in another register.
#
# Nothing could catch that. The clip is the right length, the right loudness
# and the right words, so every check this file had passed it -- the only
# instrument was somebody listening to the finished cut, and three published
# videos went out before anyone said so. The SECOND one (Getting Paid line
# 2, 174 Hz) was found by this function and not by an ear.
#
# Measured as a ratio against the script's own median, never an absolute
# band: a male/female threshold would be a guess about one voice, while
# "this line does not match the other eight" is the actual complaint and
# holds for any voice the script is spoken in.
F0_TOLERANCE = 0.40      # >40% off the script's median is not the same reader
F0_LO, F0_HI = 70.0, 350.0   # the search window, in Hz


def fundamental(path: pathlib.Path):
    """Median fundamental frequency of a clip, in Hz, or None.

    Plain autocorrelation over 40 ms frames, in pure Python -- there is no
    numpy in this venv, and at 8 kHz over a six-second clip it costs well
    under a second, which is cheaper than the API call that produced the
    file.

    Only VOICED frames count: silence and consonants have no period to
    find, and averaging them in drags every clip toward the middle of the
    search window, which is exactly where the two faults would hide.
    """
    tmp = path.with_suffix(".f0.wav")
    try:
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(path),
             "-ar", "8000", "-ac", "1", "-c:a", "pcm_s16le", str(tmp)],
            capture_output=True)
        if r.returncode:
            return None
        with wave.open(str(tmp)) as w:
            buf = array.array("h")
            buf.frombytes(w.readframes(w.getnframes()))
    except Exception:
        return None
    finally:
        tmp.unlink(missing_ok=True)

    SR, FRAME, HOP = 8000, 320, 160
    lo, hi = int(SR / F0_HI), int(SR / F0_LO)
    found = []
    for off in range(0, max(0, len(buf) - FRAME - hi), HOP):
        fr = buf[off:off + FRAME + hi]
        energy = sum(x * x for x in fr[:FRAME])
        if energy < FRAME * (1500 ** 2):          # silence, or a breath
            continue
        best, best_lag = 0.0, 0
        for lag in range(lo, hi):
            c = sum(fr[i] * fr[i + lag] for i in range(FRAME))
            if c > best:
                best, best_lag = c, lag
        # A periodic frame correlates strongly with itself one period on.
        # Below this it is a fricative or noise, where the "best" lag is
        # whichever one happened to win and means nothing.
        if best_lag and best / energy > 0.35:
            found.append(SR / best_lag)
    return statistics.median(found) if found else None


def f0_outliers(paths):
    """(index, hz, median) for every clip that is not the same reader.

    An unmeasurable clip is reported as neither -- we cannot say it is
    wrong, and guessing would re-speak a good line at ten requests a day.
    """
    hz = [fundamental(p) for p in paths]
    known = [h for h in hz if h]
    if len(known) < 3:
        return [], None          # too few to have a median worth trusting
    mid = statistics.median(known)
    return ([(i, h, mid) for i, h in enumerate(hz)
             if h and abs(h - mid) / mid > F0_TOLERANCE], mid)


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
    ap.add_argument("--reroll", default="",
                    help="line numbers (1-based, comma separated) to throw "
                         "away and speak again -- for a clip the voice "
                         "check flagged, since the cache key is the text "
                         "and re-running alone would reuse the bad take")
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

    reroll = {int(n) for n in re.findall(r"\d+", args.reroll)}
    bad = reroll - set(range(1, len(lines) + 1))
    if bad:
        sys.exit(f"--reroll names line(s) {sorted(bad)}, but this script "
                 f"has {len(lines)}")

    rules = pronunciations(args.slug)
    if rules:
        print("  saying: " + ", ".join(f"{a} -> {b}" for a, b in rules))

    clips = []
    for n, (start, text) in enumerate(lines, 1):
        # The style is part of the key, but only when there IS one: an
        # empty field appended unconditionally would change every hash
        # and re-speak ten already-cached lines at ten requests a day.
        style = style_for(args.model)
        spoken = say_as(text, rules)
        # The substitution is part of the key ONLY where it fires, so a
        # new rule re-speaks the lines it changes and leaves every other
        # cached clip exactly where it is.
        h = hashlib.sha1(
            f"{args.voice}|{args.model}{'|' + style if style else ''}|{text}"
            f"{'|say:' + spoken if spoken != text else ''}"
            .encode()).hexdigest()[:12]
        dest = CACHE / args.slug / f"{h}.wav"
        # A re-roll has to DELETE first. The key is a hash of the text, so
        # the same line asks for the same file for ever -- which is the
        # point of the cache and is also why a bad take cannot be escaped
        # by re-running, only by throwing the file away.
        if n in reroll:
            dest.unlink(missing_ok=True)
        if not dest.exists():
            speak(key, spoken, args.voice, dest, model=args.model)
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

    # NEVER trim speech away. `total` exists to match the track to the
    # video, and a track that is too LONG costs nothing -- record.py cuts
    # it to the picture -- while a track that is too short silently loses
    # the end of the script.
    #
    # 2026-12-28, the owner on the Showcases video: *"1:01 a blip of
    # voiceover, remove this ... End has a lot of blank space with no
    # voiceover"*. Both were one fault: the track had been mixed when a
    # DIFFERENT, shorter cut was on disk, so `atrim` cut it at 61.17s --
    # half a second into a closing line that runs to 70.5. The warning
    # below fired at the time and was not acted on, which is the whole
    # argument for not leaving this to a warning: the .wav is a build
    # artifact of the CUE SHEET, and re-laying cues without re-mixing
    # leaves a stale one that record.py will happily mux.
    last_end = clips[-1][0] + duration(clips[-1][1])
    if last_end > total + 0.05:
        print(f"  ! the last line ends at {last_end:.1f}s but the video is "
              f"{total:.1f}s -- keeping the track long so nothing is lost; "
              f"the BODY needs to grow", file=sys.stderr)
        total = last_end + 0.3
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

    # Is it the same reader throughout? Printed every run, because a check
    # that only speaks up when it fails is one nobody believes is running.
    odd, mid = f0_outliers([p for _, p in clips])
    if mid:
        print(f"  voice     : median {mid:.0f} Hz")
    for i, hz, m in odd:
        print(f"  ! line {i + 1} is {hz:.0f} Hz against a median of {m:.0f} "
              f"-- that is not the same voice. Re-speak it with "
              f"--reroll {i + 1}", file=sys.stderr)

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
