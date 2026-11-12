#!/usr/bin/env python3
"""Render the open and close cards of a GigsFill feature video.

    /opt/tools/pw-venv/bin/python video/make_cards.py \
        --audience VENUES --feature "Calendar" --slug venue-calendar

Writes video/out/<slug>-open.mp4 and video/out/<slug>-close.mp4.

Frames are drawn one at a time by calling `renderCard(opts, t)` in the
page and screenshotting, rather than letting CSS animate and hoping the
screenshot lands in the right place. It is slower and it is exact: the
same build produces the same frames every time.

Run it under the memory scope the other browser work here uses:

    systemd-run --scope -q -p MemoryMax=900M -p MemorySwapMax=0 \
        /opt/tools/pw-venv/bin/python video/make_cards.py ...
"""
import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "out"
FPS = 30
W, H = 1920, 1080

# What the close card says. Venues and artists are told different true
# things: a venue's question is what it costs, an artist's is whether
# there is anything here for them.
# What the close card says. Venues and artists are told different true
# things: a venue's question is what it costs, an artist's is whether
# there is anything here for them.
#
# "Pay when it's booked" was wrong and the owner caught it (2026-11-12):
# nothing is charged at booking. The venue's card is charged after the
# gig has been played, and the artist's payout fires the day after that.
# Getting this backwards in a video is worse than in a help page -- it
# is the sentence a venue repeats to their boss.
CTA = {
    "VENUES":  ["Post a gig. Pay after it's played.",
                "No monthly fees · No subscriptions"],
    "ARTISTS": ["Find gigs. Get paid the day after.",
                "Always free for artists"],
}


def render(page, opts, seconds, dest: pathlib.Path):
    """Screenshot one frame per 1/FPS second into `dest`."""
    dest.mkdir(parents=True, exist_ok=True)
    frames = int(round(seconds * FPS))
    for i in range(frames):
        page.evaluate("([o, t]) => window.renderCard(o, t)",
                      [opts, i / FPS])
        page.screenshot(path=str(dest / f"{i:05d}.png"))
    return frames


def encode(frames_dir: pathlib.Path, dest: pathlib.Path):
    """Frames → H.264. yuv420p and even dimensions, or half the players
    in the world show a green smear or refuse the file outright."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-loglevel", "error",
        "-framerate", str(FPS),
        "-i", str(frames_dir / "%05d.png"),
        "-c:v", "libx264", "-preset", "slow", "-crf", "17",
        "-pix_fmt", "yuv420p",
        str(dest),
    ], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audience", required=True, choices=sorted(CTA))
    ap.add_argument("--feature", required=True)
    ap.add_argument("--slug", required=True)
    ap.add_argument("--open-seconds", type=float, default=3.2)
    ap.add_argument("--close-seconds", type=float, default=4.0)
    ap.add_argument("--keep-frames", action="store_true")
    ap.add_argument("--require-font", default=None,
                    help="fail unless the type renders in this family")
    args = ap.parse_args()

    work = pathlib.Path(tempfile.mkdtemp(prefix="gf-cards-"))
    made = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-sandbox",
                                               "--force-device-scale-factor=1"])
            page = browser.new_page(viewport={"width": W, "height": H},
                                    device_scale_factor=1)
            page.goto((ROOT / "cards.html").as_uri(), wait_until="load")
            # Fonts and the logo, before any frame is painted.
            page.evaluate("() => window.cardReady")
            page.wait_for_function("() => document.fonts.status === 'loaded'")

            # Which face actually rendered. The brand font is Thonburi,
            # which is not installed on every machine that might build
            # these, and a card silently set in the fallback is the kind
            # of thing nobody notices until it is on YouTube.
            page.evaluate("([o, t]) => window.renderCard(o, t)",
                          [{"kind": "open", "audience": args.audience,
                            "feature": args.feature}, 9])
            family = page.evaluate("() => window.renderedFamily()")
            print(f"type set in: {family}")
            if args.require_font and family != args.require_font:
                browser.close()
                sys.exit(f"wanted {args.require_font}, got {family} -- "
                         f"install the font (any .ttf/.ttc into "
                         f"/usr/local/share/fonts, then `fc-cache -f`)")

            for kind, secs in (("open", args.open_seconds),
                               ("close", args.close_seconds)):
                opts = {"kind": kind, "audience": args.audience,
                        "feature": args.feature, "cta": CTA[args.audience]}
                frames = render(page, opts, secs, work / kind)
                dest = OUT / f"{args.slug}-{kind}.mp4"
                encode(work / kind, dest)
                made.append((dest, frames))
            browser.close()
    finally:
        if args.keep_frames:
            print(f"frames kept in {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)

    for dest, frames in made:
        print(f"{dest}  ({frames} frames, {frames / FPS:.2f}s)")


if __name__ == "__main__":
    sys.exit(main())
