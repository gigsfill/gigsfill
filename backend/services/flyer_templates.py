"""The flyer designs people choose from.

**Why these exist.** The editor was never the problem. Its template system
already pours gig data into named slots — `artist_name`, `venue_name`,
`date`, `time`, plus `venue_logo` / `artist_logo` images, and it tags each
artist photo on a multi-slot night with its own `_tplArtistId`. That is
the hard part and it works. What was missing was anything to pour the data
*into*: 98 flyers had been made from one generic design.

**What that design got wrong**, and what every layout here fixes: the
venue name was the largest element, the street address the second largest,
and the band smallest and last. On a gig flyer the band is the hero — they
are who people come for and who shares it. A suite number is the least
important thing on the page and belongs in one small line, if at all.

**Coordinate space.** Templates are authored at **416 × 520**, the
editor's display size, not the 1080 × 1350 export. The canvas scales on
export, so everything here is in display units.

**Legibility rule.** Every layout has to survive being 150px wide in a
phone feed, which is where these are actually seen. That means one
dominant word, high contrast, and nothing that matters set below ~11 display
units.
"""

W, H = 416, 520

# The generated backgrounds (see tools/make_flyer_backgrounds.py). A design
# names one and the editor cover-fits it behind everything, exactly as the
# sidebar's background presets do, so it stays a normal `_isBg` object the
# user can swap or clear.
#
# A flat colour is the right answer for Poster: it is a printed poster, and
# the thing printed posters have instead of a photograph is one loud ink.
BG = "/app/static/img/flyer-bg/%s.jpg"

# Palettes kept deliberately few and far apart, so the gallery reads as
# different *designs* rather than one design in several colours.
INK = "#0b0d14"
PAPER = "#f4f1ea"
ACCENT_VIOLET = "#8b5cf6"
ACCENT_CYAN = "#06b6d4"
ACCENT_AMBER = "#f59e0b"


def _text(var, text, *, top, left=0, width=W, size=28, family="Trebuchet MS",
          fill="#ffffff", align="center", weight="normal", spacing=0, italic=False,
          slot=None, group=None, anchor="top"):
    o = {
        "type": "textbox", "version": "5.3.1", "originX": "left",
        # A headline grows downward from its top, so on a two-band bill it
        # grows straight through the rule underneath it. Anchoring the hero
        # to its baseline instead means extra acts push UP into the empty
        # space above, and the layout below never moves. `top` is then the
        # bottom edge of the block.
        "originY": anchor,
        "left": left, "top": top, "width": width, "height": size * 1.2,
        "fill": fill, "fontSize": size, "fontFamily": family, "textAlign": align,
        "fontWeight": weight, "fontStyle": "italic" if italic else "normal",
        "text": text, "charSpacing": spacing, "scaleX": 1, "scaleY": 1,
        "angle": 0, "opacity": 1, "shadow": None, "lineHeight": 1.1,
        "splitByGrapheme": False,
        # How many lines this slot is drawn for. The editor's autoFitText()
        # otherwise measures the budget from whatever text it first finds in
        # the box — which, for a freshly applied design, is already the real
        # band name, so a two-band bill measures itself as "four lines are
        # fine" and runs straight through the rule below it. Every slot here
        # is authored as one line; a bill with two acts gets two, because the
        # fitter also counts explicit line breaks.
        "_tplLines": 1,
        # Not optional. Fabric 5 reads `styles` back as-is, and a textbox that
        # arrives without it throws inside toObject() the first time the canvas
        # is serialized — which is on every add, because the editor snapshots
        # for undo. The visible symptom is nothing to do with text: the throw
        # lands mid-`canvas.add()` inside an image's load callback, so photos
        # silently never appear.
        "styles": [],
    }
    if var:
        o["_tplVar"] = var
    if var in ("artist_name", "bill"):
        # The hydrator's legacy behaviour is to swap an `artist_name` textbox
        # for the artist's photo, because in the old single template that one
        # slot meant both, and to force it white with a black outline because
        # old placeholders were faded. These designs declare their photo zones
        # explicitly and chose their own colours — black type on the amber
        # poster is the point of the amber poster. This flag opts out of both.
        o["_tplTextOnly"] = True
    if slot is not None:
        o["_tplSlotIndex"] = slot
    if group:
        o["_tplGroup"] = group
    return o


def _rect(*, top, left=0, width=W, height=2, fill="#ffffff", opacity=1, var=None, flag=None):
    o = {
        "type": "rect", "version": "5.3.1", "originX": "left", "originY": "top",
        "left": left, "top": top, "width": width, "height": height,
        "fill": fill, "scaleX": 1, "scaleY": 1, "angle": 0, "opacity": opacity,
        "rx": 0, "ry": 0, "stroke": None, "strokeWidth": 0, "shadow": None,
    }
    if var:
        o["_tplVar"] = var
    if flag:
        o[flag] = True
    return o


def _photo_slot(var, *, top, left, width, height, label=None, slot=None, group=None):
    """A zone the hydrator swaps for the real image.

    `_isZoneRect` is what the editor already understands: it fits the photo
    to these exact bounds instead of the legacy "from here to the bottom of
    the canvas" guess, and while the zone is empty it draws its own label so
    the slot reads as somewhere a photo goes rather than as a grey hole.

    `_tplFill: "cover"` asks for the photo to fill the zone and be clipped to
    it, rather than letterboxed inside it. A header strip with bars down both
    sides looks like a mistake; the same photo cropped looks chosen. Artists
    upload square headshots far more often than wide band shots, so this is
    the common case, not the edge case.
    """
    o = _rect(top=top, left=left, width=width, height=height,
              fill="rgba(139,92,246,0.07)", var=var)
    o["stroke"] = "rgba(167,139,250,0.55)"
    o["strokeWidth"] = 1
    o["strokeDashArray"] = [6, 5]
    o["_isZoneRect"] = True
    o["_zoneLabel"] = label or ("VENUE LOGO" if var == "venue_logo" else "ARTIST PHOTO")
    o["_tplFill"] = "cover"
    if slot is not None:
        o["_tplSlotIndex"] = slot
    if group:
        o["_tplGroup"] = group
    return o


def _scrim(top=0, height=H, opacity=0.45):
    """Darkens the photo so type stays readable whatever someone uploads."""
    return _rect(top=top, height=height, fill=f"rgba(8,10,20,{opacity})",
                 flag="_isDarkOverlay")


def headline():
    """Type-first, standing in a lit club. The band name is the whole flyer.

    The one layout that is still good with no photo at all, which matters
    because most venues have no usable wide image — the room supplies the
    atmosphere the band's missing photo would have.
    """
    return {
        "background": INK,
        "background_image": BG % "club-haze",
        "objects": [
            _scrim(opacity=0.55),
            _rect(top=78, left=40, width=336, height=1, fill="rgba(255,255,255,0.25)"),
            _text("venue_name", "VENUE NAME", top=52, left=40, width=336,
                  size=15, fill="rgba(255,255,255,0.75)", spacing=360),
            _text("bill", "ARTIST NAME", top=288, left=24, width=368,
                  size=62, weight="bold", fill="#ffffff", spacing=-20,
                  anchor="bottom"),
            _rect(top=300, left=40, width=336, height=1, fill="rgba(255,255,255,0.25)"),
            _text("date", "DATE", top=320, left=24, width=368, size=30,
                  weight="bold", fill=ACCENT_AMBER),
            _text("time_span", "TIME", top=360, left=24, width=368, size=20,
                  fill="rgba(255,255,255,0.85)"),
            _text("city_state", "City, State", top=430, left=24, width=368,
                  size=12, fill="rgba(255,255,255,0.45)", spacing=120),
        ],
    }


def photo_hero():
    """Photo on top, name across the break. The default shape of a gig
    poster, and the one that rewards a good band shot.

    The lower panel is ink at 88% rather than solid, so the bar behind it
    glows faintly through the details block instead of reading as a slab
    pasted over a photo."""
    return {
        "background": INK,
        "background_image": BG % "bar-bokeh",
        "objects": [
            _rect(top=0, height=330, fill="rgba(8,10,20,0.35)"),
            _photo_slot("artist_logo", top=0, left=0, width=W, height=330),
            _scrim(top=180, height=150, opacity=0.65),
            _rect(top=330, height=190, fill="rgba(8,10,20,0.82)"),
            _text("bill", "ARTIST NAME", top=342, left=20, width=376,
                  size=46, weight="bold", fill="#ffffff", align="left", spacing=-15,
                  anchor="bottom"),
            _rect(top=352, left=20, width=60, height=3, fill=ACCENT_CYAN),
            _text("date", "DATE", top=372, left=20, width=376, size=26,
                  weight="bold", fill="#ffffff", align="left"),
            _text("time_span", "TIME", top=406, left=20, width=376, size=17,
                  fill="rgba(255,255,255,0.7)", align="left"),
            _photo_slot("venue_logo", top=440, left=20, width=110, height=58,
                        group="footer"),
            _text("venue_name", "VENUE NAME", top=452, left=146, width=250,
                  size=16, weight="bold", fill="#ffffff", align="left",
                  group="footer"),
            _text("city_state", "City, State", top=474, left=146, width=250,
                  size=11, fill="rgba(255,255,255,0.5)", align="left",
                  group="footer"),
        ],
    }


def split():
    """Photo left, facts right, on a back wall. Reads well even when the
    photo is a tight headshot, which is what most artists actually upload."""
    return {
        "background": INK,
        "background_image": BG % "brick-dark",
        "objects": [
            _rect(top=0, left=0, width=198, height=H, fill="rgba(10,12,22,0.28)"),
            _photo_slot("artist_logo", top=0, left=0, width=198, height=H),
            _rect(top=0, left=198, width=218, height=H, fill="rgba(8,10,18,0.86)"),
            _rect(top=0, left=198, width=3, height=H, fill=ACCENT_VIOLET),
            _text("venue_name", "VENUE NAME", top=52, left=214, width=186,
                  size=11, fill="rgba(255,255,255,0.65)", align="left", spacing=160),
            _text("bill", "ARTIST NAME", top=214, left=214, width=186,
                  size=34, weight="bold", fill="#ffffff", align="left", spacing=-14,
                  anchor="bottom"),
            _rect(top=300, left=214, width=44, height=2, fill=ACCENT_VIOLET),
            _text("date", "DATE", top=322, left=214, width=186, size=22,
                  weight="bold", fill=ACCENT_AMBER, align="left"),
            _text("time_span", "TIME", top=356, left=214, width=186, size=15,
                  fill="rgba(255,255,255,0.8)", align="left"),
            _text("city_state", "City, State", top=446, left=214, width=186,
                  size=11, fill="rgba(255,255,255,0.45)", align="left"),
        ],
    }


def poster():
    """Loud, printed-poster feel. No photo needed anywhere — for the rooms
    whose bands send nothing usable."""
    return {
        "background": ACCENT_AMBER,
        "objects": [
            _rect(top=0, height=H, fill=ACCENT_AMBER),
            _rect(top=26, left=26, width=364, height=468, fill="rgba(0,0,0,0)",
                  flag="_isBorder"),
            _rect(top=26, left=26, width=364, height=4, fill=INK, flag="_isBorder"),
            _rect(top=490, left=26, width=364, height=4, fill=INK, flag="_isBorder"),
            _rect(top=26, left=26, width=4, height=468, fill=INK, flag="_isBorder"),
            _rect(top=26, left=386, width=4, height=468, fill=INK, flag="_isBorder"),
            _text("venue_name", "VENUE NAME", top=60, left=46, width=324,
                  size=14, weight="bold", fill=INK, spacing=400),
            _text("bill", "ARTIST NAME", top=288, left=40, width=336,
                  size=66, weight="bold", fill=INK, spacing=-26, anchor="bottom"),
            _rect(top=300, left=140, width=136, height=3, fill=INK),
            _text("date", "DATE", top=322, left=40, width=336, size=32,
                  weight="bold", fill=INK),
            _text("time_span", "TIME", top=366, left=40, width=336, size=20, fill=INK),
            _text("city_state", "City, State", top=420, left=40, width=336,
                  size=12, fill="rgba(11,13,20,0.6)", spacing=120),
        ],
    }


def minimal():
    """Light, quiet, serif, on warm paper. For wine bars and restaurants,
    where a black rock poster is the wrong signal entirely."""
    return {
        "background": PAPER,
        "background_image": BG % "letterpress",
        "objects": [
            _text("venue_name", "VENUE NAME", top=58, left=48, width=320,
                  size=12, fill="rgba(11,13,20,0.55)", spacing=380),
            _rect(top=92, left=168, width=80, height=1, fill="rgba(11,13,20,0.25)"),
            _text("bill", "Artist Name", top=236, left=38, width=340,
                  size=48, family="Georgia", fill=INK, spacing=-10, anchor="bottom"),
            _text("live_music", "an evening of live music", top=250, left=38,
                  width=340, size=15, family="Georgia", italic=True,
                  fill="rgba(11,13,20,0.6)"),
            _rect(top=310, left=168, width=80, height=1, fill="rgba(11,13,20,0.25)"),
            _text("date", "DATE", top=338, left=38, width=340, size=26,
                  family="Georgia", fill=INK),
            _text("time_span", "TIME", top=378, left=38, width=340, size=16,
                  family="Georgia", fill="rgba(11,13,20,0.65)"),
            _text("city_state", "City, State", top=446, left=38, width=340,
                  size=12, fill="rgba(11,13,20,0.45)", spacing=120),
        ],
    }


def lineup():
    """A night with several acts. The one case the old template could not
    express at all — it had a single artist slot, so a three-band bill
    printed one name."""
    objs = [
        _scrim(opacity=0.55),
        _text("venue_name", "VENUE NAME", top=44, left=30, width=356,
              size=15, weight="bold", fill="#ffffff", spacing=320),
        _text("date", "DATE", top=78, left=30, width=356, size=30,
              weight="bold", fill=ACCENT_AMBER),
        _rect(top=126, left=30, width=356, height=1, fill="rgba(255,255,255,0.22)"),
        _text("live_music", "LIVE  TONIGHT", top=142, left=30, width=356,
              size=13, fill="rgba(255,255,255,0.6)", spacing=300),
    ]
    # Three stacked rows, each bound to a slot by position: `_tplSlotIndex`
    # tells the hydrator which act on the bill this row is. Without it every
    # row would hydrate from slot 1 and a three-band night would print the
    # same name and the same face three times — which is precisely what the
    # old single-artist template did.
    #
    # A two-act night leaves row three with no slot to fill; the hydrator
    # deletes that row outright rather than leaving "ARTIST 3" on the flyer.
    for i, top in enumerate((184, 268, 352)):
        g = f"act{i}"
        objs.append(_photo_slot("artist_logo", top=top, left=30, width=96, height=68,
                                label=f"ACT {i + 1}", slot=i, group=g))
        objs.append(_text("artist_name", f"ARTIST {i + 1}", top=top + 10, left=140,
                          width=246, size=28, weight="bold", fill="#ffffff",
                          align="left", spacing=-8, slot=i, group=g))
        objs.append(_text("slot_time", "TIME", top=top + 44, left=140, width=246,
                          size=14, fill="rgba(255,255,255,0.65)", align="left",
                          slot=i, group=g))
    objs.append(_rect(top=440, left=30, width=356, height=1, fill="rgba(255,255,255,0.22)"))
    objs.append(_text("city_state", "City, State", top=464, left=30, width=356,
                      size=12, fill="rgba(255,255,255,0.5)", spacing=120))
    return {"background": INK,
            "background_image": BG % "stage-wash",
            "objects": objs}


# Order matters: the gallery shows these left to right, and the first one
# should be the safest choice for someone who just wants a flyer.
#
# `needs_photo` drives a note in the picker. Three of these are pure type
# and look finished with nothing uploaded, which is why they come first;
# three are better with a good band shot and merely fine without one.
#
# `min_acts` is the one hard constraint. A three-row lineup given a single
# act would print one row and two-thirds of an empty page — so the gallery
# leaves it out rather than offering a design that cannot work for the gig
# in front of it. Showing a choice that is wrong is worse than showing
# fewer choices.
TEMPLATES = [
    ("Headline", "Big name, no photo needed", headline, False, 1),
    ("Poster", "Bold print, high contrast", poster, False, 1),
    ("Minimal", "Quiet and typographic", minimal, False, 1),
    ("Photo Hero", "Band photo across the top", photo_hero, True, 1),
    ("Split", "Photo beside the details", split, True, 1),
    ("Lineup", "Several acts on one night", lineup, True, 2),
]


def build(name):
    for label, _desc, fn, _p, _m in TEMPLATES:
        if label.lower() == str(name).lower():
            return fn()
    raise KeyError(name)


def all_templates():
    return [{"name": label, "description": desc, "needs_photo": needs,
             "min_acts": min_acts, "canvas": fn()}
            for label, desc, fn, needs, min_acts in TEMPLATES]


BACKGROUNDS = [
    ("Dark club", BG % "club-haze"),
    ("Bar after dark", BG % "bar-bokeh"),
    ("Stage wash", BG % "stage-wash"),
    ("Brick wall", BG % "brick-dark"),
    ("Dark oak", BG % "oak-bar"),
    ("Grey room", BG % "concrete"),
    ("Neon night", BG % "neon-night"),
    ("Warm paper", BG % "letterpress"),
]
