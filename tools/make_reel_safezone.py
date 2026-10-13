#!/opt/gigsfill/venv/bin/python
"""A 1080x1920 safe-zone overlay to drop into a video editor as a guide layer.

Exporting at 1080x1920 is correct and still gets content cut, because two
different things trim a Reel and neither is the export:

  * the FEED PREVIEW crops it to 4:5 (1080x1350), taking 285px off the top
    and 285px off the bottom;
  * the REELS PLAYER overlays UI — status bar and audio eyebrow across the
    top ~250px, caption, username, buttons and audio credit across the
    bottom ~350px, action buttons down the right ~120px.

So the band that survives everywhere is narrower than either alone. Import
the PNG as a top layer, place the logo and any text inside the clear middle,
then hide the layer before exporting.
"""
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
FEED_CROP = 1350          # 4:5 preview
UI_TOP, UI_BOTTOM = 250, 350
UI_LEFT, UI_RIGHT = 60, 120
OUT = "/opt/gigsfill/app/static/img/social/reel-safezone-1080x1920.png"


def font(size):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


def main():
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    feed_top = (H - FEED_CROP) // 2            # 285
    feed_bot = feed_top + FEED_CROP            # 1635
    safe_top = max(feed_top, UI_TOP)           # 285
    safe_bot = min(feed_bot, H - UI_BOTTOM)    # 1570

    # everything outside the surviving band
    red = (255, 40, 40, 70)
    d.rectangle([0, 0, W, safe_top], fill=red)
    d.rectangle([0, safe_bot, W, H], fill=red)
    d.rectangle([0, safe_top, UI_LEFT, safe_bot], fill=red)
    d.rectangle([W - UI_RIGHT, safe_top, W, safe_bot], fill=red)

    # the 4:5 feed crop, which is the line most people lose content to
    for y in (feed_top, feed_bot):
        d.line([(0, y), (W, y)], fill=(255, 220, 0, 230), width=4)

    d.rectangle([UI_LEFT, safe_top, W - UI_RIGHT, safe_bot],
                outline=(0, 255, 120, 230), width=5)

    f_big, f_sm = font(42), font(28)
    d.text((UI_LEFT + 24, safe_top + 22), "SAFE — put the logo and text here",
           font=f_big, fill=(0, 255, 120, 255))
    d.text((24, feed_top - 40), f"4:5 feed crop line  (y={feed_top})",
           font=f_sm, fill=(255, 220, 0, 255))
    d.text((24, feed_bot + 12), f"4:5 feed crop line  (y={feed_bot})",
           font=f_sm, fill=(255, 220, 0, 255))
    d.text((24, 30), f"cut in feed + covered by status bar  (top {safe_top}px)",
           font=f_sm, fill=(255, 190, 190, 255))
    d.text((24, H - 60), f"caption, buttons, audio credit  (bottom {H - safe_bot}px)",
           font=f_sm, fill=(255, 190, 190, 255))

    img.save(OUT)
    print(f"  {OUT.replace('/opt/gigsfill/app', '')}")
    print(f"  export size      1080 x 1920  (9:16)")
    print(f"  safe band        y {safe_top} to {safe_bot}   ({safe_bot - safe_top}px tall)")
    print(f"  safe horizontally x {UI_LEFT} to {W - UI_RIGHT}")


if __name__ == "__main__":
    main()
