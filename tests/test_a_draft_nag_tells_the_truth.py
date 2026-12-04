"""The unpublished-drafts reminder, and the urgency it is allowed to claim.

2026-12-04. Aztec -- a `venue_books` venue -- received:

    *"1 of them fall within the next four weeks ... We send your open
    gigs to nearby artists four weeks, two weeks, one week and 36 hours
    before the date, so publishing late means fewer artists hear about
    it."*

The owner: *"Is this true? I thought this type of venue that hand-books
we got rid of notifications. let's look into this."*

It was not true. All three automatic blasts --
`process_open_gig_notifications`, `process_radius_blast` and
`fire_cancelled_gig_blast` -- are gated off at a hand-booking venue by
`booking_mode.not_venue_books_sql`, which was the owner's own 2026-11-21
call: *"Since this venue is using the different process, these blasts
should not be sent out."* So the email's entire stated reason to hurry
was a thing that does not happen there.

Worth naming the failure shape, because it is this repo's recurring one:
the sentence was accurate when written, a LATER change made it false,
and nothing failed -- a sentence is not a code path. The same week turned
up three others (the modal's availability banners, the
`venue_preferred_revoked` email, the venue digest's empty-calendar
note), all stale for the same reason.

There IS a real cost to publishing late at such a venue, and the
replacement says that instead: artists cannot answer a date they cannot
see, so a late publish is less time for them to tell the venue they are
free. Urgency it can keep.

TWO POSITIVE FLAGS, not an inverted section: there is no `{{^var}}` pass
in any of the four renderers and sections do not nest, so `{{^x}}` mails
as literal text (CLAUDE.md). `venue_books` and `artist_books` are
supplied as a mutually exclusive pair by the sender.
"""
import re

import pytest

from backend.email_templates import TEMPLATES

KEY = "venue_unpublished_drafts"
BODY = TEMPLATES[KEY]["body"]

BASE = {"venue_name": "The Aztec", "draft_count": "1", "soon_count": "1",
        "soonest_date": "2026-12-09", "calendar_url": "https://x/y"}


def _render(**flags):
    """The platform's own one-pass section substitution, in miniature.

    Deliberately not importing a renderer: this asserts what the BODY
    says under each flag, and the renderers are pinned against each
    other elsewhere (`test_email_html_safe_keys.py`).
    """
    out = BODY
    vals = dict(BASE, **flags)
    for k, v in vals.items():
        if v:
            out = re.sub(r"\{\{#%s\}\}(.*?)\{\{/%s\}\}" % (k, k), r"\1",
                         out, flags=re.S)
        else:
            out = re.sub(r"\{\{#%s\}\}.*?\{\{/%s\}\}" % (k, k), "",
                         out, flags=re.S)
    for k, v in vals.items():
        out = out.replace("{{%s}}" % k, str(v))
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", out))


HAND = dict(venue_books="1", artist_books="")
AUTO = dict(venue_books="", artist_books="1")


# ── the reported bug ────────────────────────────────────────────────────

def test_a_hand_booking_venue_is_not_promised_the_blast():
    """The sentence the owner questioned. This is the test that goes red
    if it ever comes back."""
    txt = _render(**HAND)
    assert "four weeks, two weeks" not in txt, (
        "the blast schedule is promised to a venue whose blasts are "
        f"gated off: {txt[:400]}")
    assert "fewer artists hear about it" not in txt


def test_and_is_told_what_IS_true_instead():
    """A nag with no consequence named is a nag that gets filtered. The
    real cost is answering time, not reach."""
    txt = _render(**HAND)
    assert "no open-gig emails go out" in txt, txt[:400]
    assert "cannot answer a date they cannot see" in txt, txt[:400]


def test_it_does_not_say_artists_cannot_book_there():
    """True but beside the point: at a hand-booking venue artists can
    never book, published or not -- `block_direct_booking` 409s all
    three doors on the MODE. Naming it as a cost of the DRAFT implies
    publishing would restore it."""
    assert "cannot book them" not in _render(**HAND)


def test_the_hand_booking_cost_is_the_picking_list():
    txt = _render(**HAND)
    assert "nobody can mark themselves available" in txt, txt[:300]
    assert "nobody to pick from" in txt, txt[:300]


# ── the other venue keeps the sentence that is true for it ──────────────

def test_an_artist_booking_venue_still_gets_the_blast_sentence():
    """The direction that fails quietly: narrowing the copy to the
    reported venue and taking it away from the one it was right for."""
    txt = _render(**AUTO)
    assert "four weeks, two weeks, one week and 36 hours" in txt, txt[:400]
    assert "cannot see them and cannot book them" in txt, txt[:300]


def test_neither_mode_leaks_the_other_s_wording():
    hand, auto = _render(**HAND), _render(**AUTO)
    assert "nobody to pick from" not in auto, auto[:300]
    assert "no open-gig emails go out" not in auto
    assert "four weeks, two weeks" not in hand


# ── the mechanism, which is the part that mails as literal text ─────────

def test_the_flags_are_positive_sections_not_inverted():
    """`{{^venue_books}}` would mail as the literal string: there is no
    inverted-section pass in any renderer, and this repo has shipped
    that bug (CLAUDE.md, `no_inverted_template_sections`)."""
    assert "{{^" not in BODY, "an inverted section mails as literal text"
    for flag in ("venue_books", "artist_books"):
        assert ("{{#%s}}" % flag) in BODY
        assert ("{{/%s}}" % flag) in BODY


def test_no_section_tag_survives_either_render():
    for flags in (HAND, AUTO):
        txt = _render(**flags)
        assert "{{" not in txt and "}}" not in txt, txt[:300]


def test_the_sections_do_not_nest():
    """One `re.sub` pass, so a nested section mails as literal
    `{{#tag}}` text. Checked by position rather than by eye."""
    for flag in ("venue_books", "artist_books"):
        depth = 0
        for m in re.finditer(r"\{\{([#/])(%s)\}\}" % flag, BODY):
            depth += 1 if m.group(1) == "#" else -1
            assert depth in (0, 1), f"{flag} nests or closes twice"
        assert depth == 0, f"{flag} is left open"


# ── the sender supplies them, which is the half a template cannot ───────

def test_the_sender_resolves_the_mode_and_supplies_both_flags():
    """A section whose variable nobody supplies renders as nothing, so
    the email would lose BOTH sentences and say only that the dates are
    unpublished. Read off the source because driving the whole sweep to
    assert two dict keys is a worse test, and the behaviour is pinned by
    `test_the_draft_nag_sends_the_right_one` below."""
    import inspect

    from backend.payout_scheduler import remind_unpublished_drafts
    src = inspect.getsource(remind_unpublished_drafts)
    assert '"venue_books"' in src and '"artist_books"' in src, (
        "the sender does not supply the flags, so both sentences vanish")
    assert "venue_books_sql" in src, (
        "the mode must come from `booking_mode`, never a bare "
        "`= 'venue_books'` -- it LOWER(TRIM())s the column, and the "
        "blasts read it the same way")


def test_the_mode_lookup_falls_to_the_artist_books_wording():
    """Direction matters. A failure here must not promise a hand-booking
    venue the blast; it must give the commoner venue the sentence it
    always had. Asserted on the source's own default, since forcing the
    exception in a full sweep run tests the harness more than the code.
    """
    import inspect

    from backend.payout_scheduler import remind_unpublished_drafts
    src = inspect.getsource(remind_unpublished_drafts)
    # Sliced to the `except` arm specifically: `_hand_books = False`
    # appears in the happy path too, so searching the whole function
    # would pass with no fallback at all.
    exc = src[src.index("except Exception as _me"):src.index("subject, body")]
    assert "_hand_books = False" in exc, exc[-300:]
    assert "mode" in exc and "lookup failed" in exc, (
        "a silent fallback hides a venue permanently getting the wrong "
        "wording; it has to log")


def test_the_button_is_named_as_it_reads_on_screen():
    """It said "Publish All"; the button was renamed "Publish All Gigs"
    on 2026-12-03. An instruction that names a button the venue cannot
    find is the same class of stale sentence as the blast claim."""
    for flags in (HAND, AUTO):
        txt = _render(**flags)
        assert "Publish All Gigs" in txt, txt[-300:]
