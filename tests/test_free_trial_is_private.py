"""A venue's free trial is between GigsFill and that venue.

2026-11-17, the owner, twice: *"we need to remove the banner that says 'Free
Trial Venue', this info is not for anyone to know but me and the venue. we
already tell the artist that Venue Demo pays you directly."* And, on the
booking email: *"same issue with email and templates, i booked gig, received
this in email '🎟 Free Trial venue: GigsFill is not processing payment for this
gig...' remove all of this!"*

What the artist needs is **who pays them**, and every surface already says it
-- the gig modal's "Who pays the artist" row, the calendar card's "Venue pays
you direct" pill, and the booking email's `{{pays_artist}}` block, all from
the one sentence in `services/billing_mode.disclosure`. What goes is the
commercial arrangement, which is nobody else's business.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Where an artist reads about a gig and its money. `gig-modal.js` is NOT on
# this list because it serves both sides from one file -- the venue's own
# banner legitimately says the words. `test_the_gig_modal_keeps_the_banner_
# for_the_venue` is what holds that one to the venue branch.
ARTIST_SURFACES = [
    "app/static/js/artist-stripe-payment.js",
    "app/static/js/artist.book-gigs.js",
    "app/static/js/band-splits.js",
    "app/artist-book-gigs.html",
]


def _code(path):
    """The file with its comments stripped: a note explaining why the wording
    went is not the wording."""
    src = pathlib.Path(ROOT, path).read_text()
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$|(?<=[;,)}])\s*//.*$", "", src)


def test_no_artist_surface_mentions_a_free_trial():
    for path in ARTIST_SURFACES:
        code = _code(path)
        for word in ("Free Trial", "free trial", "Free trial"):
            assert word not in code, f"{word!r} still reaches the artist in {path}"


def test_the_gig_modal_keeps_the_banner_for_the_venue():
    """The venue's own copy stays -- it is their card that will not be
    charged, and they need to know before an artist books."""
    src = pathlib.Path(ROOT, "app/static/js/gig-modal.js").read_text()
    banner = src[src.index("if (data.is_free_trial"):]
    banner = banner[:banner.index("\n  }")]
    assert "_isVenueView" in banner, "venue viewers only"
    assert "your card will not be charged" in banner
    assert "vType === 'artist'" not in banner, (
        "and there is no artist branch left to re-enable by accident")


def test_the_artist_still_learns_who_pays_them():
    """Removing the banner must not remove the disclosure. Three surfaces,
    one sentence, all from `billing_mode.disclosure`."""
    modal = pathlib.Path(ROOT, "app/static/js/gig-modal.js").read_text()
    assert "_p.artist" in modal, "the Who pays the artist row"
    card = pathlib.Path(ROOT, "app/static/js/artist.book-gigs.js").read_text()
    assert "Venue pays you direct" in card, "the calendar card pill"
    tpl = pathlib.Path(ROOT, "backend/email_templates.py").read_text()
    booked = tpl[tpl.index('"artist_gig_booked": {'):
                 tpl.index('"artist_gig_cancelled": {')]
    assert "{{pays_artist}}" in booked, "the booking email's own line"


def test_the_artist_emails_carry_no_trial_block():
    tpl = pathlib.Path(ROOT, "backend/email_templates.py").read_text()
    starts = {k: tpl.index(f'"{k}": {{') for k in
              ("artist_gig_booked", "artist_gig_cancelled",
               "venue_gig_booked", "venue_gig_cancelled")}
    order = sorted(starts.items(), key=lambda kv: kv[1])
    bodies = {}
    for i, (key, at) in enumerate(order):
        end = order[i + 1][1] if i + 1 < len(order) else len(tpl)
        bodies[key] = tpl[at:end]
    assert "is_free_trial" not in bodies["artist_gig_booked"]
    assert "is_free_trial" not in bodies["artist_gig_cancelled"]
    # The venue's own copies stay: their card, their arrangement.
    assert "is_free_trial" in bodies["venue_gig_booked"]
    assert "is_free_trial" in bodies["venue_gig_cancelled"]


def test_only_the_venue_templates_use_the_flag():
    """Belt and braces on the count, so a new artist template cannot pick the
    block back up by being pasted from an old one."""
    tpl = pathlib.Path(ROOT, "backend/email_templates.py").read_text()
    assert tpl.count("{{#is_free_trial}}") == 2
    for m in re.finditer(r"\{\{#is_free_trial\}\}(.{0,500})", tpl, re.S):
        chunk = m.group(1)
        assert ("your credit card" in chunk.lower()
                or "your card was not charged" in chunk.lower()), chunk[:120]


def test_the_dispatch_still_computes_the_flag():
    """The venue templates need it, so `_venue_on_free_trial` stays -- and it
    must keep telling a free trial apart from self-pay, which share a
    column."""
    src = pathlib.Path(ROOT, "backend/services/email_dispatch.py").read_text()
    fn = src[src.index("def _venue_on_free_trial"):]
    fn = fn[:fn.index("\ndef ", 1)]
    assert "payments_suspended" in fn
    assert "self_pay" in fn, (
        "without this test every self-pay booking was labelled Free Trial")
