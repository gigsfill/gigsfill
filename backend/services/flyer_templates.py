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

# Two colours per design, and the second one does all the work: a rule, a
# date, a block, and the tone the photograph is pulled toward. Posters that
# commit to two colours read from across a room; posters that use five read
# as a slide. These are far enough apart that the gallery looks like seven
# designs rather than one design seven times.
ACID = "#e4ff3d"
HOT = "#ff2d6f"
GOLD = "#e8b457"
ICE = "#49d7ff"

# The faces. Everything was Trebuchet and Georgia, which is most of why the
# layouts read as templates however carefully they were set — a gig poster is
# mostly one word at great size, and the character of it is the face that
# word is in. Loaded from Google Fonts by the editor before anything renders.
DISPLAY = "Anton"               # condensed heavy — the workhorse of the form
DISPLAY_WIDE = "Archivo Black"  # wide heavy grotesque
CONDENSED = "Bebas Neue"        # tall condensed caps, for kickers and dates
DETAIL = "Oswald"               # the small print
SERIF = "DM Serif Display"      # high-contrast serif, for the quiet one

# Tracking is wide or it is nothing. Fabric draws text glyph by glyph as
# soon as charSpacing is set, advancing by each character's own measured
# width, which for a condensed face does not add up to the kerned string —
# small values show as ragged gaps ("SAT UR D AY") rather than as tracking.
# Above roughly 0.15em the intended gap swamps the error and it reads
# correctly, which is exactly the range an all-caps kicker wants anyway.


def _text(var, text, *, top, left=0, width=W, size=28, family="Trebuchet MS",
          fill="#ffffff", align="center", weight="normal", spacing=0, italic=False,
          slot=None, group=None, anchor="top", alt=None, line_height=1.1,
          blend=None, shadow=None):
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
        "angle": 0, "opacity": 1, "lineHeight": line_height,
        "shadow": ({"color": shadow[0], "blur": shadow[1],
                    "offsetX": shadow[2], "offsetY": shadow[3],
                    "affectStroke": False, "nonScaling": False} if shadow else None),
        # Fabric passes this straight to the 2D context. `screen` makes white
        # type lift off a dark photograph instead of sitting on top of it;
        # `multiply` lets a block of colour take the photograph's texture
        # rather than cover it. It is the difference between layers that have
        # been composited and layers that have been stacked.
        "globalCompositeOperation": blend or "source-over",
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
          flag=None, shadow=None, blend=None):
    o = {
        "type": "rect", "version": "5.3.1", "originX": "left", "originY": "top",
        "left": left, "top": top, "width": width, "height": height,
        "fill": fill, "scaleX": 1, "scaleY": 1, "angle": 0, "opacity": opacity,
        "rx": 0, "ry": 0, "stroke": None, "strokeWidth": 0,
        "shadow": ({"color": shadow[0], "blur": shadow[1],
                    "offsetX": shadow[2], "offsetY": shadow[3],
                    "affectStroke": False, "nonScaling": False} if shadow else None),
        "globalCompositeOperation": blend or "source-over",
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


def _grain(opacity=0.5):
    """One sheet of print grain over everything, in `overlay`.

    Everything a canvas draws is mathematically clean — flat fills, perfect
    gradient ramps, type with no edge at all — and that cleanliness is the
    tell. A single layer of fine noise over the whole thing puts a slight
    tooth on every surface at once and it stops looking like a screenshot of
    a canvas. Last in the list, so it sits over the type as well as the
    picture: grain under the type is a background texture, grain over
    everything is a print.

    Authored at export size and scaled down, so it stays fine when the flyer
    exports at 1080 instead of turning to mush.
    """
    return {
        "type": "image", "version": "5.3.1", "originX": "left", "originY": "top",
        "left": 0, "top": 0, "width": 1080, "height": 1350,
        "scaleX": W / 1080, "scaleY": H / 1350,
        "src": "/app/static/img/flyer-bg/grain.jpg",
        "crossOrigin": None, "filters": [],
        "angle": 0, "opacity": opacity, "shadow": None,
        "globalCompositeOperation": "overlay",
        # Locked, and it has to be. This is a full-canvas object sitting on
        # top of everything, so left clickable it would intercept every
        # click in the editor and you could never select anything again.
        # `_layerLocked` is already understood by loadCanvasData's reviver
        # and is in the save whitelist, so it stays locked across a reopen
        # while still being visible (and deletable) in the layers panel.
        "selectable": False, "evented": False,
        "_layerLocked": True,
        "_isGrain": True,
    }


def _band(*, top, height, left=0, width=W, fill="rgba(0,0,0,0.55)", rule=None,
          rule_h=3):
    """A horizontal block for the headline to live inside.

    The hero is sometimes two lines of 92px type and sometimes a band's
    wordmark, which is wide and short and cannot fill a tall slot however
    large you draw it. Centring either one in the same open space leaves a
    void above or below it, and a void in the middle of a poster reads as
    an unfinished poster.

    A band takes the vertical space itself. The headline sits inside it at
    whatever height it happens to be, the rules mark the edges, and the
    page is full either way.
    """
    out = [_rect(top=top, left=left, width=width, height=height, fill=fill)]
    if rule:
        out.append(_rect(top=top, left=left, width=width, height=rule_h, fill=rule))
        out.append(_rect(top=top + height - rule_h, left=left, width=width,
                         height=rule_h, fill=rule))
    return out


def _photo_slot(var, *, top, left, width, height, label=None, slot=None, group=None,
                prefer="photo", fit="cover", alt=None, tone=None):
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
    if tone:
        o["_tplTone"] = tone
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


def spotlight():
    """One photograph, duotoned, with the name set across the bottom of it.

    The shape most gig posters take, and the one the whole rebuild was for.
    Three things make it a poster rather than a photo with a caption: the
    picture is reduced to two colours so the type can sit on it; the name is
    set in condensed display type large enough to read across a room; and
    everything hangs off one hard left margin.
    """
    return {
        "background": INK,
        "background_image": BG % "neon-night",
        "objects": [
            _photo_slot("artist_logo", top=0, left=0, width=W, height=H,
                        label="BAND PHOTO", tone=ACID),
            _fade(top=0, height=150, stops=[(0, "rgba(4,5,10,0.85)"), (1, "rgba(4,5,10,0)")]),
            _fade(top=150, height=370,
                  stops=[(0, "rgba(4,5,10,0)"), (0.36, "rgba(4,5,10,0.66)"),
                         (0.64, "rgba(4,5,10,0.93)"), (1, "rgba(4,5,10,1)")]),
            _mark("kicker", top=22, left=22, width=112, height=54,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=30, left=22, width=372,
                  size=15, family=CONDENSED, fill=ACID, align="left", spacing=260,
                  group="kicker", alt="text"),
            _mark("hero", top=296, left=22, width=330, height=92),
            _text("bill", "ARTIST NAME", top=388, left=20, width=376,
                  size=84, family=DISPLAY, fill="#ffffff", align="left",
                  spacing=-20, anchor="bottom", group="hero", alt="text",
                  line_height=0.84, shadow=("rgba(0,0,0,0.55)", 26, 0, 6)),
            _rect(top=402, left=22, width=72, height=7, fill=ACID, blend="screen"),
            _text("date", "DATE", top=420, left=22, width=250, size=30,
                  family=CONDENSED, fill="#ffffff", align="left", spacing=0),
            _text("time_span", "TIME", top=456, left=22, width=250, size=15,
                  family=DETAIL, fill="rgba(255,255,255,0.72)", align="left"),
            _text("address_line", "123 Main St  ·  City, State", top=486, left=22,
                  width=372, size=11, family=DETAIL,
                  fill="rgba(255,255,255,0.5)", align="left"),
            _grain(0.5),
        ],
    }


def headline():
    """No photograph at all: the name is the whole poster.

    Set as large as the longest word will allow and stacked tight, which is
    what a band with nothing to show still deserves — and most rooms have no
    usable picture of the act they booked. The date sits in a solid block of
    the accent, because a flyer people act on is a flyer whose date they
    could not miss.
    """
    return {
        "background": INK,
        "background_image": BG % "club-haze",
        "objects": [
            _fade(top=0, height=210, stops=[(0, "rgba(5,6,13,0.9)"), (1, "rgba(5,6,13,0)")]),
            _fade(top=250, height=270, stops=[(0, "rgba(5,6,13,0)"), (1, "rgba(5,6,13,0.95)")]),
            _mark("kicker", top=26, left=153, width=110, height=54,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=36, left=30, width=356,
                  size=16, family=CONDENSED, fill=ICE, spacing=300,
                  group="kicker", alt="text"),
            _rect(top=86, left=176, width=64, height=2, fill="rgba(255,255,255,0.3)"),
        ] + _band(top=126, height=200, rule=ICE) + [
            _mark("hero", top=150, left=30, width=356, height=152),
            _text("bill", "ARTIST NAME", top=312, left=16, width=384,
                  size=92, family=DISPLAY, fill="#ffffff", spacing=-22,
                  anchor="bottom", group="hero", alt="text", line_height=0.82),
            _text("date", "DATE", top=358, left=30, width=356, size=42,
                  family=CONDENSED, fill=ICE, blend="screen"),
            _text("time_span", "TIME", top=412, left=30, width=356, size=18,
                  family=DETAIL, fill="rgba(255,255,255,0.86)"),
            _rect(top=452, left=176, width=64, height=2, fill="rgba(255,255,255,0.22)"),
            _text("address_line", "123 Main St  ·  City, State", top=474, left=30,
                  width=356, size=12, family=DETAIL,
                  fill="rgba(255,255,255,0.55)"),
            _grain(0.45),
        ],
    }


def marquee():
    """Billing, not a poster: the room's name across the top, the picture
    framed under it, the act below. What a venue's own listing looks like —
    and the one here that puts the venue first on purpose, for rooms whose
    regulars come for the room."""
    return {
        "background": INK,
        "background_image": BG % "oak-bar",
        "objects": [
            _rect(top=0, height=H, fill="rgba(6,8,14,0.72)"),
            _rect(top=16, left=16, width=384, height=66, fill=GOLD),
            _text("venue_name", "VENUE NAME", top=34, left=30, width=356,
                  size=28, family=CONDENSED, fill=INK, spacing=180),
            _photo_slot("artist_logo", top=98, left=16, width=384, height=206,
                        label="BAND PHOTO", tone=GOLD),
            _fade(top=228, left=16, width=384, height=76,
                  stops=[(0, "rgba(6,8,14,0)"), (1, "rgba(6,8,14,0.92)")]),
            _mark("hero", top=314, left=48, width=320, height=62),
            _text("bill", "ARTIST NAME", top=378, left=18, width=380,
                  size=52, family=DISPLAY_WIDE, fill="#ffffff", spacing=-14,
                  anchor="bottom", group="hero", alt="text", line_height=0.9),
            _rect(top=392, left=168, width=80, height=3, fill=GOLD, blend="screen"),
            _text("date", "DATE", top=408, left=30, width=356, size=28,
                  family=CONDENSED, fill=GOLD, spacing=0),
            _text("time_span", "TIME", top=444, left=30, width=356, size=16,
                  family=DETAIL, fill="rgba(255,255,255,0.8)"),
            _photo_slot("venue_logo", top=466, left=30, width=84, height=32,
                        label="VENUE", group="footer", prefer="logo", fit="contain"),
            _text("address_line", "123 Main St  ·  City, State", top=476, left=128,
                  width=258, size=11, family=DETAIL, align="left",
                  fill="rgba(255,255,255,0.5)", group="footer"),
            _grain(0.42),
        ],
    }


def poster():
    """The date, enormous.

    A printed sheet on a wall with the day's numeral used as the picture —
    the oldest device in the form, and the only one of these that works with
    nothing but a name and a date. It is what you reach for when the band
    sent nothing and the gig is next Friday.
    """
    SX, SY, SW, SH = 26, 28, 364, 464
    L, R = SX + 22, SW - 44
    return {
        "background": INK,
        "background_image": BG % "concrete",
        "objects": [
            _rect(top=SY, left=SX, width=SW, height=SH, fill="#0a0b12",
                  shadow=("rgba(0,0,0,0.8)", 28, 0, 10)),
            _rect(top=SY, left=SX, width=SW, height=8, fill=HOT),
            _rect(top=SY + SH - 8, left=SX, width=SW, height=8, fill=HOT),
            _mark("kicker", top=52, left=153, width=110, height=54,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=66, left=L, width=R,
                  size=17, family=CONDENSED, fill=HOT, spacing=300,
                  group="kicker", alt="text"),
            _rect(top=124, left=L, width=R, height=1, fill="rgba(255,255,255,0.18)"),
            # The numeral and the month share a baseline: the number is the
            # picture, the month and weekday are a caption to it.
            _text("day_num", "31", top=288, left=L - 4, width=168, size=150,
                  family=DISPLAY, fill="#ffffff", align="left", spacing=-12,
                  anchor="bottom"),
            _text("month_year", "MONTH YEAR", top=196, left=L + 168, width=R - 168,
                  size=30, family=CONDENSED, fill=HOT, align="left", spacing=0),
            _text("weekday", "WEEKDAY", top=234, left=L + 170, width=R - 170,
                  size=17, family=DETAIL, fill="rgba(255,255,255,0.75)",
                  align="left", spacing=0),
            _text("time_span", "TIME", top=260, left=L + 170, width=R - 170,
                  size=15, family=DETAIL, fill="rgba(255,255,255,0.6)", align="left"),
            _rect(top=312, left=L, width=R, height=2, fill="rgba(255,255,255,0.22)"),
            _mark("hero", top=330, left=L, width=R, height=76),
            _text("bill", "ARTIST NAME", top=394, left=L - 2, width=R + 4,
                  size=56, family=DISPLAY, fill="#ffffff", align="left",
                  spacing=-14, anchor="bottom", group="hero", alt="text",
                  line_height=0.86),
            _rect(top=410, left=L, width=56, height=5, fill=HOT),
            _text("address_line", "123 Main St  ·  City, State", top=438, left=L,
                  width=R, size=12, family=DETAIL,
                  fill="rgba(255,255,255,0.5)", align="left"),
            _grain(0.55),
        ],
    }


def split():
    """Photograph down one side, facts down the other.

    The asymmetric one, and the only design here where the band's picture and
    the band's name are read side by side rather than stacked. It survives a
    tight headshot, which a full-bleed layout does not.
    """
    return {
        "background": INK,
        "background_image": BG % "brick-dark",
        "objects": [
            _photo_slot("artist_logo", top=0, left=0, width=186, height=H,
                        label="BAND PHOTO", tone=ICE),
            _fade(top=0, left=0, width=186, height=H,
                  stops=[(0, "rgba(4,6,14,0.15)"), (1, "rgba(4,6,14,0.78)")]),
            _rect(top=0, left=186, width=230, height=H, fill="rgba(5,7,14,0.82)"),
            _rect(top=0, left=186, width=5, height=H, fill=ICE),
            _mark("kicker", top=30, left=206, width=108, height=50,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=40, left=206, width=190,
                  size=14, family=CONDENSED, fill=ICE, align="left", spacing=200,
                  group="kicker", alt="text"),
        ] + _band(top=108, left=191, width=225, height=190,
                  fill="rgba(0,0,0,0.4)", rule=ICE, rule_h=2) + [
            # 192x150 is the shape the typeset name wants; a 3:1 wordmark
            # fitted into it covers 43% and `markFillsSlot` rejects it, so
            # the one design that could show a band's mark beside their
            # photograph showed type instead. The mark gets a slot its own
            # shape, centred in the band; the name is positioned separately.
            _mark("hero", top=160, left=206, width=192, height=86),
            _text("bill", "ARTIST NAME", top=286, left=204, width=196,
                  size=52, family=DISPLAY, fill="#ffffff", align="left",
                  spacing=-14, anchor="bottom", group="hero", alt="text",
                  line_height=0.84),
            _text("date", "DATE", top=326, left=206, width=190, size=30,
                  family=CONDENSED, fill=ICE, align="left", blend="screen"),
            _text("time_span", "TIME", top=366, left=206, width=190, size=15,
                  family=DETAIL, fill="rgba(255,255,255,0.78)", align="left"),
            _rect(top=440, left=206, width=40, height=2, fill="rgba(255,255,255,0.25)"),
            _text("address_line", "123 Main St  ·  City, State", top=460, left=206,
                  width=190, size=11, family=DETAIL,
                  fill="rgba(255,255,255,0.5)", align="left"),
            _grain(0.42),
        ],
    }


def minimal():
    """Quiet, serif, low light.

    For the restaurants and wine bars where a condensed rock face is the
    wrong signal entirely. The restraint is the point: one high-contrast
    serif, two hairlines, a great deal of air, and the room lit behind it.
    """
    return {
        "background": INK,
        "background_image": BG % "bar-bokeh",
        "objects": [
            _rect(top=0, height=H, fill="rgba(8,7,10,0.74)"),
            _rect(top=24, left=24, width=368, height=1, fill="rgba(232,180,87,0.45)"),
            _rect(top=495, left=24, width=368, height=1, fill="rgba(232,180,87,0.45)"),
            _mark("kicker", top=50, left=153, width=110, height=52,
                  var="venue_logo", label="VENUE"),
            _text("venue_name", "VENUE NAME", top=66, left=48, width=320,
                  size=13, family=DETAIL, fill="rgba(255,255,255,0.6)", spacing=340,
                  group="kicker", alt="text"),
            _rect(top=122, left=188, width=40, height=1, fill="rgba(232,180,87,0.6)"),
            _mark("hero", top=168, left=68, width=280, height=86),
            _text("bill", "Artist Name", top=256, left=36, width=344,
                  size=54, family=SERIF, fill="#f4efe6", spacing=-6,
                  anchor="bottom", group="hero", alt="text", line_height=0.94),
            _text("live_music", "an evening of live music", top=280, left=36,
                  width=344, size=15, family=SERIF, italic=True,
                  fill="rgba(255,255,255,0.5)"),
            _rect(top=326, left=188, width=40, height=1, fill="rgba(232,180,87,0.6)"),
            _text("date", "DATE", top=352, left=36, width=344, size=28,
                  family=SERIF, fill=GOLD),
            _text("time_span", "TIME", top=396, left=36, width=344, size=15,
                  family=DETAIL, fill="rgba(255,255,255,0.68)"),
            _text("address_line", "123 Main St  ·  City, State", top=452, left=36,
                  width=344, size=11, family=DETAIL,
                  fill="rgba(255,255,255,0.45)"),
            _grain(0.38),
        ],
    }


def lineup():
    """A night with several acts, billed in running order.

    The one case the old template could not express at all — it had a single
    artist slot, so a three-band bill printed one name. Set like a listing:
    the date large at the top, then each act on its own line with its set
    time, because on a multi-act night that is the information people are
    actually reading for.
    """
    objs = [
        _fade(top=0, height=210, stops=[(0, "rgba(4,4,10,0.94)"), (1, "rgba(4,4,10,0)")]),
        _fade(top=286, height=234, stops=[(0, "rgba(4,4,10,0)"), (1, "rgba(4,4,10,0.95)")]),
        _mark("kicker", top=18, left=158, width=100, height=48,
              var="venue_logo", label="VENUE"),
        _text("venue_name", "VENUE NAME", top=28, left=30, width=356,
              size=16, family=CONDENSED, fill="#ffffff", spacing=300,
              group="kicker", alt="text"),
        _text("date", "DATE", top=72, left=30, width=356, size=42,
              family=DISPLAY, fill=HOT, spacing=-6, blend="screen"),
        _rect(top=130, left=30, width=356, height=2, fill="rgba(255,255,255,0.25)"),
        _text("live_music", "LIVE  TONIGHT", top=144, left=30, width=356,
              size=14, family=DETAIL, fill="rgba(255,255,255,0.6)", spacing=300),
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
        objs.append(_text("artist_name", f"ARTIST {i + 1}", top=top + 4, left=148,
                          width=238, size=36, family=DISPLAY, fill="#ffffff",
                          align="left", spacing=-8, slot=i, group=g))
        objs.append(_text("slot_time", "TIME", top=top + 46, left=148, width=238,
                          size=15, family=DETAIL, fill="rgba(255,255,255,0.65)",
                          align="left", slot=i, group=g))
    objs.append(_rect(top=442, left=30, width=356, height=2, fill="rgba(255,255,255,0.25)"))
    objs.append(_text("address_line", "123 Main St  ·  City, State", top=466, left=30,
                      width=356, size=12, family=DETAIL,
                      fill="rgba(255,255,255,0.5)"))
    objs.append(_grain(0.42))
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
    ("Marquee", "Billing, venue first", marquee, True, 1),
    ("Poster", "The date, enormous", poster, False, 1),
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
