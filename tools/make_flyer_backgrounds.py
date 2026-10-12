#!/usr/bin/env python3
"""Generate the flyer background set.

**Why generated and not photographed.** A gig flyer wants a room behind
it — a dark club, the warm end of a bar — and the obvious way to get one
is stock photography, which means a licence per image, per use, forever,
on an asset that ships inside flyers our venues then post publicly. These
are made from noise, gradients and blur instead: no licence, no
attribution, no takedown, and they regenerate identically from the seed.

**What they have to survive.** Every one of these sits under type that
must stay readable at 150px wide in a phone feed. So they are all dark,
low in contrast, and keep their detail away from the middle of the frame
where the band's name goes. They are atmosphere, not subject — if you
find yourself looking at the background, it is wrong.

Run:  python3 tools/make_flyer_backgrounds.py
"""

import os
import random
import sys
from PIL import Image, ImageChops, ImageDraw, ImageFilter

W, H = 1200, 1800           # 2:3, the existing convention; cover-fits 4:5 and 9:16
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "app", "static", "img", "flyer-bg")


# ── primitives ──────────────────────────────────────────────────────────

def _layer(w, h, rng):
    return Image.frombytes("L", (w, h), bytes(rng.randrange(256) for _ in range(w * h)))


def fbm(rng, octaves=6, base=3, persistence=0.55, w=W, h=H):
    """Fractal noise: a few octaves of random values, each twice as fine as
    the last, averaged with decreasing weight. The cheap way to get texture
    that reads as a material rather than as television static."""
    acc, acc_w, amp = None, 0.0, 1.0
    for o in range(octaves):
        lw = max(2, base * 2 ** o)
        lh = max(2, int(lw * h / w))
        layer = _layer(lw, lh, rng).resize((w, h), Image.BICUBIC)
        if acc is None:
            acc, acc_w = layer, amp
        else:
            acc = Image.blend(acc, layer, amp / (acc_w + amp))
            acc_w += amp
        amp *= persistence
    return acc


def tint(mask, lo, hi):
    """Map a greyscale mask onto a colour ramp, `lo` where black, `hi` where
    white. Doing the colour this way keeps every image to two deliberate
    colours instead of whatever a random RGB walk produces."""
    out = Image.new("RGB", mask.size)
    bands = []
    for i in range(3):
        bands.append(mask.point(lambda v, a=lo[i], b=hi[i]: int(a + (b - a) * v / 255)))
    out = Image.merge("RGB", bands)
    return out


def vignette(img, strength=0.75, softness=1.35):
    """Darken the edges. Does most of the work of making a flat texture look
    like a lit room, and pushes contrast out of the centre where type goes."""
    w, h = img.size
    g = Image.radial_gradient("L").resize((int(w * softness), int(h * softness)), Image.BICUBIC)
    g = g.crop((((g.width - w) // 2), ((g.height - h) // 2),
                ((g.width - w) // 2) + w, ((g.height - h) // 2) + h))
    g = ImageChops.invert(g).point(lambda v: int(255 - (255 - v) * strength))
    return ImageChops.multiply(img, Image.merge("RGB", (g, g, g)))


def grain(img, rng, amount=9):
    n = fbm(rng, octaves=1, base=W // 2, persistence=1.0)
    n = n.point(lambda v: 128 + int((v - 128) * amount / 128))
    return ImageChops.overlay(img, Image.merge("RGB", (n, n, n)))


def glow(size, cx, cy, r, colour, falloff=2.2):
    """A soft ball of light, drawn as a blurred disc. Several of these at
    different sizes is what fog and bokeh actually look like."""
    m = Image.new("L", size, 0)
    d = ImageDraw.Draw(m)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
    m = m.filter(ImageFilter.GaussianBlur(r / falloff))
    return ImageChops.multiply(Image.new("RGB", size, colour), Image.merge("RGB", (m, m, m)))


def add(base, *layers):
    for l in layers:
        base = ImageChops.add(base, l)
    return base


def crowd(size, rng, baseline, scale=1.0, colour=(0, 0, 0)):
    """Heads and shoulders along the bottom edge.

    The single cheapest thing that turns "a dark blue gradient" into "a
    room with people in it". Drawn as overlapping ellipses at two depths
    and blurred just enough to read as silhouette rather than as circles —
    a crowd seen from the back of a room has no detail anyway."""
    m = Image.new("L", size, 0)
    d = ImageDraw.Draw(m)
    w, _ = size
    for base_hr, lift in ((26, 0), (38, 46)):
        x = -60
        while x < w + 60:
            # Vary every person, not every row: a crowd of identical circles
            # reads as a hedge.
            hr = int(base_hr * scale * rng.uniform(0.72, 1.34))
            cy = baseline - int(lift * scale) + rng.randrange(-hr // 2, hr // 2)
            d.ellipse((x - hr, cy - hr, x + hr, cy + hr), fill=255)           # head
            sw = int(hr * rng.uniform(1.8, 2.4))
            d.ellipse((x - sw, cy + hr // 2, x + sw, cy + hr * 5), fill=255)  # shoulders
            x += int(hr * rng.uniform(1.4, 2.5))
    d.rectangle((0, baseline + int(30 * scale), w, size[1]), fill=255)
    m = m.filter(ImageFilter.GaussianBlur(3 * scale))
    return ImageChops.multiply(Image.new("RGB", size, (255, 255, 255)),
                               Image.merge("RGB", (m, m, m))), m


def darken_by(img, mask, colour=(0, 0, 0)):
    """Paint `colour` through `mask` — used to drop a silhouette in front."""
    return Image.composite(Image.new("RGB", img.size, colour), img, mask)


# ── the rooms ───────────────────────────────────────────────────────────

def club_haze(rng):
    """A dark room with the lighting rig on: beams from above cutting through
    haze, over the backs of a crowd. The most broadly useful backdrop here,
    and the one worth spending the most effort on.

    The beams are drawn as wedges, blurred only moderately, and faded along
    their length rather than across the frame — a beam is brightest at the
    lamp and dies out before it reaches the floor. Blurring them until they
    are safely abstract, which was the first attempt, leaves a blue smudge."""
    base = tint(fbm(rng, octaves=5, base=2), (5, 6, 13), (22, 24, 44))

    beams = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(beams)
    rig = [(250, 150, 150), (600, 120, 120), (950, 160, 150)]
    for apex, spread, bright in rig:
        d.polygon([(apex - 26, -40), (apex + 26, -40),
                   (apex + spread, H * 0.80), (apex - spread, H * 0.80)], fill=bright)
    beams = beams.filter(ImageFilter.GaussianBlur(34))
    # Along the beam, not across the picture: full at the lamp, gone by the floor.
    falloff = Image.linear_gradient("L").resize((W, H)).point(lambda v: max(0, 255 - int(v * 1.5)))
    beams = ImageChops.multiply(beams, falloff)
    base = add(base, ImageChops.multiply(Image.new("RGB", (W, H), (168, 150, 215)),
                                         Image.merge("RGB", (beams, beams, beams))))
    for apex, _, _ in rig:                   # the lamps themselves
        base = add(base, glow((W, H), apex, 10, 150, (84, 72, 120), falloff=1.7))
    base = add(base,                          # colour spill off the back wall
               glow((W, H), 180, int(H * .52), 460, (40, 16, 64)),
               glow((W, H), 1030, int(H * .40), 420, (8, 40, 62)))
    for _ in range(40):                      # dust caught in the beams
        base = add(base, glow((W, H), rng.randrange(W), rng.randrange(int(H * .75)),
                              rng.randrange(2, 9), (76, 70, 96), falloff=1.3))

    _, mask = crowd((W, H), rng, baseline=int(H * 0.88), scale=1.15)
    base = darken_by(base, mask, (3, 3, 8))
    return grain(vignette(base, 0.8), rng)


def bar_bokeh(rng):
    """The warm end of a brewery after dark: a wall of Edison bulbs thrown
    out of focus. Nothing in it is legible, which is the point — it reads as
    a room without competing with a word on top of it."""
    base = tint(fbm(rng, octaves=5, base=2), (10, 6, 3), (38, 24, 12))
    base = add(base, glow((W, H), 600, int(H * .22), 700, (48, 26, 8)))
    for _ in range(46):
        x, y = rng.randrange(-80, W + 80), rng.randrange(-80, int(H * 0.95))
        r = rng.choice((18, 26, 34, 46, 62, 84))
        warm = rng.randrange(150, 235)
        base = add(base, glow((W, H), x, y, r,
                              (warm, int(warm * 0.62), int(warm * 0.22)), falloff=2.6))
    for _ in range(9):                       # a few nearer, softer, bigger
        base = add(base, glow((W, H), rng.randrange(W), rng.randrange(int(H * .9)),
                              rng.randrange(110, 180), (54, 30, 10), falloff=1.6))
    return grain(vignette(base, 0.8), rng)


def stage_wash(rng):
    """Colour wash off the back wall of a stage — magenta one side, cyan the
    other, through fog. The loudest backdrop in the set; for a rock bill."""
    base = tint(fbm(rng, octaves=4, base=2), (5, 5, 12), (18, 16, 34))
    base = add(base,
               glow((W, H), 180, int(H * .62), 620, (82, 14, 72)),
               glow((W, H), 1040, int(H * .40), 560, (8, 56, 84)),
               glow((W, H), 600, int(H * .86), 760, (34, 10, 46), falloff=1.6))
    fog = fbm(rng, octaves=3, base=2).filter(ImageFilter.GaussianBlur(40))
    fog = fog.point(lambda v: max(0, v - 150))
    base = add(base, ImageChops.multiply(Image.new("RGB", (W, H), (70, 60, 90)),
                                         Image.merge("RGB", (fog, fog, fog))))
    _, mask = crowd((W, H), rng, baseline=int(H * 0.92), scale=0.9)
    base = darken_by(base, mask, (6, 3, 12))
    return grain(vignette(base, 0.82), rng)


def brick_dark(rng):
    """A back wall. Running bond, mortar you can see, every brick a slightly
    different colour, and one raking light from the upper left — which is
    the whole difference between a wall and a pattern swatch."""
    bw, bh, gap = 150, 62, 9
    face = Image.new("RGB", (W, H), (26, 20, 19))
    d = ImageDraw.Draw(face)
    row = 0
    y = -bh
    while y < H + bh:
        offset = 0 if row % 2 == 0 else -bw // 2
        x = offset - bw
        while x < W + bw:
            shade = rng.randrange(-16, 17)
            col = (max(0, 74 + shade), max(0, 38 + shade // 2), max(0, 31 + shade // 3))
            d.rectangle((x, y, x + bw - gap, y + bh - gap), fill=col)
            x += bw
        y += bh
        row += 1
    # Pitting and colour drift, so no two bricks read as copies.
    face = ImageChops.overlay(face, tint(fbm(rng, octaves=6, base=6), (90, 90, 90), (170, 170, 170)))
    face = ImageChops.multiply(face, tint(fbm(rng, octaves=3, base=2), (120, 120, 125), (255, 255, 255)))
    # Raking light from a lamp off the upper left. An earlier version rotated
    # a linear gradient, which left the rotated rectangle's own corners
    # across the wall as two hard diagonal seams. A radial falloff has no
    # edges to show.
    lamp = Image.new("L", (W, H), 0)
    ImageDraw.Draw(lamp).ellipse((-W // 2, -H // 3, W, int(H * 0.75)), fill=255)
    lamp = lamp.filter(ImageFilter.GaussianBlur(260)).point(lambda v: 96 + int(v * 0.62))
    face = ImageChops.multiply(face, Image.merge("RGB", (lamp, lamp, lamp)))
    return grain(vignette(face, 0.85), rng, amount=14)


def oak_bar(rng):
    """Dark oak with varnish on it. Grain comes from noise stretched hard in
    one axis, which is, near enough, what grain is."""
    g = fbm(rng, octaves=6, base=2, w=90, h=H).resize((W, H), Image.BICUBIC)
    g = ImageChops.multiply(g, fbm(rng, octaves=3, base=2, w=W, h=24).resize((W, H), Image.BICUBIC)
                            .point(lambda v: 150 + v // 3))
    face = tint(g, (24, 13, 7), (96, 56, 28))
    y = rng.randrange(120, 260)              # plank seams, unevenly spaced
    while y < H:
        seam = Image.new("L", (W, H), 0)
        ImageDraw.Draw(seam).rectangle((0, y, W, y + rng.randrange(3, 6)), fill=200)
        seam = seam.filter(ImageFilter.GaussianBlur(1.6))
        face = ImageChops.subtract(face, ImageChops.multiply(
            Image.new("RGB", (W, H), (60, 36, 20)), Image.merge("RGB", (seam, seam, seam))))
        y += rng.randrange(230, 360)
    sheen = Image.linear_gradient("L").resize((W, H)).rotate(0)
    sheen = sheen.point(lambda v: int(60 * (1 - abs(v - 90) / 160)) if abs(v - 90) < 160 else 0)
    face = add(face, ImageChops.multiply(Image.new("RGB", (W, H), (200, 160, 110)),
                                         Image.merge("RGB", (sheen, sheen, sheen))))
    return grain(vignette(face, 0.8), rng, amount=12)


def concrete(rng):
    """A grey room — the DIY space, the taproom with a roller-painted wall.
    The neutral one, for when the band's photo is already doing the work."""
    face = tint(fbm(rng, octaves=7, base=3), (28, 29, 33), (84, 86, 93))
    stain = fbm(rng, octaves=3, base=2).filter(ImageFilter.GaussianBlur(26))
    face = ImageChops.multiply(face, tint(stain, (132, 134, 140), (255, 255, 255)))
    face = ImageChops.overlay(face, tint(fbm(rng, octaves=2, base=W // 3), (110, 110, 110), (150, 150, 150)))
    return grain(vignette(face, 0.8), rng, amount=16)


def neon_night(rng):
    """Night outside the venue: the sign is off-frame and all you get is the
    bleed. Reads as a city at 150px, which the literal versions do not."""
    base = tint(fbm(rng, octaves=5, base=2), (5, 6, 13), (20, 20, 40))
    base = add(base,
               glow((W, H), -60, int(H * .30), 540, (96, 16, 78)),
               glow((W, H), W + 40, int(H * .66), 500, (10, 72, 96)),
               glow((W, H), 600, H + 120, 620, (26, 14, 52), falloff=1.8))
    streak = Image.new("L", (W, H), 0)
    ds = ImageDraw.Draw(streak)
    for _ in range(5):
        y = rng.randrange(int(H * .15), int(H * .9))
        ds.rectangle((0, y, W, y + rng.randrange(2, 6)), fill=rng.randrange(40, 110))
    streak = streak.filter(ImageFilter.GaussianBlur(22))
    base = add(base, ImageChops.multiply(Image.new("RGB", (W, H), (120, 90, 160)),
                                         Image.merge("RGB", (streak, streak, streak))))
    return grain(vignette(base, 0.88), rng)


def letterpress(rng):
    """Warm paper with the fibres showing. The one light background, for the
    restaurants and wine bars where a black rock poster is the wrong signal."""
    face = tint(fbm(rng, octaves=7, base=4), (228, 222, 206), (248, 245, 236))
    face = ImageChops.multiply(face, tint(fbm(rng, octaves=2, base=2), (238, 234, 224), (255, 255, 255)))
    return grain(vignette(face, 0.3), rng, amount=10)


def grain(_rng=None):
    """A print grain to lay over a finished flyer.

    Everything on a Fabric canvas is mathematically clean — flat fills, hard
    gradient ramps, type with perfect edges — and that cleanliness is a tell.
    One layer of fine noise in `overlay` across the whole thing puts a very
    slight tooth on every surface at once and the flyer stops looking like a
    screenshot of a canvas. Rendered at export size so it stays fine rather
    than turning into mush when the 416px editor canvas scales up to 1080.
    """
    gw, gh = 1080, 1350
    rng = random.Random(1009)
    fine = Image.frombytes("L", (gw, gh),
                           bytes(rng.randrange(112, 144) for _ in range(gw * gh)))
    # A coarser, blurrier layer under it, so the tooth varies across the
    # sheet the way paper does instead of reading as uniform television snow.
    coarse = _layer(gw // 6, gh // 6, rng).resize((gw, gh), Image.BICUBIC)
    coarse = coarse.filter(ImageFilter.GaussianBlur(3)).point(lambda v: 118 + (v - 128) // 7)
    mix = Image.blend(fine, coarse, 0.45)
    return Image.merge("RGB", (mix, mix, mix))


BACKGROUNDS = [
    ("club-haze",   club_haze,   11, "Dark club, lighting rig on"),
    ("bar-bokeh",   bar_bokeh,   23, "Brewery or bar after dark"),
    ("stage-wash",  stage_wash,  31, "Stage wash, magenta and cyan"),
    ("brick-dark",  brick_dark,  47, "Back wall"),
    ("oak-bar",     oak_bar,     59, "Dark oak"),
    ("concrete",    concrete,    67, "Grey room"),
    ("neon-night",  neon_night,  83, "Night outside"),
    ("letterpress", letterpress, 97, "Warm paper"),
    ("grain",       grain,      109, "Print grain overlay (used at 'overlay' blend)"),
]


def main(only=None):
    os.makedirs(OUT, exist_ok=True)
    for name, fn, seed, desc in BACKGROUNDS:
        if only and name not in only:
            continue
        img = fn(random.Random(seed))
        path = os.path.join(OUT, name + ".jpg")
        img.save(path, "JPEG", quality=92 if name == "grain" else 86,
                 optimize=True, progressive=True)
        print(f"{name:12} {os.path.getsize(path)//1024:4} KB  {desc}")


if __name__ == "__main__":
    main(sys.argv[1:] or None)
