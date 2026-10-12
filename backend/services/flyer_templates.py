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
          slot=None, group=None, anchor="top", alt=None):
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
    if alt:
        o["_tplAlt"] = alt
    return o


def _rect(*, top, left=0, width=W, height=2, fill="#ffffff", opacity=1, var=None,
          flag=None, shadow=None):
    o = {
        "type": "rect", "version": "5.3.1", "originX": "left", "originY": "top",
        "left": left, "top": top, "width": width, "height": height,
        "fill": fill, "scaleX": 1, "scaleY": 1, "angle": 0, "opacity": opacity,
        "rx": 0, "ry": 0, "stroke": None, "strokeWidth": 0,
        "shadow": ({"color": shadow[0], "blur": shadow[1],
                    "offsetX": shadow[2], "offsetY": shadow[3],
                    "affectStroke": False, "nonScaling": False} if shadow else None),
    }
    if var:
        o["_tplVar"] = var
    if flag:
        o[flag] = True
    return o


def _grad(height, stops, x=False):
    """A Fabric linear-gradient fill, top-to-bottom unless `x`.

    Worth the few lines: a flat 45%-black scrim over a photograph looks
    like a flat 45%-black scrim, and is the single clearest tell that a
    flyer was made by a template. A gradient that starts at nothing and
    ends opaque reads as the photograph getting darker, which is what
    every properly made gig poster does.

    `gradientUnits: "pixels"` means the coords are the object's own box,
    so a scrim can be placed anywhere and still fade across itself.
    """
    return {
        "type": "linear", "gradientUnits": "pixels",
        "coords": {"x1": 0, "y1": 0, "x2": (W if x else 0), "y2": (0 if x else height)},
        "colorStops": [{"offset": o, "color": c} for o, c in stops],
        "offsetX": 0, "offsetY": 0,
    }


def _fade(*, top, height, stops, left=0, width=W, x=False):
    return _rect(top=top, left=left, width=width, height=height,
                 fill=_grad(width if x else height, stops, x), flag="_isDarkOverlay")


def _photo_slot(var, *, top, left, width, height, label=None, slot=None, group=None,
                prefer="photo", fit="cover", alt=None):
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
    # cover crops to fill; contain keeps every edge. A photograph wants the
    # first, a wordmark the second — crop a logo and you have cut the band's
    # name in half.
    o["_tplFill"] = fit
    # Which of the artist's images this zone wants. A composition-filling
    # zone wants a photograph of the band; a badge beside the venue's name
    # wants their mark. Either stands in when only one exists.
    o["_tplPrefer"] = prefer
    if slot is not None:
        o["_tplSlotIndex"] = slot
    if group:
        o["_tplGroup"] = group
    if alt:
        o["_tplAlt"] = alt
    return o


def _scrim(top=0, height=H, opacity=0.45):
    """Darkens the photo so type stays readable whatever someone uploads."""
    return _rect(top=top, height=height, fill=f"rgba(8,10,20,{opacity})",
                 flag="_isDarkOverlay")


def _mark(group, *, top, left, width, height, var="artist_logo", label="LOGO"):
    """The logo half of an either/or pair.

    Bands and venues who have a wordmark have usually paid for it, and it
    is better than anything we can set in Trebuchet. So where one exists it
    takes the slot, and the typeset name beside it is dropped; where one
    does not, the type stays and this is dropped. The hydrator decides,
    because only it knows what this gig actually has.

    A multi-act bill always keeps the type: a single band's mark cannot
    stand for three names.
    """
    return _photo_slot(var, top=top, left=left, width=width, height=height,
                       label=label, group=group, prefer="logo", fit="contain",
                       alt="logo")


def headline():
    """Type-first, standing in a lit club. The band name is the whole flyer.

    The one layout that is still good with no photo at all, which matters
    because most venues have no usable image of the band.
    """
    return {
        "background": INK,
        "background_image": BG % "club-haze",
        "objects": [
            _fade(top=0, height=200, stops=[(0, "rgba(6,7,14,0.88)"), (1, "rgba(6,7,14,0)")]),
            _fade(top=300, height=220, stops=[(0, "rgba(6,7,14,0)"), (1, "rgba(6,7,14,0.92)")]),
            _mark("kicker", top=28, left=153, width=110, height=54,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=52, left=40, width=336,
                  size=15, fill="rgba(255,255,255,0.78)", spacing=360,
                  group="kicker", alt="text"),
            _rect(top=86, left=168, width=80, height=1, fill="rgba(255,255,255,0.3)"),
            _mark("hero", top=182, left=48, width=320, height=108),
            _text("bill", "ARTIST NAME", top=296, left=24, width=368,
                  size=62, weight="bold", fill="#ffffff", spacing=-20,
                  anchor="bottom", group="hero", alt="text"),
            _rect(top=316, left=180, width=56, height=3, fill=ACCENT_AMBER),
            _text("date", "DATE", top=340, left=24, width=368, size=30,
                  weight="bold", fill=ACCENT_AMBER),
            _text("time_span", "TIME", top=380, left=24, width=368, size=20,
                  fill="rgba(255,255,255,0.85)"),
            _text("address_line", "123 Main St  ·  City, State", top=452, left=24, width=368,
                  size=12, fill="rgba(255,255,255,0.5)", spacing=60),
        ],
    }


def spotlight():
    """One photograph, edge to edge, going dark at the bottom so the name can
    sit on it. The shape nearly every good gig poster takes, and the reason
    serving the band's actual photographs instead of their logo mattered.

    Everything hangs off the left margin rather than being centred: centred
    type over a photograph reads as a stock template, a hard left edge reads
    as a poster.
    """
    return {
        "background": INK,
        # A floor under the photograph. When the band has a photo it covers
        # this entirely; when all they have is a wordmark, the mark is fitted
        # whole and the room shows round it instead of flat ink.
        "background_image": BG % "neon-night",
        "objects": [
            _photo_slot("artist_logo", top=0, left=0, width=W, height=H,
                        label="BAND PHOTO"),
            _fade(top=0, height=170, stops=[(0, "rgba(6,7,14,0.88)"), (1, "rgba(6,7,14,0)")]),
            _fade(top=150, height=370,
                  stops=[(0, "rgba(6,7,14,0)"), (0.34, "rgba(6,7,14,0.62)"),
                         (0.62, "rgba(6,7,14,0.9)"), (1, "rgba(6,7,14,0.99)")]),
            _mark("kicker", top=22, left=24, width=112, height=54,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=34, left=24, width=368,
                  size=13, weight="bold", fill="rgba(255,255,255,0.88)",
                  align="left", spacing=300, group="kicker", alt="text"),
            _mark("hero", top=288, left=24, width=330, height=96),
            _text("bill", "ARTIST NAME", top=384, left=24, width=368,
                  size=54, weight="bold", fill="#ffffff", align="left",
                  spacing=-18, anchor="bottom", group="hero", alt="text"),
            _rect(top=398, left=24, width=56, height=4, fill=ACCENT_AMBER),
            _text("date", "DATE", top=414, left=24, width=368, size=26,
                  weight="bold", fill="#ffffff", align="left"),
            _text("time_span", "TIME", top=448, left=24, width=368, size=15,
                  fill="rgba(255,255,255,0.72)", align="left"),
            _text("address_line", "123 Main St  ·  City, State", top=482, left=24, width=368,
                  size=11, fill="rgba(255,255,255,0.45)", align="left", spacing=60),
        ],
    }


def marquee():
    """The photograph inset inside a frame, the way a venue's own marquee or
    a gig listing presents it: the room's name along the top, the act below
    the picture. Reads as billing rather than as a poster."""
    return {
        "background": INK,
        "background_image": BG % "oak-bar",
        "objects": [
            _rect(top=0, height=H, fill="rgba(7,9,16,0.7)"),
            _rect(top=18, left=18, width=380, height=2, fill="rgba(245,158,11,0.85)"),
            _rect(top=500, left=18, width=380, height=2, fill="rgba(245,158,11,0.85)"),
            _rect(top=18, left=18, width=2, height=484, fill="rgba(245,158,11,0.85)"),
            _rect(top=18, left=396, width=2, height=484, fill="rgba(245,158,11,0.85)"),
            _mark("kicker", top=28, left=153, width=110, height=52,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=44, left=40, width=336,
                  size=14, weight="bold", fill=ACCENT_AMBER, spacing=340,
                  group="kicker", alt="text"),
            _photo_slot("artist_logo", top=86, left=40, width=336, height=196,
                        label="BAND PHOTO"),
            _fade(top=180, left=40, width=336, height=102,
                  stops=[(0, "rgba(7,9,16,0)"), (0.55, "rgba(7,9,16,0.6)"),
                         (1, "rgba(7,9,16,0.95)")]),
            _mark("hero", top=292, left=60, width=296, height=66),
            _text("bill", "ARTIST NAME", top=358, left=40, width=336,
                  size=42, weight="bold", fill="#ffffff", spacing=-16,
                  anchor="bottom", group="hero", alt="text"),
            _rect(top=372, left=168, width=80, height=2, fill="rgba(255,255,255,0.3)"),
            _text("date", "DATE", top=388, left=40, width=336, size=26,
                  weight="bold", fill=ACCENT_AMBER),
            _text("time_span", "TIME", top=424, left=40, width=336, size=17,
                  fill="rgba(255,255,255,0.8)"),
            _text("address_line", "123 Main St  ·  City, State", top=462, left=40, width=336,
                  size=11, fill="rgba(255,255,255,0.45)", spacing=60),
        ],
    }


def split():
    """Photograph down one side, the facts down the other, on a back wall.

    The asymmetric one. It survives a tight headshot, which a full-bleed
    layout does not, and it is the only design here where the band's picture
    and the band's name are read side by side rather than stacked.
    """
    return {
        "background": INK,
        "background_image": BG % "brick-dark",
        "objects": [
            _photo_slot("artist_logo", top=0, left=0, width=190, height=H,
                        label="BAND PHOTO"),
            _fade(top=0, left=0, width=190, height=H,
                  stops=[(0, "rgba(6,7,14,0.1)"), (1, "rgba(6,7,14,0.72)")]),
            _rect(top=0, left=190, width=226, height=H, fill="rgba(8,10,18,0.78)"),
            _rect(top=0, left=190, width=3, height=H, fill=ACCENT_VIOLET),
            _mark("kicker", top=32, left=208, width=108, height=50,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=48, left=208, width=184,
                  size=11, weight="bold", fill="rgba(255,255,255,0.72)",
                  align="left", spacing=180, group="kicker", alt="text"),
            _mark("hero", top=142, left=208, width=184, height=82),
            _text("bill", "ARTIST NAME", top=228, left=208, width=184,
                  size=34, weight="bold", fill="#ffffff", align="left",
                  spacing=-14, anchor="bottom", group="hero", alt="text"),
            _rect(top=248, left=208, width=44, height=3, fill=ACCENT_AMBER),
            _text("date", "DATE", top=268, left=208, width=184, size=22,
                  weight="bold", fill=ACCENT_AMBER, align="left"),
            _text("time_span", "TIME", top=302, left=208, width=184, size=15,
                  fill="rgba(255,255,255,0.8)", align="left"),
            _text("address_line", "123 Main St  ·  City, State", top=460, left=208, width=184,
                  size=11, fill="rgba(255,255,255,0.45)", align="left"),
        ],
    }


def poster():
    """A printed sheet pasted on the wall — in ink, not in amber.

    This was a bright yellow rectangle, which is a real flyposter idiom but
    sat wrong beside six dark designs and blew out any phone feed it landed
    in. The sheet is still a sheet: inset from the frame, wall showing round
    it, a shadow under it, and no photograph anywhere, so it stays the one
    design that needs nothing at all from the band. It is just printed dark
    now, with the amber kept as a rule and a date rather than a field.
    """
    SHEET_X, SHEET_Y, SHEET_W, SHEET_H = 30, 32, 356, 456
    L, R = SHEET_X + 20, SHEET_W - 40
    return {
        "background": INK,
        "background_image": BG % "concrete",
        "objects": [
            _rect(top=SHEET_Y, left=SHEET_X, width=SHEET_W, height=SHEET_H,
                  fill="#0d0f18", shadow=("rgba(0,0,0,0.75)", 26, 0, 10)),
            _rect(top=SHEET_Y + 14, left=SHEET_X + 14, width=SHEET_W - 28, height=2,
                  fill="rgba(245,158,11,0.9)", flag="_isBorder"),
            _rect(top=SHEET_Y + SHEET_H - 16, left=SHEET_X + 14, width=SHEET_W - 28,
                  height=2, fill="rgba(245,158,11,0.9)", flag="_isBorder"),
            _rect(top=SHEET_Y + 14, left=SHEET_X + 14, width=2, height=SHEET_H - 30,
                  fill="rgba(245,158,11,0.9)", flag="_isBorder"),
            _rect(top=SHEET_Y + 14, left=SHEET_X + SHEET_W - 16, width=2,
                  height=SHEET_H - 30, fill="rgba(245,158,11,0.9)", flag="_isBorder"),
            _mark("kicker", top=56, left=L + 98, width=110, height=50,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=71, left=L, width=R,
                  size=14, weight="bold", fill=ACCENT_AMBER, spacing=400,
                  group="kicker", alt="text"),
            _rect(top=120, left=L + 98, width=120, height=1,
                  fill="rgba(255,255,255,0.22)"),
            _mark("hero", top=190, left=L + 12, width=R - 24, height=100),
            _text("bill", "ARTIST NAME", top=298, left=L, width=R,
                  size=64, weight="bold", fill="#ffffff", spacing=-26,
                  anchor="bottom", group="hero", alt="text"),
            _rect(top=314, left=SHEET_X + 110, width=136, height=3, fill=ACCENT_AMBER),
            _text("date", "DATE", top=336, left=L, width=R, size=32,
                  weight="bold", fill=ACCENT_AMBER),
            _text("time_span", "TIME", top=380, left=L, width=R, size=20,
                  fill="rgba(255,255,255,0.85)"),
            _text("address_line", "123 Main St  ·  City, State", top=440, left=L,
                  width=R, size=12, fill="rgba(255,255,255,0.5)", spacing=60),
        ],
    }


def minimal():
    """Quiet, serif, low light.

    The restaurant-and-wine-bar one, for rooms where a rock poster is the
    wrong signal. It used to be near-white paper, which read as a wedding
    invitation next to the rest and glared on a phone at night. The restraint
    is the point, not the paper — so it keeps the serif, the hairlines and
    the generous air, and sits in a dark room with the bar lit behind it.
    """
    GOLD = "rgba(214,178,116,0.95)"
    return {
        "background": INK,
        "background_image": BG % "bar-bokeh",
        "objects": [
            _rect(top=0, height=H, fill="rgba(8,7,10,0.72)"),
            _rect(top=26, left=26, width=364, height=1, fill="rgba(214,178,116,0.4)"),
            _rect(top=493, left=26, width=364, height=1, fill="rgba(214,178,116,0.4)"),
            _mark("kicker", top=46, left=153, width=110, height=52,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=62, left=48, width=320,
                  size=12, fill="rgba(255,255,255,0.6)", spacing=380,
                  group="kicker", alt="text"),
            _rect(top=116, left=168, width=80, height=1, fill="rgba(214,178,116,0.5)"),
            _mark("hero", top=160, left=68, width=280, height=88),
            _text("bill", "Artist Name", top=250, left=38, width=340,
                  size=48, family="Georgia", fill="#f2ece2", spacing=-10,
                  anchor="bottom", group="hero", alt="text"),
            _text("live_music", "an evening of live music", top=274, left=38,
                  width=340, size=15, family="Georgia", italic=True,
                  fill="rgba(255,255,255,0.55)"),
            _rect(top=318, left=168, width=80, height=1, fill="rgba(214,178,116,0.5)"),
            _text("date", "DATE", top=344, left=38, width=340, size=26,
                  family="Georgia", fill=GOLD),
            _text("time_span", "TIME", top=384, left=38, width=340, size=16,
                  family="Georgia", fill="rgba(255,255,255,0.72)"),
            _text("address_line", "123 Main St  ·  City, State", top=448, left=38,
                  width=340, size=12, fill="rgba(255,255,255,0.45)", spacing=60),
        ],
    }


def lineup():
    """A night with several acts. The one case the old template could not
    express at all — it had a single artist slot, so a three-band bill
    printed one name."""
    objs = [
        _fade(top=0, height=200, stops=[(0, "rgba(5,5,12,0.92)"), (1, "rgba(5,5,12,0)")]),
        _fade(top=290, height=230, stops=[(0, "rgba(5,5,12,0)"), (1, "rgba(5,5,12,0.94)")]),
        _mark("kicker", top=18, left=158, width=100, height=48,
              var="venue_logo", label="VENUE"),
        _text("venue_name", "VENUE NAME", top=44, left=30, width=356,
              size=15, weight="bold", fill="#ffffff", spacing=320,
              group="kicker", alt="text"),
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
        objs.append(_photo_slot("artist_logo", top=top, left=30, width=104, height=70,
                                label=f"ACT {i + 1}", slot=i, group=g,
                                prefer="logo", fit="contain"))
        objs.append(_text("artist_name", f"ARTIST {i + 1}", top=top + 8, left=148,
                          width=238, size=28, weight="bold", fill="#ffffff",
                          align="left", spacing=-8, slot=i, group=g))
        objs.append(_text("slot_time", "TIME", top=top + 44, left=148, width=238,
                          size=14, fill="rgba(255,255,255,0.65)", align="left",
                          slot=i, group=g))
    objs.append(_rect(top=440, left=30, width=356, height=1, fill="rgba(255,255,255,0.22)"))
    objs.append(_text("address_line", "123 Main St  ·  City, State", top=464, left=30, width=356,
                      size=12, fill="rgba(255,255,255,0.5)", spacing=60))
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
    ("Spotlight", "One photo, edge to edge", spotlight, True, 1),
    ("Headline", "Big name, no photo needed", headline, False, 1),
    ("Marquee", "Framed, like a venue listing", marquee, True, 1),
    ("Poster", "Printed sheet, no photo needed", poster, False, 1),
    ("Split", "Photo beside the details", split, True, 1),
    ("Minimal", "Quiet serif, low light", minimal, False, 1),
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
