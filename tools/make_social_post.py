#!/opt/gigsfill/venv/bin/python
"""Instagram-square cards with the logo across the middle.

1080x1080, the full wordmark centred, generous dead space above and below —
the brief for a first post, where the logo IS the content.

The logo used is `gigsfill-logo.png`, the dark-background version: its "GIGS"
is white and only "FILL" is purple. The `_light` file is the inverse and
vanishes on black, which is what the version pasted into chat appeared to do.

Photographs are darkened hard and faded toward the centre so the wordmark sits
on near-black whatever is behind it. A logo competing with a busy photo is a
logo nobody reads.
"""
import sys
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

sys.path.insert(0, "/opt/gigsfill")

SIZE = 1080
LOGO = "/opt/gigsfill/app/static/img/gigsfill-logo.png"
OUT = "/opt/gigsfill/app/static/img/social"
BAND = "/opt/gigsfill/app/static/uploads/artist/1/picture/cc53c3a4-45ba-4be2-8038-98ace2272c7a.jpg"
VENUE = "/opt/gigsfill/app/static/uploads/venue/1/picture/6180462f-9f76-490b-930f-517b7d5e2693.jpg"


def logo_img(width_frac=0.80, alpha=1.0):
    lg = Image.open(LOGO).convert("RGBA")
    w = int(SIZE * width_frac)
    h = int(w * lg.height / lg.width)
    lg = lg.resize((w, h), Image.LANCZOS)
    if alpha < 1.0:
        a = lg.getchannel("A").point(lambda p: int(p * alpha))
        lg.putalpha(a)
    return lg


def paste_centre(canvas, img, cy):
    canvas.alpha_composite(img, ((SIZE - img.width) // 2, cy - img.height // 2))


def cover(path, box_w, box_h, crop_top_frac=None):
    """Fill a box, optionally using only the top slice of the source."""
    im = Image.open(path).convert("RGB")
    if crop_top_frac:
        im = im.crop((0, 0, im.width, int(im.height * crop_top_frac)))
    scale = max(box_w / im.width, box_h / im.height)
    im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
    left = (im.width - box_w) // 2
    top = (im.height - box_h) // 2
    return im.crop((left, top, left + box_w, top + box_h))


def fade_to_black(tile, from_top):
    """Fade a tile into black at the edge nearest the centre of the card."""
    mask = Image.new("L", tile.size, 255)
    d = ImageDraw.Draw(mask)
    run = int(tile.height * 0.68)
    for i in range(run):
        v = int(255 * (i / run) ** 0.8)
        y = tile.height - 1 - i if from_top else i
        d.line([(0, y), (tile.width, y)], fill=v)
    black = Image.new("RGB", tile.size, (0, 0, 0))
    return Image.composite(tile, black, mask)


def option_black():
    c = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 255))
    paste_centre(c, logo_img(0.80), SIZE // 2)
    return c


def option_ghost():
    c = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 255))
    big = logo_img(1.45, alpha=0.11)
    paste_centre(c, big, int(SIZE * 0.17))
    paste_centre(c, big, int(SIZE * 0.83))
    paste_centre(c, logo_img(0.80), SIZE // 2)
    return c


def option_glow():
    c = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 255))
    glow = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    g.ellipse([SIZE * 0.08, SIZE * 0.34, SIZE * 0.92, SIZE * 0.66], fill=(139, 92, 246, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(110))
    c.alpha_composite(glow)
    paste_centre(c, logo_img(0.80), SIZE // 2)
    return c


def option_photos(darken=0.24):
    c = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 255))
    half = int(SIZE * 0.42)
    # Top: the brewery interior, using only its upper slice — the lower half
    # of that photo has "VENUE DEMO" stamped across it.
    top = cover(VENUE, SIZE, half, crop_top_frac=0.38)
    bot = cover(BAND, SIZE, half)
    top = ImageEnhance.Brightness(top).enhance(darken)
    bot = ImageEnhance.Brightness(bot).enhance(darken)
    top = fade_to_black(top, from_top=True)
    bot = fade_to_black(bot, from_top=False)
    c.paste(top, (0, 0))
    c.paste(bot, (0, SIZE - half))
    paste_centre(c, logo_img(0.80), SIZE // 2)
    return c


def main():
    import os
    os.makedirs(OUT, exist_ok=True)
    made = []
    for name, fn in (("a-black", option_black),
                     ("b-ghost", option_ghost),
                     ("c-glow", option_glow),
                     ("d-photos", option_photos)):
        img = fn().convert("RGB")
        p = f"{OUT}/ig-{name}.jpg"
        img.save(p, "JPEG", quality=94, optimize=True)
        made.append((p, os.path.getsize(p)))
    for p, n in made:
        print(f"  {p.replace('/opt/gigsfill/app', '')}  {n/1024:.0f} KB")


if __name__ == "__main__":
    main()
