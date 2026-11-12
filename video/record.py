#!/usr/bin/env python3
"""Film one GigsFill feature video.

    systemd-run --scope -q -p MemoryMax=1800M -p MemorySwapMax=0 \
      /opt/tools/pw-venv/bin/python video/record.py venue-post-a-gig

Stands up the scratch instance (video/demo_env.py), drives it in
Chromium with a visible cursor, and writes

    out/<slug>-body.mp4     the screen recording on its own
    out/<slug>.mp4          open card + body + close card

The cards come from make_cards.py; this only assembles them, so a change
to the open card does not mean re-filming the body.

Nothing here touches production. The instance is a temporary SQLite file
seeded by demo_env, with invented people in it.
"""
import argparse
import json
import pathlib
import re
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright          # noqa: E402

from video import demo_env                                # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "out"
W, H = 1920, 1080
FPS = 30
# make_cards.py's default open-card length, which is what the finished
# cut puts in front of the body.
OPEN_CARD = 3.2
# Set from --music-db; a one-element list so build_audio can read it
# without being handed the whole argparse namespace.
MUSIC_DB = [-10.0]
MUSIC_SOLO_DB = [-1.0]


# ── the hand ──────────────────────────────────────────────────────────────

class Stage:
    """The page, plus the handful of moves a video needs.

    It also keeps the clock. Playwright starts recording when the context
    is created, so the file opens with a login, a page load and a spinner
    -- fifteen seconds of nothing, before the first thing worth filming.
    `mark()` writes down when the take really begins and ends, and the
    transcode cuts to those. `log` is what the beats actually cost, which
    is the only honest way to find the slack in a two-minute take that
    was meant to run for fifty seconds.
    """

    def __init__(self, page, t0):
        self.page = page
        self.t0 = t0
        self.marks = {}
        self.log = []

    def now(self):
        return time.monotonic() - self.t0

    def mark(self, name):
        self.marks[name] = self.now()
        return self.marks[name]

    def _step(self, label, since):
        self.log.append((label, self.now() - since, self.now()))

    def beat(self, seconds=0.6):
        """A pause. Shots need air: a form that fills instantly reads as a
        screenshot, not a thing a person did."""
        self.page.wait_for_timeout(int(seconds * 1000))

    def glide(self, x, y, seconds=0.5):
        """Move the real mouse there, slowly enough to be followed."""
        steps = max(2, int(seconds * FPS))
        self.page.mouse.move(x, y, steps=steps)
        self.beat(0.08)

    def _centre(self, selector):
        el = self.page.wait_for_selector(selector, state="visible", timeout=15000)
        el.scroll_into_view_if_needed()
        box = el.bounding_box()
        if not box:
            raise RuntimeError(f"no box for {selector}")
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def point_at(self, selector, seconds=0.5):
        x, y = self._centre(selector)
        self.glide(x, y, seconds)
        return x, y

    def click(self, selector, settle=0.45, approach=0.4):
        """Move, then click where the cursor is -- never a synthetic click
        somewhere the pointer never went."""
        since = self.now()
        x, y = self.point_at(selector, approach)
        self.page.mouse.down()
        self.beat(0.07)
        self.page.mouse.up()
        self.beat(settle)
        self._step(f"click {selector[:38]}", since)

    def type_into(self, selector, text, delay=36, settle=0.35):
        since = self.now()
        self.click(selector, settle=0.12)
        self.page.keyboard.type(text, delay=delay)
        self.beat(settle)
        self._step(f"type {text[:24]!r}", since)

    def retype(self, selector, text, delay=90, settle=0.3):
        """Replace what is in a field, visibly."""
        since = self.now()
        self.click(selector, settle=0.08)
        self.page.keyboard.press("Control+a")
        self.page.keyboard.type(text, delay=delay)
        self.beat(settle)
        self._step(f"retype {text[:16]!r}", since)


# ── flows ─────────────────────────────────────────────────────────────────

def venue_post_a_gig(demo, st: Stage):
    """VENUES / Post a Gig. See scripts/venue-post-a-gig.md.

    Selectors are the modal's own: `.slot-row` holds `.slot-time-hh`,
    `.slot-time-mm`, `.slot-pay-amount` and `.slot-artist-type`, and
    there is one row per act. The type dropdown has no id, and a bare
    "select" matches fifteen hidden ones elsewhere on the page.
    """
    page = st.page
    page.goto(f"{demo.base_url}/app/venue-create-gigs.html?venue_id={demo.venue_id}",
              wait_until="networkidle")
    page.wait_for_selector(".calendar .day", timeout=20000)
    page.wait_for_timeout(900)                      # bubbles finish drawing
    st.mark("start")                                # everything before this is cut
    st.beat(1.1)                                    # the month, before anything moves

    day = demo.empty_friday.split("-")[-1].lstrip("0")
    cell = (f'xpath=//div[contains(@class,"day")]'
            f'[.//*[normalize-space(text())="{day}"]]')
    st.click(cell, settle=1.0)                      # the empty Friday

    st.type_into("#gigTitle", "Friday Night Live", settle=0.6)

    # The times and the pay are already filled in from the venue's own
    # defaults -- worth seeing before they are changed. One act until
    # 10, at the room's usual rate plus fifty.
    row1 = ".slot-row >> nth=0"
    st.retype(f"{row1} >> .slot-time-hh >> nth=1", "10", delay=110, settle=0.35)
    st.retype(f"{row1} >> .slot-pay-amount", "350.00", delay=80, settle=0.5)

    st.click(f"{row1} >> .slot-artist-type", settle=0.2)
    page.select_option(f"{row1} >> .slot-artist-type", label="🎸 Live Band")
    st.beat(0.7)

    # Picking Live Band opens the lineup and style chips, and the form
    # will not let a slot be added until a lineup is chosen -- which is
    # the shot anyway: who you are after, and what kind of night it is.
    st.click(f'{row1} >> text="Full Band"', settle=0.35)
    st.click(f'{row1} >> text="Rock"', settle=0.3)
    st.click(f'{row1} >> text="Indie"', settle=0.6)

    # A second act, with its own hours and its own money.
    st.click("#addSlotBtn", settle=1.0)
    row2 = ".slot-row >> nth=1"
    st.retype(f"{row2} >> .slot-time-hh >> nth=0", "10", delay=110, settle=0.25)
    st.retype(f"{row2} >> .slot-time-hh >> nth=1", "12", delay=110, settle=0.3)
    st.retype(f"{row2} >> .slot-pay-amount", "200.00", delay=80, settle=0.4)
    st.click(f"{row2} >> .slot-artist-type", settle=0.2)
    page.select_option(f"{row2} >> .slot-artist-type", label="🎧 DJ")
    st.beat(0.7)

    # Door Split, shown rather than described: the pill swaps the flat
    # fee for a guarantee plus a cut of the door. Filled in, held, then
    # switched back -- this gig posts at the flat 200.
    st.click(f"{row2} >> .slot-door-toggle-btn", settle=0.9)
    st.type_into(f"{row2} >> .slot-door-guarantee", "100", delay=130, settle=0.4)
    st.type_into(f"{row2} >> .slot-door-pct", "20", delay=130, settle=1.5)
    st.click(f"{row2} >> .slot-door-toggle-btn", settle=1.0)
    # A DJ slot keeps its style chips hidden, so this is "if the form
    # asks", not "if the element exists" -- the chips are in the DOM
    # either way.
    pop = page.locator(f'{row2} >> text="Pop"')
    if pop.count() and pop.first.is_visible():
        st.click(f'{row2} >> text="Pop"', settle=0.6)
    else:
        st.beat(0.4)

    st.type_into("#gigNotes",
                 "Two sets. Load in from the alley door after 6.",
                 delay=30, settle=0.7)

    # Hold Gig: offer it to the acts this room already knows before it
    # goes out to everyone. The pill is a <label> over a hidden checkbox,
    # so the label is what gets clicked -- clicking the text inside it
    # hits the row, which swallows the event.
    st.click("label.hold-master-pill", settle=1.4)
    st.beat(1.6)                                    # the panel, and the order
    st.click("label.hold-master-pill", settle=1.0)  # back off; not this gig

    # Recurring: every Friday, not just this one.
    st.click(".recurring-toggle-row >> nth=1 >> label.recurring-master-pill",
             settle=1.3)
    # The gig's own weekday is ticked for you when the panel opens (see
    # venue.create-gigs.js: "Auto-check the gig's day of week if no days
    # are selected yet"). The first take CLICKED Friday, which turned it
    # OFF, left no day selected, and walked into the validation alert on
    # save -- on camera. Point at it instead; it is already on.
    st.point_at('label.day-pill:has-text("Fri")', 0.7)
    st.beat(0.9)
    st.retype("#endAfter", "6", delay=140, settle=1.2)
    st.beat(0.8)

    st.click("#saveGig", settle=1.8)                # live
    page.wait_for_timeout(1200)

    # End on the calendar, with the nights that were empty now carrying
    # the series.
    st.glide(960, 620, 0.7)
    st.beat(2.6)
    st.mark("end")


FLOWS = {
    "venue-post-a-gig": ("VENUES", "Post a Gig", venue_post_a_gig),
}


# ── assembly ──────────────────────────────────────────────────────────────

# Per-video pacing. A single rate for a whole take is a compromise: the
# stretch that needs air and the stretch that is four fields being typed
# want different speeds, and averaging them makes one slow and the other
# a blur. A plan is a list of (start, end, speed) in the 1x body's own
# clock -- `end` of None meaning "to the end of the take" -- and the
# segments must tile it with no gaps.
#
# venue-post-a-gig: the owner timed the dull part themselves (":33-:43 is
# too slow... can free up a ton of space, we can add this space at the
# end", 2026-11-12). That is the second slot's hours, pay and type being
# entered -- four retypes in a row, nothing to read. It plays at 3.4x.
# The closing shot, the month filling with the series, goes the other
# way: 1.4x, because it is the only thing in the video anyone needs time
# to actually look at, and because the last narration line now runs over
# it.
PLANS = {
    "venue-post-a-gig": [(0.0, 52.0, 1.9), (52.0, 78.0, 3.4),
                         (78.0, 146.0, 1.9), (146.0, None, 1.4)],
}


def plan_for(slug, speed):
    """The segments to cut a body into, or one segment at `speed`."""
    return PLANS.get(slug) or [(0.0, None, speed)]


def plan_map(plan, t, total):
    """Where `t` in the 1x take lands in the sped-up body.

    Narration is written against the picture, so every cue time in the
    script comes through here. Doing it by hand with one speed was
    already a source of slips; with four it would be hopeless.
    """
    out = 0.0
    for start, end, speed in plan:
        end = total if end is None else end
        if t <= start:
            break
        out += (min(t, end) - start) / speed
    return out


def respeed(src: pathlib.Path, dest: pathlib.Path, plan, total):
    """Play one file at several speeds and join the pieces.

    Each segment is trimmed, re-timed and concatenated in one graph, so
    there are no intermediate files to go stale. `setpts` wants
    PTS-STARTPTS or every segment after the first keeps the source's
    timestamps and the concat produces a file with a frozen hour in it.
    """
    n = len(plan)
    chains = [f"[0:v]split={n}" + "".join(f"[s{i}]" for i in range(n))]
    for i, (start, end, speed) in enumerate(plan):
        trim = f"trim=start={start:.3f}"
        if end is not None:
            trim += f":end={end:.3f}"
        chains.append(f"[s{i}]{trim},setpts=(PTS-STARTPTS)/{speed}[v{i}]")
    chains.append("".join(f"[v{i}]" for i in range(n))
                  + f"concat=n={n}:v=1:a=0[cat]")
    chains.append(f"[cat]fps={FPS},format=yuv420p[out]")
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-filter_complex", ";".join(chains), "-map", "[out]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", str(dest),
    ], check=True)
    return dest


def transcode(src: pathlib.Path, dest: pathlib.Path,
              start=0.0, duration=None, speed=1.0):
    """Playwright writes VP8 webm at whatever size it likes. One H.264 at
    exactly 1920x1080 so the three pieces concatenate without surprises.

    `start`/`duration` cut the recording down to the take: the file opens
    with a login and a page load that are in no video. `speed` is the one
    liberty taken with the footage -- the clicks and the typing are real,
    they are played a little faster -- so it stays a number someone chose
    rather than a default nobody noticed.
    """
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
          f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black")
    if speed and abs(speed - 1.0) > 1e-6:
        vf += f",setpts=PTS/{speed}"
    vf += f",fps={FPS},format=yuv420p"

    args = ["ffmpeg", "-y", "-loglevel", "error"]
    if start:
        args += ["-ss", f"{start:.3f}"]
    if duration:
        args += ["-t", f"{duration:.3f}"]
    args += ["-i", str(src), "-vf", vf,
             # An intermediate: the join re-encodes it anyway, so spending
             # four minutes of this droplet's CPU on `-preset slow` here
             # buys a file that is thrown away. Quality is kept by the CRF.
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", str(dest)]
    subprocess.run(args, check=True)


def narration(slug):
    """The voice track, if narrate.py has made one."""
    wav = ROOT / "scripts" / f"{slug}.wav"
    return wav if wav.exists() else None


def music_for(slug):
    """The bed, if there is one.

    `video/music/<slug>.*` wins -- a track chosen for this video. Failing
    that `video/music/default.*`, a track for the whole series. Failing
    that the synthesised bed from music.py, which owes nobody anything
    but is not as good as a real one.
    """
    folder = ROOT / "music"
    kinds = (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg")
    for stem in (slug, "default"):
        for f in sorted(folder.glob(f"{stem}.*")):
            if f.suffix.lower() in kinds:
                return f
    # ...and if there is exactly one track in there, that is the track.
    # Naming it `default.mp3` is a convention, not a hoop to jump through
    # when someone has dropped in the file they want used.
    loose = [f for f in sorted(folder.iterdir())
             if f.is_file() and f.suffix.lower() in kinds]
    if len(loose) == 1:
        return loose[0]
    bed = ROOT / "scripts" / f"{slug}-bed.wav"
    return bed if bed.exists() else None


def soundtrack(voice, music, seconds, dest: pathlib.Path, music_db=-12.0,
               solo_db=-4.0, first=3.3, last_end=None):
    """Voice over music, at one level all the way through.

    It used to duck: `sidechaincompress` keyed on the voice pulled the
    bed down under every line. Textbook, and wrong here -- the owner
    heard the music drop out whenever anyone spoke and asked for it to
    stay constant (2026-11-12). A bed that moves draws attention to
    itself; one that sits still is just the room. So the level is picked
    once, low enough to live under the voice for the whole video.

    The music is looped if it is short, trimmed if it is long, and fades
    at both ends so it never just stops.

    Levels, measured rather than guessed. With ducking, -13 dB gave a
    music-only passage of -25.9 dB mean. Without it the same level would
    sit on top of the voice, so it comes down to -17: still audible on
    its own, and about 14 dB under a speaking line, which is where a bed
    stops competing. A product video is watched at whatever volume the
    laptop was already at, so the voice has to win by a wide margin --
    but a bed nobody can hear is not a bed, it is a file that made the
    render slower.
    """
    if not music:
        return voice
    if last_end is None:
        last_end = seconds - 6.0

    # The bed is looped to fill the video (`-stream_loop -1` below), and
    # a loop that lands inside the picture is audible as the track
    # starting over -- which is what happened at 114.2s against a 106.8s
    # cue, four seconds from the end (the owner, 2026-11-12). Nothing
    # said so: the filter graph loops without complaint. So say so. The
    # fix is never a longer loop, it is a shorter cut.
    # The bed's audible window, which is not its file. The cut is sized
    # to where the music PLAYS; see bed_window.
    seek, bed_end = bed_window(music)
    plays = bed_end - seek
    if plays and seconds > plays + 1.0:
        print(f"  ! the cut is {seconds:.1f}s and {music.name} plays for "
              f"{plays:.1f}s -- the ending will be silent, or the bed will "
              f"restart. Speed the body up or shorten the take.",
              file=sys.stderr)

    low = 10 ** (music_db / 20.0)             # under the voice
    high = 10 ** (solo_db / 20.0)             # when nobody is speaking
    fade = 1.4
    ramp = 1.2

    # The envelope, in three moves: the cue comes in at full strength,
    # steps down as the first line starts, and comes back up once the
    # last one has finished -- so the open and the hold at the end have
    # music in them rather than a whisper. Ducking under every single
    # line was the previous try and the owner heard it pumping; this
    # moves twice in ninety seconds and both moves are under something.
    a, b = first - 0.6, first + 0.6            # down, around the first line
    c, d = last_end + 0.2, last_end + 0.2 + ramp
    env = (f"if(lt(t,{a:.2f}),{high:.4f},"
           f"if(lt(t,{b:.2f}),{high:.4f}+({low:.4f}-{high:.4f})*(t-{a:.2f})/{b - a:.2f},"
           f"if(lt(t,{c:.2f}),{low:.4f},"
           f"if(lt(t,{d:.2f}),{low:.4f}+({high:.4f}-{low:.4f})*(t-{c:.2f})/{ramp:.2f},"
           f"{high:.4f}))))")

    # Level the track before anything else. This one swings 20 dB on its
    # own -- a soft intro at -22.6 dB mean, a full chorus at -12.5, an
    # outro at -31.4 -- so a fixed gain cannot hold a bed steady under a
    # voice: the same number that sits nicely under the chorus leaves the
    # intro inaudible and the outro gone. `dynaudnorm` evens it out over
    # a moving window. Settings measured, not chosen: f=250:g=15:m=12
    # left the outro 7 dB down, f=100:g=5:m=30 flattened everything
    # (which pumps), these hold intro/chorus/outro within 2 dB.
    # It is what makes "the bed is at -12 dB" a true
    # statement about every second of it rather than about its average.
    chain = (
        f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono,"
        f"atrim={seek:.3f}:{seek + seconds:.3f},asetpts=N/SR/TB,"
        f"dynaudnorm=f=150:g=9:p=0.95:m=20,"
        f"volume=eval=frame:volume='{env}',"
        f"afade=t=out:st={max(0.0, seconds - fade):.3f}:d={fade}[bed];"
        f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=mono[voc];"
        f"[voc][bed]amix=inputs=2:normalize=0:duration=longest[mix];"
        f"[mix]alimiter=limit=0.95[out]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", str(voice),
        "-stream_loop", "-1", "-i", str(music),
        "-filter_complex", chain, "-map", "[out]",
        "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1", str(dest),
    ], check=True)
    return dest


def write_timing(slug, stage, head, plan, total, card_seconds):
    """When each step happens in the FINISHED cut.

    Narration is written against the picture, and the picture's clock is
    not the take's: the head is trimmed, the body may be sped up, and the
    open card sits in front of all of it. Rather than have me guess cue
    times into the script by hand, every step is written down where it
    really lands, so the script can be set to the video instead of the
    video edited to the script.
    """
    steps = []
    for what, took, at in stage.log:
        landed = plan_map(plan, at - head, total)
        began = plan_map(plan, max(0.0, at - head - took), total)
        steps.append({"at": round(card_seconds + landed, 2),
                      "took": round(landed - began, 2), "what": what})
    dest = OUT / f"{slug}-timing.json"
    dest.write_text(json.dumps({
        "open_card": card_seconds,
        "plan": [[a, b, sp] for a, b, sp in plan],
        "body_seconds": round(plan_map(plan, total, total), 2),
        "head_trimmed": round(head, 2),
        "steps": steps,
    }, indent=2))
    return dest


def join(parts, dest: pathlib.Path, audio=None):
    """Concatenate by filter, not by the concat demuxer: the pieces are
    encoded separately and a stream copy of mismatched GOPs is how a cut
    ends up with a frozen second at the join.

    `audio` is the narration track from narrate.py, laid over the whole
    cut. It is muxed, never mixed into the picture encode, so a rewritten
    line is a thirty-second job rather than another full encode.
    """
    args = ["ffmpeg", "-y", "-loglevel", "error"]
    for p in parts:
        args += ["-i", str(p)]
    n = len(parts)
    if audio:
        args += ["-i", str(audio)]
    args += ["-filter_complex",
             "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]",
             "-map", "[v]", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
             "-pix_fmt", "yuv420p"]
    if audio:
        # -shortest, so a narration track that outruns the picture cannot
        # extend the video with a black tail.
        args += ["-map", f"{n}:a", "-c:a", "aac", "-b:a", "160k", "-shortest"]
    # +faststart moves the moov atom to the front of the file. Without it
    # ffmpeg writes it last, and a browser streaming the file over HTTP
    # cannot find the header until it has the whole thing -- Firefox
    # reports that as "No video with supported format and MIME type
    # found", which sounds like a codec problem and is not one. Every
    # upload target (YouTube included) prefers it too.
    args += ["-movflags", "+faststart", str(dest)]
    subprocess.run(args, check=True)


def build_audio(slug, body, final):
    """Whatever sound this cut has: voice, bed, both, or neither."""
    voice, music = narration(slug), music_for(slug)
    if not voice and not music:
        return None, ""
    seconds = (OPEN_CARD + probe_seconds(body)
               + probe_seconds(OUT / f"{slug}-close.mp4"))
    if voice and music:
        track = OUT / f"{slug}-audio.wav"
        cues = ROOT / "scripts" / f"{slug}-cues.json"
        edges = json.loads(cues.read_text()) if cues.exists() else {}
        return (soundtrack(voice, music, seconds, track,
                           music_db=MUSIC_DB[0], solo_db=MUSIC_SOLO_DB[0],
                           first=edges.get("first", 3.3),
                           last_end=edges.get("last_end")),
                " + voice + music")
    if voice:
        return voice, " + voice"
    track = OUT / f"{slug}-audio.wav"
    return soundtrack(None, music, seconds, track) or music, " + music"


def bed_window(path, floor_db=-40.0):
    """(first audible second, last audible second) of a music file.

    Both ends matter and for different reasons.

    The END, because a file is longer than its music: this track runs
    106.8s and stops playing at about 99, so a cut made to the file
    length finishes on silence under the held logo -- measured -30.6 dB,
    which reads as the audio dropping out, the same fault as a bed that
    restarts.

    The START, because a file begins before its music: this one has
    0.37s of digital silence and then fades in, and on top of that the
    mixer used to apply its own 0.8s fade. Together that is more than a
    second of nothing over the opening card, which the owner heard at
    once -- "Start the music on frame one of the video, now it starts a
    second after" (2026-11-12). So the bed is trimmed to its first
    audible sample and there is no fade-in at all.
    """
    out = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path),
         "-af", f"silencedetect=noise={floor_db}dB:d=0.25", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    total = probe_seconds(path)
    starts = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", out)]
    ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", out)]
    head = ends[0] if starts and starts[0] < 0.05 and ends else 0.0
    # Only a silence running to the end of the file counts: a quiet bar
    # mid-track is still the track. ffmpeg closes the last run at EOF
    # with a silence_end equal to the duration, so "no end" and "ends
    # where the file ends" are the same case -- checking only for a
    # missing end found nothing on a track whose tail is plainly silent.
    tail = total
    if starts and starts[-1] > head:
        if not ends or abs(ends[-1] - total) < 0.25:
            tail = starts[-1]
    return head, tail


def probe_seconds(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True).stdout.strip()
    return float(out or 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug", choices=sorted(FLOWS))
    ap.add_argument("--body-only", action="store_true")
    ap.add_argument("--music-db", type=float, default=-10.0,
                    help="bed level under the voice (default -10)")
    ap.add_argument("--music-solo-db", type=float, default=-1.0,
                    help="bed level where nobody is speaking (default -1)")
    ap.add_argument("--from-body", action="store_true",
                    help="re-cut the body already in out/, no filming")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="play the body faster (1.25 is about as far as "
                         "screen footage goes before it reads as a trick)")
    args = ap.parse_args()

    audience, feature, flow = FLOWS[args.slug]
    MUSIC_DB[0] = args.music_db
    MUSIC_SOLO_DB[0] = args.music_solo_db
    OUT.mkdir(parents=True, exist_ok=True)

    if args.from_body:
        # Re-cut what is already on disk. A take costs five minutes here
        # and most iterations are about pacing, not about the take.
        body = OUT / f"{args.slug}-body.mp4"
        if not body.exists():
            sys.exit(f"no body to re-cut: {body}")
        # Cards older than cards.html are cards from before the last edit.
        # A colour change sat unrendered through three re-cuts because
        # --from-body only re-joins, and nothing said so (2026-11-12).
        design = (ROOT / "cards.html").stat().st_mtime
        stale = [k for k in ("open", "close")
                 if (OUT / f"{args.slug}-{k}.mp4").exists()
                 and (OUT / f"{args.slug}-{k}.mp4").stat().st_mtime < design]
        if stale:
            sys.exit(f"{', '.join(stale)} card(s) predate cards.html -- "
                     f"re-run make_cards.py before re-cutting")
        plan = plan_for(args.slug, args.speed)
        if plan != [(0.0, None, 1.0)]:
            tag = "-".join(f"{sp:g}" for _, _, sp in plan)
            fast = OUT / f"{args.slug}-body-{tag}x.mp4"
            # Only if it is missing or older than the body it came from:
            # most re-cuts are about the cards or the voice track, and
            # re-encoding a minute of 1080p to change neither is four
            # minutes of this droplet for nothing.
            if not fast.exists() or fast.stat().st_mtime < body.stat().st_mtime:
                respeed(body, fast, plan, probe_seconds(body))
            body = fast
        final = OUT / f"{args.slug}.mp4"
        audio, what = build_audio(args.slug, body, final)
        join([OUT / f"{args.slug}-open.mp4", body,
              OUT / f"{args.slug}-close.mp4"], final, audio=audio)
        print(f"cut:  {final}{what}")
        return
    raw_dir = OUT / f"_raw-{args.slug}"
    raw_dir.mkdir(exist_ok=True)

    started = time.time()
    with demo_env.running() as demo:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=[
                "--no-sandbox", "--force-device-scale-factor=1",
                "--hide-scrollbars", "--disable-gpu",
            ])
            context = browser.new_context(
                viewport={"width": W, "height": H},
                device_scale_factor=1,
                record_video_dir=str(raw_dir),
                record_video_size={"width": W, "height": H},
            )
            context.add_init_script(path=str(ROOT / "cursor.js"))
            # Sign in through the context's own request client, which
            # shares its cookie jar. Doing it as a fetch() inside the page
            # raced index.html's own redirect and died with "execution
            # context was destroyed" -- and signing in is not in any of
            # these videos anyway.
            r = context.request.post(
                demo.base_url + "/api/login",
                data={"email": demo.venue["email"], "password": demo.password})
            if r.status != 200:
                raise RuntimeError(f"demo login failed: {r.status} {r.text()[:200]}")

            # The video file starts here, so everything after this is on
            # the clock the trim is measured against.
            t0 = time.monotonic()
            page = context.new_page()
            stage = Stage(page, t0)

            try:
                flow(demo, stage)
            except Exception:
                # A failed take is a debugging problem, and the reason is
                # always on screen.
                shot = OUT / f"{args.slug}-FAILED.png"
                try:
                    page.screenshot(path=str(shot))
                    print(f"failure shot: {shot}", file=sys.stderr)
                    print("slot rows:", page.eval_on_selector_all(
                        ".slot-row", "e => e.length"), file=sys.stderr)
                except Exception:
                    pass
                raise

            video = page.video
            context.close()                 # flushes the file
            browser.close()
            raw = pathlib.Path(video.path())

    # Where the beats actually went. A take that was written for fifty
    # seconds and came out at two minutes does not announce which step
    # ate the difference.
    for label, took, at in stage.log:
        if took >= 1.0:
            print(f"  {at:6.1f}s  {took:5.2f}s  {label}")

    head = max(0.0, stage.marks.get("start", 0.0) - 0.3)
    tail = stage.marks.get("end")
    length = (tail + 0.4 - head) if tail else None
    body = OUT / f"{args.slug}-body.mp4"
    # 1x on disk, always. The speed-up is part of the CUT -- applied
    # below and by --from-body -- so that re-cutting a take at the speed
    # it was filmed at cannot square it, and so the pace can change
    # without re-filming.
    transcode(raw, body, start=head, duration=length)
    body_1x = probe_seconds(body)
    write_timing(args.slug, stage, head, plan_for(args.slug, args.speed),
                 body_1x, card_seconds=OPEN_CARD)
    for f in raw_dir.glob("*.webm"):
        f.unlink()
    raw_dir.rmdir()
    cut = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(body)],
        capture_output=True, text=True).stdout.strip() or 0)
    print(f"body: {body}  ({cut:.1f}s, trimmed {head:.1f}s of head"
          f"{'' if args.speed == 1 else f', {args.speed}x'})")

    plan = plan_for(args.slug, args.speed)
    if plan != [(0.0, None, 1.0)]:
        tag = "-".join(f"{sp:g}" for _, _, sp in plan)
        fast = OUT / f"{args.slug}-body-{tag}x.mp4"
        respeed(body, fast, plan, body_1x)
        body = fast

    if not args.body_only:
        for kind in ("open", "close"):
            card = OUT / f"{args.slug}-{kind}.mp4"
            if not card.exists():
                subprocess.run([
                    sys.executable, str(ROOT / "make_cards.py"),
                    "--audience", audience, "--feature", feature,
                    "--slug", args.slug], check=True)
                break
        final = OUT / f"{args.slug}.mp4"
        audio, what = build_audio(args.slug, body, final)
        join([OUT / f"{args.slug}-open.mp4", body,
              OUT / f"{args.slug}-close.mp4"], final, audio=audio)
        print(f"cut:  {final}{what}")

    print(f"({time.time() - started:.0f}s)")


if __name__ == "__main__":
    sys.exit(main())
