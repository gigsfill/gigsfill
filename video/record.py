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

    st.click("#saveGig", settle=1.8)                # live
    page.wait_for_timeout(1200)

    # End on the calendar, with the night that was empty now carrying it.
    st.glide(960, 620, 0.7)
    st.beat(1.8)
    st.mark("end")


FLOWS = {
    "venue-post-a-gig": ("VENUES", "Post a Gig", venue_post_a_gig),
}


# ── assembly ──────────────────────────────────────────────────────────────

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


def write_timing(slug, stage, head, speed, card_seconds):
    """When each step happens in the FINISHED cut.

    Narration is written against the picture, and the picture's clock is
    not the take's: the head is trimmed, the body may be sped up, and the
    open card sits in front of all of it. Rather than have me guess cue
    times into the script by hand, every step is written down where it
    really lands, so the script can be set to the video instead of the
    video edited to the script.
    """
    steps = [{"at": round(card_seconds + (at - head) / speed, 2),
              "took": round(took / speed, 2), "what": what}
             for what, took, at in stage.log]
    dest = OUT / f"{slug}-timing.json"
    dest.write_text(json.dumps({
        "open_card": card_seconds, "speed": speed, "head_trimmed": round(head, 2),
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
    args += [str(dest)]
    subprocess.run(args, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug", choices=sorted(FLOWS))
    ap.add_argument("--body-only", action="store_true")
    ap.add_argument("--from-body", action="store_true",
                    help="re-cut the body already in out/, no filming")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="play the body faster (1.25 is about as far as "
                         "screen footage goes before it reads as a trick)")
    args = ap.parse_args()

    audience, feature, flow = FLOWS[args.slug]
    OUT.mkdir(parents=True, exist_ok=True)

    if args.from_body:
        # Re-cut what is already on disk. A take costs five minutes here
        # and most iterations are about pacing, not about the take.
        body = OUT / f"{args.slug}-body.mp4"
        if not body.exists():
            sys.exit(f"no body to re-cut: {body}")
        if args.speed != 1.0:
            fast = OUT / f"{args.slug}-body-{args.speed:g}x.mp4"
            transcode(body, fast, speed=args.speed)
            body = fast
        final = OUT / f"{args.slug}.mp4"
        join([OUT / f"{args.slug}-open.mp4", body,
              OUT / f"{args.slug}-close.mp4"], final, audio=narration(args.slug))
        print(f"cut:  {final}{' + voice' if narration(args.slug) else ''}")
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
    transcode(raw, body, start=head, duration=length, speed=args.speed)
    write_timing(args.slug, stage, head, args.speed, card_seconds=OPEN_CARD)
    for f in raw_dir.glob("*.webm"):
        f.unlink()
    raw_dir.rmdir()
    cut = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(body)],
        capture_output=True, text=True).stdout.strip() or 0)
    print(f"body: {body}  ({cut:.1f}s, trimmed {head:.1f}s of head"
          f"{'' if args.speed == 1 else f', {args.speed}x'})")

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
        join([OUT / f"{args.slug}-open.mp4", body,
              OUT / f"{args.slug}-close.mp4"], final, audio=narration(args.slug))
        print(f"cut:  {final}{' + voice' if narration(args.slug) else ''}")

    print(f"({time.time() - started:.0f}s)")


if __name__ == "__main__":
    sys.exit(main())
